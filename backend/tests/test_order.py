"""
Tests for /order's maths.

The shopkeeper can edit every cell, so this is the code path where a wrong
number would actually reach a supplier. It recomputes everything server-side
and must ignore whatever the browser claims.

    cd backend
    python -m pytest tests -q
"""

from __future__ import annotations

from datetime import date

import catalog
from models import OrderLineIn, OrderRequest, ShopProfile
from routes.order import build_items, totals

SHOP = ShopProfile(
    name="Sharma Kirana",
    city="Delhi",
    supplier_name="Gupta Distributors",
    supplier_phone="9876543210",
)


def _request(lines: list[OrderLineIn], festival: str | None = None) -> OrderRequest:
    return OrderRequest(shop=SHOP, items=lines, festival=festival)


# ---------------------------------------------------------------------------
# Recompute, never trust
# ---------------------------------------------------------------------------
def test_margin_is_recomputed_from_the_edited_prices():
    """A shopkeeper who types a silly sell price gets the real margin, not the old one."""
    lines = [
        OrderLineIn(item="Atta 5kg", catalog_id="atta-5kg", qty=4, buy=232, sell=232, have=2, target=9)
    ]
    rows = build_items(_request(lines), None)

    assert rows[0].margin == 0.0
    assert rows[0].margin_pct == 0.0
    assert rows[0].low_margin is True, "0% margin must be flagged low"


def test_edited_cells_are_no_longer_estimates():
    lines = [OrderLineIn(item="Atta 5kg", catalog_id="atta-5kg", qty=1, buy=232, sell=245, have=0, target=2)]
    rows = build_items(_request(lines), None)
    assert rows[0].estimate is False


def test_status_comes_from_have_and_target_not_from_qty():
    """Ordering 50 of something you already have does not make it 'Missing'."""
    lines = [
        OrderLineIn(item="Salt 1kg", catalog_id="salt-1kg", qty=50, buy=27, sell=27.44, have=40, target=9),
        OrderLineIn(item="Sugar 1kg", catalog_id="sugar-1kg", qty=3, buy=50, sell=50.96, have=0, target=7),
        OrderLineIn(item="Milk 500ml", catalog_id="milk-500ml", qty=2, buy=29, sell=30, have=4, target=10),
    ]
    rows = build_items(_request(lines), None)

    assert rows[0].status == "Overstock"
    assert rows[1].status == "Missing"
    assert rows[2].status == "Low"


def test_totals_match_the_rows_exactly():
    lines = [
        OrderLineIn(item="Atta 5kg", catalog_id="atta-5kg", qty=3, buy=232.0, sell=245.0, have=0, target=3),
        OrderLineIn(item="Ghee 500ml", catalog_id="ghee-500ml", qty=2, buy=348.0, sell=380.0, have=0, target=2),
        OrderLineIn(item="Salt 1kg", catalog_id="salt-1kg", qty=10, buy=27.0, sell=27.44, have=0, target=10),
    ]
    rows = build_items(_request(lines), None)
    total_buy, exp_revenue, exp_profit = totals(rows)

    assert total_buy == round(3 * 232.0 + 2 * 348.0 + 10 * 27.0, 2)
    assert exp_revenue == round(3 * 245.0 + 2 * 380.0 + 10 * 27.44, 2)
    assert exp_profit == round(exp_revenue - total_buy, 2)


def test_low_margin_count_matches_the_rows():
    lines = [
        OrderLineIn(item="Salt 1kg", catalog_id="salt-1kg", qty=1, buy=27, sell=27.44, have=0, target=5),
        OrderLineIn(item="Atta 5kg", catalog_id="atta-5kg", qty=1, buy=232, sell=245, have=0, target=5),
    ]
    rows = build_items(_request(lines), None)
    assert sum(1 for row in rows if row.low_margin) == 1


def test_zero_quantity_rows_still_carry_valid_margins():
    """A row edited down to 0 must not break totals or divide by zero."""
    lines = [OrderLineIn(item="Atta 5kg", catalog_id="atta-5kg", qty=0, buy=232, sell=0, have=0, target=0)]
    rows = build_items(_request(lines), None)
    total_buy, exp_revenue, exp_profit = totals(rows)

    assert rows[0].margin_pct == 0.0
    assert (total_buy, exp_revenue, exp_profit) == (0.0, 0.0, 0.0)


def test_target_falls_back_to_the_catalog_when_absent():
    """The frontend may not send `target`; the server still knows what to do."""
    lines = [OrderLineIn(item="Atta 5kg", catalog_id="atta-5kg", qty=2, buy=232, sell=245, have=0)]
    rows = build_items(_request(lines), None)

    expected = catalog.target_units(catalog.by_id()["atta-5kg"], None)
    assert rows[0].target == expected
    assert rows[0].status == "Missing"


def test_unknown_item_is_kept_not_dropped():
    """A hand-typed row the catalog does not know still appears in the order."""
    lines = [OrderLineIn(item="Special Pooja Kit", qty=2, buy=150, sell=200, have=0, target=2)]
    rows = build_items(_request(lines), None)

    assert len(rows) == 1
    assert rows[0].item == "Special Pooja Kit"
    assert rows[0].margin == 50.0


# ---------------------------------------------------------------------------
# Festival wiring
# ---------------------------------------------------------------------------
def test_order_picks_up_the_festival_for_the_shop_city():
    lines = [OrderLineIn(item="Atta 5kg", catalog_id="atta-5kg", qty=1, buy=232, sell=245, have=0)]
    request = _request(lines)
    festival = catalog.pick_festival(date.today(), request.shop.city)
    assert festival is not None
    assert festival.name
