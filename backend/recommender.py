"""
The recommend chain: Adaption (8s) -> Gemini -> rules. Response carries `source`.

The one rule that shapes this whole file:

    A model decides WHICH items and HOW MANY.
    Code decides what they COST.

Adaption and Gemini are both asked for a *plan* — a list of catalog ids and
quantities, nothing else. Every price, margin, status and total is then filled
in from data/catalog.csv by `_hydrate`. So even a model that hallucinates a
₹9 packet of cashews cannot put a wrong number in front of a shopkeeper
(constraint 4).

Plans are validated against the candidate set: an id we did not offer is
dropped, not trusted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date as Date
from typing import Any, Optional

import httpx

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

PLAN_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "order": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "catalog_id": {"type": "STRING"},
                    "qty": {"type": "INTEGER"},
                    "reason": {"type": "STRING"},
                },
                "required": ["catalog_id", "qty", "reason"],
            },
        },
        "skip": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "catalog_id": {"type": "STRING"},
                    "reason": {"type": "STRING"},
                },
                "required": ["catalog_id", "reason"],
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
    seen: dict[str, Candidate] = {}

    for line in scan:
        item = known.get(line.catalog_id) if line.catalog_id else None
        if item is None:
            item, _ = catalog.match_item(line.catalog_name or line.item)
        if item is None:
            continue

        if item.id in seen:
            seen[item.id].have += max(0, line.qty)
            continue

        seen[item.id] = Candidate(
            item=item,
            have=max(0, line.qty),
            target=catalog.target_units(item, festival),
        )

    extras: list[Candidate] = []
    if festival:
        for category in festival.categories:
            pool = [
                item
                for item in catalog.load_catalog()
                if item.category == category and item.id not in seen
            ]
            # Best sellers first: a higher baseline means it turns over faster.
            pool.sort(key=lambda i: (-i.baseline, -i.margin_pct, i.name))
            for item in pool[:MAX_EXTRA_PER_CATEGORY]:
                extras.append(
                    Candidate(
                        item=item,
                        have=0,
                        target=catalog.target_units(item, festival),
                    )
                )

    return (list(seen.values()) + extras)[:MAX_CANDIDATES]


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


def _skip_reason(candidate: Candidate, festival, today: Date) -> str:
    if candidate.status == "Overstock":
        return f"You have {candidate.have}. More than enough — do not buy more."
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
                    "reason": _skip_reason(candidate, festival, today),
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


def _as_qty(value: Any) -> int:
    for key in ("qty", "quantity", "units", "count"):
        if isinstance(value, dict) and key in value:
            value = value[key]
            break
    try:
        return max(0, min(MAX_QTY, int(round(float(value)))))
    except (TypeError, ValueError):
        return 0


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
# Link 1: Adaption, 8 second timeout
# ---------------------------------------------------------------------------
def _candidate_payload(candidates: list[Candidate]) -> list[dict[str, Any]]:
    return [
        {
            "catalog_id": candidate.item.id,
            "item": candidate.item.name,
            "category": candidate.item.category,
            "on_shelf": candidate.have,
            "target": candidate.target,
            "status": candidate.status,
            "buy": candidate.item.buy,
            "sell": candidate.item.sell,
        }
        for candidate in candidates
    ]


async def _try_adaption(
    request: RecommendRequest,
    candidates: list[Candidate],
    festival: Optional[catalog.Festival],
) -> Optional[dict[str, list[dict[str, Any]]]]:
    if not settings.has_adaption:
        return None

    payload = {
        "task": "festival_stock_order",
        "shop": request.shop.model_dump(),
        "festival": (
            {
                "name": festival.name,
                "date": festival.date.isoformat(),
                "categories": list(festival.categories),
                "demand_multiplier": festival.demand_multiplier,
            }
            if festival
            else None
        ),
        "candidates": _candidate_payload(candidates),
    }

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.adaption_timeout_seconds, connect=5.0)
        ) as client:
            response = await client.post(
                settings.adaption_endpoint,
                headers={
                    "Authorization": f"Bearer {settings.adaption_api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
    except httpx.TimeoutException:
        log.warning("adaption timed out after %.1fs", settings.adaption_timeout_seconds)
        return None
    except httpx.HTTPError as exc:
        log.warning("adaption unreachable: %s", exc)
        return None

    if response.status_code != 200:
        log.warning("adaption HTTP %s: %s", response.status_code, response.text[:200])
        return None

    try:
        body = response.json()
    except ValueError:
        log.warning("adaption returned non-JSON")
        return None

    return _normalise_plan(body, candidates)


# ---------------------------------------------------------------------------
# Link 2: Gemini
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

    if festival:
        days = (festival.date - today).days
        fest = (
            f"{festival.name} on {festival.date.isoformat()} ({days} days away). "
            f"It lifts: {', '.join(festival.categories)}. Demand multiplier "
            f"{festival.demand_multiplier}x."
        )
    else:
        fest = "No festival is coming up. Recommend a normal weekly restock."

    return f"""You are a stock advisor for a small kirana shop in India.

SHOP: {request.shop.name}, {request.shop.city or "India"}.
FESTIVAL: {fest}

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
{{"order":[{{"catalog_id":"...","qty":0,"reason":"..."}}],"skip":[{{"catalog_id":"...","reason":"..."}}]}}"""


async def _try_gemini(
    request: RecommendRequest,
    candidates: list[Candidate],
    festival: Optional[catalog.Festival],
    today: Date,
) -> Optional[dict[str, list[dict[str, Any]]]]:
    if not settings.has_gemini:
        return None

    try:
        raw = await gemini.text_json(
            _gemini_prompt(request, candidates, festival, today),
            schema=PLAN_SCHEMA,
            temperature=0.2,
            max_tokens=4096,
        )
    except gemini.GeminiError as exc:
        log.warning("gemini recommend failed: %s", exc)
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
        qty = max(0, min(MAX_QTY, int(row.get("qty") or 0)))
        reason = (row.get("reason") or "").strip() or _order_reason(candidate, festival, today)
        order.append(_row(candidate, qty, reason))

    for row in plan.get("skip", []):
        candidate = by_id.get(row.get("catalog_id", ""))
        if candidate is None or candidate.item.id in used:
            continue
        used.add(candidate.item.id)
        reason = (row.get("reason") or "").strip() or _skip_reason(candidate, festival, today)
        skip.append(_row(candidate, 0, reason))

    # Anything the model forgot still has to appear somewhere, or the shopkeeper
    # silently loses a row they were shown on the scan screen.
    for candidate in candidates:
        if candidate.item.id in used:
            continue
        skip.append(_row(candidate, 0, _skip_reason(candidate, festival, today)))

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


def _festival_info(
    festival: Optional[catalog.Festival], today: Date
) -> Optional[FestivalInfo]:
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
            festival=_festival_info(festival, today),
            notes=["Scan your shelf first. Then we can tell you what is missing."],
        )

    if not candidates:
        return RecommendResponse(
            source="rules",
            festival=_festival_info(festival, today),
            notes=[
                "We could not match anything on your shelf to the catalog.",
                "Try a closer, brighter photo.",
            ],
        )

    # --- link 1: Adaption ------------------------------------------------
    plan = await _try_adaption(request, candidates, festival)
    source = "adaption"

    # --- link 2: Gemini --------------------------------------------------
    if plan is None:
        if settings.has_adaption:
            notes.append("Adaption model did not answer in time. Used Gemini.")
        plan = await _try_gemini(request, candidates, festival, today)
        source = "gemini"

    # --- link 3: rules ---------------------------------------------------
    if plan is None:
        if settings.has_gemini:
            notes.append("Gemini did not answer. Used built-in rules.")
        plan = _rules_plan(candidates, festival, today)
        source = "rules"

    order, skip = _hydrate(plan, candidates, festival, today)

    # A model that skipped everything is not a recommendation. Never show an
    # empty order when the rules can do better.
    if not order:
        log.info("%s returned an empty order, falling back to rules", source)
        notes.append("The model returned nothing useful. Used built-in rules.")
        plan = _rules_plan(candidates, festival, today)
        source = "rules"
        order, skip = _hydrate(plan, candidates, festival, today)

    if festival:
        notes.append(
            f"Planning for {festival.name} ({festival.demand_multiplier}x demand)."
        )
    else:
        notes.append("No festival nearby — this is a normal weekly restock.")

    notes.append("Prices are estimates from your catalog. Tap any cell to change it.")

    return RecommendResponse(
        source=source,
        festival=_festival_info(festival, today),
        order=order,
        skip=skip,
        summary=_summary(order),
        notes=notes,
    )
