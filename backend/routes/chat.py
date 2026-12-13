"""
POST /chat    — grounded kirana stock assistant.
GET  /catalog — catalog search by query, category, and limit.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Query

import chatbot
from models import CatalogSearchItem, ChatRequest, ChatResponse

log = logging.getLogger("radar.chat.route")
router = APIRouter(tags=["chat"])


@router.post("/chat", response_model=ChatResponse, summary="Ask the kirana stock advisor")
async def chat_endpoint(request: ChatRequest) -> ChatResponse:
    response = await chatbot.answer_chat(request)
    log.info(
        "chat source=%s items=%d festival=%s",
        response.source,
        len(response.items),
        response.festival.name if response.festival else "-",
    )
    return response


@router.get("/catalog", response_model=list[CatalogSearchItem], summary="Search the item catalog")
def catalog_search(
    q: str = Query(default="", max_length=100, description="Search term (name, alias, or category)"),
    category: str = Query(default="", max_length=60, description="Optional category filter"),
    limit: int = Query(default=30, ge=1, le=120),
) -> list[CatalogSearchItem]:
    items = chatbot.search_catalog(q=q, category=category, limit=limit)
    return [
        CatalogSearchItem(
            id=item.id,
            name=item.name,
            category=item.category,
            mrp=item.mrp,
            buy=item.buy,
            sell=item.sell,
            margin=item.margin,
            margin_pct=item.margin_pct,
            low_margin=item.low_margin,
            baseline=item.baseline,
        )
        for item in items
    ]
