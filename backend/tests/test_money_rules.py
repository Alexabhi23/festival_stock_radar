"""
Tests for the parts that must never be wrong: prices, margins, status, totals.

Run from the backend folder:

    cd backend
    python -m pytest tests -q

Deliberately no network. The rules path is deterministic, so these tests prove
the maths without needing a Gemini key, an Adaption endpoint or a database.
"""

from __future__ import annotations

import asyncio
from datetime import date

import catalog
from models import RecommendRequest, ScanLine, ShopProfile
from recommender import build_candidates, recommend

DEMO_SHOP = ShopProfile(
    name="Sharma Kirana",
    type="kirana",
    city="Delhi",
    supplier_name="Gupta Distributors",
    supplier_phone="9876543210",
)

# The same shelf the cached demo scan describes.
DEMO_SCAN = [
    ScanLine(item="Atta 5kg", qty=2, catalog_id="atta-5kg"),
    ScanLine(item="Salt 1kg", qty=5, catalog_id="salt-1kg"),
    ScanLine(item="Sugar 1kg", qty=3, catalog_id="sugar-1kg"),
    ScanLine(item="Butter 100g", qty=1, catalog_id="butter-100g"),
    ScanLine(item="Milk 500ml", qty=4, catalog_id="milk-500ml"),
    ScanLine(item="Tea Powder 250g", qty=1, catalog_id="tea-powder-250g"),
    ScanLine(item="Instant Noodles 70g", qty=12, catalog_id="instant-noodles-70g"),
]


def _response(on_date=date(2026, 12, 13), scan=None, festival=None):
    request = RecommendRequest(
        shop=DEMO_SHOP,
        scan=scan if scan is not None else DEMO_SCAN,
        date=on_date,
        festival=festival,
    )
    return asyncio.run(recommend(request))


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def test_catalog_has_at_least_80_items():
    items = catalog.load_catalog()
    assert len(items) >= 80, f"only {len(items)} items in catalog.csv"
    assert len({item.id for item in items}) == len(items), "duplicate catalog ids"


def test_every_item_has_a_sane_price():
    for item in catalog.load_catalog():
        assert item.mrp > 0, item.name
        assert 0 < item.est_buy < item.mrp, f"{item.name}: buy must be below MRP"
        assert item.sell >= item.buy, f"{item.name}: sell must not be below buy"


def test_festival_categories_all_exist_in_catalog():
    known = {item.category for item in catalog.load_catalog()}
    for festival in catalog.load_festivals():
        for category in festival.categories:
            assert category in known, f"{festival.name} references unknown {category}"


# ---------------------------------------------------------------------------
# Status (constraint 4)
# ---------------------------------------------------------------------------
def test_status_boundaries():
    assert catalog.status_for(0, 10) == "Missing"
    assert catalog.status_for(1, 10) == "Low"
    assert catalog.status_for(9, 10) == "Low"
    assert catalog.status_for(10, 10) == "Have"
    assert catalog.status_for(15, 10) == "Have"
    assert catalog.status_for(20, 10) == "Overstock"
    assert catalog.status_for(0, 0) == "Missing"


# ---------------------------------------------------------------------------
# Margin flag (constraint 6)
# ---------------------------------------------------------------------------
def test_margin_maths_and_low_margin_flag():
    margin, pct, low = catalog.money(50.0, 50.96)
    assert margin == 0.96
    assert pct == 1.9
    assert low is True

    margin, pct, low = catalog.money(232.0, 245.0)
    assert pct == 5.3
    assert low is False

    # A zero sell price must not raise ZeroDivisionError.
    assert catalog.money(10.0, 0.0) == (-10.0, 0.0, True)


def test_low_margin_items_are_the_expected_staples():
    low = {item.name for item in catalog.load_catalog() if item.low_margin}
    assert "Sugar 1kg" in low
    assert "Salt 1kg" in low
    assert "Milk 500ml" in low


# ---------------------------------------------------------------------------
# The chain
# ---------------------------------------------------------------------------
def test_falls_back_to_rules_without_keys():
    """No Adaption, no Gemini in the test env — the chain must still answer."""
    response = _response()
    assert response.source == "rules"
    assert response.order, "rules path produced an empty order"


def test_every_price_comes_from_the_catalog():
    """Constraint 5: the model never sets a price."""
    response = _response()
    known = catalog.by_id()

    for row in response.order + response.skip:
        item = known[row.catalog_id]
        assert row.buy == item.buy, f"{row.item}: buy does not come from the catalog"
        assert row.sell == item.sell, f"{row.item}: sell does not come from the catalog"
        assert row.estimate is True


def test_margin_is_recomputed_not_trusted():
    response = _response()
    for row in response.order + response.skip:
        assert row.margin == round(row.sell - row.buy, 2)
        expected_pct = round(row.margin / row.sell * 100, 1) if row.sell else 0.0
        assert row.margin_pct == expected_pct
        assert row.low_margin == (row.margin_pct < 5.0)


def test_totals_are_summed_from_the_rows():
    response = _response()
    order = response.order

    assert response.summary.total_buy == round(sum(r.qty * r.buy for r in order), 2)
    assert response.summary.exp_revenue == round(sum(r.qty * r.sell for r in order), 2)
    assert response.summary.exp_profit == round(
        response.summary.exp_revenue - response.summary.total_buy, 2
    )
    assert response.summary.low_margin_count == sum(1 for r in order if r.low_margin)


def test_order_and_skip_together_cover_every_candidate():
    festival = catalog.pick_festival(date(2026, 12, 13), DEMO_SHOP.city)
    candidates = build_candidates(DEMO_SCAN, festival)
    response = _response()

    offered = {c.item.id for c in candidates}
    covered = {row.catalog_id for row in response.order} | {
        row.catalog_id for row in response.skip
    }
    assert offered == covered
    # Nothing may appear twice.
    assert len(response.order) + len(response.skip) == len(offered)


def test_no_item_is_both_ordered_and_skipped():
    response = _response()
    ordered = {row.catalog_id for row in response.order}
    skipped = {row.catalog_id for row in response.skip}
    assert not ordered & skipped


def test_missing_items_are_ordered():
    """The whole point: something not on the shelf must be in the order."""
    response = _response()
    missing = [row for row in response.order if row.have == 0]
    assert missing, "a festival order with nothing missing is suspicious"
    for row in missing:
        assert row.status == "Missing"
        assert row.qty == row.target


def test_overstock_items_are_never_ordered():
    response = _response()
    for row in response.order:
        assert row.status != "Overstock", f"{row.item} is overstocked but was ordered"


# ---------------------------------------------------------------------------
# Festival selection
# ---------------------------------------------------------------------------
def test_picks_the_nearest_upcoming_festival():
    festival = catalog.pick_festival(date(2026, 12, 13), "Delhi")
    assert festival is not None
    assert festival.name == "Christmas"
    assert festival.date == date(2026, 12, 25)


def test_past_festivals_are_never_picked():
    today = date(2026, 12, 13)
    for festival in catalog.upcoming_festivals(today, "Delhi", limit=20):
        assert festival.date >= today


def test_region_specific_festival_is_reachable():
    festival = catalog.pick_festival(date(2027, 8, 1), "Kochi", "Onam")
    assert festival is not None
    assert festival.name == "Onam"


def test_festival_multiplier_raises_the_target():
    """Rules formula: demand_multiplier x baseline."""
    item = catalog.by_id()["dry-fruit-gift-box-500g"]
    christmas = catalog.Festival(
        name="Christmas",
        date=date(2026, 12, 25),
        region="All India",
        categories=("Festive Gifting",),
        demand_multiplier=1.6,
    )
    plain = catalog.target_units(item, None)
    festive = catalog.target_units(item, christmas)

    assert festive > plain
    assert festive == max(1, round(item.baseline * 1.6))
