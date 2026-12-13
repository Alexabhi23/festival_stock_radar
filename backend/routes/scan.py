"""
POST /scan — shelf photo in, catalog-matched item list out.

The pipeline, in order:
  1. Accept the photo (the browser already shrank it to 1280px, constraint 7).
  2. Ask Gemini for strict JSON: [{item, brand, qty, confidence}].
  3. Validate with pydantic. If it does not fit, retry ONCE (constraint 2).
  4. Fuzzy-match every row to data/catalog.csv with rapidfuzz.
  5. Store the photo and the scan (best effort — never blocks the response).
  6. If Gemini is missing or still failing, serve the cached demo scan so the
     demo keeps working (constraint 8).

Nothing in this file prices anything. Gemini reports what it saw; catalog.py
decides what it costs.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from fastapi import APIRouter, File, Header, HTTPException, UploadFile
from pydantic import ValidationError

import catalog
import db
import gemini
from config import CACHE_DIR, settings
from models import GeminiScanPayload, ScanResponse, ScannedItem

log = logging.getLogger("radar.scan")
router = APIRouter(prefix="/scan", tags=["scan"])

DEMO_SCAN_PATH = CACHE_DIR / "demo_scan.json"


# ---------------------------------------------------------------------------
# Demo cache
# ---------------------------------------------------------------------------
def load_demo_scan() -> dict[str, Any]:
    """The one cached scan. Read from disk every time so it can be edited live."""
    try:
        with DEMO_SCAN_PATH.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        log.error("demo scan cache unreadable: %s", exc)
        return {"items": []}


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------
def _as_int(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return default


def enrich(raw_items: list[dict[str, Any]]) -> tuple[list[ScannedItem], list[ScannedItem]]:
    """
    Attach a catalog row (and therefore a price) to every detected product.

    Two rows that land on the same catalog item are merged, because a model
    often reports "Atta" and "Aashirvaad Atta" separately for one shelf.
    """
    matched: dict[str, ScannedItem] = {}
    unmatched: list[ScannedItem] = []

    for row in raw_items:
        if not isinstance(row, dict):
            continue

        text = str(row.get("item") or "").strip()
        if not text:
            continue

        brand = row.get("brand")
        brand = str(brand).strip() if brand else None
        qty = _as_int(row.get("qty"))
        confidence = _as_float(row.get("confidence"), 0.5)

        item, score = catalog.match_item(text, brand)

        if item is None:
            unmatched.append(
                ScannedItem(
                    item=text, brand=brand, qty=qty, confidence=confidence, match_score=score
                )
            )
            continue

        existing = matched.get(item.id)
        if existing:
            existing.qty += qty
            existing.confidence = max(existing.confidence, confidence)
            continue

        matched[item.id] = ScannedItem(
            item=text,
            brand=brand,
            qty=qty,
            confidence=confidence,
            catalog_id=item.id,
            catalog_name=item.name,
            category=item.category,
            match_score=score,
            matched=True,
            mrp=item.mrp,
            est_buy=item.est_buy,
        )

    # Most confident first: the shopkeeper checks the top of the list.
    ordered = sorted(matched.values(), key=lambda i: (-i.confidence, i.catalog_name or ""))
    unmatched.sort(key=lambda i: -i.confidence)
    return ordered, unmatched


# ---------------------------------------------------------------------------
# Gemini, with exactly one retry
# ---------------------------------------------------------------------------
async def _vision_with_retry(
    image_bytes: bytes, mime_type: str
) -> tuple[Optional[GeminiScanPayload], int, Optional[str]]:
    """
    Attempt 1 uses the response schema (JSON by construction).
    Attempt 2 drops the schema — a looser ask for models or API versions that
    reject it, and the one retry the brief allows. Validation runs on both.
    """
    last_error: Optional[str] = None

    for attempt in (1, 2):
        schema = gemini.SCAN_RESPONSE_SCHEMA if attempt == 1 else None
        try:
            raw = await gemini.vision_json(image_bytes, mime_type, schema=schema)
            payload = GeminiScanPayload.model_validate(raw)
            if attempt == 2:
                log.info("scan succeeded on retry")
            return payload, attempt, None
        except ValidationError as exc:
            last_error = f"JSON did not match the expected shape ({exc.error_count()} problems)"
            log.warning("scan attempt %d: %s", attempt, exc)
        except gemini.GeminiError as exc:
            last_error = str(exc)
            log.warning("scan attempt %d: %s", attempt, exc)

    return None, 2, last_error


# ---------------------------------------------------------------------------
# Persistence (best effort)
# ---------------------------------------------------------------------------
async def _persist(
    token: Optional[str], image_bytes: bytes, mime_type: str, detected: list[dict], source: str
) -> tuple[Optional[str], Optional[str]]:
    """Returns (scan_id, image_url). Any failure returns (None, None) silently."""
    if not token or not settings.has_supabase:
        return None, None

    user = await db.resolve_user(token)
    if not user:
        return None, None

    try:
        shop = await db.fetch_shop(user["id"], token)
        if not shop:
            return None, None

        image_url = await db.upload_shelf_image(image_bytes, user["id"], mime_type)
        scan_id = await db.save_scan(
            shop_id=shop["id"],
            user_id=user["id"],
            token=token,
            image_url=image_url,
            detected=detected,
            source=source,
        )
        return scan_id, image_url
    except Exception as exc:  # noqa: BLE001 - persistence must never fail a scan
        log.warning("scan not persisted: %s", exc)
        return None, None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.post("", response_model=ScanResponse, summary="Scan a shelf photo")
async def scan_shelf(
    file: UploadFile = File(..., description="Shelf photo (already resized to 1280px)"),
    authorization: Optional[str] = Header(default=None),
) -> ScanResponse:
    content = await file.read()

    if not content:
        raise HTTPException(status_code=400, detail="That photo was empty. Try again.")

    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail="Photo is too big. Please retake it.",
        )

    mime_type = (file.content_type or "image/jpeg").split(";")[0].strip()
    if not mime_type.startswith("image/"):
        raise HTTPException(status_code=415, detail="Please upload a photo (JPG or PNG).")

    token = _bearer(authorization)

    payload, attempts, error = await _vision_with_retry(content, mime_type)

    # --- Gemini worked ---------------------------------------------------
    if payload is not None:
        matched, unmatched = enrich([item.model_dump() for item in payload.items])
        detected = [item.model_dump() for item in matched]

        scan_id, image_url = await _persist(token, content, mime_type, detected, "gemini")

        return ScanResponse(
            scan_id=scan_id,
            source="gemini",
            cached=False,
            image_url=image_url,
            items=matched,
            unmatched=unmatched,
            gemini_attempts=attempts,
            note=(
                None
                if matched
                else "We could not read any products in that photo. Try a closer, brighter shot."
            ),
        )

    # --- Gemini failed: fall back to the cached demo shelf ---------------
    log.warning("scan falling back to demo cache: %s", error)
    demo = load_demo_scan()
    matched, unmatched = enrich(demo.get("items", []))

    return ScanResponse(
        source="demo_cache",
        cached=True,
        items=matched,
        unmatched=unmatched,
        gemini_attempts=attempts,
        note=(
            "Live scan is not available right now, so this is a saved demo shelf. "
            "The rest of the flow works normally."
        ),
    )


@router.get("/demo", response_model=ScanResponse, summary="The cached demo scan")
async def demo_scan() -> ScanResponse:
    """
    No photo needed. Used by the "See a demo shelf" button and by the frontend
    when it cannot reach /scan at all (constraint 8).
    """
    demo = load_demo_scan()
    matched, unmatched = enrich(demo.get("items", []))

    return ScanResponse(
        source="demo_cache",
        cached=True,
        items=matched,
        unmatched=unmatched,
        note=demo.get("label") or "Demo shelf",
    )


def _bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()
