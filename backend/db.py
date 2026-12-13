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
    key = settings.supabase_service_key if service else (settings.supabase_anon_key or settings.supabase_service_key)
    headers = {"apikey": key, "Content-Type": "application/json"}
    bearer = key if service else (token or key)
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    return headers


def _rest(path: str) -> str:
    return f"{settings.supabase_url}/rest/v1{path}"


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
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(
                f"{settings.supabase_url}/auth/v1/user",
                headers={
                    "apikey": settings.supabase_anon_key or settings.supabase_service_key,
                    "Authorization": f"Bearer {token}",
                },
            )
    except httpx.HTTPError as exc:
        log.warning("auth lookup failed: %s", exc)
        return None

    if response.status_code != 200:
        log.info("auth lookup rejected (%s)", response.status_code)
        return None

    payload = response.json()
    if not payload.get("id"):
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
    """One shop per account: insert, or update the existing row."""
    _require()
    existing = await fetch_shop(user_id, token)
    body = {
        "name": shop.get("name", ""),
        "type": shop.get("type", "kirana"),
        "city": shop.get("city", ""),
        "supplier_name": shop.get("supplier_name", ""),
        "supplier_phone": shop.get("supplier_phone", ""),
    }

    headers = {**_headers(token), "Prefer": "return=representation"}
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        if existing:
            response = await client.patch(
                _rest(f"/shops?id=eq.{existing['id']}"), headers=headers, json=body
            )
        else:
            response = await client.post(
                _rest("/shops"), headers=headers, json={**body, "user_id": user_id}
            )

    if response.status_code not in (200, 201):
        log.warning("upsert_shop %s: %s", response.status_code, response.text[:300])
        return None

    rows = response.json()
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# scans
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------
async def upload_shelf_image(
    content: bytes, user_id: str, content_type: str = "image/jpeg"
) -> Optional[str]:
    """
    Upload to the private `shelves` bucket and return a 7-day signed URL.
    Best-effort: a photo that fails to upload must never break a scan.
    """
    if not settings.has_supabase or not settings.supabase_service_key:
        return None

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    path = f"{user_id}/{stamp}-{uuid.uuid4().hex[:8]}.jpg"

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=8.0)) as client:
            upload = await client.post(
                f"{settings.supabase_url}/storage/v1/object/{settings.storage_bucket}/{path}",
                headers={
                    "apikey": settings.supabase_service_key,
                    "Authorization": f"Bearer {settings.supabase_service_key}",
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
                headers={
                    "apikey": settings.supabase_service_key,
                    "Authorization": f"Bearer {settings.supabase_service_key}",
                    "Content-Type": "application/json",
                },
                json={"expiresIn": 60 * 60 * 24 * 7},
            )
    except httpx.HTTPError as exc:
        log.warning("image upload failed: %s", exc)
        return None

    if signed.status_code != 200:
        # The object is stored; only the signed URL failed. Store the path.
        log.info("signed url failed (%s), returning bare path", signed.status_code)
        return path

    payload = signed.json()
    signed_path = payload.get("signedURL") or payload.get("signedUrl") or ""
    if signed_path.startswith("http"):
        return signed_path
    if signed_path:
        return f"{settings.supabase_url}/storage/v1{signed_path}"
    return path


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
