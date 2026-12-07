from __future__ import annotations

import json
from typing import Any
import uuid

from app.db.repositories._sqlite.utils import utc_now_iso
from app.db.sanitize import parse_jsonb, sanitize_json, sanitize_text


async def create_tool_job(
    conn,
    *,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    imagery_id: str | None = None,
    user_id: str | None = None,
    conversation_id: str | None = None,
    max_attempts: int = 3,
    job_id: str | None = None,
) -> str:
    jid = job_id or str(uuid.uuid4())
    now = utc_now_iso()
    await conn.execute(
        """
        INSERT INTO tool_jobs (
          id, tool_name, arguments, imagery_id, user_id, conversation_id, max_attempts, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        jid,
        sanitize_text(tool_name),
        json.dumps(sanitize_json(arguments or {}), ensure_ascii=False),
        sanitize_text(imagery_id) if imagery_id else None,
        user_id,
        conversation_id,
        max_attempts,
        now,
        now,
    )
    return jid


async def mark_job_running(conn, *, job_id: str) -> None:
    now = utc_now_iso()
    await conn.execute(
        """
        UPDATE tool_jobs
        SET status = 'running',
            attempts = attempts + 1,
            heartbeat_at = ?,
            updated_at = ?
        WHERE id = ? AND status = 'pending'
        """,
        now,
        now,
        job_id,
    )


async def mark_job_complete(
    conn,
    *,
    job_id: str,
    result: dict[str, Any] | None = None,
    expected_attempt: int | None = None,
) -> None:
    await conn.execute(
        """
        UPDATE tool_jobs
        SET status = 'complete',
            result = ?,
            error_code = NULL,
            error_message = NULL,
            updated_at = ?
        WHERE id = ? AND status IN ('pending', 'running')
          AND (? IS NULL OR attempts = ?)
        """,
        json.dumps(sanitize_json(result or {}), ensure_ascii=False),
        utc_now_iso(),
        job_id,
        expected_attempt,
        expected_attempt,
    )


async def mark_job_failed(
    conn,
    *,
    job_id: str,
    error_code: str | None = None,
    error_message: str | None = None,
    expected_attempt: int | None = None,
) -> None:
    await conn.execute(
        """
        UPDATE tool_jobs
        SET status = 'failed',
            error_code = ?,
            error_message = ?,
            updated_at = ?
        WHERE id = ? AND status IN ('pending', 'running')
          AND (? IS NULL OR attempts = ?)
        """,
        sanitize_text(error_code) if error_code else None,
        sanitize_text(error_message) if error_message else None,
        utc_now_iso(),
        job_id,
        expected_attempt,
        expected_attempt,
    )


async def heartbeat_job(conn, *, job_id: str, expected_attempt: int | None = None) -> None:
    now = utc_now_iso()
    await conn.execute(
        """
        UPDATE tool_jobs
        SET heartbeat_at = ?, updated_at = ?
        WHERE id = ? AND status = 'running'
          AND (? IS NULL OR attempts = ?)
        """,
        now,
        now,
        job_id,
        expected_attempt,
        expected_attempt,
    )


async def mark_job_interrupted(
    conn,
    *,
    job_id: str,
    outcome_unknown: bool,
    expected_attempt: int | None = None,
) -> None:
    await conn.execute(
        """
        UPDATE tool_jobs
        SET status = ?, error_code = ?, error_message = ?, updated_at = ?
        WHERE id = ? AND status IN ('pending', 'running')
          AND (? IS NULL OR attempts = ?)
        """,
        "outcome_unknown" if outcome_unknown else "cancelled",
        "tool_outcome_unknown" if outcome_unknown else "tool_cancelled",
        "Execution was interrupted after the runner started; completion is unconfirmed."
        if outcome_unknown
        else "Execution was cancelled before the runner started.",
        utc_now_iso(),
        job_id,
        expected_attempt,
        expected_attempt,
    )


async def requeue_job(conn, *, job_id: str, backoff_seconds: float, expected_attempt: int) -> None:
    now = utc_now_iso()
    next_hb = utc_now_iso(offset_seconds=backoff_seconds)
    await conn.execute(
        """
        UPDATE tool_jobs
        SET status = 'pending',
            heartbeat_at = ?,
            updated_at = ?
        WHERE id = ? AND status = 'running' AND attempts = ?
        """,
        next_hb,
        now,
        job_id,
        expected_attempt,
    )


async def claim_stale_job(conn, *, stale_after_seconds: int) -> dict[str, Any] | None:
    now = utc_now_iso()
    stale_cutoff = utc_now_iso(offset_seconds=-float(stale_after_seconds))
    async with conn.transaction():
        candidate = await conn.fetchrow(
            """
            SELECT id, status AS previous_status, tool_name, arguments, imagery_id,
                   user_id, conversation_id, attempts, max_attempts
            FROM tool_jobs
            WHERE attempts < max_attempts
              AND (
                (status = 'pending' AND (heartbeat_at IS NULL OR heartbeat_at < ?))
                OR (status = 'running' AND (heartbeat_at IS NULL OR heartbeat_at < ?))
              )
            ORDER BY created_at ASC
            LIMIT 1
            """,
            now,
            stale_cutoff,
        )
        if candidate is None:
            return None
        new_attempts = int(candidate["attempts"]) + 1
        updated = await conn.execute(
            """
            UPDATE tool_jobs
            SET status = 'running',
                attempts = ?,
                heartbeat_at = ?,
                updated_at = ?
            WHERE id = ? AND attempts = ?
            """,
            new_attempts,
            now,
            now,
            candidate["id"],
            candidate["attempts"],
        )
        if not updated.endswith(" 1"):
            return None
        data = dict(candidate)
        data["attempts"] = new_attempts
        data["arguments"] = parse_jsonb(data.get("arguments")) or {}
        return data


async def finalize_exhausted_jobs(conn, *, stale_after_seconds: int) -> None:
    now = utc_now_iso()
    stale_cutoff = utc_now_iso(offset_seconds=-float(stale_after_seconds))
    await conn.execute(
        """
        UPDATE tool_jobs
        SET status = 'outcome_unknown',
            error_code = 'tool_recovery_exhausted',
            error_message = 'Recovery limit reached with no confirmed result.',
            updated_at = ?
        WHERE status IN ('pending', 'running')
          AND attempts >= max_attempts
          AND (heartbeat_at IS NULL OR heartbeat_at < ?)
        """,
        now,
        stale_cutoff,
    )


async def get_tool_job(conn, *, job_id: str, user_id: str | None = None) -> dict[str, Any] | None:
    if user_id:
        row = await conn.fetchrow(
            """
            SELECT id, status, tool_name, arguments, imagery_id, user_id, conversation_id,
                   result, error_code, error_message, attempts, max_attempts,
                   heartbeat_at, created_at, updated_at
            FROM tool_jobs
            WHERE id = ? AND user_id = ?
            """,
            job_id,
            user_id,
        )
    else:
        row = await conn.fetchrow(
            """
            SELECT id, status, tool_name, arguments, imagery_id, user_id, conversation_id,
                   result, error_code, error_message, attempts, max_attempts,
                   heartbeat_at, created_at, updated_at
            FROM tool_jobs
            WHERE id = ?
            """,
            job_id,
        )
    if row is None:
        return None
    data = dict(row)
    data["arguments"] = parse_jsonb(data.get("arguments")) or {}
    data["result"] = parse_jsonb(data.get("result"))
    return data
