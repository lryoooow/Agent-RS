from __future__ import annotations

import json
from typing import Any
import uuid

from app.db.repositories._sqlite.utils import utc_now_iso
from app.db.sanitize import parse_jsonb, sanitize_json, sanitize_text


class ImageryOwnershipConflict(Exception):
    """同一 imagery_id 已属于其他用户。"""

    def __init__(self, imagery_id: str) -> None:
        super().__init__(f"imagery_id already owned by another user: {imagery_id}")
        self.imagery_id = imagery_id


async def insert_imagery(
    conn,
    *,
    imagery_id: str,
    owner_user_id: str,
    workspace_id: str | None = None,
    filename: str | None = None,
    sha256: str | None = None,
    bounds: list[float] | None = None,
    bands: int | None = None,
    storage_backend: str = "local",
    metadata: dict[str, Any] | None = None,
    create_only: bool = False,
) -> str:
    clean_id = sanitize_text(imagery_id)
    row_id = str(uuid.uuid4())
    bounds_json = json.dumps(bounds) if bounds is not None else None
    meta_json = json.dumps(sanitize_json(metadata or {}), ensure_ascii=False)
    now = utc_now_iso()

    if create_only:
        row = await conn.fetchrow(
            """
            INSERT INTO imagery (
              id, imagery_id, owner_user_id, workspace_id, filename, sha256,
              bounds, bands, storage_backend, metadata, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (imagery_id) DO NOTHING
            RETURNING id
            """,
            row_id,
            clean_id,
            owner_user_id,
            workspace_id,
            sanitize_text(filename) if filename else None,
            sanitize_text(sha256) if sha256 else None,
            bounds_json,
            bands,
            storage_backend,
            meta_json,
            now,
        )
    else:
        row = await conn.fetchrow(
            """
            INSERT INTO imagery (
              id, imagery_id, owner_user_id, workspace_id, filename, sha256,
              bounds, bands, storage_backend, metadata, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (imagery_id) DO UPDATE SET
              workspace_id = excluded.workspace_id,
              filename = excluded.filename,
              sha256 = excluded.sha256,
              bounds = excluded.bounds,
              bands = excluded.bands,
              storage_backend = excluded.storage_backend,
              metadata = excluded.metadata
            WHERE imagery.owner_user_id = excluded.owner_user_id
            RETURNING id
            """,
            row_id,
            clean_id,
            owner_user_id,
            workspace_id,
            sanitize_text(filename) if filename else None,
            sanitize_text(sha256) if sha256 else None,
            bounds_json,
            bands,
            storage_backend,
            meta_json,
            now,
        )

    if row is None:
        raise ImageryOwnershipConflict(imagery_id)
    return str(row["id"])


async def get_imagery(conn, *, imagery_id: str, owner_user_id: str | None = None) -> dict[str, Any] | None:
    if owner_user_id:
        row = await conn.fetchrow(
            """
            SELECT id, imagery_id, owner_user_id, workspace_id, filename, sha256,
                   bounds, bands, storage_backend, metadata, created_at
            FROM imagery
            WHERE imagery_id = ? AND owner_user_id = ?
            """,
            imagery_id,
            owner_user_id,
        )
    else:
        row = await conn.fetchrow(
            """
            SELECT id, imagery_id, owner_user_id, workspace_id, filename, sha256,
                   bounds, bands, storage_backend, metadata, created_at
            FROM imagery
            WHERE imagery_id = ?
            """,
            imagery_id,
        )
    return _row_to_dict(row) if row else None


async def list_imagery(conn, *, owner_user_id: str, limit: int = 200) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT id, imagery_id, owner_user_id, workspace_id, filename, sha256,
               bounds, bands, storage_backend, metadata, created_at
        FROM imagery
        WHERE owner_user_id = ?
        ORDER BY created_at DESC
        LIMIT ?
        """,
        owner_user_id,
        limit,
    )
    return [_row_to_dict(row) for row in rows]


async def delete_imagery(
    conn,
    *,
    imagery_id: str,
    owner_user_id: str,
    persistence_attempt_id: str | None = None,
) -> bool:
    if persistence_attempt_id is not None:
        result = await conn.execute(
            """
            DELETE FROM imagery
            WHERE imagery_id = ? AND owner_user_id = ?
              AND json_extract(metadata, '$._persistence_attempt_id') = ?
            """,
            imagery_id,
            owner_user_id,
            persistence_attempt_id,
        )
    else:
        result = await conn.execute(
            "DELETE FROM imagery WHERE imagery_id = ? AND owner_user_id = ?",
            imagery_id,
            owner_user_id,
        )
    return result.endswith(" 1")


def _row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    data = dict(row)
    data["metadata"] = parse_jsonb(data.get("metadata")) or {}
    raw_bounds = data.get("bounds")
    if isinstance(raw_bounds, (str, bytes)):
        try:
            parsed = json.loads(raw_bounds)
        except (ValueError, TypeError):
            parsed = None
        data["bounds"] = parsed if isinstance(parsed, list) else None
    return data
