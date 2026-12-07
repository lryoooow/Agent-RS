from __future__ import annotations

import json
from typing import Any
import uuid

from app.db.repositories.analysis_results import collect_analysis_results
from app.db.repositories._sqlite.utils import encode_vector_blob, utc_now_iso
from app.db.sanitize import parse_jsonb, sanitize_json, sanitize_text
from app.schemas.chat import ChatMessage


async def append_message(
    conn,
    *,
    conversation_id: str,
    role: str,
    content: str,
    status: str = "complete",
    metadata: dict[str, Any] | None = None,
    tokens_in: int = 0,
    tokens_out: int = 0,
) -> str:
    message_id = str(uuid.uuid4())
    await conn.execute(
        """
        INSERT INTO messages (
          id, conversation_id, role, content, status, metadata_json, tokens_in, tokens_out, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        message_id,
        conversation_id,
        role,
        sanitize_text(content),
        status,
        json.dumps(sanitize_json(metadata or {}), ensure_ascii=False),
        tokens_in,
        tokens_out,
        utc_now_iso(),
    )
    return message_id


async def update_message_complete(
    conn,
    *,
    message_id: str,
    content: str,
    status: str = "complete",
    metadata: dict[str, Any] | None = None,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
) -> None:
    existing_row = await conn.fetchrow(
        "SELECT metadata_json FROM messages WHERE id = ?",
        message_id,
    )
    if existing_row is None:
        raise LookupError("Assistant message no longer exists")
    merged = parse_jsonb(existing_row.get("metadata_json")) or {}
    if metadata:
        merged.update(sanitize_json(metadata))
    result = await conn.execute(
        """
        UPDATE messages
        SET content = ?,
            status = ?,
            metadata_json = ?,
            tokens_in = COALESCE(?, tokens_in),
            tokens_out = COALESCE(?, tokens_out)
        WHERE id = ?
        """,
        sanitize_text(content),
        status,
        json.dumps(merged, ensure_ascii=False),
        tokens_in,
        tokens_out,
        message_id,
    )
    if result == "UPDATE 0":
        raise LookupError("Assistant message no longer exists")


async def set_embedding(conn, *, message_id: str, embedding: list[float]) -> None:
    await conn.execute(
        "UPDATE messages SET embedding = ? WHERE id = ?",
        encode_vector_blob(embedding),
        message_id,
    )


async def add_embedding_retry(conn, *, message_id: str, error: str) -> None:
    await conn.execute(
        """
        INSERT INTO embedding_retry (message_id, attempts, last_error, last_attempt_at)
        VALUES (?, 1, ?, ?)
        """,
        message_id,
        error[:4000],
        utc_now_iso(),
    )


async def list_recent_messages(
    conn, *, conversation_id: str, limit: int, user_id: str | None = None
) -> list[ChatMessage]:
    if user_id:
        rows = await conn.fetch(
            """
            SELECT m.role, m.content
            FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            WHERE m.conversation_id = ?
              AND c.created_by_user_id = ?
              AND m.status = 'complete'
              AND m.role IN ('user', 'assistant', 'system')
            ORDER BY m.created_at DESC, m.seq DESC
            LIMIT ?
            """,
            conversation_id,
            user_id,
            limit,
        )
    else:
        rows = await conn.fetch(
            """
            SELECT role, content
            FROM messages
            WHERE conversation_id = ?
              AND status = 'complete'
              AND role IN ('user', 'assistant', 'system')
            ORDER BY created_at DESC, seq DESC
            LIMIT ?
            """,
            conversation_id,
            limit,
        )
    return [
        ChatMessage(role=row["role"], content=row["content"])
        for row in reversed(rows)
        if row["content"].strip()
    ]


async def list_recent_analysis_results(
    conn, *, conversation_id: str, user_id: str | None, limit: int = 5
) -> list[dict[str, Any]]:
    if not user_id:
        return []
    rows = await conn.fetch(
        """
        SELECT m.metadata_json
        FROM messages m
        JOIN conversations c ON c.id = m.conversation_id
        WHERE m.conversation_id = ?
          AND c.created_by_user_id = ?
          AND m.role = 'assistant'
          AND m.status = 'complete'
        ORDER BY m.created_at DESC, m.seq DESC
        LIMIT ?
        """,
        conversation_id,
        user_id,
        max(limit * 4, 20),
    )
    return collect_analysis_results([row["metadata_json"] for row in rows], limit=limit)


async def list_conversation_messages(
    conn,
    *,
    conversation_id: str,
    user_id: str,
    limit: int = 100,
    before: str | None = None,
) -> list[dict[str, Any]]:
    if before:
        cursor = await conn.fetchrow(
            "SELECT created_at, seq FROM messages WHERE id = ? AND conversation_id = ?",
            before,
            conversation_id,
        )
        if cursor is None:
            return []
        rows = await conn.fetch(
            """
            SELECT m.id, m.role, m.content, m.status, m.metadata_json,
                   m.tokens_in, m.tokens_out, m.created_at
            FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            WHERE m.conversation_id = ?
              AND c.created_by_user_id = ?
              AND (m.created_at < ? OR (m.created_at = ? AND m.seq < ?))
            ORDER BY m.created_at DESC, m.seq DESC
            LIMIT ?
            """,
            conversation_id,
            user_id,
            cursor["created_at"],
            cursor["created_at"],
            cursor["seq"],
            limit,
        )
    else:
        rows = await conn.fetch(
            """
            SELECT m.id, m.role, m.content, m.status, m.metadata_json,
                   m.tokens_in, m.tokens_out, m.created_at
            FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            WHERE m.conversation_id = ?
              AND c.created_by_user_id = ?
            ORDER BY m.created_at DESC, m.seq DESC
            LIMIT ?
            """,
            conversation_id,
            user_id,
            limit,
        )
    return [{**dict(row), "metadata_json": parse_jsonb(row["metadata_json"])} for row in reversed(rows)]
