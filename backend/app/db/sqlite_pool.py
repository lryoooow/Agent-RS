"""Local async SQLite connection pool (WAL + FTS5 + numpy vector recall).

Zero external dependencies beyond Python's stdlib ``sqlite3``; exposes the same
``async with pool.acquire() as conn:`` / ``fetch`` / ``fetchrow`` / ``fetchval``
/ ``execute`` / ``executemany`` / ``transaction()`` ergonomics used across the
Agent-RS backend, and guarantees clean ``WAL checkpoint`` + handle closure on
shutdown or live storage-path migration on Windows.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import sqlite3
import threading
from typing import Any, Iterable, Sequence

logger = logging.getLogger(__name__)

_SCHEMA_PATH = Path(__file__).resolve().parent / "sqlite_schema.sql"


class SQLiteUniqueViolationError(sqlite3.IntegrityError):
    """Raised when a UNIQUE or PRIMARY KEY constraint fails in SQLite."""


def _dict_factory(cursor: sqlite3.Cursor, row: tuple[Any, ...]) -> dict[str, Any]:
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


def _normalize_param(value: Any) -> Any:
    if isinstance(value, bool):
        return 1 if value else 0
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat) and not isinstance(value, (str, bytes, bytearray)):
        return isoformat()
    return value


def _normalize_params(params: Sequence[Any]) -> tuple[Any, ...]:
    return tuple(_normalize_param(v) for v in params)


def _format_status(sql: str, rowcount: int) -> str:
    verb = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else "OK"
    if verb in {"INSERT", "UPDATE", "DELETE"}:
        return f"{verb} {max(0, rowcount)}"
    return verb


def _wrap_integrity_error(exc: sqlite3.IntegrityError) -> sqlite3.IntegrityError:
    msg = str(exc).lower()
    if "unique" in msg or "primary key" in msg:
        return SQLiteUniqueViolationError(*exc.args)
    return exc


class SQLiteConnection:
    """Async facade over a shared WAL SQLite connection serialized by an RLock."""

    def __init__(self, raw: sqlite3.Connection, lock: threading.RLock) -> None:
        self._raw = raw
        self._lock = lock
        self._tx_depth = 0

    def _run_sync(self, fn):
        with self._lock:
            return fn()

    async def execute(self, sql: str, *params: Any) -> str:
        norm = _normalize_params(params)

        def _op() -> str:
            try:
                cur = self._raw.execute(sql, norm)
                if self._tx_depth == 0:
                    self._raw.commit()
                return _format_status(sql, cur.rowcount)
            except sqlite3.IntegrityError as exc:
                if self._tx_depth == 0:
                    self._raw.rollback()
                raise _wrap_integrity_error(exc) from exc

        return await asyncio.to_thread(self._run_sync, _op)

    async def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any]]) -> str:
        rows = [_normalize_params(p) for p in seq_of_params]
        if not rows:
            return _format_status(sql, 0)

        def _op() -> str:
            try:
                cur = self._raw.executemany(sql, rows)
                if self._tx_depth == 0:
                    self._raw.commit()
                return _format_status(sql, cur.rowcount)
            except sqlite3.IntegrityError as exc:
                if self._tx_depth == 0:
                    self._raw.rollback()
                raise _wrap_integrity_error(exc) from exc

        return await asyncio.to_thread(self._run_sync, _op)

    async def executescript(self, script: str) -> None:
        def _op() -> None:
            self._raw.executescript(script)
            if self._tx_depth == 0:
                self._raw.commit()

        await asyncio.to_thread(self._run_sync, _op)

    async def fetch(self, sql: str, *params: Any) -> list[dict[str, Any]]:
        norm = _normalize_params(params)

        def _op() -> list[dict[str, Any]]:
            try:
                cur = self._raw.execute(sql, norm)
                rows = cur.fetchall()
                if self._tx_depth == 0 and sql.lstrip()[:6].upper() in {"INSERT", "UPDATE", "DELETE"}:
                    self._raw.commit()
                return rows
            except sqlite3.IntegrityError as exc:
                if self._tx_depth == 0:
                    self._raw.rollback()
                raise _wrap_integrity_error(exc) from exc

        return await asyncio.to_thread(self._run_sync, _op)

    async def fetchrow(self, sql: str, *params: Any) -> dict[str, Any] | None:
        norm = _normalize_params(params)

        def _op() -> dict[str, Any] | None:
            try:
                cur = self._raw.execute(sql, norm)
                row = cur.fetchone()
                if self._tx_depth == 0 and sql.lstrip()[:6].upper() in {"INSERT", "UPDATE", "DELETE"}:
                    self._raw.commit()
                return row
            except sqlite3.IntegrityError as exc:
                if self._tx_depth == 0:
                    self._raw.rollback()
                raise _wrap_integrity_error(exc) from exc

        return await asyncio.to_thread(self._run_sync, _op)

    async def fetchval(self, sql: str, *params: Any) -> Any:
        row = await self.fetchrow(sql, *params)
        if row is None:
            return None
        return next(iter(row.values()))

    @asynccontextmanager
    async def transaction(self):
        savepoint = f"sp_{self._tx_depth + 1}"

        def _begin() -> None:
            if self._tx_depth == 0:
                self._raw.execute("BEGIN IMMEDIATE")
            else:
                self._raw.execute(f"SAVEPOINT {savepoint}")
            self._tx_depth += 1

        def _commit() -> None:
            self._tx_depth = max(0, self._tx_depth - 1)
            if self._tx_depth == 0:
                self._raw.commit()
            else:
                self._raw.execute(f"RELEASE SAVEPOINT {savepoint}")

        def _rollback() -> None:
            self._tx_depth = max(0, self._tx_depth - 1)
            if self._tx_depth == 0:
                self._raw.rollback()
            else:
                self._raw.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                self._raw.execute(f"RELEASE SAVEPOINT {savepoint}")

        await asyncio.to_thread(self._run_sync, _begin)
        try:
            yield self
        except BaseException:
            await asyncio.to_thread(self._run_sync, _rollback)
            raise
        else:
            await asyncio.to_thread(self._run_sync, _commit)


class SQLitePool:
    """Process-local SQLite pool with WAL mode and thread-safe async facade."""

    backend = "sqlite"

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._raw: sqlite3.Connection | None = None
        self._conn: SQLiteConnection | None = None
        self._closed = False

    def open_sync(self) -> None:
        with self._lock:
            if self._raw is not None:
                return
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=30.0,
                isolation_level=None,  # explicit autocommit / BEGIN IMMEDIATE control
                check_same_thread=False,
            )
            conn.row_factory = _dict_factory
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 10000;")
            conn.execute("PRAGMA cache_size = -64000;")
            conn.execute("PRAGMA temp_store = MEMORY;")
            self._raw = conn
            self._conn = SQLiteConnection(conn, self._lock)
            self._closed = False

    async def open(self) -> None:
        await asyncio.to_thread(self.open_sync)
        await self.ensure_schema()

    async def ensure_schema(self) -> None:
        schema_sql = _SCHEMA_PATH.read_text(encoding="utf-8")

        def _apply() -> None:
            with self._lock:
                assert self._raw is not None
                # executescript issues implicit COMMIT before running DDL
                self._raw.executescript(schema_sql)
                # Forward-compatible column checks for existing SQLite files
                cols = {
                    row["name"]
                    for row in self._raw.execute("PRAGMA table_info(conversations)").fetchall()
                }
                if "workspace_state_json" not in cols:
                    self._raw.execute(
                        "ALTER TABLE conversations ADD COLUMN workspace_state_json TEXT NOT NULL DEFAULT '{}'"
                    )
                self._raw.execute(
                    "INSERT OR IGNORE INTO schema_migrations(version) VALUES (?)",
                    ("sqlite_v1_initial",),
                )
                self._raw.commit()

        await asyncio.to_thread(_apply)

    @asynccontextmanager
    async def acquire(self):
        if self._closed or self._conn is None:
            raise RuntimeError("SQLite connection pool is not open.")
        yield self._conn

    # Convenience direct methods matching asyncpg.Pool (used by mcp_servers.py etc.)
    async def fetch(self, sql: str, *params: Any) -> list[dict[str, Any]]:
        async with self.acquire() as conn:
            return await conn.fetch(sql, *params)

    async def fetchrow(self, sql: str, *params: Any) -> dict[str, Any] | None:
        async with self.acquire() as conn:
            return await conn.fetchrow(sql, *params)

    async def fetchval(self, sql: str, *params: Any) -> Any:
        async with self.acquire() as conn:
            return await conn.fetchval(sql, *params)

    async def execute(self, sql: str, *params: Any) -> str:
        async with self.acquire() as conn:
            return await conn.execute(sql, *params)

    async def checkpoint(self) -> None:
        def _op() -> None:
            with self._lock:
                if self._raw is not None:
                    self._raw.execute("PRAGMA wal_checkpoint(TRUNCATE);")

        await asyncio.to_thread(_op)

    async def close(self) -> None:
        def _op() -> None:
            with self._lock:
                self._closed = True
                raw = self._raw
                self._raw = None
                self._conn = None
                if raw is not None:
                    try:
                        raw.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    except sqlite3.Error:
                        logger.debug("WAL checkpoint during close skipped", exc_info=True)
                    raw.close()

        await asyncio.to_thread(_op)
