"""
POST /order — save the table the shopkeeper edited, and do the maths again.

The browser already shows live margins and totals, but nothing it computes is
trusted. This endpoint recomputes margin, margin_pct, the low-margin flag, the
status chip and all three totals from scratch (constraint 4), then persists.

Why recompute instead of trusting the client: the client is a phone, the numbers
are money, and a shopkeeper can edit every cell (constraint 5). Recomputing is
the only way total_buy and the rows can never disagree.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date as Date, datetime, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, Header, HTTPException

import catalog
import db
from config import settings
from models import OrderItem, OrderRequest, OrderResponse

log = logging.getLogger("radar.order")
router = APIRouter(prefix="/order", tags=["order"])


def _bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


# ---------------------------------------------------------------------------
# The maths. One function, called by the route and by the tests.
# ---------------------------------------------------------------------------
def build_items(
    request: OrderRequest, festival: Optional[catalog.Festival]
) -> list[OrderItem]:
    known = catalog.by_id()
    rows: list[OrderItem] = []

    for line in request.items:
        # Look the row up by catalog id ONLY — no fuzzy matching here.
        # On the scan screen a fuzzy match is the whole point: we are guessing
        # what a photo showed. Here the shopkeeper typed the row, so their text
        # is authoritative. Guessing would silently swap "Special Pooja Kit"
        # for "Pooja Haldi 100g" in a real supplier order.
        item = known.get(line.catalog_id) if line.catalog_id else None

        buy = round(max(0.0, float(line.buy)), 2)
        sell = round(max(0.0, float(line.sell)), 2)
        margin, margin_pct, low_margin = catalog.money(buy, sell)

        have = line.have if line.have is not None else 0
        target = line.target
        if target is None:
            # No target sent: fall back to what the rules would have wanted.
            target = catalog.target_units(item, festival) if item else 0

        rows.append(
            OrderItem(
                item=item.name if item else line.item,
                catalog_id=item.id if item else line.catalog_id,
                category=item.category if item else line.category,
                qty=max(0, line.qty),
                buy=buy,
                sell=sell,
                margin=margin,
                margin_pct=margin_pct,
                status=catalog.status_for(have, target),
                reason="",
                have=have,
                target=target,
                # The shopkeeper typed these prices, so they are no longer an
                # estimate — the UI stops showing "~" once a cell is edited.
                estimate=False,
                low_margin=low_margin,
            )
        )

    return rows


def totals(rows: list[OrderItem]) -> tuple[float, float, float]:
    total_buy = round(sum(row.qty * row.buy for row in rows), 2)
    exp_revenue = round(sum(row.qty * row.sell for row in rows), 2)
    return total_buy, exp_revenue, round(exp_revenue - total_buy, 2)


# ---------------------------------------------------------------------------
# POST /order
# ---------------------------------------------------------------------------
@router.post("", response_model=OrderResponse, summary="Save the order")
async def create_order(
    request: OrderRequest,
    authorization: Optional[str] = Header(default=None),
) -> OrderResponse:
    if not request.items:
        raise HTTPException(status_code=400, detail="The order is empty. Add at least one item.")

    today = Date.today()
    festival = catalog.pick_festival(today, request.shop.city if request.shop else "", request.festival)

    rows = build_items(request, festival)
    total_buy, exp_revenue, exp_profit = totals(rows)

    order_id: Optional[str] = None
    persisted = False
    note: Optional[str] = None

    token = _bearer(authorization)
    if token and settings.has_supabase:
        try:
            user = await db.resolve_user(token)
            shop_row = await db.fetch_shop(user["id"], token) if user else None

            if user and shop_row:
                saved = await db.save_order(
                    shop_id=shop_row["id"],
                    user_id=user["id"],
                    token=token,
                    items=[row.model_dump() for row in rows],
                    total_buy=total_buy,
                    exp_revenue=exp_revenue,
                    festival=festival.name if festival else None,
                    source=request.source if request.source in {
                        "adaption", "gemini", "rules", "demo_cache", "catalog"
                    } else "rules",
                )
                if saved:
                    order_id = saved["id"]
                    persisted = True
        except Exception as exc:  # noqa: BLE001 - a save failure must not lose the order
            log.warning("order not persisted: %s", exc)

    if not persisted:
        order_id = f"local-{uuid.uuid4().hex[:8]}"
        note = (
            "Order is ready but was not saved — no database is connected."
            if settings.demo_mode
            else "Order is ready but was not saved to your account. You can still share the PDF."
        )

    return OrderResponse(
        order_id=order_id,
        items=rows,
        total_buy=total_buy,
        exp_revenue=exp_revenue,
        exp_profit=exp_profit,
        status="draft",
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        persisted=persisted,
        note=note,
    )


# ---------------------------------------------------------------------------
# GET /order/{id}
# ---------------------------------------------------------------------------
@router.get("/{order_id}", response_model=OrderResponse, summary="Re-open a saved order")
async def get_order(
    order_id: str,
    authorization: Optional[str] = Header(default=None),
) -> OrderResponse:
    token = _bearer(authorization)
    if not token or not settings.has_supabase:
        raise HTTPException(status_code=404, detail="This order was not saved.")

    user = await db.resolve_user(token)
    if not user:
        raise HTTPException(status_code=401, detail="Please log in again.")

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{settings.supabase_url}/rest/v1/orders?id=eq.{order_id}&select=*&limit=1",
                headers={
                    "apikey": settings.supabase_anon_key or settings.supabase_service_key,
                    "Authorization": f"Bearer {token}",
                },
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("get_order failed: %s", exc)
        raise HTTPException(status_code=502, detail="Could not load that order.") from exc

    if response.status_code != 200 or not response.json():
        raise HTTPException(status_code=404, detail="Order not found.")

    row = response.json()[0]
    items = [OrderItem.model_validate(entry) for entry in row.get("items") or []]

    return OrderResponse(
        order_id=row["id"],
        items=items,
        total_buy=float(row.get("total_buy") or 0),
        exp_revenue=float(row.get("exp_revenue") or 0),
        exp_profit=float(row.get("exp_profit") or 0),
        status=row.get("status") or "draft",
        created_at=row.get("created_at"),
        persisted=True,
    )
