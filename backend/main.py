"""
Festival Stock Radar — FastAPI application.

Run locally:
    cd backend
    uvicorn main:app --reload --port 8000

The frontend pings /health on load. On Render's free tier the first request after
idle has to wake the dyno, so that ping is what makes the app feel instant when
the shopkeeper actually taps something (constraint 10).
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import catalog
from config import settings
from models import HealthResponse
from routes import order as order_routes
from routes import recommend as recommend_routes
from routes import scan as scan_routes
VERSION = "1.0.0"

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s :: %(message)s",
)
log = logging.getLogger("radar")

@asynccontextmanager
async def lifespan(_: FastAPI):
    log.info(
        "Festival Stock Radar %s | gemini=%s adaption=%s supabase=%s demo_mode=%s",
        VERSION,
        settings.has_gemini,
        settings.has_adaption,
        settings.has_supabase,
        settings.demo_mode,
    )
    yield


app = FastAPI(
    title="Festival Stock Radar API",
    version=VERSION,
    description="Shelf photo in, festival-ready supplier order out.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    # Vercel preview deployments get a new subdomain on every push.
    allow_origin_regex=r"https://([a-z0-9-]+\.)*vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(scan_routes.router)
app.include_router(recommend_routes.router)
app.include_router(order_routes.router)


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    """Never return an HTML traceback to the phone — the UI expects JSON."""
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Something went wrong on our side.", "error": str(exc)[:300]},
    )


@app.get("/", include_in_schema=False)
def root() -> dict:
    return {
        "name": "Festival Stock Radar API",
        "version": VERSION,
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    """Cold-start ping. Cheap on purpose: no database call, no model call."""
    # Counts come from the CSV files already loaded in memory, not from Postgres,
    # so this endpoint stays fast enough to absorb a Render cold start.
    try:
        counts = catalog.stats()
    except Exception:  # noqa: BLE001 - health must never fail
        counts = {}
    return HealthResponse(
        status="ok",
        time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        version=VERSION,
        demo_mode=settings.demo_mode,
        integrations={
            "gemini": settings.has_gemini,
            "adaption": settings.has_adaption,
            "supabase": settings.has_supabase,
        },
        catalog_items=counts.get("catalog_items", 0),
        festivals=counts.get("festivals", 0),
        message="Server is awake." if not settings.demo_mode else "Running in demo mode (no Supabase).",
    )
