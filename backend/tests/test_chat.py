"""
Tests for POST /chat and GET /catalog.

Run from backend/:
    .\\.venv\\Scripts\\python.exe -m pytest -v
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import catalog
import chatbot
import gemini
from config import settings
from main import app

client = TestClient(app)

SHOP = {
    "name": "Sharma Kirana",
    "type": "kirana",
    "city": "Delhi",
    "supplier_name": "Gupta Distributors",
    "supplier_phone": "9876543210",
}


# ---------------------------------------------------------------------------
# GET /catalog
# ---------------------------------------------------------------------------
def test_catalog_search_filters_by_query_category_and_limit():
    # Query by alias ("cheeni" -> Sugar 1kg)
    resp = client.get("/catalog", params={"q": "cheeni", "limit": 10})
    assert resp.status_code == 200
    rows = resp.json()
    assert rows
    sugar = next((r for r in rows if r["id"] == "sugar-1kg"), None)
    assert sugar is not None
    cat_sugar = catalog.by_id()["sugar-1kg"]
    assert sugar["buy"] == cat_sugar.buy
    assert sugar["sell"] == cat_sugar.sell
    assert sugar["margin"] == cat_sugar.margin
    assert sugar["margin_pct"] == cat_sugar.margin_pct
    assert sugar["low_margin"] is True
    assert sugar["baseline"] == cat_sugar.baseline

    # Category filter + limit
    resp_cat = client.get("/catalog", params={"category": "Sweets", "limit": 3})
    assert resp_cat.status_code == 200
    sweets = resp_cat.json()
    assert 1 <= len(sweets) <= 3
    assert all(row["category"] == "Sweets" for row in sweets)

    # RapidFuzz typo fallback ("kajukatli")
    resp_fuzzy = client.get("/catalog", params={"q": "kajukatli", "limit": 5})
    assert resp_fuzzy.status_code == 200
    assert any(row["id"] == "kaju-katli-250g" for row in resp_fuzzy.json())

    # Invalid limit rejected
    assert client.get("/catalog", params={"limit": 0}).status_code == 422
    assert client.get("/catalog", params={"limit": 121}).status_code == 422


# ---------------------------------------------------------------------------
# POST /chat — deterministic rules fallback (no Gemini key)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("festival_name", ["Christmas", "Holi", "Diwali"])
def test_chat_festival_query_rules_no_scan_never_fabricates_have(festival_name, monkeypatch):
    monkeypatch.setattr(gemini, "is_configured", lambda: False)
    resp = client.post(
        "/chat",
        json={
            "message": f"What should I stock for {festival_name}?",
            "shop": SHOP,
            "date": "2026-12-13",
            "scan": [],
            "order": [],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "rules"
    assert body["festival"] is not None
    assert festival_name.lower() in body["festival"]["name"].lower()
    assert body["items"], "festival query must return grounded item suggestions"
    assert body["quick_replies"]

    known = catalog.by_id()
    for item in body["items"]:
        cat_item = known[item["catalog_id"]]
        assert item["have"] is None, "must not fabricate shelf count when scan is empty"
        assert item["status"] is None, "must not claim Missing when scan is empty"
        assert item["buy"] == cat_item.buy
        assert item["sell"] == cat_item.sell
        assert item["margin"] == cat_item.margin
        assert item["margin_pct"] == cat_item.margin_pct
        assert item["estimate"] is True


def test_chat_low_margin_query_identifies_staples(monkeypatch):
    monkeypatch.setattr(gemini, "is_configured", lambda: False)
    resp = client.post(
        "/chat",
        json={
            "message": "Which items have low margin?",
            "shop": SHOP,
            "date": "2026-12-13",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "rules"

    returned_low = {item["item"]: item for item in body["items"] if item["low_margin"]}
    assert "Sugar 1kg" in returned_low
    assert "Salt 1kg" in returned_low
    assert "Milk 500ml" in returned_low
    for item in returned_low.values():
        assert item["margin_pct"] < 5.0
        assert item["have"] is None


@pytest.mark.parametrize(
    ("query", "expected_id"),
    [
        ("What is the rate and margin of kaju katli?", "kaju-katli-250g"),
        ("Tell me about ghee", "ghee-500ml"),
    ],
)
def test_chat_specific_item_lookup_returns_exact_catalog_numbers(query, expected_id, monkeypatch):
    monkeypatch.setattr(gemini, "is_configured", lambda: False)
    resp = client.post(
        "/chat",
        json={"message": query, "shop": SHOP, "date": "2026-12-13"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "rules"
    assert body["items"]

    match = next((i for i in body["items"] if i["catalog_id"] == expected_id), None)
    assert match is not None
    cat_item = catalog.by_id()[expected_id]
    assert match["buy"] == cat_item.buy
    assert match["sell"] == cat_item.sell
    assert match["margin"] == cat_item.margin
    assert match["margin_pct"] == cat_item.margin_pct
    assert match["low_margin"] == cat_item.low_margin
    assert match["have"] is None


def test_chat_with_scan_and_order_computes_shortfalls_and_recomputes_margins(monkeypatch):
    monkeypatch.setattr(gemini, "is_configured", lambda: False)
    # Scan has 1 Kaju Katli (Christmas target > 1) and 20 Salt 1kg (Overstock)
    scan = [
        {"item": "Kaju Katli 250g", "qty": 1, "catalog_id": "kaju-katli-250g"},
        {"item": "Salt 1kg", "qty": 20, "catalog_id": "salt-1kg"},
    ]
    # Edited order row sells Salt at a loss (buy=27, sell=20)
    order = [
        {
            "item": "Salt 1kg",
            "catalog_id": "salt-1kg",
            "qty": 5,
            "buy": 27.0,
            "sell": 20.0,
        },
        {
            "item": "Atta 5kg",
            "catalog_id": "atta-5kg",
            "qty": 2,
            "buy": 232.0,
            "sell": 245.0,
        },
    ]

    # 1. Item lookup with scan context computes shortfall
    resp_item = client.post(
        "/chat",
        json={
            "message": "Check kaju katli stock",
            "shop": SHOP,
            "date": "2026-12-13",
            "scan": scan,
            "order": order,
        },
    )
    assert resp_item.status_code == 200
    kaju = next(i for i in resp_item.json()["items"] if i["catalog_id"] == "kaju-katli-250g")
    expected_target = catalog.target_units(
        catalog.by_id()["kaju-katli-250g"],
        catalog.pick_festival(date_obj := __import__("datetime").date(2026, 12, 13), "Delhi"),
    )
    assert kaju["have"] == 1
    assert kaju["target"] == expected_target
    assert kaju["status"] == catalog.status_for(1, expected_target)
    assert kaju["qty"] == max(0, expected_target - 1)
    assert kaju["action"] == "order"

    # 2. Low-margin audit on active order recomputes Salt's negative margin
    resp_margin = client.post(
        "/chat",
        json={
            "message": "Check low margin in my order",
            "shop": SHOP,
            "date": date_obj.isoformat(),
            "scan": scan,
            "order": order,
        },
    )
    assert resp_margin.status_code == 200
    body_margin = resp_margin.json()
    salt = next(i for i in body_margin["items"] if i["catalog_id"] == "salt-1kg")
    assert salt["buy"] == 27.0
    assert salt["sell"] == 20.0
    assert salt["margin"] == -7.0
    assert salt["margin_pct"] == -35.0
    assert salt["low_margin"] is True
    assert salt["estimate"] is False
    assert salt["have"] == 20
    assert salt["status"] == "Overstock"


def test_chat_shelf_summary_and_general_fallback(monkeypatch):
    monkeypatch.setattr(gemini, "is_configured", lambda: False)
    # Empty scan & order -> asks to scan/add items, no fabricated shelf items
    resp_empty = client.post(
        "/chat",
        json={"message": "Summarize my shelf status", "shop": SHOP, "date": "2026-12-13"},
    )
    assert resp_empty.status_code == 200
    body_empty = resp_empty.json()
    assert body_empty["source"] == "rules"
    assert body_empty["items"] == []

    # Active scan -> reports Missing/Low/Overstock counts & shortfalls
    resp_scan = client.post(
        "/chat",
        json={
            "message": "Summarize my shelf status",
            "shop": SHOP,
            "date": "2026-12-13",
            "scan": [
                {"item": "Atta 5kg", "qty": 1, "catalog_id": "atta-5kg"},
                {"item": "Salt 1kg", "qty": 30, "catalog_id": "salt-1kg"},
            ],
        },
    )
    assert resp_scan.status_code == 200
    body_scan = resp_scan.json()
    assert body_scan["source"] == "rules"
    assert "Missing" in body_scan["reply"]
    assert body_scan["items"]

    # General greeting fallback -> upcoming festival + top 4 picks, have=None
    resp_hi = client.post(
        "/chat",
        json={"message": "Hello!", "shop": SHOP, "date": "2026-12-13"},
    )
    assert resp_hi.status_code == 200
    body_hi = resp_hi.json()
    assert body_hi["source"] == "rules"
    assert body_hi["festival"]["name"] == "Christmas"
    assert 1 <= len(body_hi["items"]) <= 4
    assert all(i["have"] is None for i in body_hi["items"])
    assert body_hi["quick_replies"]


def test_chat_rejects_blank_message_and_oversized_history():
    assert client.post("/chat", json={"message": "   "}).status_code == 422
    too_much_history = [{"role": "user", "text": "hi"} for _ in range(13)]
    assert client.post("/chat", json={"message": "hello", "history": too_much_history}).status_code == 422


# ---------------------------------------------------------------------------
# POST /chat — mocked Gemini tier & fallback
# ---------------------------------------------------------------------------
def test_chat_gemini_hydrates_catalog_strips_unknown_and_retries_without_schema(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "gem-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.5-flash-lite")
    monkeypatch.setattr(settings, "gemini_timeout_seconds", 25.0)

    calls: list[dict] = []

    async def flaky_text_json(prompt, **kwargs):
        calls.append({"schema": kwargs.get("schema"), "timeout": kwargs.get("timeout"), "prompt": prompt})
        if len(calls) == 1:
            raise gemini.GeminiError("schema rejected")
        return {
            "reply": "Stock Kaju Katli for Christmas and watch Salt margin.",
            "festival": "Christmas",
            "items": [
                {
                    "catalog_id": "nonexistent-fake-item",
                    "action": "order",
                    "qty": 99,
                    "buy": 1.0,
                    "sell": 999.0,
                    "reason": "Hallucinated item",
                },
                {
                    "catalog_id": "kaju-katli-250g",
                    "action": "order",
                    "qty": 999,  # must be clamped to 500
                    "buy": 5.0,  # hallucinated price — must be ignored
                    "sell": 9999.0,
                    "have": 0,  # must stay None when scan is empty
                    "reason": "Top Christmas sweet",
                },
                {
                    "catalog_id": "salt-1kg",
                    "action": "info",
                    "qty": 2,
                    "reason": "Edited order row",
                },
            ],
            "quick_replies": ["Check shelf status", "More sweets"],
        }

    monkeypatch.setattr(gemini, "text_json", flaky_text_json)

    resp = client.post(
        "/chat",
        json={
            "message": "What should I focus on for Christmas?",
            "shop": SHOP,
            "date": "2026-12-13",
            "scan": [],
            "order": [
                {"item": "Salt 1kg", "catalog_id": "salt-1kg", "qty": 3, "buy": 27.0, "sell": 28.0}
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "gemini"
    assert len(calls) == 2
    assert calls[0]["schema"] == chatbot.CHAT_SCHEMA
    assert calls[1]["schema"] is None
    assert calls[0]["timeout"] == 18.0
    assert calls[1]["timeout"] == 18.0
    assert "NO_SCAN" in calls[0]["prompt"]

    ids = [i["catalog_id"] for i in body["items"]]
    assert "nonexistent-fake-item" not in ids
    assert ids == ["kaju-katli-250g", "salt-1kg"]

    kaju = body["items"][0]
    cat_kaju = catalog.by_id()["kaju-katli-250g"]
    assert kaju["qty"] == 500
    assert kaju["buy"] == cat_kaju.buy
    assert kaju["sell"] == cat_kaju.sell
    assert kaju["margin"] == cat_kaju.margin
    assert kaju["estimate"] is True
    assert kaju["have"] is None
    assert kaju["status"] is None

    salt = body["items"][1]
    assert salt["buy"] == 27.0
    assert salt["sell"] == 28.0
    assert salt["margin"] == 1.0
    assert salt["margin_pct"] == 3.6
    assert salt["low_margin"] is True
    assert salt["estimate"] is False


def test_chat_gemini_failure_falls_back_to_rules(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "gem-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.5-flash-lite")

    async def fail_text_json(*args, **kwargs):
        raise gemini.GeminiError("upstream down")

    monkeypatch.setattr(gemini, "text_json", fail_text_json)

    resp = client.post(
        "/chat",
        json={"message": "What should I stock for Holi?", "shop": SHOP, "date": "2026-12-13"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "rules"
    assert body["festival"]["name"] == "Holi"
    assert any("Gemini did not answer" in note for note in body["notes"])
