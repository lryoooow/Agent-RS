"""Personal ontology overlays. Writes use optimistic locking across workers."""
from __future__ import annotations

import json

from app.db.pool import fetch_optional_pool
from app.db.repositories._sqlite.utils import utc_now_iso
from app.db.sanitize import parse_jsonb


class OntologyStorageUnavailable(RuntimeError):
    pass


class OntologyConflict(ValueError):
    pass


async def read_overlay(user_id: str) -> tuple[dict, int, bool]:
    pool = await fetch_optional_pool()
    if pool is None:
        return {}, 0, False
    try:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT overlay, version FROM ontology_definitions WHERE user_id = ?",
                user_id,
            )
        return (parse_jsonb(row["overlay"]) or {}, int(row["version"]), True) if row else ({}, 0, True)
    except Exception as exc:
        raise OntologyStorageUnavailable("个人图谱存储暂不可用；请检查本地数据库。") from exc


async def save_overlay(user_id: str, overlay: dict, version: int) -> int:
    pool = await fetch_optional_pool()
    if pool is None:
        raise OntologyStorageUnavailable("保存定义需要本地数据库就绪。")
    payload = json.dumps(overlay, ensure_ascii=False, allow_nan=False)
    now = utc_now_iso()
    try:
        async with pool.acquire() as conn:
            if version == 0:
                row = await conn.fetchrow(
                    """
                    INSERT INTO ontology_definitions(user_id, overlay, version, created_at, updated_at)
                    VALUES(?, ?, 1, ?, ?)
                    ON CONFLICT(user_id) DO NOTHING
                    RETURNING version
                    """,
                    user_id,
                    payload,
                    now,
                    now,
                )
            else:
                row = await conn.fetchrow(
                    """
                    UPDATE ontology_definitions
                    SET overlay = ?, version = version + 1, updated_at = ?
                    WHERE user_id = ? AND version = ?
                    RETURNING version
                    """,
                    payload,
                    now,
                    user_id,
                    version,
                )
    except Exception as exc:
        raise OntologyStorageUnavailable("图谱保存失败，请检查本地数据库。") from exc
    if row is None:
        raise OntologyConflict("图谱已在另一个页面更新，请刷新后合并修改。")
    return int(row["version"])
