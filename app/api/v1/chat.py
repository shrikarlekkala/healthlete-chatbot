"""
chat.py - Marketing analytics chat endpoint with security enforcement
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from app.utils.sse import sse_response
from app.schemas.chat import ChatRequest
from app.core.security import enforce_security, validate_payload_message
from app.core.scope import is_valid_athlete_id, storage_key
from app.ai import chat

log = logging.getLogger("healthlete.api.chat")
router = APIRouter(tags=["Athlete Analytics"])


def clean_id(raw: str) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="A non-empty athlete_id is required.")
    if not is_valid_athlete_id(cleaned):
        raise HTTPException(status_code=422, detail="Invalid athlete_id.")
    return cleaned




@router.post(
    "/chat/stream",
    summary="Query Athlete Intelligence (Streaming SSE)",
)
async def chat_stream_endpoint(
    request: ChatRequest, brand_id: Optional[str] = Depends(enforce_security)
):
    """
    SSE streaming version of the /chat endpoint.

    Security checks enforced:
    1. Valid X-API-Key header required.
    2. Rate limit per brand user.
    3. Maximum query payload length (500 characters).

    Event protocol:
      data: {"type": "meta", "athlete_id": ..., "profile_name": ...}
      data: {"type": "content", "delta": "..."}
      data: {"type": "done", "athlete_id": ..., "profile_name": ..., "path": ..., "decision": ..., "answer": ..., "chat_history": [...]}
    """
    athlete_id = clean_id(request.athlete_id)
    message = validate_payload_message(request.message)
    history = [m.model_dump() for m in request.chat_history]
    fit_assessment = request.fit_assessment.model_dump() if request.fit_assessment else None

    return sse_response(
        chat.ask_stream(
            athlete_id=athlete_id,
            store_id=storage_key(brand_id, athlete_id),
            user_query=message,
            chat_history=history,
            fit_assessment=fit_assessment,
        )
    )
