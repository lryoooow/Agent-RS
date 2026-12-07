from __future__ import annotations

import json
from typing import Any
import uuid

from app.db.repositories._sqlite.utils import (
    cjk_bigrams,
    cosine_top_k,
    encode_vector_blob,
    utc_now_iso,
)
from app.db.sanitize import parse_jsonb, sanitize_json, sanitize_text


async def list_relevant_memories(
    conn,
    *,
    user_id: str,
    embedding: list[float],
    limit: int,
) -> list[dict[str, Any]]:
    if not user_id or not embedding or limit <= 0:
        return []
    rows = await conn.fetch(
        """
        SELECT id, content, memory_type, importance, metadata, embedding
        FROM memories
        WHERE user_id = ? AND embedding IS NOT NULL
        """,
        user_id,
    )
    ranked = cosine_top_k(embedding, rows, embedding_key="embedding", limit=limit)
    out: list[dict[str, Any]] = []
    for score, row in ranked:
        out.append(
            {
                "id": row["id"],
                "content": row["content"],
                "memory_type": row["memory_type"],
                "importance": row["importance"],
                "metadata": row["metadata"],
                "score": score,
            }
        )
    return out


async def insert_memory(
    conn,
    *,
    user_id: str,
    content: str,
    embedding: list[float] | None,
    memory_type: str = "fact",
    importance: float = 0.7,
    source_session_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> str:
    mem_id = str(uuid.uuid4())
    clean = sanitize_text(content)
    indexed = cjk_bigrams(clean)
    now = utc_now_iso()
    await conn.execute(
        """
        INSERT INTO memories (
          id, user_id, content, content_cjk, embedding, memory_type, importance,
          source_session_id, metadata, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        mem_id,
        user_id,
        clean,
        indexed,
        encode_vector_blob(embedding),
        memory_type,
        importance,
        source_session_id,
        json.dumps(sanitize_json(metadata or {}), ensure_ascii=False),
        now,
    )
    await conn.execute(
        "INSERT INTO memories_fts (memory_id, user_id, content_cjk) VALUES (?, ?, ?)",
        mem_id,
        user_id,
        indexed,
    )
    return mem_id


async def list_memories(conn, *, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT id, content, memory_type, importance, metadata, created_at
        FROM memories
        WHERE user_id = ?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        user_id,
        limit,
    )
    return [{**dict(row), "metadata": parse_jsonb(row["metadata"])} for row in rows]


async def delete_memory(conn, *, user_id: str, memory_id: str) -> bool:
    result = await conn.execute(
        "DELETE FROM memories WHERE id = ? AND user_id = ?",
        memory_id,
        user_id,
    )
    if result.endswith(" 1"):
        await conn.execute(
            "DELETE FROM memories_fts WHERE memory_id = ? AND user_id = ?",
            memory_id,
            user_id,
        )
        return True
    return False
