"""Overture Maps Foundation (GERS) building reference data service.

Streams GeoParquet slices by WGS84 bounding box using DuckDB (spatial + httpfs)
when available, and normalizes records into the same BuildingResult GeoJSON
contract used by the workbench 3D viewer and spatial overlay tools.
"""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from shapely import wkb
from shapely.errors import GEOSException
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.prepared import prep

from app.core.settings import get_settings
from app.services.nearby_buildings import BoxArea, MAX_BUILDINGS, RadiusArea

_RELEASE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+$")
_DEFAULT_S3_TEMPLATE = "s3://overturemaps-us-west-2/release/{release}/theme=buildings/type=building/*"


class OvertureUnavailableError(RuntimeError):
    """Raised when DuckDB or the Overture Parquet endpoint cannot be queried."""


def overture_parquet_uri(release: str | None = None, custom_uri: str | None = None) -> str:
    settings = get_settings()
    uri = (custom_uri if custom_uri is not None else settings.overture_parquet_uri).strip()
    if uri:
        return uri
    rel = (release if release is not None else settings.overture_release).strip()
    if not _RELEASE_RE.fullmatch(rel):
        raise ValueError("invalid Overture release version")
    return _DEFAULT_S3_TEMPLATE.format(release=rel)


def _normalize_geom(raw: Any) -> Polygon | MultiPolygon | None:
    try:
        if isinstance(raw, (Polygon, MultiPolygon)):
            geom = raw
        elif isinstance(raw, (bytes, bytearray, memoryview)):
            geom = wkb.loads(bytes(raw))
        elif isinstance(raw, str):
            geom = shape(json.loads(raw))
        elif isinstance(raw, dict):
            geom = shape(raw)
        else:
            return None
        if not geom.is_valid:
            geom = geom.buffer(0)
        if geom.is_empty or geom.geom_type not in ("Polygon", "MultiPolygon"):
            return None
        return geom  # type: ignore[return-value]
    except (GEOSException, ValueError, TypeError, json.JSONDecodeError):
        return None


def overture_building_collection(
    area: RadiusArea | BoxArea,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Convert raw Overture building rows into the platform BuildingResult contract."""
    aoi = area.polygon()
    aoi_prep = prep(aoi)
    features: list[dict[str, Any]] = []
    counts = {"tagged": 0, "estimated": 0, "footprint": 0}
    skipped = 0

    for row in rows:
        geom = _normalize_geom(row.get("geometry"))
        if geom is None:
            skipped += 1
            continue
        if not aoi_prep.intersects(geom):
            continue

        height_raw = row.get("height")
        floors_raw = row.get("num_floors")
        height_m: float | None = None
        kind = "footprint"
        props: dict[str, Any] = {
            "osm_id": "",
            "gers_id": str(row.get("id") or ""),
            "name": str(row.get("name") or ""),
            "building_class": str(row.get("class") or ""),
            "source": "overture",
        }
        try:
            if height_raw is not None and float(height_raw) > 0:
                height_m = round(min(float(height_raw), 1000.0), 1)
                kind = "tagged"
                props["height_tag"] = f"{height_m} m (Overture)"
            elif floors_raw is not None and int(floors_raw) > 0:
                floors = min(int(floors_raw), 250)
                height_m = round(floors * 3.0, 1)
                kind = "estimated"
                props["levels"] = floors
        except (TypeError, ValueError):
            height_m = None
            kind = "footprint"

        props["kind"] = kind
        props["height_m"] = height_m
        counts[kind] += 1
        features.append({
            "type": "Feature",
            "geometry": mapping(geom),
            "properties": props,
        })
        if len(features) >= MAX_BUILDINGS:
            break

    return {
        "buildings": {"type": "FeatureCollection", "features": features},
        "boundary": mapping(aoi),
        "counts": counts,
        "skipped": skipped,
        "source": "overture",
    }


def _query_duckdb_sync(area: RadiusArea | BoxArea, uri: str) -> list[dict[str, Any]]:
    try:
        import duckdb  # type: ignore[import-not-found]
    except ImportError as exc:
        raise OvertureUnavailableError(
            "未安装 duckdb（可选依赖），无法直接流式查询 Overture Maps GeoParquet。"
        ) from exc

    w, s, e, n = area.polygon().bounds
    con = duckdb.connect(database=":memory:")
    try:
        con.execute("LOAD spatial;")
        if uri.startswith(("s3://", "http://", "https://")):
            con.execute("LOAD httpfs;")
            con.execute("SET s3_region='us-west-2';")
        sql = """
            SELECT
                id,
                height,
                num_floors,
                class,
                names.primary AS name,
                ST_AsWKB(geometry) AS geometry
            FROM read_parquet(?, hive_partitioning=1)
            WHERE bbox.xmin <= ? AND bbox.xmax >= ?
              AND bbox.ymin <= ? AND bbox.ymax >= ?
            LIMIT ?
        """
        cursor = con.execute(sql, [uri, float(e), float(w), float(n), float(s), MAX_BUILDINGS + 1])
        cols = [desc[0] for desc in cursor.description]
        return [dict(zip(cols, rec)) for rec in cursor.fetchall()]
    except Exception as exc:
        raise OvertureUnavailableError(f"Overture Maps 查询失败：{type(exc).__name__}") from exc
    finally:
        con.close()


async def fetch_overture_buildings(
    area: RadiusArea | BoxArea,
    *,
    parquet_uri: str | None = None,
    timeout_seconds: float = 28.0,
) -> dict[str, Any]:
    uri = overture_parquet_uri(custom_uri=parquet_uri)
    async with asyncio.timeout(timeout_seconds):
        rows = await asyncio.to_thread(_query_duckdb_sync, area, uri)
    return await asyncio.to_thread(overture_building_collection, area, rows)
