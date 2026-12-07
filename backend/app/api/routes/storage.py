"""Local storage path management API (GET stats, browse local folders, migrate & switch storage root)."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import subprocess
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import require_admin
from app.core.settings import get_settings

from app.core.paths import (
    copy_storage_data,
    imagery_root,
    list_local_directories,
    storage_root,
    storage_usage_stats,
    validate_storage_root,
    write_persisted_storage_root,
)
from app.db.pool import close_db_pool, fetch_optional_pool, reload_db_pool

logger = logging.getLogger(__name__)

async def _require_storage_manager() -> None:
    """Local single-user desktop mode (AUTH_ENABLED=false) allows storage management directly;
    multi-user deployments with AUTH_ENABLED=true restrict filesystem/storage routes to admins.
    """
    if get_settings().auth_required:
        await require_admin()


router = APIRouter(
    prefix="/storage",
    tags=["storage"],
    dependencies=[Depends(_require_storage_manager)],
)
_switch_lock = asyncio.Lock()


class StorageUpdateRequest(BaseModel):
    storage_root: str = Field(min_length=1, max_length=512)
    migrate_data: bool = True


class StorageUpdateResponse(BaseModel):
    storage_root: str
    db_path: str
    db_engine: str
    migrated: bool
    copied_files: int
    total_bytes: int
    disk_total_bytes: int
    disk_free_bytes: int
    breakdown: dict[str, int]
    is_c_drive: bool
    counts: dict[str, int]


async def _db_counts() -> dict[str, int]:
    local_imagery_dirs = 0
    try:
        img_dir = imagery_root(create=False)
        if img_dir.exists():
            local_imagery_dirs = sum(
                1 for d in img_dir.iterdir() if d.is_dir() and (d / "metadata.json").exists()
            )
    except OSError:
        local_imagery_dirs = 0

    pool = await fetch_optional_pool()
    if pool is None:
        return {"conversations": 0, "messages": 0, "imagery": local_imagery_dirs, "documents": 0, "memories": 0}
    try:
        async with pool.acquire() as conn:
            db_imagery = int(await conn.fetchval("SELECT COUNT(*) FROM imagery") or 0)
            return {
                "conversations": int(await conn.fetchval("SELECT COUNT(*) FROM conversations") or 0),
                "messages": int(await conn.fetchval("SELECT COUNT(*) FROM messages") or 0),
                "imagery": max(db_imagery, local_imagery_dirs),
                "documents": int(await conn.fetchval("SELECT COUNT(*) FROM documents") or 0),
                "memories": int(await conn.fetchval("SELECT COUNT(*) FROM memories") or 0),
            }
    except Exception:
        logger.debug("Failed to count SQLite rows for storage stats", exc_info=True)
        return {"conversations": 0, "messages": 0, "imagery": local_imagery_dirs, "documents": 0, "memories": 0}


@router.get("")
async def get_storage_info() -> dict[str, Any]:
    stats = await asyncio.to_thread(storage_usage_stats)
    stats["counts"] = await _db_counts()
    return stats


@router.get("/browse")
async def browse_local_storage(path: str | None = Query(default=None, max_length=512)) -> dict[str, Any]:
    return await asyncio.to_thread(list_local_directories, path)


@router.post("/pick-folder")
async def pick_native_folder() -> dict[str, Any]:
    """Open the local OS folder chooser dialog on desktop Windows sessions."""
    if os.name != "nt":
        return {"supported": False, "path": None, "cancelled": False}

    initial = str(storage_root(create=False))
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$dlg.Description = '选择 Agent-RS 本地数据与 SQLite 数据库存储目录'; "
        f"$dlg.SelectedPath = '{initial.replace(chr(39), chr(39)*2)}'; "
        "$dlg.ShowNewFolderButton = $true; "
        "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.SelectedPath }"
    )

    def _run_dialog() -> str | None:
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            chosen = (proc.stdout or "").strip()
            return chosen or None
        except Exception:
            return None

    chosen = await asyncio.to_thread(_run_dialog)
    return {
        "supported": True,
        "path": chosen,
        "cancelled": chosen is None,
    }


@router.put("", response_model=StorageUpdateResponse)
async def update_storage_path(request: StorageUpdateRequest) -> StorageUpdateResponse:
    async with _switch_lock:
        old_root = storage_root(create=True).resolve()
        try:
            new_root = await asyncio.to_thread(validate_storage_root, request.storage_root)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": "INVALID_STORAGE_PATH", "message": str(exc)},
            ) from exc

        copied_files = 0
        migrated = False
        if new_root != old_root:
            # Flush WAL & release SQLite handles so Windows file copy succeeds cleanly
            await close_db_pool()
            try:
                if request.migrate_data:
                    copied_files = await asyncio.to_thread(copy_storage_data, old_root, new_root)
                    migrated = True
                await asyncio.to_thread(write_persisted_storage_root, new_root)
            except Exception as exc:
                # Reopen old pool if migration failed so service remains healthy
                await reload_db_pool()
                raise HTTPException(
                    status_code=400,
                    detail={"code": "STORAGE_MIGRATION_FAILED", "message": f"存储路径切换失败：{exc}"},
                ) from exc
            await reload_db_pool()
            # Reset satellite catalog cache if initialized so it follows new storage_root
            try:
                from app.services import satellite_catalog
                await satellite_catalog.close_catalog()
            except Exception:
                pass
        else:
            await asyncio.to_thread(write_persisted_storage_root, new_root)

        stats = await asyncio.to_thread(storage_usage_stats)
        counts = await _db_counts()
        return StorageUpdateResponse(
            **stats,
            migrated=migrated,
            copied_files=copied_files,
            counts=counts,
        )
