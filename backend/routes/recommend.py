"""
POST /recommend — shop profile + scan + date in, order[] and skip[] out.

Thin on purpose: the chain lives in recommender.py where it can be read in one
sitting. This file only handles transport and the festival dropdown.
"""

from __future__ import annotations

import logging
from datetime import date as Date
from typing import Optional

from fastapi import APIRouter, Query

import catalog
import recommender
from models import FestivalInfo, RecommendRequest, RecommendResponse

log = logging.getLogger("radar.recommend.route")
router = APIRouter(prefix="/recommend", tags=["recommend"])


@router.post("", response_model=RecommendResponse, summary="Build the festival order")
async def create_recommendation(request: RecommendRequest) -> RecommendResponse:
    """
    The response always carries `source`, one of:
      adaption — the trained model answered
      gemini   — the fallback LLM answered
      rules    — the built-in festival formula answered

    The UI shows it as a badge so nobody has to guess which brain was used.
    """
    response = await recommender.recommend(request)
    log.info(
        "recommend source=%s order=%d skip=%d festival=%s",
        response.source,
        len(response.order),
        len(response.skip),
        response.festival.name if response.festival else "-",
    )
    return response


@router.get(
    "/festivals",
    response_model=list[FestivalInfo],
    summary="Upcoming festivals for the shop's region",
)
async def list_festivals(
    city: str = Query(default="", description="Shop city, used to pick the region"),
    on_date: Optional[Date] = Query(default=None, description="Defaults to today"),
    limit: int = Query(default=12, ge=1, le=50),
) -> list[FestivalInfo]:
    """Feeds the festival picker on the order screen."""
    today = on_date or Date.today()
    upcoming = catalog.upcoming_festivals(today, city, limit=limit)

    return [
        FestivalInfo(
            name=festival.name,
            date=festival.date.isoformat(),
            days_away=(festival.date - today).days,
            region=festival.region,
            categories=list(festival.categories),
            demand_multiplier=festival.demand_multiplier,
        )
        for festival in upcoming
    ]
