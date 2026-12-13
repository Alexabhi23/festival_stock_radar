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
from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import ValidationError

import catalog
import db
from config import settings
from models import (
    OrderItem,
    OrderRequest,
    OrderResponse,
    OrderStatusUpdate,
    Source,
)

log = logging.getLogger("radar.order")
router = APIRouter(prefix="/order", tags=["order"])
_VALID_SOURCES = {"adaption", "gemini", "rules", "demo_cache", "catalog"}
_VALID_STATUSES = {"draft", "sent", "received", "cancelled"}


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
    status = "draft"
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    raw_source: Source = (
        request.source if request.source in _VALID_SOURCES else "rules"  # type: ignore[assignment]
    )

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
                    source=raw_source,
                )
                if saved:
                    order_id = saved["id"]
                    status = saved.get("status") or status
                    created_at = saved.get("created_at") or created_at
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
        festival=request.festival or (festival.name if festival else None),
        source=raw_source,
        status=status,
        created_at=created_at,
        persisted=persisted,
        note=note,
    )


def _row_to_order_response(row: dict) -> OrderResponse:
    items = [OrderItem.model_validate(entry) for entry in row.get("items") or []]
    raw_source = row.get("source")
    source: Optional[Source] = raw_source if raw_source in _VALID_SOURCES else None  # type: ignore[assignment]
    raw_status = row.get("status")
    status = raw_status if raw_status in _VALID_STATUSES else "draft"
    return OrderResponse(
        order_id=str(row["id"]),
        items=items,
        total_buy=float(row.get("total_buy") or 0),
        exp_revenue=float(row.get("exp_revenue") or 0),
        exp_profit=float(row.get("exp_profit") or 0),
        festival=row.get("festival"),
        source=source,
        status=status,  # type: ignore[arg-type]
        created_at=row.get("created_at"),
        persisted=True,
    )


async def _require_order_user(authorization: Optional[str]) -> tuple[str, dict]:
    token = _bearer(authorization)
    if not token or not settings.has_supabase:
        raise HTTPException(status_code=404, detail="This order was not saved.")

    user = await db.resolve_user(token)
    if not user:
        raise HTTPException(status_code=401, detail="Please log in again.")
    return token, user


# ---------------------------------------------------------------------------
# GET /order
# ---------------------------------------------------------------------------
@router.get("", response_model=list[OrderResponse], summary="List saved orders")
async def list_orders(
    limit: int = Query(default=20, ge=1, le=50),
    authorization: Optional[str] = Header(default=None),
) -> list[OrderResponse]:
    token = _bearer(authorization)
    if not token or not settings.has_supabase:
        return []

    user = await db.resolve_user(token)
    if not user:
        raise HTTPException(status_code=401, detail="Please log in again.")

    try:
        rows = await db.list_orders(user["id"], token, limit=limit)
    except Exception as exc:  # noqa: BLE001
        log.warning("list_orders failed: %s", exc)
        raise HTTPException(status_code=502, detail="Could not load order history.") from exc

    try:
        return [_row_to_order_response(row) for row in rows]
    except (ValidationError, KeyError, TypeError, ValueError) as exc:
        log.warning("list_orders malformed payload: %s", exc)
        raise HTTPException(status_code=502, detail="Could not load order history.") from exc


# ---------------------------------------------------------------------------
# GET /order/{id}
# ---------------------------------------------------------------------------
@router.get("/{order_id}", response_model=OrderResponse, summary="Re-open a saved order")
async def get_order(
    order_id: uuid.UUID,
    authorization: Optional[str] = Header(default=None),
) -> OrderResponse:
    token, _user = await _require_order_user(authorization)

    try:
        headers = db._headers(token)
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{settings.supabase_url}/rest/v1/orders?id=eq.{order_id}&select=*&limit=1",
                headers=headers,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("get_order failed: %s", exc)
        raise HTTPException(status_code=502, detail="Could not load that order.") from exc

    if response.status_code != 200:
        raise HTTPException(status_code=404, detail="Order not found.")

    try:
        rows = response.json()
    except ValueError as exc:
        log.warning("get_order non-JSON response: %s", exc)
        raise HTTPException(status_code=502, detail="Could not load that order.") from exc

    if not isinstance(rows, list):
        raise HTTPException(status_code=502, detail="Could not load that order.")
    if not rows:
        raise HTTPException(status_code=404, detail="Order not found.")

    row = rows[0]
    if not isinstance(row, dict):
        raise HTTPException(status_code=502, detail="Could not load that order.")

    try:
        return _row_to_order_response(row)
    except (ValidationError, KeyError, TypeError, ValueError) as exc:
        log.warning("get_order malformed payload: %s", exc)
        raise HTTPException(status_code=502, detail="Could not load that order.") from exc


# ---------------------------------------------------------------------------
# PATCH /order/{id}/status
# ---------------------------------------------------------------------------
@router.patch("/{order_id}/status", response_model=OrderResponse, summary="Update order status")
async def update_order_status(
    order_id: uuid.UUID,
    body: OrderStatusUpdate,
    authorization: Optional[str] = Header(default=None),
) -> OrderResponse:
    token, user = await _require_order_user(authorization)

    try:
        updated = await db.update_order_status(str(order_id), user["id"], token, body.status)
    except Exception as exc:  # noqa: BLE001
        log.warning("update_order_status failed: %s", exc)
        raise HTTPException(status_code=502, detail="Could not update order status.") from exc

    if not updated:
        raise HTTPException(status_code=404, detail="Order not found.")

    try:
        return _row_to_order_response(updated)
    except (ValidationError, KeyError, TypeError, ValueError) as exc:
        log.warning("update_order_status malformed payload: %s", exc)
        raise HTTPException(status_code=502, detail="Could not update order status.") from exc
