from __future__ import annotations

import json
from typing import Any
import uuid

from app.db.repositories._sqlite.utils import cjk_bigrams, encode_vector_blob, utc_now_iso
from app.db.sanitize import sanitize_json, sanitize_text


async def insert_document(
    conn,
    *,
    title: str,
    content: str,
    source_url: str | None = None,
    doc_type: str | None = None,
    metadata: dict[str, Any] | None = None,
    user_id: str,
) -> str:
    doc_id = str(uuid.uuid4())
    now = utc_now_iso()
    await conn.execute(
        """
        INSERT INTO documents (
          id, title, content, source_url, doc_type, metadata, created_by_user_id, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        doc_id,
        sanitize_text(title),
        sanitize_text(content),
        sanitize_text(source_url) if source_url else None,
        sanitize_text(doc_type) if doc_type else None,
        json.dumps(sanitize_json(metadata or {}), ensure_ascii=False),
        user_id,
        now,
        now,
    )
    return doc_id


async def insert_chunks(
    conn,
    *,
    document_id: str,
    chunks: list[tuple[int, str, list[float], int | None, dict[str, Any] | None]],
) -> None:
    if not chunks:
        return
    doc_row = await conn.fetchrow("SELECT created_by_user_id FROM documents WHERE id = ?", document_id)
    user_id = str(doc_row["created_by_user_id"]) if doc_row else ""
    now = utc_now_iso()

    chunk_rows = []
    fts_rows = []
    for chunk_index, content, embedding, token_count, metadata in chunks:
        cid = str(uuid.uuid4())
        clean = sanitize_text(content)
        indexed = cjk_bigrams(clean)
        chunk_rows.append(
            (
                cid,
                document_id,
                chunk_index,
                clean,
                indexed,
                encode_vector_blob(embedding),
                token_count,
                json.dumps(sanitize_json(metadata or {}), ensure_ascii=False),
                now,
            )
        )
        fts_rows.append((cid, document_id, user_id, indexed))

    await conn.executemany(
        """
        INSERT INTO document_chunks (
          id, document_id, chunk_index, content, content_cjk, embedding, token_count, metadata, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        chunk_rows,
    )
    await conn.executemany(
        """
        INSERT INTO document_chunks_fts (chunk_id, document_id, user_id, content_cjk)
        VALUES (?, ?, ?, ?)
        """,
        fts_rows,
    )


async def list_documents(conn, *, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT
          d.id,
          d.title,
          d.source_url,
          d.doc_type,
          d.metadata,
          d.created_at,
          d.updated_at,
          (SELECT COUNT(*) FROM document_chunks c WHERE c.document_id = d.id) AS chunk_count,
          (SELECT j.status FROM document_ingest_jobs j
           WHERE j.document_id = d.id AND j.created_by_user_id = ?
           ORDER BY j.created_at DESC LIMIT 1) AS latest_job_status,
          (SELECT j.id FROM document_ingest_jobs j
           WHERE j.document_id = d.id AND j.created_by_user_id = ?
           ORDER BY j.created_at DESC LIMIT 1) AS latest_job_id
        FROM documents d
        WHERE d.created_by_user_id = ?
        ORDER BY d.created_at DESC
        LIMIT ?
        """,
        user_id,
        user_id,
        user_id,
        limit,
    )
    return [dict(row) for row in rows]


async def get_document(conn, *, document_id: str, user_id: str) -> dict[str, Any] | None:
    row = await conn.fetchrow(
        """
        SELECT
          d.id,
          d.title,
          d.content,
          d.source_url,
          d.doc_type,
          d.metadata,
          d.created_at,
          d.updated_at,
          (SELECT COUNT(*) FROM document_chunks c WHERE c.document_id = d.id) AS chunk_count
        FROM documents d
        WHERE d.id = ? AND d.created_by_user_id = ?
        """,
        document_id,
        user_id,
    )
    return dict(row) if row else None


async def list_document_chunks(
    conn,
    *,
    document_id: str,
    user_id: str,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT c.id, c.document_id, c.chunk_index, c.content,
               c.token_count, c.metadata, c.created_at
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.document_id = ? AND d.created_by_user_id = ?
        ORDER BY c.chunk_index ASC
        LIMIT ? OFFSET ?
        """,
        document_id,
        user_id,
        limit,
        offset,
    )
    return [dict(row) for row in rows]


async def fetch_adjacent_chunks(
    conn,
    *,
    document_id: str,
    indices: list[int],
    user_id: str,
) -> list[dict[str, Any]]:
    if not indices:
        return []
    placeholders = ",".join("?" for _ in indices)
    rows = await conn.fetch(
        f"""
        SELECT c.id, c.document_id, c.chunk_index, c.content, c.metadata
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.document_id = ?
          AND d.created_by_user_id = ?
          AND c.chunk_index IN ({placeholders})
        ORDER BY c.chunk_index ASC
        """,
        document_id,
        user_id,
        *indices,
    )
    return [dict(row) for row in rows]


async def delete_document(conn, *, document_id: str, user_id: str) -> bool:
    result = await conn.execute(
        "DELETE FROM documents WHERE id = ? AND created_by_user_id = ?",
        document_id,
        user_id,
    )
    if result.endswith(" 1"):
        await conn.execute(
            "DELETE FROM document_chunks_fts WHERE document_id = ? AND user_id = ?",
            document_id,
            user_id,
        )
        return True
    return False
