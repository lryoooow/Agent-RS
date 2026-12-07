from __future__ import annotations

import json
from typing import Any
import uuid

from app.core.settings import Settings
from app.db.repositories._sqlite.utils import utc_now_iso
from app.db.sanitize import parse_jsonb, sanitize_json

_RESULT_TYPE_TAGS: dict[str, str] = {
    "ndvi": "NDVI",
    "spectral_index": "光谱指数",
    "water_mask": "水体",
    "cloud_mask": "云掩膜",
    "band_composite": "波段合成",
    "clip_reproject": "裁剪",
    "landcover": "地物分类",
    "change_detection": "变化检测",
    "detect": "目标检测",
    "active_fires": "火点",
    "spatial_overlay": "受灾叠加",
    "eo_foundation": "大模型分割",
    "roi_segment": "选区分割",
    "imagery_search": "影像检索",
    "report": "报告",
}


def _extract_layer_summary(workspace_state: dict[str, Any], metadatas: list[Any]) -> tuple[int, list[str]]:
    tags: list[str] = []
    seen_tags: set[str] = set()
    layer_count = 0

    if workspace_state.get("active_imagery_id"):
        layer_count += 1
        if "影像" not in seen_tags:
            seen_tags.add("影像")
            tags.append("影像")

    seen_results: set[str] = set()
    for raw in metadatas:
        meta = parse_jsonb(raw)
        if not meta:
            continue
        geo = meta.get("geospatial_result")
        if not isinstance(geo, dict):
            continue
        rtype = str(geo.get("type") or "").strip().lower()
        key = f"{rtype}:{geo.get('layer_url') or geo.get('imagery_id') or ''}"
        if key in seen_results:
            continue
        seen_results.add(key)
        if geo.get("layer_url") or geo.get("geojson") or rtype in {
            "ndvi", "spectral_index", "water_mask", "cloud_mask", "band_composite",
            "landcover", "change_detection", "detect", "active_fires", "spatial_overlay",
            "eo_foundation", "roi_segment",
        }:
            layer_count += 1
        tag = _RESULT_TYPE_TAGS.get(rtype)
        if tag and tag not in seen_tags:
            seen_tags.add(tag)
            tags.append(tag)

    return layer_count, tags[:3]


async def create_conversation(
    conn,
    *,
    user_id: str,
    settings: Settings,
    title: str = "新对话",
    scenario_id: str = "chat_default",
    model_name: str | None = None,
) -> str:
    conversation_id = str(uuid.uuid4())
    now = utc_now_iso()
    await conn.execute(
        """
        INSERT INTO conversations (
          id, workspace_id, created_by_user_id, title, scenario_id, model_name,
          metadata_json, workspace_state_json, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, '{}', '{}', ?, ?)
        """,
        conversation_id,
        settings.default_workspace_id,
        user_id,
        title,
        scenario_id,
        model_name,
        now,
        now,
    )
    return conversation_id


async def get_conversation(conn, conversation_id: str, user_id: str) -> dict[str, Any] | None:
    row = await conn.fetchrow(
        """
        SELECT id, workspace_id, created_by_user_id, title, scenario_id, model_name,
               workspace_state_json, created_at, updated_at
        FROM conversations
        WHERE id = ? AND created_by_user_id = ?
        """,
        conversation_id,
        user_id,
    )
    if not row:
        return None
    out = dict(row)
    out["workspace_state"] = parse_jsonb(out.pop("workspace_state_json", None)) or {}
    return out


def _fallback_title(raw_title: str, first_user_content: str | None, max_len: int = 28) -> str:
    title = (raw_title or "").strip()
    if title and title != "新对话":
        return title
    collapsed = " ".join((first_user_content or "").split()).strip()
    if not collapsed:
        return title or "新对话"
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rstrip("，,、。：:；; ") + "…"


async def list_conversations(conn, *, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT c.id, c.title, c.scenario_id, c.model_name, c.workspace_state_json,
               c.created_at, c.updated_at,
               COUNT(m.id) AS message_count
        FROM conversations c
        LEFT JOIN messages m ON m.conversation_id = c.id
        WHERE c.created_by_user_id = ?
        GROUP BY c.id
        ORDER BY c.updated_at DESC
        LIMIT ?
        """,
        user_id,
        limit,
    )
    if not rows:
        return []

    conv_ids = [r["id"] for r in rows]
    placeholders = ",".join("?" for _ in conv_ids)
    meta_rows = await conn.fetch(
        f"""
        SELECT conversation_id, metadata_json
        FROM messages
        WHERE conversation_id IN ({placeholders})
          AND role = 'assistant'
          AND status = 'complete'
        ORDER BY seq DESC
        """,
        *conv_ids,
    )
    metas_by_conv: dict[str, list[Any]] = {}
    for mr in meta_rows:
        metas_by_conv.setdefault(mr["conversation_id"], []).append(mr["metadata_json"])

    # 对仍为默认“新对话”的历史会话，自动从首条用户消息推导可读标题
    untitled_ids = [r["id"] for r in rows if not (r["title"] or "").strip() or r["title"] == "新对话"]
    first_user_by_conv: dict[str, str] = {}
    if untitled_ids:
        up = ",".join("?" for _ in untitled_ids)
        user_rows = await conn.fetch(
            f"""
            SELECT conversation_id, content
            FROM messages
            WHERE conversation_id IN ({up})
              AND role = 'user'
            ORDER BY seq ASC
            """,
            *untitled_ids,
        )
        for ur in user_rows:
            cid = ur["conversation_id"]
            if cid not in first_user_by_conv and ur["content"]:
                first_user_by_conv[cid] = str(ur["content"])

    result: list[dict[str, Any]] = []
    for row in rows:
        ws = parse_jsonb(row.get("workspace_state_json")) or {}
        layer_count, layer_tags = _extract_layer_summary(ws, metas_by_conv.get(row["id"], []))
        result.append(
            {
                "id": row["id"],
                "title": _fallback_title(row["title"], first_user_by_conv.get(row["id"])),
                "scenario_id": row["scenario_id"],
                "model_name": row["model_name"],
                "message_count": int(row["message_count"] or 0),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "workspace_state": ws,
                "layer_count": layer_count,
                "layer_tags": layer_tags,
            }
        )
    return result


async def update_conversation_title(
    conn,
    *,
    conversation_id: str,
    user_id: str,
    title: str,
) -> bool:
    result = await conn.execute(
        """
        UPDATE conversations
        SET title = ?, updated_at = ?
        WHERE id = ? AND created_by_user_id = ?
        """,
        title,
        utc_now_iso(),
        conversation_id,
        user_id,
    )
    return result.endswith(" 1")


async def update_conversation_workspace_state(
    conn,
    *,
    conversation_id: str,
    user_id: str,
    workspace_state: dict[str, Any],
) -> bool:
    row = await conn.fetchrow(
        """
        SELECT workspace_state_json
        FROM conversations
        WHERE id = ? AND created_by_user_id = ?
        """,
        conversation_id,
        user_id,
    )
    if row is None:
        return False
    existing = parse_jsonb(row.get("workspace_state_json")) or {}
    merged = {**existing, **sanitize_json(workspace_state)}
    result = await conn.execute(
        """
        UPDATE conversations
        SET workspace_state_json = ?, updated_at = ?
        WHERE id = ? AND created_by_user_id = ?
        """,
        json.dumps(merged, ensure_ascii=False),
        utc_now_iso(),
        conversation_id,
        user_id,
    )
    return result.endswith(" 1")


async def delete_conversation(conn, *, conversation_id: str, user_id: str) -> bool:
    result = await conn.execute(
        "DELETE FROM conversations WHERE id = ? AND created_by_user_id = ?",
        conversation_id,
        user_id,
    )
    return result.endswith(" 1")


async def touch_conversation(conn, conversation_id: str) -> None:
    await conn.execute(
        "UPDATE conversations SET updated_at = ? WHERE id = ?",
        utc_now_iso(),
        conversation_id,
    )
