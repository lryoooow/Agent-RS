from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from app.agent.tools.common import (
    IMAGERY_ID_PATTERN,
    classify_rs_tool_failure,
    execution_metadata,
    provenance_stats,
    imagery_not_found_result,
    invalid_bands_result,
    invalid_imagery_id_result,
    read_bounds,
    resolve_imagery_paths,
    validate_band_indices,
)
from app.agent.tools.water_mask.formatter import checked_mask_counts, format_water_mask_context, validated_water_stats
from app.agent.tools.water_mask.schema import WaterMaskArguments
from app.agent.types import AgentArtifact, ToolRunResult
from app.core.settings import get_settings
from app.mcp.client import MCPCallError
from app.mcp.rs_tools_client import RSToolsMCPClient
from app.schemas.chat import ToolExecutionInfo
from app.services.raster_semantics import resolve_spectral_bands

logger = logging.getLogger(__name__)


async def run_water_mask(args: WaterMaskArguments) -> ToolRunResult:
    if not IMAGERY_ID_PATTERN.fullmatch(args.imagery_id):
        return invalid_imagery_id_result("水体掩膜")
    source_path, imagery_dir, results_dir = resolve_imagery_paths(args.imagery_id)
    if source_path is None:
        return imagery_not_found_result(args.imagery_id)
    results_dir.mkdir(parents=True, exist_ok=True)

    # 波段角色解析（A4）：模型显式给出的波段参数优先；未显式给出的用影像
    # band_roles 覆盖 GF-2 默认值。
    try:
        bands = await asyncio.to_thread(
            resolve_spectral_bands,
            source_path,
            {"green": args.green_band, "nir": args.nir_band},
            explicit={"green_band", "nir_band"} & args.model_fields_set,
        )
    except ValueError as exc:
        return _error_result(f"水体掩膜失败: {exc}", getattr(exc, "code", "band_roles_unknown"))

    band_error = await validate_band_indices(source_path, bands)
    if band_error:
        return invalid_bands_result("水体掩膜", band_error)

    settings = get_settings()
    if not settings.rs_tools_mcp_use_docker:
        return _error_result("水体掩膜失败: RS Tools Docker MCP 未启用。", "mcp_disabled")
    payload = {
        "green_band": bands["green"],
        "nir_band": bands["nir"],
        "threshold": args.threshold,
    }
    try:
        stats = await _client(settings).call_tool(
            "extract_water_mask",
            source_path=source_path,
            output_dir=results_dir,
            arguments=payload,
        )
    except (FileNotFoundError, asyncio.TimeoutError, MCPCallError) as exc:
        logger.warning("Water mask failed: %s", exc)
        if isinstance(exc, MCPCallError) and "unexpected keyword argument 'threshold'" in str(exc):
            return _error_result("水体工具镜像不支持指定的固定 NDWI 阈值，请核对工具版本。", "water_tool_version_mismatch")
        code, classified_message = classify_rs_tool_failure(exc)
        return _error_result(
            classified_message or "水体掩膜失败，请稍后重试或检查影像与服务状态。", code
        )
    except Exception as exc:
        logger.exception("Water mask unexpected error: %s", exc)
        return _error_result("水体掩膜失败，请稍后重试或检查影像与服务状态。", "unexpected_error")

    try:
        stats = validated_water_stats(stats, args.threshold)
    except ValueError as exc:
        return _error_result(f"水体掩膜的统计结果无法核验：{exc}", "water_statistics_unverified")
    result_filename = stats.get("output_png")
    if (not isinstance(result_filename, str) or Path(result_filename).name != result_filename
            or not result_filename.lower().endswith(".png")
            or (results_dir / result_filename).is_symlink() or not (results_dir / result_filename).is_file()
            or (results_dir / result_filename).stat().st_size == 0):
        return _error_result("水体掩膜缺少本次计算可访问的预览文件。", "artifact_publication_failed")
    mask_filename = stats.get("output_tif")
    if (not isinstance(mask_filename, str) or Path(mask_filename).name != mask_filename
            or not mask_filename.lower().endswith((".tif", ".tiff"))):
        return _error_result("水体工具未返回可核验的分类栅格。", "artifact_publication_failed")
    mask_path = results_dir / mask_filename
    if mask_path.is_symlink() or not mask_path.is_file():
        return _error_result("水体分类栅格不可访问。", "artifact_publication_failed")
    try:
        stats = await asyncio.to_thread(checked_mask_counts, source_path, mask_path, stats)
    except (ValueError, OSError) as exc:
        return _error_result(f"水体掩膜与统计无法核对：{exc}", "water_statistics_unverified")
    stats = {**stats, "resolved_bands": bands}
    execution_info = ToolExecutionInfo(mode="docker_mcp", fallback_used=False)
    geospatial_result = {
        "type": "water_mask",
        "imagery_id": args.imagery_id,
        "result_url": f"/api/imagery/{args.imagery_id}/results/{result_filename}",
        "bounds": read_bounds(imagery_dir / "metadata.json"),
        "stats": {
            **provenance_stats(stats, bands),
            "water_pixels": stats["water_pixels"],
            "non_water_pixels": stats["non_water_pixels"],
            "nodata_pixels": stats["nodata_pixels"],
            "total_pixels": stats["total_pixels"],
            "valid_pixels": stats["valid_pixels"],
            "percentage_denominator": stats["percentage_denominator"],
            "water_pct": stats["water_pct"],
            "non_water_pct": stats.get("non_water_pct"),
            "nodata_pct": stats.get("nodata_pct"),
            "ndwi_threshold": stats.get("ndwi_threshold"),
            "threshold_method": stats.get("threshold_method"),
            "threshold_value": stats.get("threshold_value"),
        },
        "execution": execution_info.model_dump(exclude_none=True),
        "legend": {
            "label": "水体掩膜",
            "classes": [
                {"code": 0, "name": "非水体"},
                {"code": 1, "name": "水体"},
                {"code": 2, "name": "无效"},
            ],
        },
    }
    return ToolRunResult(
        tool_context=format_water_mask_context(args.imagery_id, stats, result_filename),
        result_count=1,
        query=f"extract_water_mask({args.imagery_id})",
        geospatial_result=geospatial_result,
        artifacts=[AgentArtifact(type="geospatial", payload=geospatial_result)],
        metadata=execution_metadata("docker_mcp"),
    )


def _client(settings) -> RSToolsMCPClient:
    return RSToolsMCPClient(
        image=settings.rs_tools_mcp_image,
        timeout_seconds=settings.rs_tools_docker_timeout_seconds,
        memory_limit=settings.rs_tools_mcp_memory_limit,
        cpus=settings.rs_tools_mcp_cpus,
        network=settings.rs_tools_mcp_network,
    )


def _error_result(message: str, code: str) -> ToolRunResult:
    return ToolRunResult(
        tool_context=message,
        error=code,
        metadata=execution_metadata("failed", error_code=code),
    )
