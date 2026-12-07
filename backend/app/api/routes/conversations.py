from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.errors import require_uuid
from app.auth import get_current_user_id
from app.db.pool import fetch_optional_pool
from app.db.repositories.conversation import (
    delete_conversation,
    get_conversation,
    list_conversations,
    update_conversation_title,
    update_conversation_workspace_state,
)
from app.db.repositories.message import list_conversation_messages

router = APIRouter(tags=["conversations"])


class ConversationItem(BaseModel):
    id: str
    title: str
    scenario_id: str | None = None
    model_name: str | None = None
    message_count: int
    layer_count: int = 0
    layer_tags: list[str] = Field(default_factory=list)
    workspace_state: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str


class ConversationListResponse(BaseModel):
    conversations: list[ConversationItem]


class ConversationUpdateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class WorkspaceStateUpdateRequest(BaseModel):
    active_imagery_id: str | None = None
    layer_overrides: dict[str, dict[str, Any]] | None = None
    map_viewport: dict[str, Any] | None = None


class ConversationMessageItem(BaseModel):
    id: str
    role: str
    content: str
    status: str
    metadata: dict[str, Any] | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    created_at: str


class ConversationMessagesResponse(BaseModel):
    messages: list[ConversationMessageItem]
    workspace_state: dict[str, Any] = Field(default_factory=dict)


@router.get("/conversations", response_model=ConversationListResponse)
async def list_user_conversations(
    limit: int = Query(default=50, ge=1, le=100),
) -> ConversationListResponse:
    pool = await _require_db()
    user_id = get_current_user_id()
    async with pool.acquire() as conn:
        rows = await list_conversations(conn, user_id=user_id, limit=limit)
    return ConversationListResponse(
        conversations=[
            ConversationItem(
                id=row["id"],
                title=row["title"],
                scenario_id=row["scenario_id"],
                model_name=row["model_name"],
                message_count=row["message_count"],
                layer_count=int(row.get("layer_count") or 0),
                layer_tags=list(row.get("layer_tags") or []),
                workspace_state=dict(row.get("workspace_state") or {}),
                created_at=_iso(row["created_at"]),
                updated_at=_iso(row["updated_at"]),
            )
            for row in rows
        ]
    )


@router.get("/conversations/{conversation_id}/messages", response_model=ConversationMessagesResponse)
async def list_user_conversation_messages(
    conversation_id: str,
    limit: int = Query(default=100, ge=1, le=100),
    before: str | None = Query(default=None, pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"),
) -> ConversationMessagesResponse:
    conversation_id = require_uuid(
        conversation_id,
        code="CONVERSATION_NOT_FOUND",
        message="Conversation was not found.",
    )
    pool = await _require_db()
    user_id = get_current_user_id()
    async with pool.acquire() as conn:
        conv = await get_conversation(conn, conversation_id, user_id)
        if not conv:
            raise HTTPException(
                status_code=404,
                detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation was not found."},
            )
        rows = await list_conversation_messages(
            conn,
            conversation_id=conversation_id,
            user_id=user_id,
            limit=limit,
            before=before,
        )
    return ConversationMessagesResponse(
        messages=[
            ConversationMessageItem(
                id=row["id"],
                role=row["role"],
                content=row["content"],
                status=row["status"],
                metadata=row["metadata_json"],
                tokens_in=row["tokens_in"],
                tokens_out=row["tokens_out"],
                created_at=_iso(row["created_at"]),
            )
            for row in rows
        ],
        workspace_state=dict(conv.get("workspace_state") or {}),
    )


@router.patch("/conversations/{conversation_id}")
async def update_user_conversation(
    conversation_id: str,
    request: ConversationUpdateRequest,
) -> dict[str, bool]:
    conversation_id = require_uuid(
        conversation_id,
        code="CONVERSATION_NOT_FOUND",
        message="Conversation was not found.",
    )
    pool = await _require_db()
    async with pool.acquire() as conn:
        updated = await update_conversation_title(
            conn,
            conversation_id=conversation_id,
            user_id=get_current_user_id(),
            title=request.title.strip(),
        )
    if not updated:
        raise HTTPException(
            status_code=404,
            detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation was not found."},
        )
    return {"updated": True}


@router.patch("/conversations/{conversation_id}/workspace-state")
async def save_conversation_workspace_state(
    conversation_id: str,
    request: WorkspaceStateUpdateRequest,
) -> dict[str, bool]:
    conversation_id = require_uuid(
        conversation_id,
        code="CONVERSATION_NOT_FOUND",
        message="Conversation was not found.",
    )
    pool = await _require_db()
    patch: dict[str, Any] = {}
    fields = request.model_fields_set
    if "active_imagery_id" in fields:
        patch["active_imagery_id"] = request.active_imagery_id
    if "layer_overrides" in fields and request.layer_overrides is not None:
        patch["layer_overrides"] = request.layer_overrides
    if "map_viewport" in fields and request.map_viewport is not None:
        patch["map_viewport"] = request.map_viewport
    if not patch:
        return {"updated": True}
    async with pool.acquire() as conn:
        updated = await update_conversation_workspace_state(
            conn,
            conversation_id=conversation_id,
            user_id=get_current_user_id(),
            workspace_state=patch,
        )
    if not updated:
        raise HTTPException(
            status_code=404,
            detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation was not found."},
        )
    return {"updated": True}


@router.delete("/conversations/{conversation_id}")
async def delete_user_conversation(conversation_id: str) -> dict[str, bool]:
    conversation_id = require_uuid(
        conversation_id,
        code="CONVERSATION_NOT_FOUND",
        message="Conversation was not found.",
    )
    pool = await _require_db()
    async with pool.acquire() as conn:
        async with conn.transaction():
            deleted = await delete_conversation(
                conn,
                conversation_id=conversation_id,
                user_id=get_current_user_id(),
            )
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation was not found."},
        )
    return {"deleted": True}


async def _require_db():
    pool = await fetch_optional_pool()
    if pool is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "DATABASE_UNAVAILABLE", "message": "Database is unavailable."},
        )
    return pool


def _iso(value: Any) -> str:
    isoformat = getattr(value, "isoformat", None)
    return isoformat() if callable(isoformat) else str(value)
