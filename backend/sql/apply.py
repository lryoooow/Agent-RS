from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.settings import get_settings
from app.db.pool import close_db_pool, get_db_pool, init_db_pool

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_MIGRATION_NAME = re.compile(r"^(\d{4})_.+\.sql$")
_VECTOR_TYPE_RE = re.compile(r"^vector\((\d+)\)$")
_MIGRATION_LOCK_SQL = "SELECT pg_advisory_lock(hashtext('agent-rs-schema-migrations'))"
_MIGRATION_UNLOCK_SQL = "SELECT pg_advisory_unlock(hashtext('agent-rs-schema-migrations'))"
_EMBEDDING_MIGRATIONS = frozenset({"0000_base_schema.sql", "0001_messages_embedding.sql"})
_EMBEDDING_TARGETS: tuple[tuple[str, str, str | None], ...] = (
    ("agent_rs", "messages", None),
    ("public", "document_chunks", "idx_document_chunks_embedding_hnsw"),
    ("public", "memories", "idx_memories_embedding_hnsw"),
)


def render_migration_sql(path: Path, sql: str, embedding_dimensions: int) -> str:
    """Adapt base vector(1536) DDL to the configured EMBEDDING_DIMENSIONS on fresh init."""
    if not isinstance(embedding_dimensions, int) or not (1 <= embedding_dimensions <= 4096):
        raise ValueError(f"非法的 EMBEDDING_DIMENSIONS：{embedding_dimensions}")
    if path.name in _EMBEDDING_MIGRATIONS and embedding_dimensions != 1536:
        return sql.replace("vector(1536)", f"vector({embedding_dimensions})")
    return sql


async def _ensure_embedding_dimensions(conn, target_dim: int, *, log=print) -> None:
    """Align empty vector columns to EMBEDDING_DIMENSIONS; fail fast on populated mismatch."""
    for schema, table, hnsw_index in _EMBEDDING_TARGETS:
        col_type = await conn.fetchval(
            """
            SELECT format_type(a.atttypid, a.atttypmod)
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = $1 AND c.relname = $2
              AND a.attname = 'embedding' AND NOT a.attisdropped
            """,
            schema,
            table,
        )
        if not col_type:
            continue
        match = _VECTOR_TYPE_RE.fullmatch(col_type)
        if match is None or int(match.group(1)) == target_dim:
            continue
        current_dim = int(match.group(1))
        fq = f"{schema}.{table}"
        populated = await conn.fetchval(f"SELECT EXISTS (SELECT 1 FROM {fq} WHERE embedding IS NOT NULL)")
        if populated:
            raise RuntimeError(
                f"向量列 {fq}.embedding 当前维度为 {current_dim}，与配置 EMBEDDING_DIMENSIONS={target_dim} "
                "不一致且表内已有向量数据；请先重建或迁移向量后再启动。"
            )
        async with conn.transaction():
            if hnsw_index:
                await conn.execute(f"DROP INDEX IF EXISTS {schema}.{hnsw_index}")
            await conn.execute(f"ALTER TABLE {fq} ALTER COLUMN embedding TYPE vector({target_dim})")
            if hnsw_index:
                await conn.execute(
                    f"CREATE INDEX IF NOT EXISTS {hnsw_index} ON {fq} "
                    "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
                )
        if log is not None:
            log(f"aligned {fq}.embedding: vector({current_dim}) -> vector({target_dim})")


def migration_paths(directory: Path = MIGRATIONS_DIR) -> list[Path]:
    """Return a complete, uniquely numbered migration sequence.

    A skipped or duplicate number is treated as a packaging error before any SQL
    is executed. Reserved numbers must therefore have an explicit no-op migration,
    making an intentional gap auditable instead of indistinguishable from loss.
    """
    paths = sorted(directory.glob("*.sql"))
    if not paths:
        raise RuntimeError(f"没有找到数据库迁移文件：{directory}")

    numbers: list[int] = []
    for path in paths:
        match = _MIGRATION_NAME.fullmatch(path.name)
        if match is None:
            raise RuntimeError(f"迁移文件名不符合 NNNN_name.sql 约定：{path.name}")
        numbers.append(int(match.group(1)))
    if len(numbers) != len(set(numbers)):
        raise RuntimeError("数据库迁移版本号重复。")
    expected = list(range(numbers[0], numbers[-1] + 1))
    if numbers != expected:
        missing = sorted(set(expected) - set(numbers))
        rendered = ", ".join(f"{number:04d}" for number in missing)
        raise RuntimeError(f"数据库迁移版本不连续，缺少：{rendered}")
    return paths


async def run_migrations(conn, *, log=print) -> list[str]:
    """Apply all migrations once, serialized across concurrent app instances."""
    paths = migration_paths()
    await conn.execute(_MIGRATION_LOCK_SQL)
    try:
        return await _run_migrations_locked(conn, paths=paths, log=log)
    finally:
        await conn.execute(_MIGRATION_UNLOCK_SQL)


async def _run_migrations_locked(conn, *, paths: list[Path], log=print) -> list[str]:
    # Compatibility path for databases created before the Agent-RS rename.
    old_exists = await conn.fetchval(
        "SELECT 1 FROM information_schema.schemata WHERE schema_name = 'chatbot'"
    )
    new_exists = await conn.fetchval(
        "SELECT 1 FROM information_schema.schemata WHERE schema_name = 'agent_rs'"
    )
    if old_exists and not new_exists:
        await conn.execute("ALTER SCHEMA chatbot RENAME TO agent_rs")
    await conn.execute("CREATE SCHEMA IF NOT EXISTS agent_rs")
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_rs.schema_migrations (
          version TEXT PRIMARY KEY,
          applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    rows = await conn.fetch("SELECT version FROM agent_rs.schema_migrations")
    applied = {row["version"] for row in rows}

    target_dim = get_settings().embedding_dimensions
    newly_applied: list[str] = []
    for path in paths:
        version = path.stem
        if version in applied:
            continue
        sql = render_migration_sql(path, path.read_text(encoding="utf-8"), target_dim)
        async with conn.transaction():
            await conn.execute(sql)
            await conn.execute(
                "INSERT INTO agent_rs.schema_migrations (version) VALUES ($1)",
                version,
            )
        newly_applied.append(version)
        if log is not None:
            log(f"applied {version}")
    await _ensure_embedding_dimensions(conn, target_dim, log=log)
    return newly_applied


async def apply_migrations() -> None:
    await init_db_pool()
    pool = await get_db_pool()
    if pool is None:
        raise RuntimeError("Database is disabled or DATABASE_URL is not configured.")

    async with pool.acquire() as conn:
        await run_migrations(conn)

    await close_db_pool()


def main() -> None:
    asyncio.run(apply_migrations())


if __name__ == "__main__":
    main()
