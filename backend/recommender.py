"""
The recommend chain: Gemini -> rules. Response carries `source`.

The one rule that shapes this whole file:

    A model decides WHICH items and HOW MANY.
    Code decides what they COST.

Gemini is asked for a *plan* — a list of catalog ids and quantities, nothing
else. Every price, margin, status and total is then filled in from
data/catalog.csv by `_hydrate`. So even a model that hallucinates a ₹9 packet
of cashews cannot put a wrong number in front of a shopkeeper (constraint 4).

Plans are validated against the candidate set: an id we did not offer is
dropped, not trusted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date as Date
from typing import Any, Optional

import catalog
import gemini
from config import settings
from models import (
    FestivalInfo,
    OrderItem,
    RecommendRequest,
    RecommendResponse,
    RecommendSummary,
    ScanLine,
)

log = logging.getLogger("radar.recommend")

# How many catalog items to offer per festival category, and in total. A real
# kirana order is 20-30 lines; a 101-line "order everything" is useless.
MAX_EXTRA_PER_CATEGORY = 3
MAX_CANDIDATES = 40
MAX_QTY = 500

RECOMMEND_SYSTEM_INSTRUCTION = (
    "Given shop type, city, date, upcoming festivals and current stock, "
    "output a JSON stock order with item, qty, buy, sell, reason, plus a skip list."
)

PLAN_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "order": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "catalog_id": {"type": "STRING"},
                    "item": {"type": "STRING"},
                    "qty": {"type": "INTEGER"},
                    "buy": {"type": "NUMBER"},
                    "sell": {"type": "NUMBER"},
                    "reason": {"type": "STRING"},
                },
                "required": ["catalog_id", "item", "qty", "buy", "sell", "reason"],
            },
        },
        "skip": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "catalog_id": {"type": "STRING"},
                    "item": {"type": "STRING"},
                    "reason": {"type": "STRING"},
                },
                "required": ["catalog_id", "item", "reason"],
            },
        },
    },
    "required": ["order", "skip"],
}


# ---------------------------------------------------------------------------
# Candidates — the only items a model is allowed to talk about
# ---------------------------------------------------------------------------
@dataclass
class Candidate:
    item: catalog.CatalogItem
    have: int
    target: int

    @property
    def status(self) -> str:
        return catalog.status_for(self.have, self.target)

    @property
    def shortfall(self) -> int:
        return max(0, self.target - self.have)


def aggregate_scan(scan: list[ScanLine]) -> dict[str, int]:
    """Resolve each scan line to a catalog id and sum quantities per item."""
    known = catalog.by_id()
    totals: dict[str, int] = {}
    for line in scan:
        item = known.get(line.catalog_id) if line.catalog_id else None
        if item is None:
            item, _ = catalog.match_item(line.catalog_name or line.item)
        if item is None:
            continue
        totals[item.id] = totals.get(item.id, 0) + max(0, line.qty)
    return totals


def build_candidates(
    scan: list[ScanLine], festival: Optional[catalog.Festival]
) -> list[Candidate]:
    """
    Two sources:
      1. What the scan actually saw — we know the real quantity.
      2. Festival-critical items that are NOT on the shelf at all — these are
         the "Missing" rows, and the reason this app exists.
    """
    known = catalog.by_id()
    seen: dict[str, Candidate] = {
        cat_id: Candidate(
            item=known[cat_id],
            have=have,
            target=catalog.target_units(known[cat_id], festival),
        )
        for cat_id, have in aggregate_scan(scan).items()
    }

    extras: list[Candidate] = []
    if festival:
        catalog_items = catalog.load_catalog()
        extra_ids: set[str] = set()
        for category in festival.categories:
            pool = [
                item
                for item in catalog_items
                if item.category == category and item.id not in seen and item.id not in extra_ids
            ]
            # Best sellers first: a higher baseline means it turns over faster.
            pool.sort(key=lambda i: (-i.baseline, -i.margin_pct, i.name))
            for item in pool[:MAX_EXTRA_PER_CATEGORY]:
                extra_ids.add(item.id)
                extras.append(
                    Candidate(
                        item=item,
                        have=0,
                        target=catalog.target_units(item, festival),
                    )
                )

    scanned = list(seen.values())
    if len(scanned) + len(extras) <= MAX_CANDIDATES:
        return scanned + extras

    # Reserve space for Missing festival items so a large shelf scan does not drop them.
    extras_cap = min(len(extras), MAX_CANDIDATES // 2)
    kept_extras = extras[: max(extras_cap, MAX_CANDIDATES - len(scanned))]
    kept_scanned = scanned[: MAX_CANDIDATES - len(kept_extras)]
    return kept_scanned + kept_extras


# ---------------------------------------------------------------------------
# Reasons — short, plain, no jargon
# ---------------------------------------------------------------------------
def _when(festival: Optional[catalog.Festival], today: Date) -> str:
    if not festival:
        return ""
    days = (festival.date - today).days
    if days <= 0:
        return f"{festival.name} is today. "
    if days == 1:
        return f"{festival.name} is tomorrow. "
    return f"{festival.name} in {days} days. "


def _order_reason(candidate: Candidate, festival, today: Date) -> str:
    when = _when(festival, today)
    if candidate.have <= 0:
        return f"Not on your shelf. {when}Keep {candidate.target}."
    return f"Only {candidate.have} left. {when}Keep {candidate.target}."


def _skip_reason(candidate: Candidate) -> str:
    if candidate.status == "Overstock":
        return f"You have {candidate.have}. More than enough — do not buy more."
    if candidate.have < candidate.target:
        return "Skipped for this cycle."
    return f"You have {candidate.have}. That is enough."


# ---------------------------------------------------------------------------
# Rules fallback — the spec's formula, in code
# ---------------------------------------------------------------------------
def _rules_plan(
    candidates: list[Candidate], festival: Optional[catalog.Festival], today: Date
) -> dict[str, list[dict[str, Any]]]:
    order: list[dict[str, Any]] = []
    skip: list[dict[str, Any]] = []

    for candidate in candidates:
        if candidate.shortfall > 0:
            order.append(
                {
                    "catalog_id": candidate.item.id,
                    "qty": candidate.shortfall,
                    "reason": _order_reason(candidate, festival, today),
                }
            )
        else:
            skip.append(
                {
                    "catalog_id": candidate.item.id,
                    "reason": _skip_reason(candidate),
                }
            )

    return {"order": order, "skip": skip}


# ---------------------------------------------------------------------------
# Plan normalisation — tolerant of whatever the model actually returned
# ---------------------------------------------------------------------------
def _pick_list(raw: dict[str, Any], *keys: str) -> list[dict[str, Any]]:
    for key in keys:
        value = raw.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    return []


def _resolve_id(
    row: dict[str, Any], by_id: dict[str, Candidate]
) -> Optional[Candidate]:
    """Accept a catalog id, an item name, or a fuzzy name. Reject anything else."""
    for key in ("catalog_id", "id", "item_id", "sku"):
        value = row.get(key)
        if isinstance(value, str) and value in by_id:
            return by_id[value]

    for key in ("item", "name", "catalog_name", "product"):
        value = row.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        direct = catalog.by_id().get(catalog.slugify(value))
        if direct and direct.id in by_id:
            return by_id[direct.id]
        matched, _ = catalog.match_item(value)
        if matched and matched.id in by_id:
            return by_id[matched.id]

    return None


def clamp_qty(value: Any, default: int = 0) -> int:
    """Coerce a raw quantity into [0, MAX_QTY]."""
    try:
        return max(0, min(MAX_QTY, int(round(float(value)))))
    except (TypeError, ValueError, OverflowError):
        return default


def _as_qty(value: Any) -> int:
    for key in ("qty", "quantity", "units", "count"):
        if isinstance(value, dict) and key in value:
            value = value[key]
            break
    return clamp_qty(value)


def _normalise_plan(
    raw: Any, candidates: list[Candidate]
) -> Optional[dict[str, list[dict[str, Any]]]]:
    """Turn a model response into {order, skip} keyed on catalog ids we offered."""
    if not isinstance(raw, dict):
        return None

    # Some endpoints wrap the answer one level down.
    for wrapper in ("result", "output", "data", "prediction"):
        inner = raw.get(wrapper)
        if isinstance(inner, dict):
            raw = inner
            break

    by_id = {candidate.item.id: candidate for candidate in candidates}
    order: list[dict[str, Any]] = []
    skip: list[dict[str, Any]] = []
    used: set[str] = set()

    for row in _pick_list(raw, "order", "items", "order_items", "recommendations"):
        candidate = _resolve_id(row, by_id)
        if candidate is None or candidate.item.id in used:
            continue
        qty = _as_qty(row)
        reason = row.get("reason")
        reason = reason.strip() if isinstance(reason, str) else ""
        if qty <= 0:
            skip.append({"catalog_id": candidate.item.id, "reason": reason})
            used.add(candidate.item.id)
            continue
        order.append({"catalog_id": candidate.item.id, "qty": qty, "reason": reason})
        used.add(candidate.item.id)

    for row in _pick_list(raw, "skip", "skipped", "not_needed", "ignore"):
        candidate = _resolve_id(row, by_id)
        if candidate is None or candidate.item.id in used:
            continue
        reason = row.get("reason")
        skip.append(
            {
                "catalog_id": candidate.item.id,
                "reason": reason.strip() if isinstance(reason, str) else "",
            }
        )
        used.add(candidate.item.id)

    if not order:
        return None

    return {"order": order, "skip": skip}


# ---------------------------------------------------------------------------
# Link 1: Gemini
# ---------------------------------------------------------------------------
def _gemini_prompt(
    request: RecommendRequest,
    candidates: list[Candidate],
    festival: Optional[catalog.Festival],
    today: Date,
) -> str:
    lines = []
    for candidate in candidates:
        lines.append(
            f"{candidate.item.id} | {candidate.item.name} | {candidate.item.category} "
            f"| on shelf {candidate.have} | festival target {candidate.target} "
            f"| status {candidate.status} | buy {candidate.item.buy} | sell {candidate.item.sell}"
        )

    upcoming = catalog.upcoming_festivals(today, request.shop.city, limit=4)
    if upcoming:
        upcoming_str = "; ".join(
            f"{f.name} on {f.date.isoformat()} (in {(f.date - today).days} days, "
            f"lifts: {', '.join(f.categories)}, {f.demand_multiplier}x)"
            for f in upcoming
        )
    else:
        upcoming_str = "None"

    if festival:
        days = (festival.date - today).days
        if days < 0:
            when_phrase = f"{-days} days ago"
        elif days == 0:
            when_phrase = "today"
        elif days == 1:
            when_phrase = "tomorrow"
        else:
            when_phrase = f"in {days} days"
        fest = (
            f"{festival.name} on {festival.date.isoformat()} ({when_phrase}). "
            f"It lifts: {', '.join(festival.categories)}. Demand multiplier "
            f"{festival.demand_multiplier}x."
        )
    else:
        fest = "No festival is coming up. Recommend a normal weekly restock."

    return f"""You are a stock advisor for a small kirana shop in India.

SHOP: {request.shop.name} ({request.shop.type}), {request.shop.city or "India"}.
DATE: {today.isoformat()}.
UPCOMING FESTIVALS: {upcoming_str}.
CURRENTLY SELECTED FESTIVAL: {fest}

Below is every item you may recommend. Format:
catalog_id | item | category | on shelf | festival target | status | buy | sell

{chr(10).join(lines)}

Decide what the shopkeeper should buy now.

Rules:
- Use ONLY the catalog_id values listed above. Never invent an item.
- qty is units to BUY, an integer. Use 0 or leave the item out if it is not needed.
- A Missing item with a festival coming up is a priority.
- Overstock means do not buy.
- "reason" is one short sentence a shopkeeper understands. No jargon. Never
  mention prices — the system adds those.
- Cover the whole list: every item goes in either "order" or "skip".

Return JSON only:
{{"order":[{{"catalog_id":"...","item":"...","qty":0,"buy":0.0,"sell":0.0,"reason":"..."}}],"skip":[{{"catalog_id":"...","item":"...","reason":"..."}}]}}"""


async def _try_gemini(
    request: RecommendRequest,
    candidates: list[Candidate],
    festival: Optional[catalog.Festival],
    today: Date,
    *,
    timeout: Optional[float] = None,
) -> Optional[dict[str, list[dict[str, Any]]]]:
    if not settings.has_gemini:
        return None

    prompt = _gemini_prompt(request, candidates, festival, today)
    raw: Optional[dict[str, Any]] = None
    for attempt, schema in ((1, PLAN_SCHEMA), (2, None)):
        try:
            raw = await gemini.text_json(
                prompt,
                schema=schema,
                system_instruction=RECOMMEND_SYSTEM_INSTRUCTION,
                temperature=0.2,
                max_tokens=4096,
                timeout=timeout,
            )
            break
        except gemini.GeminiError as exc:
            log.warning("gemini recommend attempt %d failed: %s", attempt, exc)

    if raw is None:
        return None

    return _normalise_plan(raw, candidates)


# ---------------------------------------------------------------------------
# Hydration — prices, margins, status, totals. Code only.
# ---------------------------------------------------------------------------
def _row(candidate: Candidate, qty: int, reason: str) -> OrderItem:
    item = candidate.item
    margin, margin_pct, low_margin = catalog.money(item.buy, item.sell)

    return OrderItem(
        item=item.name,
        catalog_id=item.id,
        category=item.category,
        qty=qty,
        buy=item.buy,
        sell=item.sell,
        margin=margin,
        margin_pct=margin_pct,
        # Status describes the SHELF, so it comes from have/target, not from
        # whatever quantity the model asked for.
        status=candidate.status,
        reason=reason,
        have=candidate.have,
        target=candidate.target,
        estimate=True,
        low_margin=low_margin,
    )


def _hydrate(
    plan: dict[str, list[dict[str, Any]]],
    candidates: list[Candidate],
    festival: Optional[catalog.Festival],
    today: Date,
) -> tuple[list[OrderItem], list[OrderItem]]:
    by_id = {candidate.item.id: candidate for candidate in candidates}
    order: list[OrderItem] = []
    skip: list[OrderItem] = []
    used: set[str] = set()

    for row in plan.get("order", []):
        candidate = by_id.get(row.get("catalog_id", ""))
        if candidate is None or candidate.item.id in used:
            continue
        used.add(candidate.item.id)
        qty = clamp_qty(row.get("qty"))
        reason = (row.get("reason") or "").strip() or _order_reason(candidate, festival, today)
        order.append(_row(candidate, qty, reason))

    for row in plan.get("skip", []):
        candidate = by_id.get(row.get("catalog_id", ""))
        if candidate is None or candidate.item.id in used:
            continue
        used.add(candidate.item.id)
        reason = (row.get("reason") or "").strip() or _skip_reason(candidate)
        skip.append(_row(candidate, 0, reason))

    # Anything the model forgot still has to appear somewhere, or the shopkeeper
    # silently loses a row they were shown on the scan screen.
    for candidate in candidates:
        if candidate.item.id in used:
            continue
        skip.append(_row(candidate, 0, _skip_reason(candidate)))

    order.sort(key=lambda row: (row.status != "Missing", -row.margin_pct))
    skip.sort(key=lambda row: -row.have)
    return order, skip


def _summary(order: list[OrderItem]) -> RecommendSummary:
    total_buy = round(sum(row.qty * row.buy for row in order), 2)
    exp_revenue = round(sum(row.qty * row.sell for row in order), 2)
    return RecommendSummary(
        total_buy=total_buy,
        exp_revenue=exp_revenue,
        exp_profit=round(exp_revenue - total_buy, 2),
        low_margin_count=sum(1 for row in order if row.low_margin),
    )


def festival_info(
    festival: Optional[catalog.Festival], today: Date
) -> Optional[FestivalInfo]:
    """Convert an internal Festival dataclass to the API FestivalInfo schema."""
    if festival is None:
        return None
    return FestivalInfo(
        name=festival.name,
        date=festival.date.isoformat(),
        days_away=(festival.date - today).days,
        region=festival.region,
        categories=list(festival.categories),
        demand_multiplier=festival.demand_multiplier,
    )


# ---------------------------------------------------------------------------
# Public handles used by adaption/generate.py
# ---------------------------------------------------------------------------
# The training set must ask the model the exact same question the app asks at
# runtime, or the fine-tune learns a different task. These aliases exist so the
# dataset builder reuses this code instead of copying it.
build_plan_prompt = _gemini_prompt
rules_plan = _rules_plan


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
async def recommend(request: RecommendRequest) -> RecommendResponse:
    today = request.date or Date.today()
    festival = catalog.pick_festival(today, request.shop.city, request.festival)
    candidates = build_candidates(request.scan, festival)
    notes: list[str] = []

    # No shelf data means no honest recommendation. Without a scan we have never
    # seen this shop's shelf, so calling every festival item "Missing" would be
    # inventing a fact. Ask for the photo instead.
    if not request.scan:
        return RecommendResponse(
            source="rules",
            festival=festival_info(festival, today),
            notes=["Scan your shelf first. Then we can tell you what is missing."],
        )

    if not candidates:
        return RecommendResponse(
            source="rules",
            festival=festival_info(festival, today),
            notes=[
                "We could not match anything on your shelf to the catalog.",
                "Try a closer, brighter photo.",
            ],
        )

    # --- link 1: Gemini --------------------------------------------------
    plan: Optional[dict[str, list[dict[str, Any]]]] = None
    source = "rules"
    gemini_failed = False
    empty_model = False

    if settings.has_gemini:
        plan = await _try_gemini(request, candidates, festival, today)
        if plan is not None:
            source = "gemini"
        else:
            gemini_failed = True

    # --- link 2: rules ---------------------------------------------------
    if plan is None:
        plan = _rules_plan(candidates, festival, today)
        source = "rules"

    order, skip = _hydrate(plan, candidates, festival, today)

    # A model that skipped everything is not a recommendation. Never show an
    # empty order when the rules can do better.
    if not order and source != "rules":
        log.info("%s returned an empty order, falling back to rules", source)
        empty_model = True
        plan = _rules_plan(candidates, festival, today)
        source = "rules"
        order, skip = _hydrate(plan, candidates, festival, today)

    if source == "rules":
        if empty_model:
            notes.append("Gemini returned nothing useful. Used built-in rules.")
        elif gemini_failed:
            notes.append("Gemini did not answer. Used built-in rules.")

    if festival:
        notes.append(
            f"Planning for {festival.name} ({festival.demand_multiplier}x demand)."
        )
    else:
        notes.append("No festival nearby — this is a normal weekly restock.")

    notes.append("Prices are estimates from your catalog. Tap any cell to change it.")

    return RecommendResponse(
        source=source,
        festival=festival_info(festival, today),
        order=order,
        skip=skip,
        summary=_summary(order),
        notes=notes,
    )
