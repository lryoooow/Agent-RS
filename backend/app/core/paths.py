from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import string
from typing import Any

from app.core.settings import get_settings

_CONFIG_FILENAME = "storage_location.json"
_SUBDIRS = ("db", "imagery", "scenes", "documents", "reports", "satellite_catalog")


def project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def storage_config_file() -> Path:
    """Tiny pointer file (<200 bytes) in the repo root recording the active local storage root.

    Keeps user data off C:\\ by default and survives restarts without requiring .env edits.
    """
    return project_root() / _CONFIG_FILENAME


def resolve_project_path(path_value: str) -> Path:
    path = Path(path_value)
    if path.is_absolute():
        return path
    return project_root() / path


def read_persisted_storage_root() -> Path | None:
    cfg = storage_config_file()
    if not cfg.exists():
        return None
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
        raw = str(data.get("storage_root") or "").strip()
        if raw:
            return Path(raw).expanduser()
    except (OSError, ValueError, TypeError):
        return None
    return None


def write_persisted_storage_root(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    payload = {"storage_root": str(resolved)}
    storage_config_file().write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return resolved


def storage_root(*, create: bool = False) -> Path:
    """Unified root directory for all local Agent-RS data (SQLite DB, imagery, scenes, docs, reports).

    Resolution order:
    1. Explicit ``STORAGE_ROOT`` setting / env var (for tests & deployment overrides).
    2. User-selected path in ``storage_location.json``.
    3. Default ``<project_root>/storage`` (lives on the project drive, never forces C:\\).
    """
    settings = get_settings()
    env_override = str(getattr(settings, "storage_root", "") or "").strip()
    if env_override:
        root = resolve_project_path(env_override)
    else:
        persisted = read_persisted_storage_root()
        root = persisted if persisted is not None else (project_root() / "storage")
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def db_dir(*, create: bool = False) -> Path:
    path = storage_root(create=create) / "db"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def sqlite_db_path(*, create_parent: bool = False) -> Path:
    settings = get_settings()
    explicit = str(getattr(settings, "sqlite_db_path", "") or "").strip()
    if explicit:
        path = resolve_project_path(explicit)
        if create_parent:
            path.parent.mkdir(parents=True, exist_ok=True)
        return path
    return db_dir(create=create_parent) / "agent_rs.sqlite3"


def scenes_root(*, create: bool = False) -> Path:
    """场景检索产物（预览/合成 TIF）根目录，per-user 隔离在下一级。"""
    configured = str(get_settings().scene_cache_dir or "").strip()
    if configured and Path(configured).is_absolute():
        root = Path(configured)
    else:
        root = storage_root(create=create) / "scenes"
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def imagery_root(*, create: bool = False) -> Path:
    configured = str(get_settings().imagery_upload_dir or "").strip()
    if configured and Path(configured).is_absolute():
        root = Path(configured)
    else:
        root = storage_root(create=create) / "imagery"
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def documents_root(*, create: bool = False) -> Path:
    root = storage_root(create=create) / "documents"
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def reports_root(*, create: bool = False) -> Path:
    root = storage_root(create=create) / "reports"
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def satellite_catalog_root(*, create: bool = False) -> Path:
    root = storage_root(create=create) / "satellite_catalog"
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for entry in path.rglob("*"):
        try:
            if entry.is_file():
                total += entry.stat().st_size
        except OSError:
            continue
    return total


def validate_storage_root(candidate: str) -> Path:
    raw = (candidate or "").strip()
    if not raw:
        raise ValueError("存储路径不能为空。")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError("请填写绝对路径（例如 D:\\Agent-RS-Data）。")
    if path.exists() and not path.is_dir():
        raise ValueError("目标路径已存在且不是文件夹。")
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".agent_rs_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise ValueError(f"目标路径不可写或无权限：{exc}") from exc
    return path.resolve()


def storage_usage_stats() -> dict[str, Any]:
    root = storage_root(create=True)
    breakdown: dict[str, int] = {}
    for name in _SUBDIRS:
        breakdown[name] = _dir_size_bytes(root / name)
    total_used = sum(breakdown.values())
    disk_total = disk_free = 0
    try:
        usage = shutil.disk_usage(root)
        disk_total = int(usage.total)
        disk_free = int(usage.free)
    except OSError:
        pass
    db_file = sqlite_db_path(create_parent=False)
    return {
        "storage_root": str(root),
        "db_path": str(db_file),
        "db_engine": "sqlite",
        "total_bytes": total_used,
        "disk_total_bytes": disk_total,
        "disk_free_bytes": disk_free,
        "breakdown": breakdown,
        "is_c_drive": str(root).upper().startswith("C:\\") or str(root).upper().startswith("C:/"),
    }


def list_local_directories(target_path: str | None = None) -> dict[str, Any]:
    """List local drives (Windows) or child directories for the in-app storage folder picker."""
    drives: list[dict[str, Any]] = []
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            drive_path = Path(f"{letter}:\\")
            if drive_path.exists():
                try:
                    usage = shutil.disk_usage(drive_path)
                    free_gb = round(usage.free / (1024 ** 3), 1)
                except OSError:
                    free_gb = None
                drives.append(
                    {
                        "path": str(drive_path),
                        "label": f"{letter}: 盘" + (f"（可用 {free_gb} GB）" if free_gb is not None else ""),
                        "is_system_drive": letter == "C",
                        "free_gb": free_gb,
                    }
                )
    else:
        drives.append({"path": "/", "label": "/", "is_system_drive": False, "free_gb": None})

    current = Path(target_path).expanduser() if target_path and target_path.strip() else storage_root(create=False)
    if not current.exists() or not current.is_dir():
        current = current.parent if current.parent.exists() else (Path(drives[0]["path"]) if drives else Path.home())
    current = current.resolve()

    parent = str(current.parent) if current.parent != current else None
    directories: list[dict[str, str]] = []
    try:
        for child in sorted(current.iterdir(), key=lambda p: p.name.lower()):
            if child.name.startswith(".") or child.name.startswith("$"):
                continue
            try:
                if child.is_dir():
                    directories.append({"name": child.name, "path": str(child)})
            except OSError:
                continue
    except OSError:
        pass

    return {
        "current_path": str(current),
        "parent_path": parent,
        "drives": drives,
        "directories": directories[:200],
    }


def copy_storage_data(source_root: Path, dest_root: Path) -> int:
    """Copy managed Agent-RS subdirectories from source_root to dest_root safely."""
    src = source_root.resolve()
    dst = dest_root.resolve()
    if src == dst:
        return 0
    try:
        dst.relative_to(src)
        raise ValueError("新存储路径不能位于当前存储目录内部。")
    except ValueError as exc:
        if "不能位于" in str(exc):
            raise
    copied_files = 0
    for name in _SUBDIRS:
        sdir = src / name
        if not sdir.exists() or not sdir.is_dir():
            continue
        ddir = dst / name
        ddir.mkdir(parents=True, exist_ok=True)
        for item in sdir.rglob("*"):
            if not item.is_file():
                continue
            # Skip transient WAL/SHM files after checkpoint
            if item.name.endswith(("-wal", "-shm", ".healthcheck")):
                continue
            rel = item.relative_to(sdir)
            target = ddir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            copied_files += 1
    return copied_files
