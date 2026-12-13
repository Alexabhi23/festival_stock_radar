"""
Isolate the test suite from developer-local `.env` credentials so unit and HTTP
tests never hit external Gemini, Adaption, or Supabase endpoints accidentally.
Mocked tests override `settings` per test via `monkeypatch`.
"""

from __future__ import annotations

import pytest

from config import settings


@pytest.fixture(autouse=True)
def _isolate_settings_from_local_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "adaption_api_key", "")
    monkeypatch.setattr(settings, "adaption_endpoint", "")
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "supabase_anon_key", "")
    monkeypatch.setattr(settings, "supabase_service_key", "")
