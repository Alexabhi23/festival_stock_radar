"""
Pydantic contracts.

Two jobs:
1. Constrain what Gemini is allowed to return (constraint 2). Anything that does
   not fit `GeminiScanPayload` is rejected and retried once.
2. Define the exact JSON the frontend receives, so the UI never guesses.
"""

from __future__ import annotations

from datetime import date as Date
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

Status = Literal["Have", "Low", "Missing", "Overstock"]
Source = Literal["adaption", "gemini", "rules", "demo_cache", "catalog"]


# ---------------------------------------------------------------------------
# Shop
# ---------------------------------------------------------------------------
class ShopProfile(BaseModel):
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=120)
    type: str = Field(default="kirana", max_length=40)
    city: str = Field(default="", max_length=80)
    supplier_name: str = Field(default="", max_length=120)
    supplier_phone: str = Field(default="", max_length=20)

    @field_validator("supplier_phone")
    @classmethod
    def _digits_only(cls, value: str) -> str:
        cleaned = "".join(ch for ch in value if ch.isdigit() or ch == "+")
        return cleaned[:16]


# ---------------------------------------------------------------------------
# Gemini vision output — strict
# ---------------------------------------------------------------------------
class GeminiScanItem(BaseModel):
    item: str = Field(min_length=1, max_length=120)
    brand: Optional[str] = Field(default=None, max_length=80)
    qty: int = Field(default=1, ge=0, le=9999)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)

    @field_validator("brand")
    @classmethod
    def _blank_brand_is_none(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("item")
    @classmethod
    def _clean_item(cls, value: str) -> str:
        return " ".join(value.split())


class GeminiScanPayload(BaseModel):
    """The only shape Gemini is allowed to answer with."""

    items: list[GeminiScanItem] = Field(default_factory=list, max_length=200)


# ---------------------------------------------------------------------------
# Scan API
# ---------------------------------------------------------------------------
class ScannedItem(BaseModel):
    """A Gemini row after fuzzy matching against the catalog."""

    item: str
    brand: Optional[str] = None
    qty: int = 0
    confidence: float = 0.0

    # filled in by the matcher
    catalog_id: Optional[str] = None
    catalog_name: Optional[str] = None
    category: Optional[str] = None
    match_score: float = 0.0
    matched: bool = False

    mrp: Optional[float] = None
    est_buy: Optional[float] = None


class ScanResponse(BaseModel):
    scan_id: Optional[str] = None
    source: Source = "gemini"
    cached: bool = False
    image_url: Optional[str] = None
    items: list[ScannedItem] = Field(default_factory=list)
    unmatched: list[ScannedItem] = Field(default_factory=list)
    note: Optional[str] = None
    gemini_attempts: int = 0


# ---------------------------------------------------------------------------
# Recommend API
# ---------------------------------------------------------------------------
class ScanLine(BaseModel):
    """What the frontend posts back to /recommend (user may have edited qty)."""

    item: str
    qty: int = Field(default=0, ge=0, le=9999)
    catalog_id: Optional[str] = None
    catalog_name: Optional[str] = None
    category: Optional[str] = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class RecommendRequest(BaseModel):
    shop: ShopProfile
    scan: list[ScanLine] = Field(default_factory=list)
    date: Optional[Date] = None
    festival: Optional[str] = None


class OrderItem(BaseModel):
    """One row of the order table. Margin and status are computed, never modelled."""

    item: str
    catalog_id: Optional[str] = None
    category: Optional[str] = None
    qty: int = Field(ge=0)
    buy: float = Field(ge=0)
    sell: float = Field(ge=0)
    margin: float = 0.0
    margin_pct: float = 0.0
    status: Status = "Low"
    reason: str = ""
    have: int = 0
    target: int = 0
    estimate: bool = True
    low_margin: bool = False


class FestivalInfo(BaseModel):
    name: str
    date: str
    days_away: int
    region: str = "All India"
    categories: list[str] = Field(default_factory=list)
    demand_multiplier: float = 1.0


class RecommendSummary(BaseModel):
    total_buy: float = 0.0
    exp_revenue: float = 0.0
    exp_profit: float = 0.0
    low_margin_count: int = 0


class RecommendResponse(BaseModel):
    source: Source
    festival: Optional[FestivalInfo] = None
    order: list[OrderItem] = Field(default_factory=list)
    skip: list[OrderItem] = Field(default_factory=list)
    summary: RecommendSummary = Field(default_factory=RecommendSummary)
    notes: list[str] = Field(default_factory=list)
    cached: bool = False


# ---------------------------------------------------------------------------
# Order API
# ---------------------------------------------------------------------------
class OrderLineIn(BaseModel):
    """
    One row as the shopkeeper left it after editing the table.

    Only qty, buy and sell are editable. `have` and `target` come back from
    /recommend unchanged so the server can recompute the status chip itself
    instead of trusting whatever the browser sends.
    """

    item: str
    catalog_id: Optional[str] = None
    category: Optional[str] = None
    qty: int = Field(default=0, ge=0, le=99999)
    buy: float = Field(default=0, ge=0, le=10_000_000)
    sell: float = Field(default=0, ge=0, le=10_000_000)
    have: Optional[int] = Field(default=None, ge=0, le=99999)
    target: Optional[int] = Field(default=None, ge=0, le=99999)


class OrderRequest(BaseModel):
    shop: Optional[ShopProfile] = None
    items: list[OrderLineIn] = Field(default_factory=list)
    festival: Optional[str] = None
    source: str = "rules"


class OrderResponse(BaseModel):
    order_id: Optional[str] = None
    items: list[OrderItem] = Field(default_factory=list)
    total_buy: float = 0.0
    exp_revenue: float = 0.0
    exp_profit: float = 0.0
    status: str = "draft"
    created_at: Optional[str] = None
    persisted: bool = False
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------
class HealthResponse(BaseModel):
    status: str = "ok"
    time: str
    version: str
    demo_mode: bool
    integrations: dict[str, bool]
    catalog_items: int
    festivals: int
    message: str = ""
