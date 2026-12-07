#!/usr/bin/env python3
"""Fail a release before cutover when required frontend payloads are missing."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

SAM3_ADAPTER_PATHS: tuple[str, ...] = (
    "ops/sam3_service.py",
    "ops/sam3_runtime/runtime.py",
    "ops/sam3_runtime/geometry.py",
    "ops/sam3_runtime/hygon_compat.py",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_runtime_manifest(
    root: Path,
    release_name: str,
    extra_paths: tuple[str, ...] = (),
) -> dict[str, object]:
    """Build runtime-manifest.json covering the SAM3 adapter files expected at startup."""
    release_id = release_name.strip()
    if not release_id:
        raise ValueError("release name must be non-empty")
    root = root.resolve()
    files: dict[str, str] = {}
    for relative in dict.fromkeys((*SAM3_ADAPTER_PATHS, *extra_paths)):
        rel_path = Path(relative)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError(f"invalid manifest path: {relative}")
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError(f"missing required adapter file: {relative}")
        files[rel_path.as_posix()] = _sha256_file(target)
    return {"release": release_id, "files": files}


def verify_runtime_manifest(root: Path, *, required: bool = False) -> int:
    """Validate runtime-manifest.json and all declared adapter digests against root."""
    root = root.resolve()
    manifest_path = root / "runtime-manifest.json"
    if not manifest_path.is_file():
        if required:
            raise ValueError("runtime-manifest.json is missing")
        return 0
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("runtime-manifest.json must be a JSON object")
    release = payload.get("release")
    files = payload.get("files")
    if not isinstance(release, str) or not release.strip():
        raise ValueError("runtime-manifest.json missing valid release field")
    if not isinstance(files, dict) or not files:
        raise ValueError("runtime-manifest.json missing valid files mapping")
    missing_adapters = [rel for rel in SAM3_ADAPTER_PATHS if rel not in files]
    if missing_adapters:
        raise ValueError("runtime-manifest.json missing SAM3 adapters: " + ", ".join(missing_adapters))
    for relative, expected in files.items():
        if not isinstance(relative, str) or not isinstance(expected, str) or not expected:
            raise ValueError(f"invalid runtime-manifest entry: {relative!r}")
        rel_path = Path(relative)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ValueError(f"illegal runtime-manifest path: {relative}")
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError(f"runtime-manifest target missing: {relative}")
        if _sha256_file(target) != expected:
            raise ValueError(f"runtime-manifest checksum mismatch: {relative}")
    return len(files)


def verify_catalog(directory: Path, config_path: Path) -> int:
    expected = {group["name"] for group in json.loads(config_path.read_text(encoding="utf-8"))["groups"]}
    index = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    groups = index["groups"]
    if len(groups) != len(expected) or {group["name"] for group in groups} != expected:
        raise ValueError("satellite catalogue is missing expected groups")
    for group in groups:
        name = group["name"]
        # Only known core group names can become paths; malformed release data
        # cannot validate an arbitrary file outside the catalogue directory.
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            raise ValueError("invalid satellite group name")
        path = directory / (name + ".json")
        if path.stat().st_size > 12 * 1024 * 1024:
            raise ValueError("satellite group is too large")
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or not rows or len(rows) != group["count"]:
            raise ValueError(f"satellite group {name} is empty or has an incorrect count")
        for row in rows:
            if not isinstance(row.get("NORAD_CAT_ID"), int) or row["NORAD_CAT_ID"] <= 0 or not row.get("OBJECT_NAME") or not row.get("EPOCH"):
                raise ValueError(f"satellite group {name} contains invalid OMM records")
            for key in ("MEAN_MOTION", "ECCENTRICITY", "INCLINATION", "RA_OF_ASC_NODE", "ARG_OF_PERICENTER", "MEAN_ANOMALY"):
                value = row.get(key)
                if not isinstance(value, (float, int)) or not math.isfinite(value):
                    raise ValueError(f"satellite group {name} contains invalid orbital elements")
    return len(groups)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Agent-RS release payloads before cutover.")
    parser.add_argument("root", nargs="?", default=".", help="Release root directory")
    parser.add_argument(
        "--require-runtime-manifest",
        action="store_true",
        help="Fail when runtime-manifest.json is absent.",
    )
    parser.add_argument(
        "--write-runtime-manifest",
        metavar="RELEASE_NAME",
        help="Generate runtime-manifest.json for RELEASE_NAME before verifying.",
    )
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.write_runtime_manifest:
        try:
            manifest = build_runtime_manifest(root, args.write_runtime_manifest)
            (root / "runtime-manifest.json").write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except (OSError, ValueError) as exc:
            print(f"release verification failed; unable to write runtime-manifest.json: {exc}", file=sys.stderr)
            return 1
    dist = root / "Agent-frontend" / "dist"
    required = [
        dist / "index.html",
        dist / "satvis" / "index.html",
        dist / "satvis" / "sw.js",
        dist / "satvis" / "LICENSE.txt",
        dist / "satvis/data/starmap/deepstar_2020_1024_px.webp",
        dist / "satvis/data/starmap/deepstar_2020_2048_px.webp",
    ]
    missing = [str(path.relative_to(root)) for path in required if not path.is_file() or path.stat().st_size == 0]
    if missing:
        print("release verification failed; missing: " + ", ".join(missing), file=sys.stderr)
        return 1

    leaked_maps = [str(p.relative_to(root)) for p in dist.rglob("*.map")]
    if leaked_maps:
        print(
            "release verification failed; sourcemaps are forbidden in dist: " + ", ".join(leaked_maps[:10]),
            file=sys.stderr,
        )
        return 1

    satvis_html = required[1].read_text(encoding="utf-8")
    entries = re.findall(r'(?:src|href)="\.(/assets/[^"]+)"', satvis_html)
    missing_entries = [entry for entry in entries if not (dist / "satvis" / entry.lstrip("/")).is_file()]
    if not entries or missing_entries:
        print(
            "release verification failed; SatVis entry assets missing: "
            + (", ".join(missing_entries) if missing_entries else "no entry assets found"),
            file=sys.stderr,
        )
        return 1

    try:
        sky_manifest = json.loads((root / "ops/satvis-assets/manifest.json").read_text(encoding="utf-8"))
        for item in sky_manifest["assets"]:
            name = item["name"]
            if Path(name).name != name:
                raise ValueError("invalid sky texture filename")
            if hashlib.sha256((dist / "satvis/data/starmap" / name).read_bytes()).hexdigest() != item["sha256"]:
                raise ValueError("sky texture checksum mismatch")
        group_count = verify_catalog(dist / "satvis/data/gp", root / "backend/app/data/satellite_catalog/config.json")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"release verification failed; satellite catalogue unavailable: {exc}", file=sys.stderr)
        return 1

    try:
        manifest_count = verify_runtime_manifest(
            root,
            required=args.require_runtime_manifest or bool(args.write_runtime_manifest),
        )
    except (OSError, ValueError) as exc:
        print(f"release verification failed; runtime manifest invalid: {exc}", file=sys.stderr)
        return 1

    print(
        f"release verified: {root} (SatVis assets: {len(entries)}, "
        f"satellite groups: {group_count}, runtime manifest files: {manifest_count})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
