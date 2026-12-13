"""
Data-grounded kirana chatbot and catalog search.

Every price, margin, status, and stock count comes from `catalog.py`, the
shopkeeper's scan, or the shopkeeper's edited order — never from an LLM.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date as Date
from typing import Any, Literal, Optional

from rapidfuzz import fuzz, process

import catalog
import gemini
import recommender
from config import settings
from models import (
    ChatItemSuggestion,
    ChatRequest,
    ChatResponse,
    FestivalInfo,
    ScanLine,
    Status,
)

log = logging.getLogger("radar.chatbot")

MAX_QTY = 500
MAX_CATALOG_CONTEXT = 36
MAX_SUGGESTIONS = 8

CHAT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "reply": {"type": "STRING"},
        "festival": {"type": "STRING"},
        "items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "catalog_id": {"type": "STRING"},
                    "action": {"type": "STRING"},
                    "qty": {"type": "INTEGER"},
                    "reason": {"type": "STRING"},
                },
                "required": ["catalog_id", "action", "qty", "reason"],
            },
        },
        "quick_replies": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
        },
    },
    "required": ["reply", "items", "quick_replies"],
}

_STOP_WORDS = {
    "what", "is", "the", "price", "rate", "rates", "cost", "margin", "profit",
    "of", "for", "on", "my", "shelf", "how", "much", "many", "should", "i",
    "stock", "buy", "order", "check", "tell", "me", "about", "do", "you",
    "have", "we", "any", "kirana", "shop", "rupees", "rs", "mrp", "please",
    "today", "tomorrow", "with", "and", "or", "in", "to", "a", "an", "are",
    "items", "item", "product", "products", "festival", "festivals", "best",
    "top", "low", "high", "need", "needed", "missing", "status", "summary",
    "summarize", "summarise", "audit", "overview", "report", "review",
    "hi", "hello", "hey", "help", "can", "could", "would", "suggest",
    "recommend", "recommendations", "show", "list", "give", "get", "which",
    "kya", "kitna", "ka", "ki", "ke", "hai", "hain", "munafa", "kam",
}

_FESTIVAL_SHORT_ALIASES: dict[str, str] = {
    "eid": "Eid ul-Fitr",
    "rakhi": "Raksha Bandhan",
    "ganesh": "Ganesh Chaturthi",
    "chhath": "Chhath Puja",
    "sankranti": "Makar Sankranti",
    "shivratri": "Maha Shivratri",
}

_CATEGORY_SYNONYMS: dict[str, str] = {
    "dry fruit": "Dry Fruits",
    "sweet": "Sweets",
    "spice": "Spices",
    "pulse": "Pulses",
    "snack": "Snacks",
    "biscuit": "Biscuits",
    "beverage": "Beverages",
    "staple": "Staples",
    "gift": "Festive Gifting",
    "gifting": "Festive Gifting",
}


# ---------------------------------------------------------------------------
# Catalog search (shared by GET /catalog and chat grounding)
# ---------------------------------------------------------------------------
def search_catalog(
    q: str = "",
    category: str = "",
    limit: int = 30,
) -> list[catalog.CatalogItem]:
    """Search catalog items by category, substring match, and rapidfuzz fallback."""
    items = list(catalog.load_catalog())

    cat_needle = (category or "").strip().lower()
    if cat_needle:
        exact = [item for item in items if item.category.lower() == cat_needle]
        items = exact if exact else [item for item in items if cat_needle in item.category.lower()]

    query = " ".join((q or "").lower().split())
    if not query:
        return items[:limit]

    scored: list[tuple[int, int, catalog.CatalogItem]] = []
    matched_ids: set[str] = set()

    for idx, item in enumerate(items):
        name_l = item.name.lower()
        cat_l = item.category.lower()
        if name_l == query or query in item.aliases:
            rank = 0
        elif name_l.startswith(query) or any(a.startswith(query) for a in item.aliases):
            rank = 1
        elif query in name_l:
            rank = 2
        elif any(query in a for a in item.aliases):
            rank = 3
        elif query in cat_l:
            rank = 4
        else:
            continue
        scored.append((rank, idx, item))
        matched_ids.add(item.id)

    scored.sort(key=lambda row: (row[0], row[1]))
    results = [row[2] for row in scored]

    if len(results) < limit:
        remaining = [item for item in items if item.id not in matched_ids]
        if remaining:
            choices: list[str] = []
            choice_items: list[catalog.CatalogItem] = []
            for item in remaining:
                for text in (item.name.lower(), *item.aliases, item.category.lower()):
                    choices.append(text)
                    choice_items.append(item)

            fuzzy_hits = process.extract(
                query,
                choices,
                scorer=fuzz.WRatio,
                score_cutoff=65.0,
                limit=limit * 3,
            )
            for _, _, pos in fuzzy_hits:
                item = choice_items[pos]
                if item.id not in matched_ids:
                    matched_ids.add(item.id)
                    results.append(item)
                    if len(results) >= limit:
                        break

    return results[:limit]


# ---------------------------------------------------------------------------
# Authoritative shop / shelf / order context
# ---------------------------------------------------------------------------
@dataclass
class _OrderRow:
    catalog_id: str
    item: str
    category: str
    raw_qty: int
    qty: int
    buy: float
    sell: float
    margin: float
    margin_pct: float
    low_margin: bool
    have: Optional[int]
    target: Optional[int]
    status: Optional[Status]
    estimate: bool
    in_catalog: bool


@dataclass
class _ChatContext:
    today: Date
    city: str
    festival: Optional[catalog.Festival]
    has_scan: bool
    shelf_map: dict[str, int]
    order_rows: list[_OrderRow]
    order_by_id: dict[str, _OrderRow]
    total_buy: float
    exp_revenue: float
    exp_profit: float
    low_margin_count: int


def _clamp_qty(value: Any, default: int = 0) -> int:
    try:
        return max(0, min(MAX_QTY, int(round(float(value)))))
    except (TypeError, ValueError, OverflowError):
        return default


def _build_context(request: ChatRequest) -> _ChatContext:
    today = request.date or Date.today()
    city = request.shop.city if request.shop else ""
    festival = catalog.pick_festival(today, city, request.festival)

    known = catalog.by_id()
    by_name_lower = {item.name.lower(): item for item in catalog.load_catalog()}

    shelf_map: dict[str, int] = {}
    for line in request.scan:
        cat_item = known.get(line.catalog_id) if line.catalog_id else None
        if cat_item is None:
            cat_item, _ = catalog.match_item(line.catalog_name or line.item)
        if cat_item is None:
            continue
        shelf_map[cat_item.id] = shelf_map.get(cat_item.id, 0) + max(0, line.qty)

    has_scan = bool(request.scan)

    order_rows: list[_OrderRow] = []
    order_by_id: dict[str, _OrderRow] = {}
    for line in request.order:
        cat_item = known.get(line.catalog_id) if line.catalog_id else by_name_lower.get(line.item.lower())
        if line.buy > 0 or line.sell > 0:
            buy = round(max(0.0, float(line.buy)), 2)
            sell = round(max(0.0, float(line.sell)), 2)
            estimate = False
        elif cat_item is not None:
            buy = cat_item.buy
            sell = cat_item.sell
            estimate = True
        else:
            buy = round(max(0.0, float(line.buy)), 2)
            sell = round(max(0.0, float(line.sell)), 2)
            estimate = False

        margin, margin_pct, low_margin = catalog.money(buy, sell)
        raw_qty = max(0, line.qty)
        qty = _clamp_qty(raw_qty)

        target: Optional[int] = line.target
        if target is None and cat_item is not None:
            target = catalog.target_units(cat_item, festival)

        have: Optional[int] = None
        if cat_item is not None and cat_item.id in shelf_map:
            have = shelf_map[cat_item.id]
        elif line.have is not None:
            have = max(0, line.have)
        elif has_scan:
            have = 0

        status: Optional[Status] = (
            catalog.status_for(have, target or 0) if have is not None else None
        )

        row = _OrderRow(
            catalog_id=cat_item.id if cat_item else (line.catalog_id or catalog.slugify(line.item)),
            item=cat_item.name if cat_item else line.item,
            category=cat_item.category if cat_item else (line.category or "Other"),
            raw_qty=raw_qty,
            qty=qty,
            buy=buy,
            sell=sell,
            margin=margin,
            margin_pct=margin_pct,
            low_margin=low_margin,
            have=have,
            target=target,
            status=status,
            estimate=estimate,
            in_catalog=cat_item is not None,
        )
        order_rows.append(row)
        if cat_item is not None and cat_item.id not in order_by_id:
            order_by_id[cat_item.id] = row

    total_buy = round(sum(r.raw_qty * r.buy for r in order_rows), 2)
    exp_revenue = round(sum(r.raw_qty * r.sell for r in order_rows), 2)
    exp_profit = round(exp_revenue - total_buy, 2)
    low_margin_count = sum(1 for r in order_rows if r.low_margin)

    return _ChatContext(
        today=today,
        city=city,
        festival=festival,
        has_scan=has_scan,
        shelf_map=shelf_map,
        order_rows=order_rows,
        order_by_id=order_by_id,
        total_buy=total_buy,
        exp_revenue=exp_revenue,
        exp_profit=exp_profit,
        low_margin_count=low_margin_count,
    )


def _suggestion_for_item(
    cat_item: catalog.CatalogItem,
    ctx: _ChatContext,
    festival: Optional[catalog.Festival],
    *,
    action: Literal["order", "skip", "info"] = "info",
    qty: Optional[int] = None,
    reason: str = "",
) -> ChatItemSuggestion:
    """Hydrate one catalog item with authoritative prices, margins, and shelf status."""
    order_row = ctx.order_by_id.get(cat_item.id)
    if order_row is not None:
        buy = order_row.buy
        sell = order_row.sell
        margin = order_row.margin
        margin_pct = order_row.margin_pct
        low_margin = order_row.low_margin
        estimate = order_row.estimate
    else:
        buy = cat_item.buy
        sell = cat_item.sell
        margin, margin_pct, low_margin = catalog.money(buy, sell)
        estimate = True

    have: Optional[int] = None
    if cat_item.id in ctx.shelf_map:
        have = ctx.shelf_map[cat_item.id]
    elif order_row is not None and order_row.have is not None:
        have = order_row.have
    elif ctx.has_scan:
        have = 0

    if order_row is not None and order_row.target is not None:
        target = order_row.target
    else:
        target = catalog.target_units(cat_item, festival)

    status: Optional[Status] = catalog.status_for(have, target) if have is not None else None

    if qty is None:
        if action == "skip":
            resolved_qty = 0
        elif have is not None:
            resolved_qty = max(0, target - have)
        else:
            resolved_qty = target
    else:
        resolved_qty = _clamp_qty(qty)

    return ChatItemSuggestion(
        catalog_id=cat_item.id,
        item=cat_item.name,
        category=cat_item.category,
        action=action,
        qty=resolved_qty,
        buy=buy,
        sell=sell,
        margin=margin,
        margin_pct=margin_pct,
        low_margin=low_margin,
        have=have,
        target=target,
        status=status,
        estimate=estimate,
        reason=reason,
    )


def _suggestion_from_order_row(row: _OrderRow, *, action: Literal["order", "skip", "info"], reason: str) -> ChatItemSuggestion:
    return ChatItemSuggestion(
        catalog_id=row.catalog_id,
        item=row.item,
        category=row.category,
        action=action,
        qty=0 if action == "skip" else row.qty,
        buy=row.buy,
        sell=row.sell,
        margin=row.margin,
        margin_pct=row.margin_pct,
        low_margin=row.low_margin,
        have=row.have,
        target=row.target,
        status=row.status,
        estimate=row.estimate,
        reason=reason,
    )


# ---------------------------------------------------------------------------
# Natural-language query helpers
# ---------------------------------------------------------------------------
def _detect_festival_in_message(
    message: str, today: Date, city: str
) -> Optional[catalog.Festival]:
    msg_lower = message.lower()
    terms: list[tuple[str, str]] = []
    for fest in catalog.load_festivals():
        base = re.sub(r"\s+\d{4}$", "", fest.name).strip()
        terms.append((base.lower(), base))
        terms.append((fest.name.lower(), fest.name))
    for alias, target_name in _FESTIVAL_SHORT_ALIASES.items():
        terms.append((alias, target_name))

    # Longest match first so "makar sankranti" beats "sankranti"
    terms.sort(key=lambda pair: -len(pair[0]))
    for needle, festival_query in terms:
        if re.search(rf"\b{re.escape(needle)}\b", msg_lower):
            return catalog.pick_festival(today, city, festival_query)
    return None


def _match_query_items(message: str) -> tuple[list[catalog.CatalogItem], Optional[str]]:
    """
    Extract catalog items or a category mentioned in a natural-language query.

    Returns (items, matched_category_name).
    """
    msg_lower = " ".join(message.lower().split())
    all_items = catalog.load_catalog()

    # 1. Whole-phrase match against item names and aliases, longest phrase first
    #    with span tracking so "kaju katli" does not also trigger "kaju" (Cashew).
    phrase_entries: list[tuple[str, catalog.CatalogItem]] = []
    for item in all_items:
        phrase_entries.append((item.name.lower(), item))
        for alias in item.aliases:
            if len(alias) >= 3:
                phrase_entries.append((alias, item))
    phrase_entries.sort(key=lambda entry: (-len(entry[0]), entry[1].name))

    matched_items: list[catalog.CatalogItem] = []
    seen_ids: set[str] = set()
    used_spans: list[tuple[int, int]] = []

    for phrase, item in phrase_entries:
        for match in re.finditer(rf"\b{re.escape(phrase)}\b", msg_lower):
            span = match.span()
            if any(not (span[1] <= s[0] or span[0] >= s[1]) for s in used_spans):
                continue
            used_spans.append(span)
            if item.id not in seen_ids:
                seen_ids.add(item.id)
                matched_items.append(item)
            break

    if matched_items:
        return matched_items[:MAX_SUGGESTIONS], None

    # 2. Category match
    categories = sorted({item.category for item in all_items}, key=lambda c: -len(c))
    for cat in categories:
        if re.search(rf"\b{re.escape(cat.lower())}\b", msg_lower):
            pool = [item for item in all_items if item.category == cat]
            pool.sort(key=lambda i: (-i.baseline, -i.margin_pct, i.name))
            return pool[:6], cat

    for syn, cat in _CATEGORY_SYNONYMS.items():
        if re.search(rf"\b{re.escape(syn)}\b", msg_lower):
            pool = [item for item in all_items if item.category == cat]
            pool.sort(key=lambda i: (-i.baseline, -i.margin_pct, i.name))
            return pool[:6], cat

    # 3. Fuzzy fallback on remaining non-stopword tokens
    fest_words: set[str] = set()
    for fest in catalog.load_festivals():
        fest_words.update(re.findall(r"[a-z0-9]+", fest.name.lower()))
    fest_words.update(_FESTIVAL_SHORT_ALIASES)

    tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]+", msg_lower)
        if tok not in _STOP_WORDS and tok not in fest_words
    ]
    remainder = " ".join(tokens).strip()
    if len(remainder) >= 4:
        item, _ = catalog.match_item(remainder)
        if item is not None:
            best_ratio = max(
                fuzz.ratio(remainder, candidate)
                for candidate in (item.name.lower(), *item.aliases)
            )
            if best_ratio >= 75.0:
                return [item], None

    return [], None


def _festival_picks(
    ctx: _ChatContext,
    festival: Optional[catalog.Festival],
    *,
    limit: int = 6,
    exclude_ids: Optional[set[str]] = None,
    prefer_high_margin: bool = False,
) -> list[catalog.CatalogItem]:
    """Select top items for a festival, prioritizing scanned shortfalls or high turnover."""
    all_items = catalog.load_catalog()
    excluded = exclude_ids or set()
    categories = list(festival.categories) if festival else []

    if categories:
        pool = [item for item in all_items if item.category in categories and item.id not in excluded]
    else:
        pool = [item for item in all_items if item.id not in excluded]

    def _sort_key(item: catalog.CatalogItem) -> tuple:
        target = catalog.target_units(item, festival)
        if ctx.has_scan:
            have = ctx.shelf_map.get(item.id, 0)
            shortfall = max(0, target - have)
            missing_flag = 0 if shortfall > 0 else 1
        else:
            shortfall = target
            missing_flag = 0
        if prefer_high_margin:
            return (missing_flag, -item.margin_pct, -shortfall, item.name)
        return (missing_flag, -item.baseline, -item.margin_pct, item.name)

    pool.sort(key=_sort_key)

    # Diversify across festival categories when picking general festival stock
    if categories and not prefer_high_margin:
        picked: list[catalog.CatalogItem] = []
        picked_ids: set[str] = set()
        for cat in categories:
            cat_pool = [i for i in pool if i.category == cat and i.id not in picked_ids]
            if cat_pool:
                picked.append(cat_pool[0])
                picked_ids.add(cat_pool[0].id)
                if len(picked) >= limit:
                    return picked
        for item in pool:
            if item.id not in picked_ids:
                picked.append(item)
                picked_ids.add(item.id)
                if len(picked) >= limit:
                    break
        return picked

    return pool[:limit]


def _when_phrase(festival: catalog.Festival, today: Date) -> str:
    days = (festival.date - today).days
    if days <= 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days} days"


def _build_notes(
    ctx: _ChatContext,
    festival: Optional[catalog.Festival],
    items: list[ChatItemSuggestion],
    *,
    gemini_failed: bool = False,
) -> list[str]:
    notes: list[str] = []
    if gemini_failed:
        notes.append("Gemini did not answer. Used built-in rules.")
    if festival:
        notes.append(f"Festival context: {festival.name} ({festival.demand_multiplier}x demand).")
    if not ctx.has_scan and not ctx.order_rows:
        notes.append("No shelf scan attached — current shelf counts are not assumed.")
    if any(item.estimate for item in items):
        notes.append("Catalog prices are estimates; tap any order cell to edit.")
    elif ctx.order_rows:
        notes.append("Order rows use your active order prices.")
    return notes


# ---------------------------------------------------------------------------
# Tier 1: Gemini grounded chat
# ---------------------------------------------------------------------------
def _context_catalog_subset(
    request: ChatRequest, ctx: _ChatContext, festival: Optional[catalog.Festival]
) -> list[catalog.CatalogItem]:
    known = catalog.by_id()
    chosen: dict[str, catalog.CatalogItem] = {}

    def _add(item: Optional[catalog.CatalogItem]) -> None:
        if item is not None and item.id not in chosen and len(chosen) < MAX_CATALOG_CONTEXT:
            chosen[item.id] = item

    # 1. Query matches
    query_items, _ = _match_query_items(request.message)
    for item in query_items:
        _add(item)
    for item in search_catalog(q=request.message, limit=8):
        _add(item)

    # 2. Active scan and order items
    for cat_id in ctx.shelf_map:
        _add(known.get(cat_id))
    for cat_id in ctx.order_by_id:
        _add(known.get(cat_id))

    # 3. Low-margin staples
    for item in catalog.load_catalog():
        if item.low_margin:
            _add(item)

    # 4. Top festival items
    for item in _festival_picks(ctx, festival, limit=16):
        _add(item)

    return list(chosen.values())


def _gemini_prompt(
    request: ChatRequest, ctx: _ChatContext, subset: list[catalog.CatalogItem]
) -> str:
    shop_desc = (
        f"{request.shop.name} ({request.shop.type}, {request.shop.city or 'India'})"
        if request.shop
        else "Indian kirana shop (profile not specified)"
    )

    upcoming = catalog.upcoming_festivals(ctx.today, ctx.city, limit=5)
    fest_lines = [
        f"- {f.name} on {f.date.isoformat()} ({(f.date - ctx.today).days}d away, "
        f"{f.demand_multiplier}x, categories: {', '.join(f.categories)})"
        for f in upcoming
    ] or ["- None upcoming"]

    if ctx.has_scan:
        scan_lines = []
        for cat_id, qty in ctx.shelf_map.items():
            item = catalog.by_id().get(cat_id)
            if not item:
                continue
            target = catalog.target_units(item, ctx.festival)
            status = catalog.status_for(qty, target)
            scan_lines.append(
                f"{item.id} | {item.name} | have={qty} | target={target} | status={status}"
            )
        scan_block = "\n".join(scan_lines) if scan_lines else "SCAN_PRESENT_NO_CATALOG_MATCH"
    else:
        scan_block = "NO_SCAN"

    if ctx.order_rows:
        order_lines = [
            f"{r.catalog_id} | {r.item} | qty={r.qty} | buy={r.buy} | sell={r.sell} "
            f"| margin_pct={r.margin_pct}% | low_margin={r.low_margin}"
            for r in ctx.order_rows
        ]
        order_block = (
            f"Totals: total_buy=₹{ctx.total_buy}, exp_revenue=₹{ctx.exp_revenue}, "
            f"exp_profit=₹{ctx.exp_profit}, low_margin_count={ctx.low_margin_count}\n"
            + "\n".join(order_lines)
        )
    else:
        order_block = "NO_ORDER"

    catalog_lines = [
        f"{i.id} | {i.name} | {i.category} | buy=₹{i.buy} | sell=₹{i.sell} "
        f"| margin=₹{i.margin} ({i.margin_pct}%) | low_margin={i.low_margin} "
        f"| target={catalog.target_units(i, ctx.festival)}"
        for i in subset
    ]

    history_lines = [
        f"{turn.role}: {turn.text}" for turn in request.history[-8:]
    ] or ["(none)"]

    active_fest = (
        f"{ctx.festival.name} ({_when_phrase(ctx.festival, ctx.today)}, {ctx.festival.demand_multiplier}x)"
        if ctx.festival
        else "None"
    )

    return f"""You are StockRadar Assistant, a concise, practical advisor for an Indian kirana shopkeeper.

TODAY: {ctx.today.isoformat()}
SHOP: {shop_desc}
ACTIVE FESTIVAL: {active_fest}

UPCOMING FESTIVALS:
{chr(10).join(fest_lines)}

SHELF SCAN:
{scan_block}

ACTIVE ORDER:
{order_block}

GROUNDED CATALOG ITEMS (use ONLY these catalog_id values and ONLY these numbers):
{chr(10).join(catalog_lines)}

RECENT CHAT:
{chr(10).join(history_lines)}

USER MESSAGE: {request.message}

STRICT RULES:
- Never invent prices, margins, or shelf stock numbers.
- If SHELF SCAN is NO_SCAN, NEVER claim any item has 0 on shelf or is Missing.
- Only include catalog_id values from GROUNDED CATALOG ITEMS above.
- action must be "order", "skip", or "info"; qty must be an integer 0..500.
- Keep "reply" short, clear, and helpful for a shopkeeper (under 120 words).
- Provide 2 to 3 short follow-up prompts in "quick_replies".

Return JSON only:
{{"reply":"...","festival":"...","items":[{{"catalog_id":"...","action":"order|skip|info","qty":0,"reason":"..."}}],"quick_replies":["..."]}}"""


def _hydrate_gemini_chat(
    raw: dict[str, Any], request: ChatRequest, ctx: _ChatContext
) -> Optional[ChatResponse]:
    reply_raw = raw.get("reply")
    reply = reply_raw.strip() if isinstance(reply_raw, str) else ""
    if not reply:
        return None

    resolved_festival = ctx.festival
    if not request.festival:
        raw_fest = raw.get("festival")
        if isinstance(raw_fest, str) and raw_fest.strip():
            picked = catalog.pick_festival(ctx.today, ctx.city, raw_fest.strip())
            if picked is not None:
                resolved_festival = picked

    known = catalog.by_id()
    suggestions: list[ChatItemSuggestion] = []
    seen_ids: set[str] = set()

    raw_items = raw.get("items")
    if isinstance(raw_items, list):
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            cat_id = entry.get("catalog_id")
            if not isinstance(cat_id, str) or cat_id not in known or cat_id in seen_ids:
                continue
            seen_ids.add(cat_id)
            cat_item = known[cat_id]

            raw_action = entry.get("action")
            action: Literal["order", "skip", "info"] = (
                raw_action if raw_action in ("order", "skip", "info") else "info"
            )
            qty = _clamp_qty(entry.get("qty"), default=0 if action == "skip" else 1)
            reason = entry.get("reason")
            reason_str = reason.strip() if isinstance(reason, str) else ""

            suggestions.append(
                _suggestion_for_item(
                    cat_item,
                    ctx,
                    resolved_festival,
                    action=action,
                    qty=qty,
                    reason=reason_str,
                )
            )
            if len(suggestions) >= MAX_SUGGESTIONS:
                break

    raw_qr = raw.get("quick_replies")
    quick_replies = (
        [q.strip() for q in raw_qr if isinstance(q, str) and q.strip()][:4]
        if isinstance(raw_qr, list)
        else []
    )

    return ChatResponse(
        source="gemini",
        reply=reply,
        festival=recommender._festival_info(resolved_festival, ctx.today),
        items=suggestions,
        quick_replies=quick_replies,
        notes=_build_notes(ctx, resolved_festival, suggestions),
    )


async def _try_gemini_chat(
    request: ChatRequest, ctx: _ChatContext
) -> Optional[ChatResponse]:
    if not gemini.is_configured():
        return None

    subset = _context_catalog_subset(request, ctx, ctx.festival)
    prompt = _gemini_prompt(request, ctx, subset)
    timeout = min(settings.gemini_timeout_seconds, 18.0)

    for attempt, schema in ((1, CHAT_SCHEMA), (2, None)):
        try:
            raw = await gemini.text_json(
                prompt,
                schema=schema,
                temperature=0.2,
                max_tokens=2048,
                timeout=timeout,
            )
        except gemini.GeminiError as exc:
            log.warning("gemini chat attempt %d failed: %s", attempt, exc)
            continue

        hydrated = _hydrate_gemini_chat(raw, request, ctx)
        if hydrated is not None:
            return hydrated
        log.warning("gemini chat attempt %d returned empty/invalid payload", attempt)

    return None


# ---------------------------------------------------------------------------
# Tier 2: Deterministic offline rules fallback
# ---------------------------------------------------------------------------
def _rules_low_margin(ctx: _ChatContext, festival: Optional[catalog.Festival]) -> ChatResponse:
    suggestions: list[ChatItemSuggestion] = []
    known = catalog.by_id()

    if ctx.order_rows:
        low_rows = [r for r in ctx.order_rows if r.low_margin]
        for row in low_rows[:4]:
            cat_item = known.get(row.catalog_id)
            reason = f"Low margin ({row.margin_pct}% < 5%)."
            if cat_item is not None:
                suggestions.append(
                    _suggestion_for_item(
                        cat_item, ctx, festival, action="info", qty=row.qty, reason=reason
                    )
                )
            else:
                suggestions.append(_suggestion_from_order_row(row, action="info", reason=reason))

        order_ids = {r.catalog_id for r in ctx.order_rows}
        boosters = _festival_picks(ctx, festival, limit=3, exclude_ids=order_ids, prefer_high_margin=True)
        for item in boosters:
            suggestions.append(
                _suggestion_for_item(
                    item,
                    ctx,
                    festival,
                    action="order",
                    reason=f"High-margin pick ({item.margin_pct}%) to boost order profit.",
                )
            )

        if low_rows:
            names = ", ".join(f"{r.item} ({r.margin_pct}%)" for r in low_rows)
            reply = (
                f"Your active order has {len(low_rows)} low-margin (<5%) item(s): {names}. "
                f"Current order total is ₹{ctx.total_buy:.2f} with ₹{ctx.exp_profit:.2f} expected profit. "
                "Pair staples with higher-margin festive picks below to lift your net margin."
            )
        else:
            reply = (
                f"Good news — none of your {len(ctx.order_rows)} active order items are below 5% margin. "
                f"Total buy is ₹{ctx.total_buy:.2f} and expected profit is ₹{ctx.exp_profit:.2f}."
            )
    else:
        low_items = [item for item in catalog.load_catalog() if item.low_margin]
        low_items.sort(key=lambda i: i.margin_pct)
        for item in low_items[:5]:
            suggestions.append(
                _suggestion_for_item(
                    item,
                    ctx,
                    festival,
                    action="info",
                    reason=f"Traffic-driver staple at {item.margin_pct}% margin (<5%).",
                )
            )

        low_ids = {i.id for i in low_items}
        boosters = _festival_picks(ctx, festival, limit=3, exclude_ids=low_ids, prefer_high_margin=True)
        for item in boosters:
            suggestions.append(
                _suggestion_for_item(
                    item,
                    ctx,
                    festival,
                    action="order",
                    reason=f"High-margin festive item ({item.margin_pct}%) to balance staples.",
                )
            )

        names = ", ".join(f"{i.name} ({i.margin_pct}%)" for i in low_items)
        fest_label = festival.name if festival else "the season"
        reply = (
            f"Catalog staples below 5% margin: {names}. "
            f"These bring footfall, so balance them with high-margin {fest_label} items like "
            + ", ".join(f"{b.name} ({b.margin_pct}%)" for b in boosters[:2])
            + "."
        )

    fest_name = festival.name if festival else "next festival"
    return ChatResponse(
        source="rules",
        reply=reply,
        festival=recommender._festival_info(festival, ctx.today),
        items=suggestions[:MAX_SUGGESTIONS],
        quick_replies=[
            f"What should I stock for {fest_name}?",
            "Summarize my shelf status",
            "Check Kaju Katli margin",
        ],
        notes=_build_notes(ctx, festival, suggestions),
    )


def _rules_item_lookup(
    matched_items: list[catalog.CatalogItem],
    matched_category: Optional[str],
    ctx: _ChatContext,
    festival: Optional[catalog.Festival],
) -> ChatResponse:
    suggestions: list[ChatItemSuggestion] = []
    parts: list[str] = []

    for item in matched_items[:6]:
        target = catalog.target_units(item, festival)
        if ctx.has_scan:
            have = ctx.shelf_map.get(item.id, 0)
            shortfall = max(0, target - have)
            status = catalog.status_for(have, target)
            if status == "Overstock":
                action: Literal["order", "skip", "info"] = "skip"
                qty = 0
                reason = f"On shelf: {have} vs target {target} (Overstock — skip)."
            elif shortfall > 0:
                action = "order"
                qty = shortfall
                reason = f"On shelf: {have} vs target {target} ({status}). Order {shortfall}."
            else:
                action = "info"
                qty = 0
                reason = f"On shelf: {have} vs target {target} (Have enough)."
        else:
            action = "info"
            qty = target
            reason = f"Target {target} units" + (f" for {festival.name}." if festival else " per week.")

        sugg = _suggestion_for_item(item, ctx, festival, action=action, qty=qty, reason=reason)
        suggestions.append(sugg)

        line = (
            f"{sugg.item}: buy ₹{sugg.buy:.2f}, sell ₹{sugg.sell:.2f}, "
            f"margin ₹{sugg.margin:.2f} ({sugg.margin_pct}%)"
        )
        if sugg.low_margin:
            line += " [low margin]"
        if sugg.have is not None:
            line += f", shelf {sugg.have}/{sugg.target} ({sugg.status})"
        else:
            line += f", target {sugg.target}"
        parts.append(line)

    if matched_category:
        reply = f"Top {matched_category} items: " + "; ".join(parts) + "."
    else:
        reply = "Here are the catalog details: " + "; ".join(parts) + "."

    return ChatResponse(
        source="rules",
        reply=reply,
        festival=recommender._festival_info(festival, ctx.today),
        items=suggestions,
        quick_replies=[
            f"What should I stock for {festival.name}?" if festival else "Upcoming festival picks",
            "Which items have low margin?",
        ],
        notes=_build_notes(ctx, festival, suggestions),
    )


def _rules_festival(
    ctx: _ChatContext,
    festival: Optional[catalog.Festival],
    *,
    limit: int = 6,
    intro_prefix: str = "",
) -> ChatResponse:
    picks = _festival_picks(ctx, festival, limit=limit)
    suggestions: list[ChatItemSuggestion] = []

    for item in picks:
        target = catalog.target_units(item, festival)
        if ctx.has_scan:
            have = ctx.shelf_map.get(item.id, 0)
            shortfall = max(0, target - have)
            status = catalog.status_for(have, target)
            if shortfall > 0:
                action: Literal["order", "skip", "info"] = "order"
                qty = shortfall
                reason = f"Shelf {have}/{target} ({status}). Order {shortfall} for {festival.name}." if festival else f"Shelf {have}/{target}. Order {shortfall}."
            else:
                action = "skip"
                qty = 0
                reason = f"Shelf {have}/{target} ({status}) — enough in stock."
        else:
            action = "order"
            qty = target
            reason = (
                f"Target {target} units for {festival.name} ({festival.demand_multiplier}x demand)."
                if festival
                else f"Weekly target {target} units."
            )

        suggestions.append(
            _suggestion_for_item(item, ctx, festival, action=action, qty=qty, reason=reason)
        )

    if festival:
        when = _when_phrase(festival, ctx.today)
        cats = ", ".join(festival.categories[:4])
        top_names = ", ".join(
            f"{s.item} ({s.qty} units, {s.margin_pct}% margin)" for s in suggestions[:3]
        )
        if ctx.has_scan:
            reply = (
                f"{intro_prefix}{festival.name} is {when} ({festival.demand_multiplier}x demand on {cats}). "
                f"Based on your shelf scan, prioritize: {top_names}."
            )
        else:
            reply = (
                f"{intro_prefix}{festival.name} is {when} ({festival.demand_multiplier}x demand on {cats}). "
                f"Recommended targets (scan shelf to adjust for stock on hand): {top_names}."
            )
    else:
        top_names = ", ".join(f"{s.item} ({s.qty} units)" for s in suggestions[:3])
        reply = f"{intro_prefix}No major festival right away. Focus on steady weekly movers: {top_names}."

    return ChatResponse(
        source="rules",
        reply=reply,
        festival=recommender._festival_info(festival, ctx.today),
        items=suggestions,
        quick_replies=[
            "Which items have low margin?",
            "Check Kaju Katli price",
            "Summarize my shelf status",
        ],
        notes=_build_notes(ctx, festival, suggestions),
    )


def _rules_shelf_or_order_summary(
    ctx: _ChatContext, festival: Optional[catalog.Festival]
) -> ChatResponse:
    if ctx.order_rows:
        suggestions: list[ChatItemSuggestion] = []
        known = catalog.by_id()
        for row in ctx.order_rows[:MAX_SUGGESTIONS]:
            action: Literal["order", "skip", "info"] = "order" if row.qty > 0 else "skip"
            reason = (
                f"Qty {row.qty} | margin {row.margin_pct}%"
                + (" (low margin <5%)" if row.low_margin else "")
            )
            cat_item = known.get(row.catalog_id)
            if cat_item is not None:
                suggestions.append(
                    _suggestion_for_item(
                        cat_item, ctx, festival, action=action, qty=row.qty, reason=reason
                    )
                )
            else:
                suggestions.append(_suggestion_from_order_row(row, action=action, reason=reason))

        reply = (
            f"Your active order has {len(ctx.order_rows)} item(s): "
            f"total buy ₹{ctx.total_buy:.2f}, expected revenue ₹{ctx.exp_revenue:.2f}, "
            f"expected profit ₹{ctx.exp_profit:.2f} ({ctx.low_margin_count} low-margin item(s))."
        )
        return ChatResponse(
            source="rules",
            reply=reply,
            festival=recommender._festival_info(festival, ctx.today),
            items=suggestions,
            quick_replies=[
                "Audit low-margin items in order",
                f"Top picks for {festival.name}" if festival else "Top picks",
            ],
            notes=_build_notes(ctx, festival, suggestions),
        )

    if ctx.has_scan:
        known = catalog.by_id()
        candidates = recommender.build_candidates(
            [
                ScanLine(item=known[cid].name, qty=q, catalog_id=cid, catalog_name=known[cid].name)
                for cid, q in ctx.shelf_map.items()
                if cid in known
            ],
            festival,
        )
        counts = {"Missing": 0, "Low": 0, "Overstock": 0, "Have": 0}
        for c in candidates:
            counts[c.status] = counts.get(c.status, 0) + 1

        candidates.sort(key=lambda c: (c.status != "Missing", c.status != "Low", -c.item.margin_pct))
        suggestions = []
        for c in candidates[:MAX_SUGGESTIONS]:
            if c.shortfall > 0:
                action: Literal["order", "skip", "info"] = "order"
                qty = c.shortfall
                reason = f"{c.status}: {c.have} on shelf vs target {c.target}. Order {c.shortfall}."
            elif c.status == "Overstock":
                action = "skip"
                qty = 0
                reason = f"Overstock: {c.have} on shelf vs target {c.target}."
            else:
                action = "info"
                qty = 0
                reason = f"Have {c.have} vs target {c.target}."
            suggestions.append(
                _suggestion_for_item(c.item, ctx, festival, action=action, qty=qty, reason=reason)
            )

        fest_label = festival.name if festival else "this week"
        reply = (
            f"Shelf summary for {fest_label}: {counts['Missing']} Missing, "
            f"{counts['Low']} Low, {counts['Have']} Have, {counts['Overstock']} Overstock."
        )
        return ChatResponse(
            source="rules",
            reply=reply,
            festival=recommender._festival_info(festival, ctx.today),
            items=suggestions,
            quick_replies=[
                "Which items have low margin?",
                f"What should I stock for {festival.name}?" if festival else "Top picks",
            ],
            notes=_build_notes(ctx, festival, suggestions),
        )

    return ChatResponse(
        source="rules",
        reply=(
            "You have not scanned a shelf or added items to an order yet. "
            "Upload a shelf photo or add items to your order table so I can check stock gaps and totals."
        ),
        festival=recommender._festival_info(festival, ctx.today),
        items=[],
        quick_replies=[
            f"What should I stock for {festival.name}?" if festival else "Upcoming festival picks",
            "Which items have low margin?",
            "Check Kaju Katli price",
        ],
        notes=_build_notes(ctx, festival, []),
    )


def _rules_chat(request: ChatRequest, ctx: _ChatContext) -> ChatResponse:
    msg_lower = " ".join(request.message.lower().split())
    detected_festival = _detect_festival_in_message(msg_lower, ctx.today, ctx.city)
    target_festival = detected_festival or ctx.festival

    matched_items, matched_category = _match_query_items(msg_lower)

    has_explicit_low_margin = any(
        kw in msg_lower for kw in ("low margin", "low-margin", "kam munafa", "less than 5")
    )
    has_margin_intent = has_explicit_low_margin or any(
        re.search(rf"\b{kw}\b", msg_lower) for kw in ("margin", "profit", "munafa", "loss")
    )
    has_summary_intent = any(
        re.search(rf"\b{kw}\b", msg_lower)
        for kw in ("shelf", "scan", "summary", "status", "missing", "overstock", "order", "total", "bill", "cart")
    )
    has_festival_intent = detected_festival is not None or any(
        re.search(rf"\b{kw}\b", msg_lower)
        for kw in ("festival", "stock", "stocking", "tyohar", "recommend", "suggest", "prepare", "mangaye")
    )

    # 1. Low-margin / profit audit (unless user asked margin of a specific item without "low margin")
    if has_explicit_low_margin or (has_margin_intent and not matched_items and not matched_category):
        return _rules_low_margin(ctx, target_festival)

    # 2. Specific item / category lookup
    if matched_items or matched_category:
        return _rules_item_lookup(matched_items, matched_category, ctx, target_festival)

    # 3. Festival stocking advice
    if has_festival_intent:
        return _rules_festival(ctx, target_festival, limit=6)

    # 4. Shelf / order status summary
    if has_summary_intent:
        return _rules_shelf_or_order_summary(ctx, target_festival)

    # 5. General fallback
    return _rules_festival(
        ctx,
        target_festival,
        limit=4,
        intro_prefix="I can help with festival stocking, catalog prices, margins, and shelf checks. ",
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
async def answer_chat(request: ChatRequest) -> ChatResponse:
    ctx = _build_context(request)
    gemini_failed = False

    if gemini.is_configured():
        response = await _try_gemini_chat(request, ctx)
        if response is not None:
            return response
        gemini_failed = True

    response = _rules_chat(request, ctx)
    if gemini_failed:
        response.notes = _build_notes(
            ctx,
            catalog.pick_festival(ctx.today, ctx.city, response.festival.name if response.festival else request.festival),
            response.items,
            gemini_failed=True,
        )
    return response
