from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from app.db.repositories._sqlite.utils import utc_now_iso


def _bool_user(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    if "email_verified" in out:
        out["email_verified"] = bool(out["email_verified"])
    if "is_active" in out:
        out["is_active"] = bool(out["is_active"])
    return out


async def find_user_by_email(conn, *, email: str) -> dict[str, Any] | None:
    row = await conn.fetchrow(
        """
        SELECT id, email, password_hash, name, email_verified, is_active, created_at
        FROM users
        WHERE lower(email) = lower(?)
        """,
        email,
    )
    return _bool_user(row)


async def get_user_by_id(conn, *, user_id: str) -> dict[str, Any] | None:
    row = await conn.fetchrow(
        """
        SELECT id, email, name, email_verified, is_active, created_at
        FROM users
        WHERE id = ?
        """,
        user_id,
    )
    return _bool_user(row)


async def lock_user_for_login(conn, *, user_id: str) -> dict[str, Any] | None:
    row = await conn.fetchrow(
        """
        SELECT id, email, password_hash, name, email_verified, is_active, created_at
        FROM users
        WHERE id = ? AND is_active = 1
        """,
        user_id,
    )
    return _bool_user(row)


async def create_user(conn, *, email: str, password_hash: str, name: str) -> dict[str, Any]:
    user_id = str(uuid.uuid4())
    now = utc_now_iso()
    row = await conn.fetchrow(
        """
        INSERT INTO users (
          id, email, password_hash, name, email_verified, is_active, created_at, updated_at
        )
        VALUES (?, lower(?), ?, ?, 0, 1, ?, ?)
        RETURNING id, email, name, email_verified, is_active, created_at
        """,
        user_id,
        email,
        password_hash,
        name,
        now,
        now,
    )
    return _bool_user(row) or {}


async def create_session(
    conn,
    *,
    user_id: str,
    token_hash: str,
    days: int,
) -> dict[str, Any]:
    session_id = str(uuid.uuid4())
    now = utc_now_iso()
    expires_at = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    row = await conn.fetchrow(
        """
        INSERT INTO sessions (id, user_id, token_hash, expires_at, created_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?, ?)
        RETURNING id, user_id, token_hash, expires_at, created_at, last_seen_at
        """,
        session_id,
        user_id,
        token_hash,
        expires_at,
        now,
        now,
    )
    return dict(row) if row else {}


async def ensure_workspace_membership(
    conn,
    *,
    workspace_id: str,
    user_id: str,
    role: str = "member",
) -> None:
    await conn.execute(
        """
        INSERT OR IGNORE INTO memberships (id, workspace_id, user_id, role, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        str(uuid.uuid4()),
        workspace_id,
        user_id,
        role,
        utc_now_iso(),
    )


async def find_user_by_session(conn, *, token_hash: str) -> dict[str, Any] | None:
    now = utc_now_iso()
    row = await conn.fetchrow(
        """
        SELECT u.id, u.email, u.name, u.email_verified, u.is_active, u.created_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ?
          AND s.expires_at > ?
          AND u.is_active = 1
        """,
        token_hash,
        now,
    )
    if row is None:
        return None
    await conn.execute(
        "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?",
        now,
        token_hash,
    )
    return _bool_user(row)


async def delete_session(conn, *, token_hash: str) -> bool:
    result = await conn.execute("DELETE FROM sessions WHERE token_hash = ?", token_hash)
    return result.endswith(" 1")


async def prune_expired_sessions(conn) -> int:
    result = await conn.execute("DELETE FROM sessions WHERE expires_at <= ?", utc_now_iso())
    return int(result.rsplit(" ", 1)[-1])


async def list_users(conn, *, limit: int = 200) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        """
        SELECT id, email, name, email_verified, is_active, created_at
        FROM users
        ORDER BY created_at DESC
        LIMIT ?
        """,
        limit,
    )
    return [_bool_user(row) for row in rows if row is not None]


async def set_user_active(conn, *, user_id: str, is_active: bool) -> bool:
    result = await conn.execute(
        """
        UPDATE users
        SET is_active = ?, updated_at = ?
        WHERE id = ?
        """,
        1 if is_active else 0,
        utc_now_iso(),
        user_id,
    )
    return result.endswith(" 1")


async def update_user_password_hash(conn, *, user_id: str, password_hash: str) -> None:
    await conn.execute(
        """
        UPDATE users
        SET password_hash = ?, updated_at = ?
        WHERE id = ?
        """,
        password_hash,
        utc_now_iso(),
        user_id,
    )


async def limit_user_sessions(conn, *, user_id: str, keep: int) -> int:
    result = await conn.execute(
        """
        DELETE FROM sessions
        WHERE id IN (
          SELECT id
          FROM sessions
          WHERE user_id = ?
          ORDER BY created_at DESC, id DESC
          LIMIT -1 OFFSET ?
        )
        """,
        user_id,
        max(1, keep),
    )
    return int(result.rsplit(" ", 1)[-1])
