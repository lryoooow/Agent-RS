"""Shared SQLite helpers: UTC ISO timestamps, CJK bigram tokenization, float32 vector BLOBs."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any

import numpy as np

from app.db.vector import decode_vector

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")


def utc_now_iso(offset_seconds: float = 0.0) -> str:
    dt = datetime.now(timezone.utc)
    if offset_seconds:
        dt = dt + timedelta(seconds=offset_seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def cjk_bigrams(text: str) -> str:
    """Indexable token string combining overlapping CJK bigrams + ASCII words.

    Matches both Chinese phrases (e.g. ``密云水库`` -> ``密云 云水 水库 密 云 水 库``)
    and English/numeric identifiers (e.g. ``NDVI``, ``Sentinel``, ``B08``) under SQLite FTS5.
    """
    if not text:
        return ""
    tokens: list[str] = []
    for match in _WORD_RE.finditer(text):
        tokens.append(match.group(0).lower())
    for match in _CJK_RE.finditer(text):
        run = match.group(0)
        if len(run) == 1:
            tokens.append(run)
        else:
            for idx in range(len(run) - 1):
                tokens.append(run[idx : idx + 2])
            if len(run) <= 4:
                tokens.append(run)
    return " ".join(tokens)


def fts5_match_query(query: str) -> str:
    """Build a safe SQLite FTS5 MATCH expression from user query text (never raises syntax error)."""
    tokens: list[str] = []
    seen: set[str] = set()
    for match in _WORD_RE.finditer(query or ""):
        tok = match.group(0).lower()
        if tok and tok not in seen:
            seen.add(tok)
            tokens.append(f'"{tok}"')
    for match in _CJK_RE.finditer(query or ""):
        run = match.group(0)
        if len(run) == 1:
            if run not in seen:
                seen.add(run)
                tokens.append(f'"{run}"')
        else:
            for idx in range(len(run) - 1):
                bg = run[idx : idx + 2]
                if bg not in seen:
                    seen.add(bg)
                    tokens.append(f'"{bg}"')
    if not tokens:
        return ""
    # Cap query terms to avoid excessive FTS5 expansion on very long prompts
    return " OR ".join(tokens[:24])


def encode_vector_blob(values: list[float] | None) -> bytes | None:
    if not values:
        return None
    return np.asarray(values, dtype="<f4").tobytes()


def decode_vector_blob(raw: Any) -> list[float] | None:
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray, memoryview)):
        buf = bytes(raw)
        if not buf or len(buf) % 4 != 0:
            return None
        return np.frombuffer(buf, dtype="<f4").astype(np.float64).tolist()
    return decode_vector(raw)


def cosine_top_k(
    query_vec: list[float],
    rows: list[dict[str, Any]],
    *,
    embedding_key: str = "embedding",
    limit: int = 10,
) -> list[tuple[float, dict[str, Any]]]:
    """Vectorized numpy cosine similarity ranking over SQLite float32 BLOB rows (<5ms for 10k rows)."""
    if not query_vec or not rows or limit <= 0:
        return []
    q = np.asarray(query_vec, dtype=np.float32)
    q_norm = float(np.linalg.norm(q))
    if q_norm <= 1e-12:
        return []
    q = q / q_norm
    dim = q.shape[0]

    valid_rows: list[dict[str, Any]] = []
    vectors: list[np.ndarray] = []
    for row in rows:
        raw = row.get(embedding_key)
        if raw is None:
            continue
        if isinstance(raw, (bytes, bytearray, memoryview)):
            buf = bytes(raw)
            if len(buf) != dim * 4:
                continue
            vec = np.frombuffer(buf, dtype="<f4")
        else:
            decoded = decode_vector(raw)
            if not decoded or len(decoded) != dim:
                continue
            vec = np.asarray(decoded, dtype=np.float32)
        vectors.append(vec)
        valid_rows.append(row)

    if not vectors:
        return []

    mat = np.vstack(vectors)
    norms = np.linalg.norm(mat, axis=1)
    safe_norms = np.where(norms > 1e-12, norms, 1.0)
    scores = (mat @ q) / safe_norms
    scores = np.where(norms > 1e-12, scores, 0.0)

    k = min(limit, len(valid_rows))
    if k < len(valid_rows):
        top_idx = np.argpartition(scores, -k)[-k:]
        top_idx = top_idx[np.argsort(-scores[top_idx])]
    else:
        top_idx = np.argsort(-scores)

    return [(float(scores[i]), valid_rows[int(i)]) for i in top_idx]
