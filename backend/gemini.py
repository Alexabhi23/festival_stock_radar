"""
Gemini client.

One thin httpx wrapper used by three callers:
  * routes/scan.py       — shelf photo -> strict JSON item list (vision)
  * recommender.py       — second link in the chain (text only)
  * adaption/generate.py — building the training set

The model name always comes from GEMINI_MODEL (constraint 2). Nothing here
decides what a price or a margin is — Gemini only ever returns *what it saw*.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any, Optional

import httpx

from config import settings

log = logging.getLogger("radar.gemini")


class GeminiError(RuntimeError):
    """Any failure talking to Gemini: HTTP, empty response, or unparseable JSON."""


# Schema handed to Gemini so the answer is JSON by construction, not by luck.
SCAN_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "item": {"type": "STRING"},
                    "brand": {"type": "STRING"},
                    "qty": {"type": "INTEGER"},
                    "confidence": {"type": "NUMBER"},
                },
                "required": ["item", "qty", "confidence"],
            },
        }
    },
    "required": ["items"],
}

SCAN_PROMPT = """You are looking at a photo of a small Indian kirana shop shelf.

List every distinct product you can clearly identify. For each one give:
- "item": the product name as printed, including size/weight if visible (e.g. "Atta 5kg", "Parle-G Biscuit 200g")
- "brand": the brand if visible, else null
- "qty": how many units of that product you can see facing the camera (an integer, 0 if unsure)
- "confidence": 0.0 to 1.0, how sure you are about that row

Rules:
- Only list products you can actually see. Do not guess or invent.
- If two rows look like the same product, merge them and add the quantities.
- Ignore price tags, shelf labels, posters and people.
- If the photo is not a shop shelf, return {"items": []}.

Return JSON only, exactly this shape:
{"items": [{"item": "string", "brand": "string or null", "qty": 0, "confidence": 0.0}]}"""


def is_configured() -> bool:
    return settings.has_gemini


def _endpoint() -> str:
    return (
        f"{settings.gemini_base_url}/models/{settings.gemini_model}:generateContent"
    )


def _extract_json(text: str) -> dict[str, Any]:
    """
    Pull one JSON object out of a model response.

    Handles the two things that actually happen in practice: a ```json fence,
    and a sentence of chatter before the object.
    """
    if not text or not text.strip():
        raise GeminiError("Gemini returned an empty response")

    cleaned = text.strip()

    fenced = re.search(r"```(?:json)?\s*(.+?)```", cleaned, re.DOTALL)
    if fenced:
        cleaned = fenced.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise GeminiError(f"Gemini did not return JSON: {cleaned[:200]!r}") from None
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise GeminiError(f"Gemini returned broken JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise GeminiError("Gemini returned JSON that is not an object")
    return parsed


async def _call(
    parts: list[dict[str, Any]],
    *,
    schema: Optional[dict[str, Any]] = None,
    system_instruction: Optional[str] = None,
    temperature: float = 0.1,
    max_tokens: int = 2048,
    timeout: Optional[float] = None,
) -> str:
    if not settings.has_gemini:
        raise GeminiError("GEMINI_API_KEY / GEMINI_MODEL are not set")

    generation_config: dict[str, Any] = {
        "temperature": temperature,
        "maxOutputTokens": max_tokens,
        # Ask for JSON at the transport level, not just in the prompt.
        "responseMimeType": "application/json",
    }
    if schema:
        generation_config["responseSchema"] = schema

    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": generation_config,
        "safetySettings": [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_ONLY_HIGH"},
        ],
    }
    if system_instruction and system_instruction.strip():
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout or settings.gemini_timeout_seconds, connect=10.0)
        ) as client:
            response = await client.post(
                _endpoint(),
                headers={"x-goog-api-key": settings.gemini_api_key},
                json=payload,
            )
    except httpx.TimeoutException as exc:
        raise GeminiError("Gemini timed out") from exc
    except httpx.HTTPError as exc:
        raise GeminiError(f"Could not reach Gemini ({type(exc).__name__})") from exc

    if response.status_code != 200:
        raise GeminiError(f"Gemini HTTP {response.status_code}: {response.text[:300]}")

    try:
        body = response.json()
    except ValueError as exc:
        raise GeminiError("Gemini returned non-JSON response") from exc

    candidates = body.get("candidates") or []
    if not candidates:
        blocked = (body.get("promptFeedback") or {}).get("blockReason")
        raise GeminiError(f"Gemini returned no candidates (blocked: {blocked})")

    candidate = candidates[0]
    finish = candidate.get("finishReason")
    if finish and finish != "STOP":
        raise GeminiError(f"Gemini stopped early: {finish}")

    parts_out = (candidate.get("content") or {}).get("parts") or []
    text = "".join(
        part.get("text", "")
        for part in parts_out
        if isinstance(part, dict) and not part.get("thought")
    )
    if not text.strip():
        raise GeminiError("Gemini returned no text")

    return text


async def vision_json(
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
    prompt: str = SCAN_PROMPT,
    schema: Optional[dict[str, Any]] = SCAN_RESPONSE_SCHEMA,
    timeout: Optional[float] = None,
) -> dict[str, Any]:
    """One vision attempt. Retry policy lives in the caller, where it is visible."""
    if not image_bytes:
        raise GeminiError("No image bytes to send")

    parts = [
        {"text": prompt},
        {
            "inline_data": {
                "mime_type": mime_type or "image/jpeg",
                "data": base64.b64encode(image_bytes).decode("ascii"),
            }
        },
    ]
    text = await _call(parts, schema=schema, temperature=0.1, max_tokens=4096, timeout=timeout)
    return _extract_json(text)


async def text_json(
    prompt: str,
    *,
    schema: Optional[dict[str, Any]] = None,
    system_instruction: Optional[str] = None,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    timeout: Optional[float] = None,
) -> dict[str, Any]:
    """Text-only JSON call, used by the recommend chain and the dataset builder."""
    text = await _call(
        [{"text": prompt}],
        schema=schema,
        system_instruction=system_instruction,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
    )
    return _extract_json(text)
