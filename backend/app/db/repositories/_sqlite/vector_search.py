from __future__ import annotations

import logging
import time
from typing import Any

from app.core.logging import log_event
from app.db.repositories._sqlite.utils import (
    cosine_top_k,
    decode_vector_blob,
    fts5_match_query,
)

logger = logging.getLogger(__name__)


async def search_vector_only(
    conn,
    *,
    embedding: list[float],
    limit: int,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    if not user_id or not embedding or limit <= 0:
        return []
    rows = await conn.fetch(
        """
        SELECT c.id, c.document_id, c.chunk_index, c.content, c.metadata, c.embedding
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE d.created_by_user_id = ? AND c.embedding IS NOT NULL
        """,
        user_id,
    )
    ranked = cosine_top_k(embedding, rows, embedding_key="embedding", limit=limit)
    normalized = [
        _normalize_row({**row, "vector_score": score})
        for score, row in ranked
    ]
    normalized.sort(key=lambda r: (-(float(r.get("vector_score") or 0.0)), str(r.get("id") or "")))
    return normalized


async def search_tsv_only(
    conn,
    *,
    query: str,
    limit: int,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    if not query.strip() or not user_id or limit <= 0:
        return []
    fts_expr = fts5_match_query(query)
    if not fts_expr:
        return []
    rows = await conn.fetch(
        """
        SELECT c.id, c.document_id, c.chunk_index, c.content, c.metadata, c.embedding,
               (-bm25(document_chunks_fts)) AS text_score
        FROM document_chunks_fts
        JOIN document_chunks c ON c.id = document_chunks_fts.chunk_id
        JOIN documents d ON d.id = c.document_id
        WHERE document_chunks_fts MATCH ?
          AND document_chunks_fts.user_id = ?
          AND d.created_by_user_id = ?
        ORDER BY bm25(document_chunks_fts) ASC
        LIMIT ?
        """,
        fts_expr,
        user_id,
        user_id,
        limit,
    )
    return [_normalize_row(row) for row in rows]


async def search_hybrid_rrf(
    conn,
    *,
    embedding: list[float],
    query: str,
    limit: int,
    k: int = 60,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    started = time.perf_counter()
    if not query.strip():
        results = await search_vector_only(conn, embedding=embedding, limit=limit, user_id=user_id)
        log_event(
            logger,
            "rag.recall",
            vector_top=len(results),
            tsv_top=0,
            fused=len(results),
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )
        return results

    vector_rows = await search_vector_only(conn, embedding=embedding, limit=limit, user_id=user_id)
    tsv_rows = await search_tsv_only(conn, query=query, limit=limit, user_id=user_id)
    fused = _rrf_fuse(vector_rows, tsv_rows, k=k)
    results = fused[:limit]
    log_event(
        logger,
        "rag.recall",
        vector_top=len(vector_rows),
        tsv_top=len(tsv_rows),
        fused=len(results),
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )
    return results


async def search_document_chunks(
    conn,
    *,
    embedding: list[float],
    query: str,
    limit: int,
    hybrid_with_tsv: bool = True,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    if hybrid_with_tsv:
        return await search_hybrid_rrf(conn, embedding=embedding, query=query, limit=limit, user_id=user_id)
    return await search_vector_only(conn, embedding=embedding, limit=limit, user_id=user_id)


def _rrf_fuse(
    vector_rows: list[dict[str, Any]],
    tsv_rows: list[dict[str, Any]],
    *,
    k: int,
) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for rows, source in ((vector_rows, "vector"), (tsv_rows, "tsv")):
        for rank, row in enumerate(rows, start=1):
            row_id = str(row["id"])
            current = by_id.setdefault(row_id, dict(row))
            current.setdefault("rrf_sources", [])
            current["rrf_sources"].append(source)
            current["rrf_score"] = float(current.get("rrf_score") or 0) + 1 / (k + rank)
            if row.get("vector_score") is not None:
                current["vector_score"] = row["vector_score"]
            if row.get("text_score") is not None:
                current["text_score"] = row["text_score"]
            if row.get("embedding") is not None:
                current["embedding"] = row["embedding"]
    return sorted(by_id.values(), key=lambda item: float(item.get("rrf_score") or 0), reverse=True)


def _normalize_row(row: Any) -> dict[str, Any]:
    value = dict(row)
    if "embedding" in value:
        value["embedding"] = decode_vector_blob(value["embedding"])
    return value
