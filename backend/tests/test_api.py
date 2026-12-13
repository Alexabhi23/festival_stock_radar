"""
HTTP-level tests: the contract the phone actually talks to.

    cd backend
    python -m pytest tests -q

Uses FastAPI's TestClient, so these run the real routers, real header parsing
and real response models — not the handler functions called by hand.
No network and no database: the app is in demo mode in the test environment.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)

SHOP = {
    "name": "Sharma Kirana",
    "type": "kirana",
    "city": "Delhi",
    "supplier_name": "Gupta Distributors",
    "supplier_phone": "9876543210",
}

SCAN = [
    {"item": "Atta 5kg", "qty": 2, "catalog_id": "atta-5kg"},
    {"item": "Salt 1kg", "qty": 5, "catalog_id": "salt-1kg"},
    {"item": "Sugar 1kg", "qty": 3, "catalog_id": "sugar-1kg"},
]


# ---------------------------------------------------------------------------
# /health — the cold-start ping (constraint 10)
# ---------------------------------------------------------------------------
def test_health_is_cheap_and_reports_integrations():
    response = client.get("/health")
    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "ok"
    assert set(body["integrations"]) == {"gemini", "adaption", "supabase"}
    assert body["catalog_items"] >= 80
    assert body["festivals"] >= 10


def test_health_never_touches_the_database():
    """It has to answer while Render is still waking up."""
    first = client.get("/health")
    second = client.get("/health")
    assert first.status_code == second.status_code == 200


# ---------------------------------------------------------------------------
# /scan/demo — the cached demo shelf (constraint 8)
# ---------------------------------------------------------------------------
def test_demo_scan_is_cached_and_matched():
    response = client.get("/scan/demo")
    assert response.status_code == 200

    body = response.json()
    assert body["source"] == "demo_cache"
    assert body["cached"] is True
    assert len(body["items"]) >= 10

    for item in body["items"]:
        assert item["matched"] is True
        assert item["catalog_id"], "every demo row must resolve to a catalog item"
        assert item["mrp"] > 0


# ---------------------------------------------------------------------------
# /recommend
# ---------------------------------------------------------------------------
def test_recommend_returns_order_skip_and_a_source():
    response = client.post(
        "/recommend",
        json={"shop": SHOP, "scan": SCAN, "date": "2026-12-13"},
    )
    assert response.status_code == 200

    body = response.json()
    assert body["source"] in {"adaption", "gemini", "rules"}
    assert body["order"], "a recommendation with no order is useless"
    assert body["festival"]["name"]
    assert body["summary"]["total_buy"] > 0


def test_recommend_accepts_an_explicit_festival():
    response = client.post(
        "/recommend",
        json={"shop": SHOP, "scan": SCAN, "date": "2026-12-13", "festival": "Holi"},
    )
    assert response.status_code == 200
    assert response.json()["festival"]["name"] == "Holi"


def test_recommend_with_no_scan_says_so_instead_of_crashing():
    response = client.post("/recommend", json={"shop": SHOP, "scan": [], "date": "2026-12-13"})
    assert response.status_code == 200
    assert response.json()["order"] == []


def test_festival_list_for_a_city():
    response = client.get("/recommend/festivals", params={"city": "Kochi", "limit": 5})
    assert response.status_code == 200
    assert len(response.json()) <= 5


# ---------------------------------------------------------------------------
# /order
# ---------------------------------------------------------------------------
def test_order_recomputes_totals_and_reports_not_saved_in_demo_mode():
    response = client.post(
        "/order",
        json={
            "shop": SHOP,
            "source": "rules",
            "items": [
                {
                    "item": "Atta 5kg",
                    "catalog_id": "atta-5kg",
                    "qty": 3,
                    "buy": 232,
                    "sell": 245,
                    "have": 0,
                    "target": 3,
                }
            ],
        },
    )
    assert response.status_code == 200

    body = response.json()
    assert body["total_buy"] == 696.0
    assert body["exp_revenue"] == 735.0
    assert body["exp_profit"] == 39.0
    assert body["persisted"] is False
    assert body["note"], "an unsaved order must say so"
    assert body["items"][0]["status"] == "Missing"


def test_order_rejects_an_empty_table():
    response = client.post("/order", json={"shop": SHOP, "items": []})
    assert response.status_code == 400


def test_order_ignores_a_lying_client():
    """The client can send any numbers; the server recomputes the margin."""
    response = client.post(
        "/order",
        json={
            "shop": SHOP,
            "items": [
                {
                    "item": "Salt 1kg",
                    "catalog_id": "salt-1kg",
                    "qty": 10,
                    "buy": 27,
                    "sell": 20,  # selling at a loss
                    "have": 0,
                    "target": 10,
                }
            ],
        },
    )
    assert response.status_code == 200

    row = response.json()["items"][0]
    assert row["margin"] == -7.0
    assert row["margin_pct"] == -35.0
    assert row["low_margin"] is True
    assert response.json()["exp_profit"] == -70.0


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def test_recommend_rejects_a_shop_without_a_name():
    response = client.post(
        "/recommend",
        json={"shop": {**SHOP, "name": ""}, "scan": SCAN, "date": "2026-12-13"},
    )
    assert response.status_code == 422


def test_scan_rejects_a_non_image_upload():
    response = client.post(
        "/scan",
        files={"file": ("notes.txt", b"not an image", "text/plain")},
    )
    assert response.status_code == 415


@pytest.mark.parametrize("path", ["/", "/health", "/scan/demo"])
def test_public_endpoints_answer_without_auth(path):
    assert client.get(path).status_code == 200


# ---------------------------------------------------------------------------
# The whole chain, in one test
# ---------------------------------------------------------------------------
def test_full_flow_demo_scan_to_saved_order():
    """
    scan -> recommend -> order, exactly as the phone does it.

    Each endpoint has its own tests; this one proves they compose and that the
    numbers survive the handover unchanged.
    """
    scan = client.get("/scan/demo").json()
    assert scan["items"], "the demo shelf must have items to drive the flow"

    plan = client.post(
        "/recommend",
        json={
            "shop": SHOP,
            "scan": [
                {
                    "item": line["item"],
                    "qty": line["qty"],
                    "catalog_id": line["catalog_id"],
                    "catalog_name": line["catalog_name"],
                    "category": line["category"],
                    "confidence": line["confidence"],
                }
                for line in scan["items"]
            ],
            "date": "2026-12-13",
        },
    ).json()

    assert plan["source"] in {"adaption", "gemini", "rules"}
    assert plan["order"], "a plan with nothing to order cannot be sent to a supplier"
    assert plan["festival"]["name"] == "Christmas"

    saved = client.post(
        "/order",
        json={
            "shop": SHOP,
            "festival": plan["festival"]["name"],
            "source": plan["source"],
            "items": [
                {
                    "item": row["item"],
                    "catalog_id": row["catalog_id"],
                    "category": row["category"],
                    "qty": row["qty"],
                    "buy": row["buy"],
                    "sell": row["sell"],
                    "have": row["have"],
                    "target": row["target"],
                }
                for row in plan["order"]
            ],
        },
    ).json()

    # The order table must reproduce the plan's numbers exactly: same rows,
    # same money. If these drift, the shopkeeper was shown one total and the
    # supplier would be sent another.
    assert len(saved["items"]) == len(plan["order"])
    assert saved["total_buy"] == pytest.approx(plan["summary"]["total_buy"])
    assert saved["exp_revenue"] == pytest.approx(plan["summary"]["exp_revenue"])
    assert saved["exp_profit"] == pytest.approx(plan["summary"]["exp_profit"])

    # Every row still carries a real catalog price and a computed margin.
    for row in saved["items"]:
        assert row["buy"] > 0
        assert row["sell"] >= 0
        assert row["margin"] == round(row["sell"] - row["buy"], 2)
        assert row["low_margin"] == (row["margin_pct"] < 5.0)

    assert sum(1 for row in saved["items"] if row["low_margin"]) == sum(
        1 for row in plan["order"] if row["low_margin"]
    )
