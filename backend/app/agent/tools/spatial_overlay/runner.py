from __future__ import annotations

import asyncio
from collections import Counter
import json
import logging
import math
from pathlib import Path
from typing import Any
import uuid

import numpy as np
import rasterio
from rasterio.features import shapes as raster_shapes
from rasterio.warp import transform_geom
from shapely.geometry import mapping, shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

from app.agent.tools.common import (
    IMAGERY_ID_PATTERN,
    execution_metadata,
    imagery_not_found_result,
    invalid_imagery_id_result,
    read_bounds,
    resolve_imagery_paths,
)
from app.agent.tools.spatial_overlay.schema import (
    SPATIAL_OVERLAY_TOOL_NAME,
    SpatialOverlayArguments,
)
from app.agent.types import ToolRunResult
from app.services.nearby_buildings import BoxArea, RadiusArea, fetch_osm_buildings
from app.services.overture_buildings import OvertureUnavailableError, fetch_overture_buildings

logger = logging.getLogger(__name__)

_MASK_PATTERNS = (
    "change_*.tif",
    "prithvi_*.tif",
    "water_mask*.tif",
    "*_mask*.tif",
)
_MAX_HOTSPOT_CLUSTERS = 5
_MAX_INLINE_GEOJSON_FEATURES = 200
_HEIGHT_PROVENANCE_KINDS = frozenset({"tagged", "estimated", "footprint"})


def _safe_mask_path(results_dir: Path, filename: str | None) -> Path | None:
    if filename is not None:
        if filename in ("", ".", "..") or "/" in filename or "\\" in filename:
            raise ValueError("非法掩膜文件名。")
        candidate = (results_dir / filename).resolve()
        candidate.relative_to(results_dir.resolve())
        if not candidate.is_file():
            return None
        return candidate
    if not results_dir.exists():
        return None
    found: list[Path] = []
    for pattern in _MASK_PATTERNS:
        found.extend(p for p in results_dir.glob(pattern) if p.is_file())
    if not found:
        return None
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found[0]


def _extract_mask_union_wgs84(mask_path: Path) -> tuple[Any, tuple[float, float, float, float]]:
    with rasterio.open(mask_path) as src:
        data = src.read(1)
        # Downsample very large masks to keep polygonization fast and bounded
        step = max(1, int(math.ceil(max(data.shape[0], data.shape[1]) / 1024)))
        if step > 1:
            data = data[::step, ::step]
            transform = src.transform * rasterio.Affine.scale(step, step)
        else:
            transform = src.transform
        binary = (np.isfinite(data) & (data > 0)).astype(np.uint8)
        geoms = []
        for geom_dict, val in raster_shapes(binary, mask=binary > 0, transform=transform):
            if val <= 0:
                continue
            if src.crs and src.crs.to_string().upper() != "EPSG:4326":
                geom_dict = transform_geom(src.crs, "EPSG:4326", geom_dict)
            g = shape(geom_dict)
            if not g.is_valid:
                g = g.buffer(0)
            if not g.is_empty:
                geoms.append(g)
        if not geoms:
            return None, (0.0, 0.0, 0.0, 0.0)
        merged = unary_union(geoms)
        return merged, merged.bounds


def _approx_area_m2(geom: Any) -> float:
    if geom is None or geom.is_empty:
        return 0.0
    lat = geom.centroid.y
    m_per_deg_lat = 111_132.95
    m_per_deg_lon = max(1.0, 111_319.49 * math.cos(math.radians(lat)))
    return float(geom.area * m_per_deg_lat * m_per_deg_lon)


def _approx_distance_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    mid_lat = math.radians((lat1 + lat2) / 2.0)
    dx = (lon2 - lon1) * 111_319.49 * math.cos(mid_lat)
    dy = (lat2 - lat1) * 111_132.95
    return math.hypot(dx, dy)


def _select_distinct_hotspots(
    points: list[dict[str, Any]],
    *,
    min_spacing_m: float,
    limit: int = _MAX_HOTSPOT_CLUSTERS,
) -> list[dict[str, Any]]:
    ranked = sorted(
        points,
        key=lambda p: (float(p["frp_mw"]) if p.get("frp_mw") is not None else -1.0),
        reverse=True,
    )
    selected: list[dict[str, Any]] = []
    for pt in ranked:
        if any(_approx_distance_m(pt["lon"], pt["lat"], prev["lon"], prev["lat"]) < min_spacing_m for prev in selected):
            continue
        selected.append(pt)
        if len(selected) >= limit:
            break
    return selected


def _compute_overlay(
    mask_union: Any,
    asset_features: list[dict[str, Any]],
    max_assets: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    geoms = []
    valid_features = []
    for feat in asset_features[:max_assets]:
        if not isinstance(feat, dict) or not feat.get("geometry"):
            continue
        try:
            g = shape(feat["geometry"])
            if not g.is_valid:
                g = g.buffer(0)
            if g.is_empty:
                continue
            geoms.append(g)
            valid_features.append(feat)
        except Exception:
            continue

    if not geoms:
        return [], {
            "total_assets_checked": 0,
            "affected_count": 0,
            "affected_area_m2": 0.0,
            "class_breakdown": {},
            "top_affected": [],
        }

    tree = STRtree(geoms)
    hit_indices = tree.query(mask_union, predicate="intersects")
    affected_features: list[dict[str, Any]] = []
    class_counter: Counter[str] = Counter()
    total_area_m2 = 0.0
    top_items: list[dict[str, Any]] = []

    for idx in hit_indices:
        g = geoms[int(idx)]
        feat = valid_features[int(idx)]
        props = dict(feat.get("properties") or {})
        overlap = g.intersection(mask_union)
        area_m2 = round(_approx_area_m2(overlap), 1)
        total_area_m2 += area_m2
        raw_kind = str(props.get("kind") or "")
        kind_fallback = raw_kind if raw_kind and raw_kind not in _HEIGHT_PROVENANCE_KINDS else ""
        bclass = str(props.get("building_class") or props.get("class") or kind_fallback or "building")
        class_counter[bclass] += 1
        enriched = {
            **props,
            "building_class": bclass,
            "affected_area_m2": area_m2,
        }
        affected_features.append({
            "type": "Feature",
            "geometry": mapping(g),
            "properties": enriched,
        })
        top_items.append({
            "id": props.get("gers_id") or props.get("osm_id") or f"asset-{int(idx)}",
            "name": props.get("name") or "未命名建筑",
            "class": bclass,
            "height_m": props.get("height_m"),
            "affected_area_m2": area_m2,
        })

    top_items.sort(key=lambda item: item["affected_area_m2"], reverse=True)
    summary = {
        "total_assets_checked": len(valid_features),
        "affected_count": len(affected_features),
        "affected_area_m2": round(total_area_m2, 1),
        "class_breakdown": dict(class_counter.most_common(10)),
        "top_affected": top_items[:10],
    }
    return affected_features, summary


async def _fetch_buildings_with_fallback(
    area: RadiusArea | BoxArea,
    asset_source: str,
    *,
    timeout: float = 15.0,
) -> tuple[list[dict[str, Any]], str, str | None]:
    """拉取建筑矢量；overture 缺少 duckdb 或不可用时自动降级到 osm，不再直接阻断。"""
    if asset_source == "overture":
        try:
            data = await fetch_overture_buildings(area)
            return data["buildings"]["features"], "overture", None
        except OvertureUnavailableError as exc:
            logger.info("Overture unavailable (%s); auto-falling back to OSM buildings.", exc)
            parsed = await fetch_osm_buildings(area, timeout=timeout)
            return (
                parsed["buildings"]["features"],
                "osm",
                "Overture Maps（需可选依赖 duckdb）当前未启用，已自动切换为 OpenStreetMap（OSM）建筑矢量。",
            )
    parsed = await fetch_osm_buildings(area, timeout=timeout)
    return parsed["buildings"]["features"], "osm", None


async def _run_hotspot_overlay(args: SpatialOverlayArguments) -> ToolRunResult:
    raw_points: list[dict[str, Any]] = list(args.hotspots or [])
    if args.center is not None and not raw_points:
        raw_points = [{"lon": args.center[0], "lat": args.center[1]}]

    selected = _select_distinct_hotspots(
        raw_points,
        min_spacing_m=max(200.0, args.buffer_radius_m * 0.6),
        limit=_MAX_HOTSPOT_CLUSTERS,
    )
    if not selected:
        return ToolRunResult(
            tool_context="未提供有效的火点或评估中心坐标。",
            error="invalid_arguments",
            metadata=execution_metadata("failed", error_code="invalid_arguments"),
        )

    areas: list[tuple[dict[str, Any], RadiusArea]] = []
    for pt in selected:
        try:
            area = RadiusArea(mode="radius", center=(float(pt["lon"]), float(pt["lat"])), radius_m=args.buffer_radius_m)
            areas.append((pt, area))
        except ValueError:
            continue
    if not areas:
        return ToolRunResult(
            tool_context="所提供的火点坐标超出缓冲区评估范围（纬度需在 -85° 至 85° 之间）。",
            error="invalid_arguments",
            metadata=execution_metadata("failed", error_code="invalid_arguments"),
        )

    asset_features: list[dict[str, Any]] = []
    used_source = args.asset_source
    fallback_note: str | None = None
    failed_points = 0

    if args.asset_source == "geojson":
        raw_fc = args.assets_geojson or {}
        raw_feats = raw_fc.get("features") if isinstance(raw_fc, dict) else None
        if not isinstance(raw_feats, list):
            return ToolRunResult(
                tool_context="asset_source='geojson' 时必须提供有效的 GeoJSON FeatureCollection。",
                error="invalid_arguments",
                metadata=execution_metadata("failed", error_code="invalid_arguments"),
            )
        asset_features = raw_feats
    else:
        sem = asyncio.Semaphore(3)

        async def _fetch_one(area: RadiusArea) -> tuple[list[dict[str, Any]], str, str | None]:
            async with sem:
                return await _fetch_buildings_with_fallback(area, args.asset_source, timeout=12.0)

        results = await asyncio.gather(*(_fetch_one(area) for _, area in areas), return_exceptions=True)
        seen_ids: set[str] = set()
        for res in results:
            if isinstance(res, Exception):
                failed_points += 1
                logger.warning("Hotspot OSM/Overture building fetch failed: %s", type(res).__name__)
                continue
            feats, src, note = res
            used_source = src
            if note and not fallback_note:
                fallback_note = note
            for feat in feats:
                props = feat.get("properties") or {}
                dedup_key = str(props.get("gers_id") or props.get("osm_id") or "")
                if dedup_key and dedup_key in seen_ids:
                    continue
                if dedup_key:
                    seen_ids.add(dedup_key)
                asset_features.append(feat)

        if failed_points == len(areas):
            return ToolRunResult(
                tool_context="周边建筑矢量服务（OSM/Overpass）暂时不可达，未能拉取火点缓冲区建筑资产，请稍后重试。",
                error="osm_unavailable",
                metadata=execution_metadata("failed", error_code="osm_unavailable"),
            )

    buffer_polys = [area.polygon() for _, area in areas]
    mask_union = unary_union(buffer_polys)
    affected_features, summary = await asyncio.to_thread(
        _compute_overlay, mask_union, asset_features, args.max_assets
    )

    bw, bs, be, bn = mask_union.bounds
    cx = (bw + be) / 2.0
    cy = (bs + bn) / 2.0
    bounds = [round(bw, 5), round(bs, 5), round(be, 5), round(bn, 5)]
    map_target = {
        "center": [round(cx, 5), round(cy, 5)],
        "bbox": [[bounds[0], bounds[1]], [bounds[2], bounds[3]]],
        "label": f"火点周边 {args.buffer_radius_m}m 受影响建筑评估区",
    }

    buffer_features = [
        {
            "type": "Feature",
            "geometry": mapping(area.polygon()),
            "properties": {
                "_role": "buffer_zone",
                "radius_m": args.buffer_radius_m,
                "lat": pt["lat"],
                "lon": pt["lon"],
                "frp_mw": pt.get("frp_mw"),
            },
        }
        for pt, area in areas
    ]
    inline_geojson = {
        "type": "FeatureCollection",
        "features": buffer_features + affected_features[:_MAX_INLINE_GEOJSON_FEATURES],
    }
    hotspot_dicts = [
        {
            "lat": round(float(p["lat"]), 5),
            "lon": round(float(p["lon"]), 5),
            "frp_mw": round(float(p["frp_mw"]), 2) if p.get("frp_mw") is not None else 0.0,
            **({"confidence": p["confidence"]} if p.get("confidence") else {}),
            **({"acq_utc": p["acq_utc"]} if p.get("acq_utc") else {}),
        }
        for p in raw_points[:50]
    ]

    geospatial_result: dict[str, Any] = {
        "type": "spatial_overlay",
        "imagery_id": None,
        "mask_filename": f"火点周边 {args.buffer_radius_m}m 缓冲区（{len(areas)} 处核心点）",
        "buffer_radius_m": args.buffer_radius_m,
        "evaluated_hotspot_count": len(areas),
        "asset_source": used_source,
        "geojson_url": None,
        "affected_geojson": inline_geojson,
        "hotspots": hotspot_dicts,
        "bounds": bounds,
        "map_target": map_target,
        **({"fallback_note": fallback_note} if fallback_note else {}),
        **summary,
    }

    breakdown_text = "、".join(f"{k}:{v}栋" for k, v in summary["class_breakdown"].items()) or "无"
    named_items = [
        f"{item['name']}（{item['class']}，重叠约 {item['affected_area_m2']} ㎡）"
        for item in summary["top_affected"][:6]
        if item.get("name") and item["name"] != "未命名建筑"
    ]
    pts_desc = "；".join(
        f"({float(pt['lon']):.4f}, {float(pt['lat']):.4f}"
        + (f", FRP={pt['frp_mw']}MW)" if pt.get("frp_mw") is not None else ")")
        for pt, _ in areas
    )
    lines = [
        f"火点/点位周边建筑空间叠置评估完成（缓冲半径：{args.buffer_radius_m} 米，参考源：{used_source.upper()}）：",
        f"- 评估核心点位（共 {len(areas)} 处，已自动聚类去重）：{pts_desc}",
        f"- 缓冲区核查建筑总数：{summary['total_assets_checked']} 栋",
        f"- 缓冲区受影响建筑数量：{summary['affected_count']} 栋（分类：{breakdown_text}）",
        f"- 缓冲区内建筑重叠占地总面积：{summary['affected_area_m2']:.1f} ㎡",
    ]
    if named_items:
        lines.append("- 重点具名建筑/设施：" + "；".join(named_items))
    elif summary["affected_count"] == 0:
        lines.append("- 提示：该缓冲区内 OSM 公开矢量未收录具名或轮廓建筑（林区/农田/郊区 OSM 覆盖率可能偏低，建议叠加高分影像复核）。")
    if failed_points > 0:
        lines.append(f"- 注：其中 {failed_points} 处点位因 OSM 上游超时未计入。")
    if fallback_note:
        lines.append(f"- 数据源说明：{fallback_note}")

    return ToolRunResult(
        tool_context="\n".join(lines),
        geospatial_result=geospatial_result,
        metadata={**execution_metadata("remote_api"), "map_target": map_target},
    )


async def run_spatial_overlay(args: SpatialOverlayArguments) -> ToolRunResult:
    if not args.imagery_id:
        return await _run_hotspot_overlay(args)

    if not IMAGERY_ID_PATTERN.fullmatch(args.imagery_id):
        return invalid_imagery_id_result(SPATIAL_OVERLAY_TOOL_NAME)

    source_path, imagery_dir, results_dir = resolve_imagery_paths(args.imagery_id)
    if source_path is None:
        return imagery_not_found_result(args.imagery_id)

    try:
        mask_path = _safe_mask_path(results_dir, args.mask_filename)
    except ValueError as exc:
        return ToolRunResult(
            tool_context=f"空间叠置参数无效：{exc}",
            error="invalid_arguments",
            metadata=execution_metadata("failed", error_code="invalid_arguments"),
        )
    if mask_path is None:
        return ToolRunResult(
            tool_context="当前影像尚无可用的分析掩膜产物（请先运行水体提取、变化检测或基础模型分割后再做空间叠置统计；若要按火点或坐标直接评估周边建筑，可省略 imagery_id 并传入 hotspots 或 center）。",
            error="mask_not_found",
            metadata=execution_metadata("failed", error_code="mask_not_found"),
        )

    mask_union, mask_bounds = await asyncio.to_thread(_extract_mask_union_wgs84, mask_path)
    if mask_union is None:
        return ToolRunResult(
            tool_context=f"掩膜 {mask_path.name} 中未检测到有效正类像元，受影响资产数量为 0。",
            metadata=execution_metadata("local"),
        )

    asset_features: list[dict[str, Any]] = []
    used_source = args.asset_source
    fallback_note: str | None = None
    if args.asset_source == "geojson":
        raw_fc = args.assets_geojson or {}
        raw_feats = raw_fc.get("features") if isinstance(raw_fc, dict) else None
        if not isinstance(raw_feats, list):
            return ToolRunResult(
                tool_context="asset_source='geojson' 时必须提供有效的 GeoJSON FeatureCollection。",
                error="invalid_arguments",
                metadata=execution_metadata("failed", error_code="invalid_arguments"),
            )
        asset_features = raw_feats
    else:
        w, s, e, n = mask_bounds
        # Clamp bbox span within BoxArea's 4 km guard when querying public services
        try:
            area = BoxArea(mode="bbox", bbox=(w, s, e, n))
        except ValueError as exc:
            return ToolRunResult(
                tool_context=f"掩膜外包框超出单次在线资产查询范围限制：{exc}。请先裁剪小范围或使用自定义 assets_geojson。",
                error="area_too_large",
                metadata=execution_metadata("failed", error_code="area_too_large"),
            )
        try:
            asset_features, used_source, fallback_note = await _fetch_buildings_with_fallback(
                area, args.asset_source, timeout=15.0
            )
        except Exception as exc:
            return ToolRunResult(
                tool_context=f"建筑资产拉取失败：{type(exc).__name__}",
                error="osm_unavailable",
                metadata=execution_metadata("failed", error_code="osm_unavailable"),
            )

    affected_features, summary = await asyncio.to_thread(
        _compute_overlay, mask_union, asset_features, args.max_assets
    )

    results_dir.mkdir(parents=True, exist_ok=True)
    out_name = f"spatial_overlay_{uuid.uuid4().hex[:8]}.geojson"
    out_path = results_dir / out_name
    fc_out = {
        "type": "FeatureCollection",
        "properties": {"source": used_source, "mask": mask_path.name, **summary},
        "features": affected_features,
    }
    await asyncio.to_thread(out_path.write_text, json.dumps(fc_out, ensure_ascii=False), "utf-8")

    bounds = read_bounds(imagery_dir / "metadata.json") or list(mask_bounds)
    geospatial_result = {
        "type": "spatial_overlay",
        "imagery_id": args.imagery_id,
        "mask_filename": mask_path.name,
        "asset_source": used_source,
        "geojson_url": f"/api/imagery/{args.imagery_id}/results/{out_name}",
        "affected_geojson": {
            "type": "FeatureCollection",
            "features": affected_features[:_MAX_INLINE_GEOJSON_FEATURES],
        },
        "bounds": list(bounds),
        **({"fallback_note": fallback_note} if fallback_note else {}),
        **summary,
    }
    breakdown_text = "、".join(f"{k}:{v}栋" for k, v in summary["class_breakdown"].items()) or "无"
    context = (
        f"空间叠置统计完成（掩膜：{mask_path.name}，参考源：{used_source}）：\n"
        f"- 核查资产总数：{summary['total_assets_checked']} 栋\n"
        f"- 受影响资产数量：{summary['affected_count']} 栋（分类：{breakdown_text}）\n"
        f"- 掩膜与建筑重叠总面积：{summary['affected_area_m2']:.1f} ㎡\n"
        f"- 受影响要素 GeoJSON：/api/imagery/{args.imagery_id}/results/{out_name}"
    )
    if fallback_note:
        context += f"\n- 数据源说明：{fallback_note}"
    return ToolRunResult(
        tool_context=context,
        geospatial_result=geospatial_result,
        metadata=execution_metadata("local"),
    )
