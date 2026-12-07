from __future__ import annotations

import json
import logging
import os
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.auth.security import is_secure_auth_secret
from app.core.settings import get_settings
from app.db.pool import fetch_optional_pool
from app.db.repositories._sqlite.utils import utc_now_iso
from app.mcp.types import MCPServerSpec


logger = logging.getLogger(__name__)


def _cipher() -> AESGCM:
    secret = get_settings().auth_secret_key
    if not is_secure_auth_secret(secret):
        raise ValueError("外部服务凭据需要已配置的平台加密密钥")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"agent-rs/mcp-credentials/v1").derive(secret.encode())
    return AESGCM(key)


class RegistryConflictError(RuntimeError):
    pass


class MCPServerRepository:
    async def pool(self):
        pool = await fetch_optional_pool()
        if pool is None:
            raise RuntimeError("MCP 服务持久化需要本地 SQLite 数据库就绪")
        return pool

    async def revisions(self):
        return {
            row["slug"]: row["updated_at"]
            for row in await (await self.pool()).fetch("SELECT slug, updated_at FROM mcp_servers")
        }

    async def list(self) -> list[MCPServerSpec]:
        rows = await (await self.pool()).fetch("SELECT * FROM mcp_servers ORDER BY slug")
        specs = []
        for row in rows:
            encrypted = row["auth_header_encrypted"]
            try:
                token = _cipher().decrypt(encrypted[:12], encrypted[12:], row["slug"].encode()).decode() if encrypted else None
            except Exception:
                logger.warning("Failed to decrypt MCP server credentials for slug=%s; skipping", row["slug"])
                continue
            specs.append(
                MCPServerSpec(
                    slug=row["slug"],
                    name=row["name"],
                    endpoint_url=row["endpoint_url"],
                    enabled=bool(row["enabled"]),
                    timeout_seconds=float(row["timeout_seconds"]),
                    auth_bearer_token=token,
                )
            )
        return specs

    async def save(self, spec: MCPServerSpec, tools: list, status: str, *, create: bool, expected_revision=None):
        secret = spec.auth_bearer_token
        encrypted = None
        if create and secret:
            nonce = os.urandom(12)
            encrypted = nonce + _cipher().encrypt(nonce, secret.get_secret_value().encode(), spec.slug.encode())
        pool = await self.pool()
        now = utc_now_iso()
        if create:
            return await pool.fetchval(
                """
                INSERT INTO mcp_servers (
                  slug, name, transport, endpoint_url, auth_header_encrypted, enabled,
                  tool_prefix, timeout_seconds, allowed_domains, last_health_status,
                  cached_tools_json, created_at, updated_at
                )
                VALUES (?, ?, 'streamable_http', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (slug) DO NOTHING
                RETURNING updated_at
                """,
                spec.slug,
                spec.name,
                spec.endpoint_url,
                encrypted,
                1 if spec.enabled else 0,
                f"ext_{spec.slug}__",
                spec.timeout_seconds,
                json.dumps([urlsplit(spec.endpoint_url).hostname], ensure_ascii=False),
                status,
                json.dumps(tools, ensure_ascii=False),
                now,
                now,
            )
        else:
            changed = await pool.fetchval(
                """
                UPDATE mcp_servers
                SET enabled = ?, last_health_status = ?, cached_tools_json = ?, updated_at = ?
                WHERE slug = ? AND (? IS NULL OR updated_at = ?)
                RETURNING updated_at
                """,
                1 if spec.enabled else 0,
                status,
                json.dumps(tools, ensure_ascii=False),
                now,
                spec.slug,
                expected_revision,
                expected_revision,
            )
            if changed is None:
                raise RegistryConflictError("服务记录已在其他进程更改，请刷新后重试")
            return changed

    async def delete(self, slug: str):
        await (await self.pool()).execute("DELETE FROM mcp_servers WHERE slug = ?", slug)
