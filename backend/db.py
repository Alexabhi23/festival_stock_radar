"""
Supabase access.

We talk to Supabase over its REST API with httpx instead of the official Python
SDK. Two reasons that matter for a 48-hour build on a brand-new Python:

1. Fewer moving parts on Render's free tier — no heavy client to install.
2. The architecture is the right one anyway: every call made *on behalf of a
   shopkeeper* carries THEIR access token, so Postgres RLS is the thing
   enforcing ownership, not application code (constraint 9).

The service role key is used in exactly two places: seeding reference data and
uploading a shelf photo. It never reaches the browser.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from config import settings

log = logging.getLogger("radar.db")

TIMEOUT = httpx.Timeout(15.0, connect=8.0)


class SupabaseNotConfigured(RuntimeError):
    """Raised when Supabase env vars are missing — routes degrade to demo mode."""


def _require() -> None:
    if not settings.has_supabase:
        raise SupabaseNotConfigured("Supabase env vars are not set")


def _headers(token: Optional[str] = None, service: bool = False) -> dict[str, str]:
    if service:
        key = settings.supabase_service_key
        if not key:
            raise SupabaseNotConfigured("SUPABASE_SERVICE_ROLE_KEY is not set")
        return {
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

    key = settings.supabase_anon_key
    if not key or not token:
        raise SupabaseNotConfigured("SUPABASE_ANON_KEY and user token are required")
    return {
        "apikey": key,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def _rest(path: str) -> str:
    return f"{settings.supabase_url}/rest/v1{path}"


def bearer_token(authorization: Optional[str]) -> Optional[str]:
    """Extract the bearer token from an Authorization header, if valid."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
async def resolve_user(token: Optional[str]) -> Optional[dict[str, Any]]:
    """
    Turn a Supabase access token into a user record.

    We ask Supabase rather than decoding the JWT ourselves: it validates the
    signature and the expiry for us, and it keeps this file free of JWT crypto.
    """
    if not token or not settings.has_supabase:
        return None

    try:
        headers = _headers(token)
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(
                f"{settings.supabase_url}/auth/v1/user",
                headers=headers,
            )
    except (SupabaseNotConfigured, httpx.HTTPError) as exc:
        log.warning("auth lookup failed: %s", exc)
        return None

    if response.status_code != 200:
        log.info("auth lookup rejected (%s)", response.status_code)
        return None

    try:
        payload = response.json()
    except ValueError:
        log.warning("auth lookup returned non-JSON")
        return None
    if not isinstance(payload, dict) or not payload.get("id"):
        return None
    return payload


# ---------------------------------------------------------------------------
# shops
# ---------------------------------------------------------------------------
async def fetch_shop(user_id: str, token: str) -> Optional[dict[str, Any]]:
    _require()
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.get(
            _rest(f"/shops?user_id=eq.{user_id}&select=*&limit=1"),
            headers=_headers(token),
        )
    if response.status_code != 200:
        log.warning("fetch_shop %s: %s", response.status_code, response.text[:200])
        return None
    rows = response.json()
    return rows[0] if rows else None


async def upsert_shop(user_id: str, token: str, shop: dict[str, Any]) -> Optional[dict[str, Any]]:
    """One shop per account: atomic insert-or-update keyed on user_id."""
    _require()
    body = {
        "user_id": user_id,
        "name": shop.get("name", ""),
        "type": shop.get("type", "kirana"),
        "city": shop.get("city", ""),
        "supplier_name": shop.get("supplier_name", ""),
        "supplier_phone": shop.get("supplier_phone", ""),
    }

    headers = {
        **_headers(token),
        "Prefer": "resolution=merge-duplicates,return=representation",
    }
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(
            _rest("/shops?on_conflict=user_id"), headers=headers, json=body
        )

    if response.status_code not in (200, 201):
        log.warning("upsert_shop %s: %s", response.status_code, response.text[:300])
        return None

    rows = response.json()
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# scans
# ---------------------------------------------------------------------------
async def _list_rows(
    table: str, user_id: str, token: str, limit: int = 20
) -> list[dict[str, Any]]:
    """Fetch user-owned rows ordered newest-first from Supabase REST."""
    _require()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(
                _rest(
                    f"/{table}?user_id=eq.{user_id}&select=*&order=created_at.desc&limit={limit}"
                ),
                headers=_headers(token),
            )
    except httpx.HTTPError as exc:
        log.warning("list_%s failed: %s", table, exc)
        raise RuntimeError(f"Failed to list {table}") from exc

    if response.status_code != 200:
        log.warning("list_%s %s: %s", table, response.status_code, response.text[:300])
        raise RuntimeError(f"Failed to list {table}: HTTP {response.status_code}")

    try:
        rows = response.json()
    except ValueError as exc:
        log.warning("list_%s returned non-JSON", table)
        raise RuntimeError(f"Failed to list {table}: invalid JSON") from exc

    if not isinstance(rows, list):
        log.warning("list_%s returned non-list payload", table)
        raise RuntimeError(f"Failed to list {table}: invalid payload")

    return [row for row in rows if isinstance(row, dict)]


async def save_scan(
    shop_id: str, user_id: str, token: str, image_url: Optional[str], detected: list[dict], source: str
) -> Optional[str]:
    _require()
    body = {
        "shop_id": shop_id,
        "user_id": user_id,
        "image_url": image_url,
        "detected": detected,
        "source": source,
    }
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(
            _rest("/scans"),
            headers={**_headers(token), "Prefer": "return=representation"},
            json=body,
        )
    if response.status_code not in (200, 201):
        log.warning("save_scan %s: %s", response.status_code, response.text[:300])
        return None
    rows = response.json()
    return rows[0]["id"] if rows else None


async def list_scans(user_id: str, token: str, limit: int = 20) -> list[dict[str, Any]]:
    """Return the user's recent scans, newest first."""
    return await _list_rows("scans", user_id, token, limit=limit)


# ---------------------------------------------------------------------------
# orders
# ---------------------------------------------------------------------------
async def save_order(
    shop_id: str,
    user_id: str,
    token: str,
    items: list[dict],
    total_buy: float,
    exp_revenue: float,
    festival: Optional[str],
    source: str,
) -> Optional[dict[str, Any]]:
    """
    Persist the order. exp_profit is NOT sent — Postgres generates it from
    exp_revenue - total_buy, so the profit figure cannot drift from its inputs.
    """
    _require()
    body = {
        "shop_id": shop_id,
        "user_id": user_id,
        "items": items,
        "total_buy": round(float(total_buy), 2),
        "exp_revenue": round(float(exp_revenue), 2),
        "status": "draft",
        "festival": festival,
        "source": source,
    }
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(
            _rest("/orders"),
            headers={**_headers(token), "Prefer": "return=representation"},
            json=body,
        )
    if response.status_code not in (200, 201):
        log.warning("save_order %s: %s", response.status_code, response.text[:300])
        return None
    rows = response.json()
    return rows[0] if rows else None


async def list_orders(user_id: str, token: str, limit: int = 20) -> list[dict[str, Any]]:
    """Return the user's recent orders, newest first."""
    return await _list_rows("orders", user_id, token, limit=limit)


def _parse_single_row(response: httpx.Response, op: str) -> Optional[dict[str, Any]]:
    if response.status_code == 404:
        return None
    if response.status_code not in (200, 201):
        log.warning("%s %s: %s", op, response.status_code, response.text[:300])
        raise RuntimeError(f"Failed to {op}: HTTP {response.status_code}")

    try:
        rows = response.json()
    except ValueError as exc:
        log.warning("%s returned non-JSON", op)
        raise RuntimeError(f"Failed to {op}: invalid JSON") from exc

    if not isinstance(rows, list):
        log.warning("%s returned non-list payload", op)
        raise RuntimeError(f"Failed to {op}: invalid payload")

    if not rows:
        return None
    row = rows[0]
    if not isinstance(row, dict):
        log.warning("%s returned non-dict row", op)
        raise RuntimeError(f"Failed to {op}: invalid payload")
    return row


async def get_order(
    order_id: str, user_id: str, token: str
) -> Optional[dict[str, Any]]:
    """Fetch a single order owned by user_id."""
    _require()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(
                _rest(f"/orders?id=eq.{order_id}&user_id=eq.{user_id}&select=*&limit=1"),
                headers=_headers(token),
            )
    except httpx.HTTPError as exc:
        log.warning("get_order failed: %s", exc)
        raise RuntimeError("Failed to get order") from exc

    return _parse_single_row(response, "get order")


async def update_order_status(
    order_id: str, user_id: str, token: str, status: str
) -> Optional[dict[str, Any]]:
    """Update an order's status for the owning user and return the updated row."""
    _require()
    headers = {**_headers(token), "Prefer": "return=representation"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.patch(
                _rest(f"/orders?id=eq.{order_id}&user_id=eq.{user_id}"),
                headers=headers,
                json={"status": status},
            )
    except httpx.HTTPError as exc:
        log.warning("update_order_status failed: %s", exc)
        raise RuntimeError("Failed to update order status") from exc

    return _parse_single_row(response, "update order status")


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
_CONTENT_TYPE_EXT = {
    "image/png": "png",
    "image/webp": "webp",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
}


async def upload_shelf_image(
    content: bytes, user_id: str, content_type: str = "image/jpeg"
) -> Optional[str]:
    """
    Upload to the private `shelves` bucket and return a 7-day signed URL.
    Best-effort: a photo that fails to upload must never break a scan.
    """
    if not settings.has_supabase or not settings.supabase_service_key:
        return None

    normalized_ct = (content_type or "image/jpeg").split(";")[0].strip().lower()
    ext = _CONTENT_TYPE_EXT.get(normalized_ct, "jpg")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    path = f"{user_id}/{stamp}-{uuid.uuid4().hex[:8]}.{ext}"

    service_headers = _headers(service=True)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=8.0)) as client:
            upload = await client.post(
                f"{settings.supabase_url}/storage/v1/object/{settings.storage_bucket}/{path}",
                headers={
                    **service_headers,
                    "Content-Type": content_type,
                    "x-upsert": "true",
                },
                content=content,
            )
            if upload.status_code not in (200, 201):
                log.warning("image upload %s: %s", upload.status_code, upload.text[:200])
                return None

            signed = await client.post(
                f"{settings.supabase_url}/storage/v1/object/sign/{settings.storage_bucket}/{path}",
                headers=service_headers,
                json={"expiresIn": 60 * 60 * 24 * 7},
            )
    except httpx.HTTPError as exc:
        log.warning("image upload failed: %s", exc)
        return None

    if signed.status_code != 200:
        log.warning("signed url failed (%s)", signed.status_code)
        return None

    try:
        payload = signed.json()
    except ValueError:
        log.warning("signed url returned non-JSON")
        return None

    signed_path = payload.get("signedURL") or payload.get("signedUrl") or ""
    if signed_path.startswith("http"):
        return signed_path
    if signed_path:
        return f"{settings.supabase_url}/storage/v1{signed_path}"
    return None


# ---------------------------------------------------------------------------
# Service-role helpers (seed.py only)
# ---------------------------------------------------------------------------
async def service_upsert(table: str, rows: list[dict[str, Any]], conflict: str) -> int:
    """Insert-or-update reference data with the service role. Idempotent."""
    if not settings.supabase_service_key:
        raise SupabaseNotConfigured("SUPABASE_SERVICE_ROLE_KEY is required to seed")

    written = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
        # Chunked so a 100-row catalog is not one giant request.
        for start in range(0, len(rows), 100):
            chunk = rows[start : start + 100]
            response = await client.post(
                _rest(f"/{table}?on_conflict={conflict}"),
                headers={
                    "apikey": settings.supabase_service_key,
                    "Authorization": f"Bearer {settings.supabase_service_key}",
                    "Content-Type": "application/json",
                    "Prefer": "resolution=merge-duplicates,return=minimal",
                },
                json=chunk,
            )
            if response.status_code not in (200, 201, 204):
                raise RuntimeError(
                    f"seed {table} failed ({response.status_code}): {response.text[:400]}"
                )
            written += len(chunk)
    return written
