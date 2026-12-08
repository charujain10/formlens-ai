"""FastAPI endpoints for the FormLens AI conversational Gemini agent."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agent.service import (
    AgentConfigError,
    AgentRateLimitError,
    AgentUpstreamError,
    get_agent,
)

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=128)


class ChatStatusResponse(BaseModel):
    configured: bool
    model: str


@router.get("/status", response_model=ChatStatusResponse)
def chat_status() -> ChatStatusResponse:
    agent = get_agent()
    return ChatStatusResponse(configured=agent.is_configured(), model=agent.model)


@router.post("")
def chat_turn(req: ChatRequest) -> dict[str, Any]:
    agent = get_agent()
    try:
        return agent.chat(req.message, session_id=req.session_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AgentConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AgentRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except AgentUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.delete("/{session_id}")
def clear_chat_session(session_id: str) -> dict[str, Any]:
    cleared = get_agent().store.clear(session_id)
    return {"cleared": cleared, "session_id": session_id}
