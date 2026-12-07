from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from app.agent.tools.common import (
    IMAGERY_ID_PATTERN,
    classify_rs_tool_failure,
    execution_metadata,
    imagery_not_found_result,
    invalid_bands_result,
    invalid_imagery_id_result,
    read_bounds,
    resolve_imagery_paths,
    validate_band_indices,
)
from app.agent.tools.ocr.formatter import format_ocr_context
from app.agent.tools.ocr.schema import OcrArguments
from app.agent.types import AgentArtifact, ToolRunResult
from app.core.settings import get_settings
from app.mcp.client import MCPCallError
from app.mcp.rs_tools_client import RSToolsMCPClient
from app.schemas.chat import ToolExecutionInfo
from app.services.raster_semantics import resolve_rgb

logger = logging.getLogger(__name__)


async def run_ocr(args: OcrArguments) -> ToolRunResult:
    if not IMAGERY_ID_PATTERN.fullmatch(args.imagery_id):
        return invalid_imagery_id_result("影像 OCR")
    source_path, imagery_dir, results_dir = resolve_imagery_paths(args.imagery_id)
    if source_path is None:
        return imagery_not_found_result(args.imagery_id)
    results_dir.mkdir(parents=True, exist_ok=True)

    try:
        requested = {"red": args.red_band} if args.grayscale else {"red": args.red_band, "green": args.green_band, "blue": args.blue_band}
        if args.grayscale and "red_band" in args.model_fields_set:
            bands = {"channel_gray": args.red_band}  # An explicitly chosen display channel is not claimed to be red light.
        else:
            bands = await asyncio.to_thread(resolve_rgb, source_path, requested,
                explicit={name + "_band" for name in requested} & args.model_fields_set)
            args = args.model_copy(update={name + "_band": index for name, index in bands.items()})
    except ValueError as exc:
        return invalid_bands_result("影像 OCR", str(exc))
    band_error = await validate_band_indices(source_path, bands)
    if band_error:
        return invalid_bands_result("影像 OCR", band_error)

    settings = get_settings()
    if not settings.rs_doc_mcp_use_docker:
        return _error_result("影像 OCR 失败: RS Doc Docker MCP 未启用。", "mcp_disabled")
    payload = {
        "red_band": args.red_band,
        "green_band": args.green_band,
        "blue_band": args.blue_band,
        "grayscale": args.grayscale,
        "max_dimension": args.max_dimension,
        "min_confidence": args.min_confidence,
    }
    try:
        stats = await _client(settings).call_tool(
            "ocr_recognize",
            source_path=source_path,
            output_dir=results_dir,
            arguments=payload,
        )
    except (FileNotFoundError, asyncio.TimeoutError, MCPCallError) as exc:
        logger.warning("OCR failed: %s", exc)
        code, classified_message = classify_rs_tool_failure(exc)
        return _error_result(classified_message or "影像 OCR 失败，请稍后重试或检查影像与服务状态。", code)
    except Exception as exc:
        logger.exception("OCR unexpected error: %s", exc)
        return _error_result("影像 OCR 失败，请稍后重试或检查影像与服务状态。", "unexpected_error")

    max_chars = settings.ai_context_max_tool_chars
    full_text = str(stats.get("full_text") or "")
    block_count = int(stats.get("block_count") or 0)
    execution_info = ToolExecutionInfo(mode="docker_mcp", fallback_used=False)
    geospatial_result = {
        "type": "ocr",
        "imagery_id": args.imagery_id,
        "bounds": read_bounds(imagery_dir / "metadata.json"),
        "stats": {
            "block_count": block_count,
            "char_count": int(stats.get("char_count") or len(full_text)),
            "avg_confidence": stats.get("avg_confidence"),
            "min_confidence_seen": stats.get("min_confidence_seen"),
            "grayscale": bool(stats.get("grayscale")),
        },
        "execution": execution_info.model_dump(exclude_none=True),
    }
    detail = stats.get("output_json")
    if isinstance(detail, str) and Path(detail).name == detail and (results_dir / detail).is_file():
        geospatial_result["download_url"] = f"/api/imagery/{args.imagery_id}/results/{detail}"
    return ToolRunResult(
        tool_context=format_ocr_context(args.imagery_id, stats, max_chars=max_chars),
        result_count=block_count,
        query=f"ocr_recognize({args.imagery_id})",
        geospatial_result=geospatial_result,
        artifacts=[AgentArtifact(type="geospatial", payload=geospatial_result)],
        metadata=execution_metadata("docker_mcp"),
    )


def _client(settings) -> RSToolsMCPClient:
    return RSToolsMCPClient(
        image=settings.rs_doc_mcp_image,
        timeout_seconds=settings.rs_doc_docker_timeout_seconds,
        memory_limit=settings.rs_doc_mcp_memory_limit,
        cpus=settings.rs_doc_mcp_cpus,
        network=settings.rs_doc_mcp_network,
    )


def _error_result(message: str, code: str) -> ToolRunResult:
    return ToolRunResult(
        tool_context=message,
        error=code,
        metadata=execution_metadata("failed", error_code=code),
    )
