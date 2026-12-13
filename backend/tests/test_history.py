r"""
Tests for order & scan history endpoints and status updates.

    cd backend
    .\.venv\Scripts\python.exe -m pytest -v
"""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock

import httpx
from fastapi.testclient import TestClient

import db
from config import settings
from main import app

client = TestClient(app)


def _make_response(
    status_code: int,
    json_body=None,
    text_body: str = "",
    url: str = "https://example.test",
) -> httpx.Response:
    req = httpx.Request("GET", url)
    if json_body is not None:
        return httpx.Response(status_code=status_code, json=json_body, request=req)
    return httpx.Response(status_code=status_code, text=text_body, request=req)


class _FakeAsyncClient:
    def __init__(self, handler):
        self._handler = handler

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url, **kwargs):
        return await self._handler("GET", url, **kwargs)

    async def patch(self, url, **kwargs):
        return await self._handler("PATCH", url, **kwargs)


def _enable_supabase(monkeypatch) -> None:
    monkeypatch.setattr(settings, "supabase_url", "https://sb.test")
    monkeypatch.setattr(settings, "supabase_anon_key", "anon-key")


# ---------------------------------------------------------------------------
# Demo mode (no Supabase / no token)
# ---------------------------------------------------------------------------
def test_history_endpoints_return_empty_list_in_demo_mode(monkeypatch):
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "supabase_anon_key", "")
    monkeypatch.setattr(settings, "supabase_service_key", "")

    ord_resp = client.get("/order")
    assert ord_resp.status_code == 200
    assert ord_resp.json() == []

    scan_resp = client.get("/scan")
    assert scan_resp.status_code == 200
    assert scan_resp.json() == []


def test_history_endpoints_return_empty_list_without_token(monkeypatch):
    _enable_supabase(monkeypatch)

    assert client.get("/order").status_code == 200
    assert client.get("/order").json() == []
    assert client.get("/scan").status_code == 200
    assert client.get("/scan").json() == []


# ---------------------------------------------------------------------------
# POST /order & GET /order/{order_id} include festival + source
# ---------------------------------------------------------------------------
def test_post_order_returns_festival_and_source():
    resp = client.post(
        "/order",
        json={
            "festival": "Diwali",
            "source": "adaption",
            "items": [
                {
                    "item": "Atta 5kg",
                    "catalog_id": "atta-5kg",
                    "qty": 2,
                    "buy": 232.0,
                    "sell": 245.0,
                    "have": 0,
                    "target": 2,
                }
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["festival"] == "Diwali"
    assert body["source"] == "adaption"
    assert body["status"] == "draft"


# ---------------------------------------------------------------------------
# GET /order
# ---------------------------------------------------------------------------
def test_get_orders_auth_limit_and_mocked_rows(monkeypatch):
    _enable_supabase(monkeypatch)

    # Limit validation
    assert client.get("/order?limit=0").status_code == 422
    assert client.get("/order?limit=51").status_code == 422

    # Invalid token -> 401
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value=None))
    resp_401 = client.get("/order", headers={"Authorization": "Bearer bad-tok"})
    assert resp_401.status_code == 401

    # Valid token -> 200 with mocked Supabase rows via db.httpx.AsyncClient
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value={"id": "user-1"}))
    order_id = str(uuid.uuid4())
    captured: dict = {}

    async def handler(method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["headers"] = kwargs.get("headers") or {}
        return _make_response(
            200,
            json_body=[
                {
                    "id": order_id,
                    "festival": "Christmas",
                    "source": "rules",
                    "status": "sent",
                    "created_at": "2026-12-13T07:00:00Z",
                    "total_buy": 464.0,
                    "exp_revenue": 490.0,
                    "exp_profit": 26.0,
                    "items": [
                        {
                            "item": "Atta 5kg",
                            "catalog_id": "atta-5kg",
                            "category": "Staples",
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

    monkeypatch.setattr(db.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(handler))
    resp_200 = client.get("/order?limit=10", headers={"Authorization": "Bearer good-tok"})
    assert resp_200.status_code == 200
    assert captured["method"] == "GET"
    assert (
        captured["url"]
        == "https://sb.test/rest/v1/orders?user_id=eq.user-1&select=*&order=created_at.desc&limit=10"
    )
    assert captured["headers"]["Authorization"] == "Bearer good-tok"

    rows = resp_200.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["order_id"] == order_id
    assert row["festival"] == "Christmas"
    assert row["source"] == "rules"
    assert row["status"] == "sent"
    assert row["created_at"] == "2026-12-13T07:00:00Z"
    assert row["total_buy"] == 464.0
    assert row["exp_profit"] == 26.0
    assert row["persisted"] is True
    assert len(row["items"]) == 1
    assert row["items"][0]["item"] == "Atta 5kg"


def test_get_orders_upstream_failure_returns_502(monkeypatch):
    _enable_supabase(monkeypatch)
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value={"id": "user-1"}))

    async def fail_handler(method, url, **kwargs):
        return _make_response(500, text_body="db down")

    monkeypatch.setattr(db.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(fail_handler))
    resp = client.get("/order", headers={"Authorization": "Bearer good-tok"})
    assert resp.status_code == 502


# ---------------------------------------------------------------------------
# GET /scan
# ---------------------------------------------------------------------------
def test_get_scans_auth_and_mocked_rows(monkeypatch):
    _enable_supabase(monkeypatch)

    # Limit validation
    assert client.get("/scan?limit=0").status_code == 422
    assert client.get("/scan?limit=51").status_code == 422

    # Invalid token -> 401
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value=None))
    resp_401 = client.get("/scan", headers={"Authorization": "Bearer bad-tok"})
    assert resp_401.status_code == 401

    # Valid token -> 200 with both pre-enriched and raw detected items
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value={"id": "user-1"}))
    scan_id_1 = str(uuid.uuid4())
    scan_id_2 = str(uuid.uuid4())
    captured: dict = {}

    async def handler(method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        return _make_response(
            200,
            json_body=[
                {
                    "id": scan_id_1,
                    "source": "gemini",
                    "image_url": "https://sb.test/storage/v1/object/sign/shelves/u1/img.jpg",
                    "created_at": "2026-12-13T08:00:00Z",
                    "detected": [
                        {
                            "item": "Atta 5kg",
                            "brand": "Aashirvaad",
                            "qty": 3,
                            "confidence": 0.92,
                            "catalog_id": "atta-5kg",
                            "catalog_name": "Atta 5kg",
                            "category": "Staples",
                            "match_score": 100.0,
                            "matched": True,
                            "mrp": 265.0,
                            "est_buy": 232.0,
                        }
                    ],
                },
                {
                    "id": scan_id_2,
                    "source": "demo_cache",
                    "image_url": None,
                    "created_at": "2026-12-12T10:00:00Z",
                    "detected": [
                        {"item": "Salt 1kg", "qty": 4, "confidence": 0.85},
                    ],
                },
            ],
        )

    monkeypatch.setattr(db.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(handler))
    resp_200 = client.get("/scan?limit=5", headers={"Authorization": "Bearer good-tok"})
    assert resp_200.status_code == 200
    assert captured["method"] == "GET"
    assert (
        captured["url"]
        == "https://sb.test/rest/v1/scans?user_id=eq.user-1&select=*&order=created_at.desc&limit=5"
    )

    body = resp_200.json()
    assert len(body) == 2

    assert body[0]["scan_id"] == scan_id_1
    assert body[0]["source"] == "gemini"
    assert body[0]["image_url"] == "https://sb.test/storage/v1/object/sign/shelves/u1/img.jpg"
    assert body[0]["created_at"] == "2026-12-13T08:00:00Z"
    assert body[0]["items"][0]["catalog_id"] == "atta-5kg"
    assert body[0]["items"][0]["matched"] is True

    assert body[1]["scan_id"] == scan_id_2
    assert body[1]["source"] == "demo_cache"
    assert body[1]["items"][0]["catalog_id"] == "salt-1kg"
    assert body[1]["items"][0]["matched"] is True
    assert body[1]["items"][0]["mrp"] > 0


# ---------------------------------------------------------------------------
# PATCH /order/{order_id}/status
# ---------------------------------------------------------------------------
def test_patch_order_status_validation_demo_auth_not_found_and_success(monkeypatch):
    valid_id = str(uuid.uuid4())

    # 422 on non-UUID or invalid status
    assert (
        client.patch("/order/not-a-uuid/status", json={"status": "sent"}).status_code
        == 422
    )
    assert (
        client.patch(f"/order/{valid_id}/status", json={"status": "shipped"}).status_code
        == 422
    )

    # 404 in demo mode (no Supabase)
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "supabase_anon_key", "")
    monkeypatch.setattr(settings, "supabase_service_key", "")
    assert (
        client.patch(f"/order/{valid_id}/status", json={"status": "sent"}).status_code
        == 404
    )

    # Enable Supabase
    _enable_supabase(monkeypatch)

    # 404 when no token
    assert (
        client.patch(f"/order/{valid_id}/status", json={"status": "sent"}).status_code
        == 404
    )

    # 401 on invalid token
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value=None))
    resp_401 = client.patch(
        f"/order/{valid_id}/status",
        headers={"Authorization": "Bearer bad-tok"},
        json={"status": "sent"},
    )
    assert resp_401.status_code == 401

    # Valid token
    monkeypatch.setattr(db, "resolve_user", AsyncMock(return_value={"id": "user-1"}))

    # 404 when Supabase returns empty list (order not found / not owned)
    async def not_found_handler(method, url, **kwargs):
        return _make_response(200, json_body=[])

    monkeypatch.setattr(db.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(not_found_handler))
    resp_404 = client.patch(
        f"/order/{valid_id}/status",
        headers={"Authorization": "Bearer good-tok"},
        json={"status": "sent"},
    )
    assert resp_404.status_code == 404

    # 200 on mocked Supabase update
    captured: dict = {}

    async def ok_patch_handler(method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["headers"] = kwargs.get("headers") or {}
        captured["json"] = kwargs.get("json")
        return _make_response(
            200,
            json_body=[
                {
                    "id": valid_id,
                    "festival": "Diwali",
                    "source": "gemini",
                    "status": "received",
                    "created_at": "2026-12-13T08:15:00Z",
                    "total_buy": 232.0,
                    "exp_revenue": 245.0,
                    "exp_profit": 13.0,
                    "items": [
                        {
                            "item": "Atta 5kg",
                            "catalog_id": "atta-5kg",
                            "qty": 1,
                            "buy": 232.0,
                            "sell": 245.0,
                            "margin": 13.0,
                            "margin_pct": 5.3,
                            "status": "Low",
                            "have": 1,
                            "target": 2,
                        }
                    ],
                }
            ],
        )

    monkeypatch.setattr(db.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(ok_patch_handler))
    resp_200 = client.patch(
        f"/order/{valid_id}/status",
        headers={"Authorization": "Bearer good-tok"},
        json={"status": "received"},
    )
    assert resp_200.status_code == 200
    assert captured["method"] == "PATCH"
    assert (
        captured["url"]
        == f"https://sb.test/rest/v1/orders?id=eq.{valid_id}&user_id=eq.user-1"
    )
    assert captured["headers"]["Prefer"] == "return=representation"
    assert captured["json"] == {"status": "received"}

    body = resp_200.json()
    assert body["order_id"] == valid_id
    assert body["festival"] == "Diwali"
    assert body["source"] == "gemini"
    assert body["status"] == "received"
    assert body["total_buy"] == 232.0
    assert body["exp_profit"] == 13.0
    assert body["created_at"] == "2026-12-13T08:15:00Z"
    assert body["persisted"] is True


def test_db_helpers_return_empty_list_cleanly(monkeypatch):
    _enable_supabase(monkeypatch)

    async def empty_handler(method, url, **kwargs):
        return _make_response(200, json_body=[])

    monkeypatch.setattr(db.httpx, "AsyncClient", lambda **kw: _FakeAsyncClient(empty_handler))
    assert asyncio.run(db.list_orders("u-1", "tok")) == []
    assert asyncio.run(db.list_scans("u-1", "tok")) == []
