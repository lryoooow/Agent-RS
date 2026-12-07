from __future__ import annotations

import uuid

from app.core.settings import Settings
from app.db.repositories._sqlite.utils import utc_now_iso


async def ensure_default_identity(conn, settings: Settings) -> tuple[str, str]:
    ready = await conn.fetchval(
        """
        SELECT EXISTS(
          SELECT 1
          FROM users u
          JOIN memberships m ON m.user_id = u.id
          JOIN workspaces w ON w.id = m.workspace_id
          WHERE u.id = ? AND lower(u.email) = lower(?) AND w.id = ? AND w.slug = ? AND w.owner_user_id = u.id
        )
        """,
        settings.default_user_id,
        settings.default_user_email,
        settings.default_workspace_id,
        settings.default_workspace_slug,
    )
    if ready:
        return settings.default_user_id, settings.default_workspace_id

    now = utc_now_iso()
    await conn.execute(
        """
        INSERT OR IGNORE INTO users (
          id, email, password_hash, name, email_verified, is_active, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, 1, 1, ?, ?)
        """,
        settings.default_user_id,
        settings.default_user_email,
        "disabled",
        settings.default_user_name,
        now,
        now,
    )
    user_matches = await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM users WHERE id = ? AND lower(email) = lower(?))",
        settings.default_user_id,
        settings.default_user_email,
    )
    if not user_matches:
        raise RuntimeError("Default identity configuration conflicts with existing records.")

    await conn.execute(
        """
        INSERT OR IGNORE INTO workspaces (
          id, name, slug, owner_user_id, metadata_json, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, '{}', ?, ?)
        """,
        settings.default_workspace_id,
        settings.default_workspace_name,
        settings.default_workspace_slug,
        settings.default_user_id,
        now,
        now,
    )
    workspace_matches = await conn.fetchval(
        "SELECT EXISTS(SELECT 1 FROM workspaces WHERE id = ? AND slug = ? AND owner_user_id = ?)",
        settings.default_workspace_id,
        settings.default_workspace_slug,
        settings.default_user_id,
    )
    if not workspace_matches:
        raise RuntimeError("Default workspace configuration conflicts with existing records.")

    await conn.execute(
        """
        INSERT OR IGNORE INTO memberships (id, workspace_id, user_id, role, created_at)
        VALUES (?, ?, ?, 'owner', ?)
        """,
        str(uuid.uuid4()),
        settings.default_workspace_id,
        settings.default_user_id,
        now,
    )
    return settings.default_user_id, settings.default_workspace_id
