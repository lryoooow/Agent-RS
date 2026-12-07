from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from app.core.paths import sqlite_db_path
from app.core.settings import get_settings
from app.db.sqlite_pool import SQLitePool

logger = logging.getLogger(__name__)

_pool: SQLitePool | None = None
_pool_initialized = False
_pool_state_lock: asyncio.Lock | None = None
_pool_state_lock_loop: asyncio.AbstractEventLoop | None = None


def _get_pool_state_lock() -> asyncio.Lock:
    global _pool_state_lock, _pool_state_lock_loop
    loop = asyncio.get_running_loop()
    if _pool_state_lock is None or _pool_state_lock_loop is not loop:
        _pool_state_lock = asyncio.Lock()
        _pool_state_lock_loop = loop
    return _pool_state_lock


async def init_db_pool() -> None:
    async with _get_pool_state_lock():
        await _init_db_pool_locked()


async def _init_db_pool_locked() -> None:
    global _pool, _pool_initialized
    settings = get_settings()

    if not settings.database_enabled:
        _pool = None
        _pool_initialized = True
        return

    if _pool is not None or _pool_initialized:
        return

    db_file = sqlite_db_path(create_parent=True)
    pool = SQLitePool(db_file)
    try:
        await pool.open()
    except Exception as exc:
        await pool.close()
        _pool = None
        _pool_initialized = False
        raise RuntimeError(
            f"本地 SQLite 数据库初始化失败（{db_file}）：{exc}"
        ) from exc

    _pool = pool
    _pool_initialized = True
    logger.info("Local SQLite database ready at %s (WAL + FTS5).", db_file)


async def close_db_pool() -> None:
    global _pool, _pool_initialized
    async with _get_pool_state_lock():
        pool = _pool
        _pool = None
        _pool_initialized = False
        if pool is not None:
            await pool.close()


async def reload_db_pool() -> SQLitePool | None:
    """Close current SQLite pool cleanly (with WAL checkpoint) and reopen at current storage_root."""
    async with _get_pool_state_lock():
        global _pool, _pool_initialized
        old = _pool
        _pool = None
        _pool_initialized = False
        if old is not None:
            await old.close()
        await _init_db_pool_locked()
        return _pool


def get_active_db_path() -> Path | None:
    return _pool.db_path if _pool is not None else None


async def get_db_pool() -> Any | None:
    if _pool is None and not _pool_initialized:
        await init_db_pool()
    return _pool


async def fetch_optional_pool() -> Any | None:
    try:
        return await get_db_pool()
    except Exception:
        logger.exception("Failed to fetch local SQLite database pool.")
        return None
