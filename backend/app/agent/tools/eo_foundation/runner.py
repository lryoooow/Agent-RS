from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import httpx
import rasterio

from app.agent.tools.common import (
    IMAGERY_ID_PATTERN,
    execution_metadata,
    imagery_not_found_result,
    invalid_imagery_id_result,
    read_bounds,
    resolve_imagery_paths,
)
from app.agent.tools.eo_foundation.schema import EO_FOUNDATION_TOOL_NAME, EOFoundationArguments
from app.agent.types import ToolRunResult
from app.core.settings import get_settings

logger = logging.getLogger(__name__)
_HLS_ROLES = ("blue", "green", "red", "nir", "swir1", "swir2")


def eo_foundation_available() -> bool:
    return bool(get_settings().prithvi_enabled)


def _resolve_hls_six_bands(source_path: Path, explicit: list[int] | None) -> list[int]:
    with rasterio.open(source_path) as src:
        count = src.count
    if explicit is not None:
        if any(b < 1 or b > count for b in explicit) or len(set(explicit)) != 6:
            raise ValueError(f"指定的 6 波段索引 {explicit} 超出影像波段数 {count} 或存在重复。")
        return list(explicit)
    if count < 6:
        raise ValueError(f"Prithvi-EO-2.0 需要 6 波段（Blue/Green/Red/NIR/SWIR1/SWIR2），当前影像仅 {count} 个波段。")
    try:
        from app.services.raster_semantics import band_semantics
        sem = band_semantics(source_path)
        role_map = {info.role: idx for idx, info in enumerate(sem.bands, 1) if info.role}
        if all(r in role_map for r in _HLS_ROLES):
            return [role_map[r] for r in _HLS_ROLES]
    except Exception:
        pass
    return [1, 2, 3, 4, 5, 6]


async def run_eo_foundation(args: EOFoundationArguments) -> ToolRunResult:
    if not IMAGERY_ID_PATTERN.fullmatch(args.imagery_id):
        return invalid_imagery_id_result(EO_FOUNDATION_TOOL_NAME)

    settings = get_settings()
    if not settings.prithvi_enabled:
        return ToolRunResult(
            tool_context=(
                "Prithvi-EO-2.0 基础模型推理服务未启用（PRITHVI_ENABLED=false）。"
                "若在本地 GPU 启用，请启动 `ops/prithvi_service.py` 并配置 PRITHVI_ENABLED=true；"
                "当前可使用 water_mask、calculate_spectral_index 或 change_detection 作为光谱替代方案。"
            ),
            error="service_disabled",
            metadata=execution_metadata("failed", error_code="service_disabled"),
        )

    source_path, imagery_dir, results_dir = resolve_imagery_paths(args.imagery_id)
    if source_path is None:
        return imagery_not_found_result(args.imagery_id)

    try:
        bands = await asyncio.to_thread(_resolve_hls_six_bands, source_path, args.bands)
    except ValueError as exc:
        return ToolRunResult(
            tool_context=f"Prithvi-EO-2.0 输入波段不满足要求：{exc}",
            error="invalid_bands",
            metadata=execution_metadata("failed", error_code="invalid_bands"),
        )

    results_dir.mkdir(parents=True, exist_ok=True)
    url = f"{settings.prithvi_service_url.rstrip('/')}/infer"
    payload: dict[str, Any] = {
        "input_path": str(source_path.resolve()),
        "output_dir": str(results_dir.resolve()),
        "task": args.task,
        "bands": bands,
    }
    try:
        async with httpx.AsyncClient(
            timeout=settings.prithvi_inference_timeout_seconds,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
    except httpx.ConnectError:
        return ToolRunResult(
            tool_context=(
                "无法连接本地 Prithvi-EO-2.0 推理服务，请先在本地启动 `uvicorn ops.prithvi_service:app --port 18083`；"
                "或改用 change_detection / water_mask 执行轻量光谱分析。"
            ),
            error="service_unavailable",
            metadata=execution_metadata("failed", error_code="service_unavailable"),
        )
    except (httpx.TimeoutException, TimeoutError):
        return ToolRunResult(
            tool_context="Prithvi-EO-2.0 推理超时，建议先使用 clip_reproject 裁剪较小区域后再试。",
            error="inference_timeout",
            metadata=execution_metadata("failed", error_code="inference_timeout"),
        )
    except httpx.HTTPError as exc:
        logger.warning("Prithvi inference returned HTTP error: %s", type(exc).__name__)
        return ToolRunResult(
            tool_context="Prithvi-EO-2.0 推理服务返回错误，请检查推理服务日志。",
            error="service_error",
            metadata=execution_metadata("failed", error_code="service_error"),
        )

    bounds = read_bounds(imagery_dir / "metadata.json")
    geospatial_result = {
        "type": "eo_foundation_segment",
        "task": args.task,
        "model_name": data.get("checkpoint") or "Prithvi-EO-2.0",
        "imagery_id": args.imagery_id,
        "result_url": f"/api/imagery/{args.imagery_id}/results/{data['overlay_png']}",
        "tif_url": f"/api/imagery/{args.imagery_id}/results/{data['mask_tif']}",
        "mask_filename": data["mask_tif"],
        "bounds": list(bounds) if bounds else None,
        "positive_ratio": data.get("positive_ratio", 0.0),
        "positive_pixels": data.get("positive_pixels", 0),
    }
    context = (
        f"Prithvi-EO-2.0 专向解译完成（任务：{args.task}，模型：{geospatial_result['model_name']}）：\n"
        f"- 目标检出占比：{geospatial_result['positive_ratio'] * 100:.2f}%（{geospatial_result['positive_pixels']} 像元）\n"
        f"- 叠加层 PNG：{geospatial_result['result_url']}\n"
        f"- 掩膜 GeoTIFF（可供 spatial_overlay_assets 统计受影响建筑）：{data['mask_tif']}"
    )
    return ToolRunResult(
        tool_context=context,
        geospatial_result=geospatial_result,
        metadata=execution_metadata("local_service"),
    )
