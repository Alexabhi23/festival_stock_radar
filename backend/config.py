"""
Central configuration.

Every secret and every integration switch is read from the environment here and
nowhere else. Nothing in this repo hardcodes a key (constraint 9).

If Supabase is not configured the API still runs, in `demo_mode`, using an
in-memory store. That is what keeps the hackathon demo alive when a key is
missing or a free-tier project is paused.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parent
DATA_DIR = REPO_ROOT / "data"
CACHE_DIR = BACKEND_DIR / "cache"

# .env sits next to main.py. Real deployments set real environment variables.
load_dotenv(BACKEND_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = _env(name)
    if not raw:
        return default
    return [part.strip() for part in raw.split(",") if part.strip()]


class Settings:
    """Immutable-ish settings bag, built once at import time."""

    # --- Gemini vision -------------------------------------------------
    gemini_api_key: str = _env("GEMINI_API_KEY")
    gemini_model: str = _env("GEMINI_MODEL", "gemini-2.5-flash")
    gemini_base_url: str = _env(
        "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
    )
    gemini_timeout_seconds: float = _env_float("GEMINI_TIMEOUT_SECONDS", 25.0)

    # --- Adaption trained recommender ----------------------------------
    adaption_api_key: str = _env("ADAPTION_API_KEY")
    adaption_endpoint: str = _env("ADAPTION_ENDPOINT")
    adaption_timeout_seconds: float = _env_float("ADAPTION_TIMEOUT_SECONDS", 8.0)

    # --- Supabase ------------------------------------------------------
    supabase_url: str = _env("SUPABASE_URL").rstrip("/")
    supabase_anon_key: str = _env("SUPABASE_ANON_KEY")
    supabase_service_key: str = _env("SUPABASE_SERVICE_ROLE_KEY")
    storage_bucket: str = _env("SUPABASE_STORAGE_BUCKET", "shelves")

    # --- App -----------------------------------------------------------
    frontend_origin: str = _env("FRONTEND_ORIGIN", "http://localhost:3000")
    cors_origin_regex: Optional[str] = _env("CORS_ORIGIN_REGEX") or None
    max_upload_bytes: int = _env_int("MAX_UPLOAD_BYTES", 8 * 1024 * 1024)
    log_level: str = _env("LOG_LEVEL", "INFO")

    @property
    def cors_origins(self) -> list[str]:
        return _env_list(
            "FRONTEND_ORIGIN", ["http://localhost:3000", "http://127.0.0.1:3000"]
        )

    # --- Capability switches (read by /health) -------------------------
    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key and self.gemini_model)

    @property
    def has_adaption(self) -> bool:
        return bool(self.adaption_api_key and self.adaption_endpoint)

    @property
    def has_supabase(self) -> bool:
        return bool(self.supabase_url and (self.supabase_anon_key or self.supabase_service_key))

    @property
    def demo_mode(self) -> bool:
        """True when we have no database to write to."""
        return not self.has_supabase


settings = Settings()

# Guarantee the cache directory exists; the demo scan lives here (constraint 8).
CACHE_DIR.mkdir(parents=True, exist_ok=True)
