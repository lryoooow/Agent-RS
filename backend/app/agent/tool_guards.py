from __future__ import annotations

from typing import Any

from app.agent.imagery_access import user_owns_imagery
from app.agent.tool_registry import get_tool
from app.db.pool import fetch_optional_pool
from app.db.repositories.document import get_document


async def validate_tool_access(
    tool_name: str,
    arguments: dict[str, Any],
    user_id: str | None,
    *,
    tool: Any | None = None,
) -> str | None:
    if tool is None:
        tool = get_tool(tool_name)
    if tool_name.startswith("ext_") and not user_id:
        return "owner_required"
    if tool is None:
        return "tool_unavailable"
    if tool.resource_kind == "document":
        if not user_id:
            return "owner_required"
        document_id = str(arguments.get("document_id") or "")
        pool = await fetch_optional_pool()
        if pool is None:
            return "document_not_found_or_forbidden"
        try:
            async with pool.acquire() as conn:
                document = await get_document(
                    conn,
                    document_id=document_id,
                    user_id=user_id,
                )
        except Exception:
            return "document_not_found_or_forbidden"
        return None if document is not None else "document_not_found_or_forbidden"
    imagery_id = str(arguments.get("imagery_id") or "")
    requires_imagery_owner = tool.resource_kind == "imagery" or (
        tool_name == "spatial_overlay_assets" and bool(imagery_id)
    )
    if not requires_imagery_owner:
        return None
    if not user_id:
        return "owner_required"
    if not await user_owns_imagery(imagery_id, user_id):
        return "imagery_not_found_or_forbidden"
    return None
