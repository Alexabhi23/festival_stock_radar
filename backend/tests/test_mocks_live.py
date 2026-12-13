"""
Mocked tests for live integrations (Gemini, Adaption, Supabase) and edge cases.

Run from the backend folder:
    cd backend
    python -m pytest -v
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import date
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

import catalog
import db
import gemini
import recommender
from config import settings
from main import app
from models import RecommendRequest, ScanLine, ShopProfile
from routes import scan as scan_route

client = TestClient(app)

SHOP_DICT = {
    "name": "Sharma Kirana",
    "type": "kirana",
    "city": "Delhi",
    "supplier_name": "Gupta Distributors",
    "supplier_phone": "9876543210",
}

SHOP = ShopProfile(**SHOP_DICT)


def _make_response(status_code: int, json_body=None, text_body: str = "", url: str = "https://example.test") -> httpx.Response:
    req = httpx.Request("POST", url)
    if json_body is not None:
        return httpx.Response(status_code=status_code, json=json_body, request=req)
    return httpx.Response(status_code=status_code, text=text_body, request=req)


class _FakeAsyncClient:
    """Minimal async context manager replacing httpx.AsyncClient in unit tests."""

    def __init__(self, handler):
        self._handler = handler

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def post(self, url, **kwargs):
        return await self._handler("POST", url, **kwargs)

    async def get(self, url, **kwargs):
        return await self._handler("GET", url, **kwargs)


# ---------------------------------------------------------------------------
# gemini.py + POST /scan
# ---------------------------------------------------------------------------
def test_scan_schema_brand_is_not_nullable():
    brand_schema = gemini.SCAN_RESPONSE_SCHEMA["properties"]["items"]["items"]["properties"]["brand"]
    assert "nullable" not in brand_schema
    assert brand_schema == {"type": "STRING"}


def test_gemini_vision_uses_header_skips_thoughts_and_accepts_timeout(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "secret-gem-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")

    captured: dict = {}

    async def handler(method, url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs.get("headers") or {}
        captured["params"] = kwargs.get("params")
        return _make_response(
            200,
            json_body={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"thought": True, "text": "{broken thinking json"},
                                {"text": '{"items": [{"item": "Atta 5kg", "qty": 2, "confidence": 0.9}]}'},
                            ]
                        },
                    }
                ]
            },
        )

    monkeypatch.setattr(gemini.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(handler))
    result = asyncio.run(gemini.vision_json(b"img-bytes", "image/jpeg", timeout=12.5))

    assert result["items"][0]["item"] == "Atta 5kg"
    assert "key=" not in captured["url"]
    assert captured["params"] is None
    assert captured["headers"].get("x-goog-api-key") == "secret-gem-key"


def test_gemini_rejects_max_tokens_and_bad_json_and_sanitizes_http_error(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "super-secret-token")
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")

    # 1. MAX_TOKENS must raise GeminiError
    async def max_tokens_handler(method, url, **kwargs):
        return _make_response(
            200,
            json_body={
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS",
                        "content": {"parts": [{"text": '{"items": ['}]},
                    }
                ]
            },
        )

    monkeypatch.setattr(gemini.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(max_tokens_handler))
    with pytest.raises(gemini.GeminiError, match="MAX_TOKENS"):
        asyncio.run(gemini.vision_json(b"img", "image/jpeg"))

    # 2. Non-JSON 200 HTTP body must raise GeminiError
    async def non_json_handler(method, url, **kwargs):
        return _make_response(200, text_body="<html>not json</html>")

    monkeypatch.setattr(gemini.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(non_json_handler))
    with pytest.raises(gemini.GeminiError, match="non-JSON"):
        asyncio.run(gemini.vision_json(b"img", "image/jpeg"))

    # 3. httpx.HTTPError must be sanitized so URLs/secrets never leak
    async def error_handler(method, url, **kwargs):
        raise httpx.ConnectError("failed calling https://secret-host/?key=super-secret-token")

    monkeypatch.setattr(gemini.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(error_handler))
    with pytest.raises(gemini.GeminiError) as exc_info:
        asyncio.run(gemini.vision_json(b"img", "image/jpeg"))
    assert "super-secret-token" not in str(exc_info.value)
    assert "https://" not in str(exc_info.value)


def test_post_scan_success_uppercase_mime_and_whitespace_brand(monkeypatch):
    mock_vision = AsyncMock(
        return_value={
            "items": [
                {"item": "Atta 5kg", "brand": "   ", "qty": 3, "confidence": 0.95},
                {"item": "Unknown Mystery Snack", "brand": " ", "qty": 1, "confidence": 0.6},
            ]
        }
    )
    monkeypatch.setattr(gemini, "vision_json", mock_vision)

    resp = client.post(
        "/scan",
        files={"file": ("shelf.JPG", b"fake-jpeg-bytes", "IMAGE/JPEG")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "gemini"
    assert body["cached"] is False
    assert body["gemini_attempts"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["brand"] is None
    assert body["unmatched"][0]["brand"] is None


def test_post_scan_retries_once_on_bad_json_or_max_tokens(monkeypatch):
    calls: list = []

    async def flaky_vision(image_bytes, mime_type, **kwargs):
        calls.append(kwargs.get("schema"))
        if len(calls) == 1:
            raise gemini.GeminiError("Gemini stopped early: MAX_TOKENS")
        return {"items": [{"item": "Salt 1kg", "brand": None, "qty": 4, "confidence": 0.9}]}

    monkeypatch.setattr(gemini, "vision_json", flaky_vision)

    resp = client.post(
        "/scan",
        files={"file": ("shelf.jpg", b"fake-jpeg-bytes", "image/jpeg")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "gemini"
    assert body["gemini_attempts"] == 2
    assert calls[0] == gemini.SCAN_RESPONSE_SCHEMA
    assert calls[1] is None


def test_post_scan_falls_back_to_demo_cache_on_non_json_200(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")

    async def non_json_handler(method, url, **kwargs):
        return _make_response(200, text_body="not json at all")

    monkeypatch.setattr(gemini.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(non_json_handler))

    resp = client.post(
        "/scan",
        files={"file": ("shelf.jpg", b"fake-jpeg-bytes", "image/jpeg")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "demo_cache"
    assert body["cached"] is True
    assert body["gemini_attempts"] == 2
    assert len(body["items"]) >= 10


def test_post_scan_oversized_upload_returns_413(monkeypatch):
    monkeypatch.setattr(settings, "max_upload_bytes", 128)
    resp = client.post(
        "/scan",
        files={"file": ("big.jpg", b"x" * 129, "image/jpeg")},
    )
    assert resp.status_code == 413


# ---------------------------------------------------------------------------
# recommender.py
# ---------------------------------------------------------------------------
def test_recommend_gemini_success_enforces_catalog_prices_and_system_instruction(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "gem-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")

    captured: list[dict] = []

    async def ok_text_json(prompt, **kwargs):
        captured.append(
            {
                "prompt": prompt,
                "schema": kwargs.get("schema"),
                "system_instruction": kwargs.get("system_instruction"),
            }
        )
        return {
            "order": [
                {
                    "item": "Atta 5kg",
                    "qty": 4,
                    "buy": 1.0,
                    "sell": 9999.0,
                    "reason": "Festive staple",
                }
            ],
            "skip": [
                {
                    "catalog_id": "salt-1kg",
                    "item": "Salt 1kg",
                    "reason": "Enough in stock",
                }
            ],
        }

    monkeypatch.setattr(gemini, "text_json", ok_text_json)
    req = RecommendRequest(
        shop=SHOP,
        scan=[
            ScanLine(item="Atta 5kg", qty=1, catalog_id="atta-5kg"),
            ScanLine(item="Salt 1kg", qty=10, catalog_id="salt-1kg"),
        ],
        date=date(2026, 12, 13),
    )
    res = asyncio.run(recommender.recommend(req))

    assert res.source == "gemini"
    assert len(captured) == 1
    assert captured[0]["system_instruction"] == recommender.RECOMMEND_SYSTEM_INSTRUCTION
    assert captured[0]["schema"] == recommender.PLAN_SCHEMA
    assert SHOP.type in captured[0]["prompt"]
    assert "2026-12-13" in captured[0]["prompt"]
    assert "UPCOMING FESTIVALS:" in captured[0]["prompt"]
    assert "Christmas" in captured[0]["prompt"]

    atta_row = next(r for r in res.order if r.catalog_id == "atta-5kg")
    atta_catalog = catalog.by_id()["atta-5kg"]
    assert atta_row.qty == 4
    assert atta_row.buy == atta_catalog.buy
    assert atta_row.sell == atta_catalog.sell
    assert atta_row.buy != 1.0
    assert atta_row.sell != 9999.0


def test_recommend_gemini_schemaless_retry(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "gem-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")

    gemini_calls: list[dict] = []

    async def flaky_text_json(prompt, **kwargs):
        gemini_calls.append(
            {
                "schema": kwargs.get("schema"),
                "system_instruction": kwargs.get("system_instruction"),
            }
        )
        if len(gemini_calls) == 1:
            raise gemini.GeminiError("schema rejected")
        return {
            "order": [
                {
                    "catalog_id": "atta-5kg",
                    "item": "Atta 5kg",
                    "qty": 5,
                    "buy": 200.0,
                    "sell": 240.0,
                    "reason": "Low on shelf",
                }
            ],
            "skip": [],
        }

    monkeypatch.setattr(gemini, "text_json", flaky_text_json)

    req = RecommendRequest(
        shop=SHOP,
        scan=[ScanLine(item="Atta 5kg", qty=1, catalog_id="atta-5kg")],
        date=date(2026, 12, 13),
    )
    res = asyncio.run(recommender.recommend(req))

    assert res.source == "gemini"
    assert len(gemini_calls) == 2
    assert gemini_calls[0]["schema"] == recommender.PLAN_SCHEMA
    assert gemini_calls[1]["schema"] is None
    assert gemini_calls[0]["system_instruction"] == recommender.RECOMMEND_SYSTEM_INSTRUCTION
    assert gemini_calls[1]["system_instruction"] == recommender.RECOMMEND_SYSTEM_INSTRUCTION
    assert not any("Adaption" in note for note in res.notes)


def test_recommend_falls_back_to_rules_without_double_running(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "gem-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")

    async def fail_gemini(*args, **kwargs):
        raise gemini.GeminiError("down")

    monkeypatch.setattr(gemini, "text_json", fail_gemini)

    rules_calls = 0
    orig_rules = recommender._rules_plan

    def counted_rules(candidates, festival, today):
        nonlocal rules_calls
        rules_calls += 1
        return {"order": [], "skip": [{"catalog_id": c.item.id, "reason": "ok"} for c in candidates]}

    monkeypatch.setattr(recommender, "_rules_plan", counted_rules)

    req = RecommendRequest(
        shop=SHOP,
        scan=[ScanLine(item="Atta 5kg", qty=1, catalog_id="atta-5kg")],
        date=date(2026, 12, 13),
    )
    res = asyncio.run(recommender.recommend(req))
    assert res.source == "rules"
    assert rules_calls == 1
    assert "Gemini did not answer. Used built-in rules." in res.notes
    assert not any("Adaption" in note for note in res.notes)
    monkeypatch.setattr(recommender, "_rules_plan", orig_rules)


def test_build_candidates_preserves_festival_missing_items_when_scan_exceeds_max():
    items = catalog.load_catalog()
    festival = catalog.Festival(
        name="Test Fest",
        date=date(2026, 12, 25),
        region="All India",
        categories=("Sweets", "Sweets", "Dry Fruits", "Pooja"),
        demand_multiplier=1.6,
    )
    non_fest = [i for i in items if i.category not in festival.categories]
    scan = [
        ScanLine(item=item.name, qty=2, catalog_id=item.id)
        for item in non_fest[:45]
    ]
    assert len(scan) >= recommender.MAX_CANDIDATES

    candidates = recommender.build_candidates(scan, festival)
    assert len(candidates) <= recommender.MAX_CANDIDATES

    missing_extras = [c for c in candidates if c.have == 0 and c.item.category in festival.categories]
    assert missing_extras, "festival Missing items must not be dropped when scan >= 40"
    extra_ids = [c.item.id for c in missing_extras]
    assert len(extra_ids) == len(set(extra_ids)), "festival extras must be deduplicated"


def test_as_qty_skip_reason_and_gemini_prompt_edge_cases():
    assert recommender._as_qty(float("inf")) == 0
    assert recommender._as_qty("-inf") == 0
    assert recommender._as_qty({"qty": float("inf")}) == 0

    item = catalog.by_id()["atta-5kg"]
    cand = recommender.Candidate(item=item, have=0, target=6)
    assert recommender._skip_reason(cand, None, date(2026, 12, 13)) == "Skipped for this cycle."

    fest = catalog.Festival(
        name="Christmas",
        date=date(2026, 12, 25),
        region="All India",
        categories=("Sweets",),
        demand_multiplier=1.6,
    )
    prompt_today = recommender._gemini_prompt(
        RecommendRequest(shop=SHOP, scan=[ScanLine(item="Atta 5kg", qty=1, catalog_id="atta-5kg")]),
        [cand],
        fest,
        date(2026, 12, 25),
    )
    assert "(today)" in prompt_today
    assert "0 days away" not in prompt_today

    prompt_past = recommender._gemini_prompt(
        RecommendRequest(shop=SHOP, scan=[ScanLine(item="Atta 5kg", qty=1, catalog_id="atta-5kg")]),
        [cand],
        fest,
        date(2026, 12, 27),
    )
    assert "(2 days ago)" in prompt_past
    assert "-2 days away" not in prompt_past


# ---------------------------------------------------------------------------
# GET /order/{order_id} + POST /order + models validation
# ---------------------------------------------------------------------------
def test_order_get_validation_auth_success_and_502(monkeypatch):
    # Non-UUID -> 422 before hitting auth or Supabase
    assert client.get("/order/not-a-uuid").status_code == 422
    assert client.get("/order/123&select=*").status_code == 422

    monkeypatch.setattr(settings, "supabase_url", "https://sb.test")
    monkeypatch.setattr(settings, "supabase_anon_key", "anon-key")

    valid_id = str(uuid.uuid4())

    # Invalid token -> 401
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value=None))
    resp_401 = client.get(f"/order/{valid_id}", headers={"Authorization": "Bearer bad-tok"})
    assert resp_401.status_code == 401

    # Valid token -> 200 mocked fetch
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value={"id": "user-1"}))

    async def ok_order_fetch(method, url, **kwargs):
        return _make_response(
            200,
            json_body=[
                {
                    "id": valid_id,
                    "status": "sent",
                    "created_at": "2026-12-13T06:00:00Z",
                    "total_buy": 464.0,
                    "exp_revenue": 490.0,
                    "exp_profit": 26.0,
                    "items": [
                        {
                            "item": "Atta 5kg",
                            "catalog_id": "atta-5kg",
                            "qty": 2,
                            "buy": 232.0,
                            "sell": 245.0,
                            "margin": 13.0,
                            "margin_pct": 5.3,
                            "status": "Low",
                            "have": 1,
                            "target": 3,
                        }
                    ],
                }
            ],
        )

    monkeypatch.setattr("routes.order.httpx.AsyncClient", lambda **kw: _FakeAsyncClient(ok_order_fetch))
    resp_200 = client.get(f"/order/{valid_id}", headers={"Authorization": "Bearer good-tok"})
    assert resp_200.status_code == 200
    body = resp_200.json()
    assert body["order_id"] == valid_id
    assert body["persisted"] is True
    assert body["status"] == "sent"
    assert body["items"][0]["item"] == "Atta 5kg"

    # Malformed JSON -> 502
    async def bad_json_fetch(method, url, **kwargs):
        return _make_response(200, text_body="not-json")

    monkeypatch.setattr("routes.order.httpx.AsyncClient", lambda **kw: _FakeAsyncClient(bad_json_fetch))
    resp_502_json = client.get(f"/order/{valid_id}", headers={"Authorization": "Bearer good-tok"})
    assert resp_502_json.status_code == 502

    # Malformed OrderItem -> 502
    async def bad_item_fetch(method, url, **kwargs):
        return _make_response(
            200,
            json_body=[{"id": valid_id, "items": [{"qty": -5}]}],
        )

    monkeypatch.setattr("routes.order.httpx.AsyncClient", lambda **kw: _FakeAsyncClient(bad_item_fetch))
    resp_502_item = client.get(f"/order/{valid_id}", headers={"Authorization": "Bearer good-tok"})
    assert resp_502_item.status_code == 502


def test_post_order_uses_saved_created_at_and_status(monkeypatch):
    monkeypatch.setattr(settings, "supabase_url", "https://sb.test")
    monkeypatch.setattr(settings, "supabase_anon_key", "anon-key")
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value={"id": "user-1"}))
    monkeypatch.setattr(db, "fetch_shop", AsyncMock(return_value={"id": "shop-1"}))
    monkeypatch.setattr(
        db,
        "save_order",
        AsyncMock(
            return_value={
                "id": "ord-123",
                "status": "sent",
                "created_at": "2026-12-13T01:02:03+00:00",
            }
        ),
    )

    resp = client.post(
        "/order",
        headers={"Authorization": "Bearer user-tok"},
        json={
            "shop": SHOP_DICT,
            "items": [{"item": "Atta 5kg", "catalog_id": "atta-5kg", "qty": 1, "buy": 232, "sell": 245}],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["persisted"] is True
    assert body["order_id"] == "ord-123"
    assert body["status"] == "sent"
    assert body["created_at"] == "2026-12-13T01:02:03+00:00"


def test_whitespace_only_item_names_rejected():
    resp_rec = client.post(
        "/recommend",
        json={"shop": SHOP_DICT, "scan": [{"item": "   ", "qty": 1}]},
    )
    assert resp_rec.status_code == 422

    resp_ord = client.post(
        "/order",
        json={"shop": SHOP_DICT, "items": [{"item": "   ", "qty": 1, "buy": 10, "sell": 12}]},
    )
    assert resp_ord.status_code == 422


# ---------------------------------------------------------------------------
# db.py + catalog.py
# ---------------------------------------------------------------------------
def test_db_headers_never_leak_service_key_when_service_false(monkeypatch):
    monkeypatch.setattr(settings, "supabase_anon_key", "")
    monkeypatch.setattr(settings, "supabase_service_key", "srv-secret")

    with pytest.raises(db.SupabaseNotConfigured):
        db._headers(token="user-jwt", service=False)

    monkeypatch.setattr(settings, "supabase_anon_key", "anon-key")
    with pytest.raises(db.SupabaseNotConfigured):
        db._headers(token=None, service=False)

    user_headers = db._headers(token="user-jwt", service=False)
    assert user_headers["apikey"] == "anon-key"
    assert user_headers["Authorization"] == "Bearer user-jwt"
    assert "srv-secret" not in json.dumps(user_headers)

    srv_headers = db._headers(service=True)
    assert srv_headers["apikey"] == "srv-secret"
    assert srv_headers["Authorization"] == "Bearer srv-secret"


def test_db_resolve_user_and_upsert_shop_and_upload(monkeypatch):
    monkeypatch.setattr(settings, "supabase_url", "https://sb.test")
    monkeypatch.setattr(settings, "supabase_anon_key", "anon-key")
    monkeypatch.setattr(settings, "supabase_service_key", "srv-secret")

    calls: list[dict] = []

    async def handler(method, url, **kwargs):
        calls.append({"method": method, "url": url, "headers": kwargs.get("headers"), "json": kwargs.get("json")})
        if "/auth/v1/user" in url:
            return _make_response(200, json_body={"id": "u-1", "email": "a@b.com"})
        if "/rest/v1/shops" in url:
            return _make_response(201, json_body=[{"id": "s-1", "user_id": "u-1", "name": "My Shop"}])
        if "/storage/v1/object/sign/" in url:
            return _make_response(500, text_body="sign failed")
        if "/storage/v1/object/" in url:
            return _make_response(200, json_body={"Key": "ok"})
        return _make_response(404)

    monkeypatch.setattr(db.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(handler))

    user = asyncio.run(db.resolve_user("user-jwt"))
    assert user == {"id": "u-1", "email": "a@b.com"}
    assert calls[0]["headers"]["apikey"] == "anon-key"

    shop = asyncio.run(db.upsert_shop("u-1", "user-jwt", {"name": "My Shop"}))
    assert shop["id"] == "s-1"
    assert calls[1]["method"] == "POST"
    assert calls[1]["url"].endswith("/rest/v1/shops?on_conflict=user_id")
    assert calls[1]["headers"]["Prefer"] == "resolution=merge-duplicates,return=representation"
    assert calls[1]["headers"]["apikey"] == "anon-key"

    # upload_shelf_image derives .png and returns None when signed URL creation fails
    uploaded = asyncio.run(db.upload_shelf_image(b"png-bytes", "u-1", "image/png"))
    assert uploaded is None
    assert calls[2]["url"].endswith(".png")


def test_catalog_match_item_handles_none_text():
    item, score = catalog.match_item(None, "Amul")
    assert item is None or item.id
    assert isinstance(score, float)
    assert catalog.match_item(None, None) == (None, 0.0)


def test_catalog_regions_for_rajasthan_cities():
    assert catalog.regions_for_city("Udaipur") == ("North India", "West India")
    assert catalog.regions_for_city("Jodhpur") == ("North India", "West India")
    assert catalog.regions_for_city("Kota") == ("North India", "West India")


def test_gemini_text_json_sends_system_instruction(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "gem-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")

    captured: dict = {}

    async def handler(method, url, **kwargs):
        captured["json"] = kwargs.get("json")
        return _make_response(
            200,
            json_body={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": '{"order": [], "skip": []}'}]},
                    }
                ]
            },
        )

    monkeypatch.setattr(gemini.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(handler))
    result = asyncio.run(
        gemini.text_json(
            "hello",
            schema=recommender.PLAN_SCHEMA,
            system_instruction=recommender.RECOMMEND_SYSTEM_INSTRUCTION,
        )
    )
    assert result == {"order": [], "skip": []}
    assert captured["json"]["systemInstruction"] == {
        "parts": [{"text": recommender.RECOMMEND_SYSTEM_INSTRUCTION}]
    }
    assert captured["json"]["generationConfig"]["responseMimeType"] == "application/json"
    assert captured["json"]["generationConfig"]["responseSchema"] == recommender.PLAN_SCHEMA
