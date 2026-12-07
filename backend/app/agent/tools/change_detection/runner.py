from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any
import uuid

import numpy as np
from PIL import Image
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.warp import reproject, transform_bounds

from app.agent.imagery_access import user_owns_imagery
from app.agent.tools.change_detection.schema import CHANGE_DETECTION_TOOL_NAME, ChangeDetectionArguments
from app.agent.tools.common import (
    IMAGERY_ID_PATTERN,
    execution_metadata,
    imagery_not_found_result,
    invalid_imagery_id_result,
    resolve_imagery_paths,
)
from app.agent.types import ToolRunResult
from app.auth import peek_current_user_id

_MAX_PIXELS = 16_000_000


def _resolve_band(src: rasterio.DatasetReader, role: str, explicit: int | None) -> int | None:
    if explicit is not None:
        return explicit if 1 <= explicit <= src.count else None
    try:
        from app.services.raster_semantics import band_semantics
        sem = band_semantics(Path(src.name))
        for idx, info in enumerate(sem.bands, 1):
            if info.role == role:
                return idx
    except Exception:
        pass
    # Conservative fallback for common multi-band stacks when metadata tags are absent
    defaults = {
        "blue": 1 if src.count >= 3 else None,
        "green": 2 if src.count >= 3 else None,
        "red": 3 if src.count >= 3 else 1,
        "nir": 4 if src.count >= 4 else None,
        "swir2": 6 if src.count >= 6 else (5 if src.count == 5 else None),
    }
    return defaults.get(role)


def _pixel_area_m2(crs: Any, bounds_native: tuple[float, float, float, float], width: int, height: int) -> float:
    w, s, e, n = bounds_native
    if crs and crs.is_projected:
        px_w = abs(e - w) / max(1, width)
        px_h = abs(n - s) / max(1, height)
        return px_w * px_h
    lat = (s + n) / 2.0
    m_lat = abs(n - s) * 111_132.95 / max(1, height)
    m_lon = abs(e - w) * max(1.0, 111_319.49 * math.cos(math.radians(lat))) / max(1, width)
    return m_lat * m_lon


def _safe_norm_diff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    denom = a + b
    out = np.full(a.shape, np.nan, dtype=np.float32)
    valid = np.isfinite(denom) & (np.abs(denom) > 1e-6)
    out[valid] = (a[valid] - b[valid]) / denom[valid]
    return out


def _read_aligned_band(
    src: rasterio.DatasetReader,
    band_idx: int,
    dst_shape: tuple[int, int],
    dst_transform: rasterio.Affine,
    dst_crs: Any,
) -> np.ndarray:
    dst = np.full(dst_shape, np.nan, dtype=np.float32)
    reproject(
        source=rasterio.band(src, band_idx),
        destination=dst,
        src_transform=src.transform,
        src_crs=src.crs,
        dst_transform=dst_transform,
        dst_crs=dst_crs,
        src_nodata=src.nodata,
        dst_nodata=np.nan,
        resampling=Resampling.bilinear,
    )
    return dst


def _run_change_sync(
    before_path: Path,
    after_path: Path,
    results_dir: Path,
    args: ChangeDetectionArguments,
) -> dict[str, Any]:
    with rasterio.open(before_path) as src_b, rasterio.open(after_path) as src_a:
        if not src_b.crs or not src_a.crs:
            raise ValueError("双期变化检测要求两幅影像均包含有效空间参考坐标系（CRS）。")

        target_crs = src_b.crs
        a_bounds_in_b = transform_bounds(src_a.crs, target_crs, *src_a.bounds, densify_pts=21)
        left = max(src_b.bounds.left, a_bounds_in_b[0])
        bottom = max(src_b.bounds.bottom, a_bounds_in_b[1])
        right = min(src_b.bounds.right, a_bounds_in_b[2])
        top = min(src_b.bounds.top, a_bounds_in_b[3])
        if left >= right or bottom >= top:
            raise ValueError("前期影像与后期影像不存在空间重叠区域，无法执行变化检测。")

        res_x = abs(src_b.transform.a)
        res_y = abs(src_b.transform.e)
        width = max(1, int(round((right - left) / res_x)))
        height = max(1, int(round((top - bottom) / res_y)))
        if width * height > _MAX_PIXELS:
            scale = math.sqrt((width * height) / _MAX_PIXELS)
            width = max(1, int(width / scale))
            height = max(1, int(height / scale))

        dst_transform = from_bounds(left, bottom, right, top, width, height)
        dst_shape = (height, width)

        required_roles: dict[str, tuple[str, ...]] = {
            "dnbr": ("nir", "swir2"),
            "dndvi": ("nir", "red"),
            "dndwi": ("green", "nir"),
            "rgb_diff": ("red", "green", "blue"),
        }
        explicit_map = {
            "red": args.red_band,
            "green": args.green_band,
            "blue": args.blue_band,
            "nir": args.nir_band,
            "swir2": args.swir2_band,
        }
        roles = required_roles[args.mode]
        b_bands: dict[str, np.ndarray] = {}
        a_bands: dict[str, np.ndarray] = {}
        for role in roles:
            bi = _resolve_band(src_b, role, explicit_map.get(role))
            ai = _resolve_band(src_a, role, explicit_map.get(role))
            if bi is None or ai is None:
                raise ValueError(f"影像缺少 {args.mode.upper()} 所需的 {role} 波段，请显式指定或使用包含该波段的影像。")
            b_bands[role] = _read_aligned_band(src_b, bi, dst_shape, dst_transform, target_crs)
            a_bands[role] = _read_aligned_band(src_a, ai, dst_shape, dst_transform, target_crs)

        cls = np.zeros(dst_shape, dtype=np.uint8)
        palette: dict[int, tuple[int, int, int, int]] = {}
        class_labels: dict[int, str] = {}

        if args.mode == "dnbr":
            nbr_b = _safe_norm_diff(b_bands["nir"], b_bands["swir2"])
            nbr_a = _safe_norm_diff(a_bands["nir"], a_bands["swir2"])
            diff = nbr_b - nbr_a
            cls[(diff >= 0.10) & (diff < 0.27)] = 1
            cls[(diff >= 0.27) & (diff < 0.44)] = 2
            cls[(diff >= 0.44) & (diff < 0.66)] = 3
            cls[diff >= 0.66] = 4
            palette = {
                1: (253, 224, 71, 175),   # low severity
                2: (251, 146, 60, 195),   # moderate-low
                3: (239, 68, 68, 210),    # moderate-high
                4: (153, 27, 27, 230),    # high severity
            }
            class_labels = {1: "轻度过火", 2: "中低度过火", 3: "中高度过火", 4: "重度过火"}
        elif args.mode == "dndvi":
            ndvi_b = _safe_norm_diff(b_bands["nir"], b_bands["red"])
            ndvi_a = _safe_norm_diff(a_bands["nir"], a_bands["red"])
            diff = ndvi_a - ndvi_b
            cls[diff >= 0.20] = 1
            cls[diff <= -0.20] = 2
            palette = {1: (34, 197, 94, 190), 2: (239, 68, 68, 210)}
            class_labels = {1: "植被显著恢复", 2: "植被显著退化/受损"}
        elif args.mode == "dndwi":
            ndwi_b = _safe_norm_diff(b_bands["green"], b_bands["nir"])
            ndwi_a = _safe_norm_diff(a_bands["green"], a_bands["nir"])
            diff = ndwi_a - ndwi_b
            cls[diff <= -0.20] = 1
            cls[diff >= 0.20] = 2
            palette = {1: (250, 204, 21, 180), 2: (37, 99, 235, 215)}
            class_labels = {1: "水体退缩", 2: "新增淹没/水体扩张"}
        else:
            def _norm(arr: np.ndarray) -> np.ndarray:
                vmax = float(np.nanpercentile(arr, 98)) if np.isfinite(arr).any() else 1.0
                return np.clip(arr / max(vmax, 1e-6), 0.0, 1.0)
            dist = np.sqrt(
                (_norm(a_bands["red"]) - _norm(b_bands["red"])) ** 2
                + (_norm(a_bands["green"]) - _norm(b_bands["green"])) ** 2
                + (_norm(a_bands["blue"]) - _norm(b_bands["blue"])) ** 2
            ) / math.sqrt(3.0)
            cls[dist >= 0.25] = 1
            palette = {1: (244, 63, 94, 200)}
            class_labels = {1: "显著辐射变化"}

        px_area_m2 = _pixel_area_m2(target_crs, (left, bottom, right, top), width, height)
        total_pixels = width * height
        classes_stats: list[dict[str, Any]] = []
        changed_pixels = 0
        for code, label in class_labels.items():
            cnt = int(np.sum(cls == code))
            changed_pixels += cnt
            area_ha = round(cnt * px_area_m2 / 10_000.0, 2)
            classes_stats.append({
                "code": code,
                "label": label,
                "pixels": cnt,
                "ratio": round(cnt / max(1, total_pixels), 4),
                "area_ha": area_ha,
            })

        results_dir.mkdir(parents=True, exist_ok=True)
        run_id = uuid.uuid4().hex[:8]
        tif_name = f"change_{args.mode}_{run_id}.tif"
        png_name = f"change_{args.mode}_{run_id}.png"
        tif_path = results_dir / tif_name
        png_path = results_dir / png_name

        with rasterio.open(
            tif_path,
            "w",
            driver="GTiff",
            height=height,
            width=width,
            count=1,
            dtype="uint8",
            crs=target_crs,
            transform=dst_transform,
            nodata=0,
            compress="deflate",
        ) as dst:
            dst.write(cls, 1)

        rgba = np.zeros((height, width, 4), dtype=np.uint8)
        for code, color in palette.items():
            rgba[cls == code] = color
        img = Image.fromarray(rgba, mode="RGBA")
        if max(width, height) > 2048:
            img.thumbnail((2048, 2048), Image.Resampling.NEAREST)
        img.save(png_path, format="PNG")

        wgs_bounds = transform_bounds(target_crs, "EPSG:4326", left, bottom, right, top, densify_pts=21)
        return {
            "tif_name": tif_name,
            "png_name": png_name,
            "bounds": [round(float(v), 6) for v in wgs_bounds],
            "grid": {"width": width, "height": height},
            "changed_area_ha": round(changed_pixels * px_area_m2 / 10_000.0, 2),
            "changed_ratio": round(changed_pixels / max(1, total_pixels), 4),
            "classes": classes_stats,
        }


async def run_change_detection(args: ChangeDetectionArguments) -> ToolRunResult:
    if not IMAGERY_ID_PATTERN.fullmatch(args.imagery_id) or not IMAGERY_ID_PATTERN.fullmatch(args.after_imagery_id):
        return invalid_imagery_id_result(CHANGE_DETECTION_TOOL_NAME)

    # Secondary imagery ownership check (primary imagery_id is verified by tool_guards.py).
    user_id = peek_current_user_id()
    if user_id and not await user_owns_imagery(args.after_imagery_id, user_id):
        return ToolRunResult(
            tool_context="工具访问被拒绝：当前用户无权访问后期对比影像。",
            error="imagery_not_found_or_forbidden",
            metadata=execution_metadata("failed", error_code="imagery_not_found_or_forbidden"),
        )

    before_path, _, results_dir = resolve_imagery_paths(args.imagery_id)
    after_path, _, _ = resolve_imagery_paths(args.after_imagery_id)
    if before_path is None:
        return imagery_not_found_result(args.imagery_id)
    if after_path is None:
        return imagery_not_found_result(args.after_imagery_id)

    try:
        output = await asyncio.to_thread(_run_change_sync, before_path, after_path, results_dir, args)
    except ValueError as exc:
        return ToolRunResult(
            tool_context=f"变化检测无法完成：{exc}",
            error="invalid_change_inputs",
            metadata=execution_metadata("failed", error_code="invalid_change_inputs"),
        )
    except Exception:
        return ToolRunResult(
            tool_context="双期变化检测计算失败，请确认两幅影像空间参考与波段完整性。",
            error="change_detection_failed",
            metadata=execution_metadata("failed", error_code="change_detection_failed"),
        )

    geospatial_result = {
        "type": "change_detection",
        "mode": args.mode,
        "imagery_id": args.imagery_id,
        "after_imagery_id": args.after_imagery_id,
        "result_url": f"/api/imagery/{args.imagery_id}/results/{output['png_name']}",
        "tif_url": f"/api/imagery/{args.imagery_id}/results/{output['tif_name']}",
        "mask_filename": output["tif_name"],
        "bounds": output["bounds"],
        "changed_area_ha": output["changed_area_ha"],
        "changed_ratio": output["changed_ratio"],
        "classes": output["classes"],
    }
    cls_lines = "\n".join(
        f"  - {c['label']}：{c['area_ha']} 公顷（占比 {c['ratio'] * 100:.2f}%）"
        for c in output["classes"]
    )
    context = (
        f"多时相变化检测（{args.mode.upper()}）完成（前期：{args.imagery_id} → 后期：{args.after_imagery_id}）：\n"
        f"- 显著变化总面积：{output['changed_area_ha']} 公顷（占比 {output['changed_ratio'] * 100:.2f}%）\n"
        f"{cls_lines}\n"
        f"- 叠加层 PNG：/api/imagery/{args.imagery_id}/results/{output['png_name']}\n"
        f"- 变化掩膜 GeoTIFF（可供 spatial_overlay_assets 统计受灾建筑）：{output['tif_name']}"
    )
    return ToolRunResult(
        tool_context=context,
        geospatial_result=geospatial_result,
        metadata=execution_metadata("local"),
    )
