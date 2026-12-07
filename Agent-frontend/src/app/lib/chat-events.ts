import type { Dispatch, SetStateAction } from "react";
import type { StreamHandlers } from "./sse";
import { isHiddenAgentStatus, isToolRunningStatus, isToolSettlingStatus, updateToolRuns } from "./agent-status";
import {
  appendThinkingSummary,
  appendToTurn,
  completeThinkingSummary,
  updateAnalysisStatus,
  uid,
  updateTurn,
} from "./turns";
import { normalizeThinkingSummaryStage } from "./thinking-summary";
import { isSafeSameOriginUrl } from "./urls";
import { parseAnalysisProvenance, parseMaskLegend, parseMaskStats } from "./analysis-results";
import type {
  AgentStatus,
  AnalysisStatus,
  ChatResponse,
  ChatTurn,
  GeospatialResult,
  LegendInfo,
  RasterCapabilities,
  TaskFailure,
  ToolExecutionInfo,
  ToolResult,
  Usage,
} from "../types";

type SetTurns = Dispatch<SetStateAction<ChatTurn[]>>;

export function createStreamHandlers(
  setTurns: SetTurns,
  assistantId: string,
  onConversationId?: (conversationId: string) => void,
  onMapControl?: (target: Record<string, unknown>) => void,
): StreamHandlers {
  let receivedMapControl = false;
  return {
    onMeta: (data) => {
      if (typeof data.conversation_id === "string") {
        onConversationId?.(data.conversation_id);
      }
      setTurns((prev) =>
        updateTurn(prev, assistantId, {
          model: typeof data.model === "string" ? data.model : undefined,
          provider: typeof data.provider === "string" ? data.provider : undefined,
        }),
      );
    },
    onDelta: (content) => {
      setTurns((prev) => appendToTurn(prev, assistantId, content));
    },
    onThinkingSummary: (data) => {
      const stage = normalizeThinkingSummaryStage(data.stage);
      if (!stage) return;
      setTurns((prev) => appendThinkingSummary(prev, assistantId, stage));
    },
    onMapControl: (target) => {
      receivedMapControl = true;
      onMapControl?.(target);
    },
    onAnalysisStatus: (data) => {
      const status = normalizeAnalysisStatus(data.status);
      if (!status) return;
      const label = typeof data.label === "string" ? data.label : undefined;
      setTurns((prev) => updateAnalysisStatus(prev, assistantId, status, label));
    },
    onAgentStatus: (data) => {
      const status = normalizeAgentStatus(data.status);
      if (!status) return;
      const label = typeof data.label === "string" ? data.label : undefined;
      const failureUpdate: { taskFailure?: TaskFailure } = {};
      if ("task_failure" in data) {
        failureUpdate.taskFailure = parseTaskFailure(data.task_failure);
      } else if (status === "tool_execution_failed") {
        failureUpdate.taskFailure = {
          tool_name: typeof data.tool_name === "string" ? data.tool_name : "tool",
          error_code: typeof data.error_code === "string" ? data.error_code : "tool_error",
          label: label || "工具执行失败",
        };
      } else if (status === "tool_execution_completed") {
        failureUpdate.taskFailure = undefined;
      }
      // AutoGen 路由/选人等内部步骤只记录 agentStatus，不覆盖顶部进度行，
      // 避免“正在思考中”被框架调度噪声闪掉。
      if (isHiddenAgentStatus(status)) {
        setTurns((prev) =>
          updateTurn(prev, assistantId, { agentStatus: status, agentLabel: label, ...failureUpdate }),
        );
        return;
      }
      // 顶部进度行（阶段摘要）与工具气泡分离：
      // - agentLabel 始终保留后端精确标签（如"正在进行地物分类"），喂工具气泡。
      // - analysisLabel 走干净的 4 段进度：执行态显示具体工具名（第 2 段），
      //   执行后态统一"正在梳理结果"（第 3 段），final_answering→"正在生成回复"。
      let analysisStatus: AnalysisStatus;
      let analysisLabel: string | undefined;
      if (status === "final_answering") {
        analysisStatus = "answering";
        analysisLabel = "正在生成回复...";
      } else if (isToolRunningStatus(status)) {
        analysisStatus = "preparing";
        analysisLabel = label; // 具体工具名（第 2 段，动态随任务变化）
      } else if (isToolSettlingStatus(status)) {
        analysisStatus = "preparing";
        analysisLabel = "正在梳理结果...";
      } else {
        analysisStatus = "preparing";
        analysisLabel = label;
      }
      setTurns((prev) => {
        const turn = prev.find(item => item.id === assistantId);
        if (!turn) return prev;
        const runId = data.child_run_id;
        if (runId && status === "tool_execution_progress" && (turn.finishReason || turn.analysisStatus === "complete"))
          return prev;
        const toolRuns = typeof runId === "string" && runId.length > 0
          ? updateToolRuns(turn.toolRuns, status, runId, label, data.percent)
          : turn.toolRuns;
        if (status === "tool_execution_progress" && toolRuns === turn.toolRuns && runId) return prev;
        return updateTurn(prev, assistantId, {
          agentStatus: status,
          agentLabel: label,
          toolRuns,
          analysisStatus,
          analysisLabel,
          ...failureUpdate,
        });
      });
    },
    onDone: (data) => {
      if (!receivedMapControl && data.map_target && typeof data.map_target === "object") {
        onMapControl?.(data.map_target as Record<string, unknown>);
      }
      const geospatialResult = parseGeospatialResult(data.geospatial_result);
      const toolResult = parseToolResult(data.tool_result);
      const finishReason = typeof data.finish_reason === "string" ? data.finish_reason : undefined;
      const failed = finishReason === "error";
      setTurns((prev) => {
        const taskFailure = "task_failure" in data
          ? parseTaskFailure(data.task_failure)
          : prev.find(turn => turn.id === assistantId)?.taskFailure;
        return completeThinkingSummary(
          updateTurn(prev, assistantId, {
          analysisStatus: failed ? "answering" : "complete",
          analysisLabel: failed ? "回答生成失败" : taskFailure?.label ?? "处理完成",
          error: failed,
          usage: data.usage as Usage | undefined,
          finishReason,
          retrievedChunks:
            typeof data.retrieved_chunks === "number" ? data.retrieved_chunks : undefined,
          ragTrace:
            data.rag_trace && typeof data.rag_trace === "object"
              ? (data.rag_trace as Record<string, unknown>)
              : undefined,
          agentTrace:
            data.agent_trace && typeof data.agent_trace === "object"
              ? (data.agent_trace as Record<string, unknown>)
              : undefined,
          selectedImageryId: typeof data.active_imagery_id === "string" ? data.active_imagery_id : undefined,
          geospatialResult,
          toolResult,
          taskFailure,
          }),
          assistantId,
        );
      });
    },
  };
}

export function appendAssistantResponse(setTurns: SetTurns, data: ChatResponse) {
  const geospatialResult = parseGeospatialResult(data.geospatial_result);
  const toolResult = parseToolResult(data.tool_result);
  setTurns((prev) => [
    ...prev,
    {
      id: uid(),
      role: "assistant",
      content: data.content ?? "",
      model: data.model,
      provider: data.provider,
      usage: data.usage,
      finishReason: data.finish_reason,
      retrievedChunks: data.retrieved_chunks,
      ragTrace: data.rag_trace,
      agentTrace: data.agent_trace,
      selectedImageryId: typeof data.active_imagery_id === "string" ? data.active_imagery_id : undefined,
      geospatialResult,
      toolResult,
      taskFailure: parseTaskFailure(data.task_failure),
    },
  ]);
}

function normalizeAnalysisStatus(value: unknown): AnalysisStatus | null {
  if (value === "analyzing" || value === "preparing" || value === "answering" || value === "complete") {
    return value;
  }
  return null;
}

function normalizeAgentStatus(value: unknown): AgentStatus | null {
  if (
    value === "context_assembled" ||
    value === "routing_selected" ||
    value === "agent_selected" ||
    value === "tool_requested" ||
    value === "child_agent_running" ||
    value === "tool_execution_started" ||
    value === "tool_execution_progress" ||
    value === "tool_execution_completed" ||
    value === "tool_execution_failed" ||
    value === "tool_context_ready" ||
    value === "geospatial_result_ready" ||
    value === "final_answering"
  ) {
    return value;
  }
  return null;
}

export function parseGeospatialResult(value: unknown): GeospatialResult | undefined {
  if (!value || typeof value !== "object") return undefined;
  const candidate = value as Record<string, unknown>;
  if (candidate.type === "ocr" || candidate.type === "clip_reproject") {
    if (typeof candidate.imagery_id !== "string" || !candidate.stats || typeof candidate.stats !== "object") return undefined;
    if (candidate.bounds != null && !isBounds(candidate.bounds)) return undefined;
    const stats = candidate.stats as Record<string, unknown>;
    const common = {
      imagery_id: candidate.imagery_id,
      bounds: candidate.bounds ?? null,
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
    if (candidate.type === "ocr") {
      if (!isCount(stats.block_count) || !isCount(stats.char_count)) return undefined;
      const download = candidate.download_url;
      const download_url = isSafeSameOriginUrl(download) && download.startsWith(`/api/imagery/${candidate.imagery_id}/results/`) ? download : undefined;
      return { type: "ocr", ...common, download_url, stats: {
        block_count: stats.block_count, char_count: stats.char_count,
        avg_confidence: numberOrNull(stats.avg_confidence),
        min_confidence_seen: numberOrNull(stats.min_confidence_seen),
        grayscale: stats.grayscale === true,
      } };
    }
    if (!isSafeSameOriginUrl(candidate.result_url) || !isSafeSameOriginUrl(candidate.download_url)) return undefined;
    if (["width", "height", "band_count"].some(key => stats[key] != null && (!isCount(stats[key]) || stats[key] === 0))) return undefined;
    return { type: "clip_reproject", ...common,
      result_url: candidate.result_url, download_url: candidate.download_url,
      stats: {
        src_crs: typeof stats.src_crs === "string" ? stats.src_crs : null,
        dst_crs: typeof stats.dst_crs === "string" ? stats.dst_crs : null,
        width: numberOrNull(stats.width), height: numberOrNull(stats.height), band_count: numberOrNull(stats.band_count),
        clipped: stats.clipped === true, reprojected: stats.reprojected === true,
      },
    };
  }
  // 报告结果形态独立（无 result_url/bounds，带 download_url），先于通用校验单独处理。
  if (candidate.type === "report") {
    if (typeof candidate.imagery_id !== "string") return undefined;
    if (!isSafeSameOriginUrl(candidate.download_url)) return undefined;
    return {
      type: "report",
      imagery_id: candidate.imagery_id,
      filename: typeof candidate.filename === "string" ? candidate.filename : "report.docx",
      download_url: candidate.download_url,
    };
  }
  // 影像检索结果形态独立：场景卡片数组（无 result_url/bounds，带 preview/download_url）。
  if (candidate.type === "scene_search") {
    if (!Array.isArray(candidate.scenes)) return undefined;
    const scenes = candidate.scenes
      .map((raw) => (raw && typeof raw === "object" ? (raw as Record<string, unknown>) : null))
      .filter((item): item is Record<string, unknown> => item !== null)
      .map((item) => {
        if (typeof item.key !== "string" || !isSafeSameOriginUrl(item.preview_url)) return null;
        if (!isSafeSameOriginUrl(item.download_url)) return null;
        if (!Array.isArray(item.bbox) || item.bbox.length !== 4) return null;
        return {
          key: item.key,
          satellite: typeof item.satellite === "string" ? item.satellite : "",
          item_id: typeof item.item_id === "string" ? item.item_id : item.key,
          datetime: typeof item.datetime === "string" ? item.datetime : "",
          cloud_cover: typeof item.cloud_cover === "number" ? item.cloud_cover : null,
          bbox: item.bbox as number[],
          resolution_m: typeof item.resolution_m === "number" ? item.resolution_m : null,
          display_name: typeof item.display_name === "string" ? item.display_name : "",
          preview_url: item.preview_url,
          download_url: item.download_url,
        };
      })
      .filter((item): item is NonNullable<typeof item> => item !== null);
    return {
      type: "scene_search",
      scenes,
      notes: Array.isArray(candidate.notes)
        ? candidate.notes.filter((n) => typeof n === "string")
        : undefined,
    };
  }
  if (candidate.type === "spatial_overlay") {
    const imageryId = typeof candidate.imagery_id === "string" && candidate.imagery_id.trim()
      ? candidate.imagery_id
      : null;
    const rawBounds = candidate.bounds;
    const bounds = rawBounds == null ? null : isBounds(rawBounds) ? rawBounds : null;
    const geojson_url = isSafeSameOriginUrl(candidate.geojson_url) ? candidate.geojson_url : null;
    const rawBreakdown = candidate.class_breakdown && typeof candidate.class_breakdown === "object"
      ? (candidate.class_breakdown as Record<string, unknown>) : {};
    const class_breakdown = Object.fromEntries(
      Object.entries(rawBreakdown).filter((entry): entry is [string, number] => typeof entry[1] === "number"),
    );
    const rawFc = candidate.affected_geojson;
    const affected_geojson =
      rawFc &&
      typeof rawFc === "object" &&
      (rawFc as Record<string, unknown>).type === "FeatureCollection" &&
      Array.isArray((rawFc as Record<string, unknown>).features)
        ? (rawFc as GeoJSON.FeatureCollection)
        : null;
    const hotspots = parseHotspotList(candidate.hotspots);
    const rawFireSummary =
      candidate.active_fires_summary && typeof candidate.active_fires_summary === "object"
        ? (candidate.active_fires_summary as Record<string, unknown>)
        : null;
    const active_fires_summary = rawFireSummary
      ? {
          sensor: typeof rawFireSummary.sensor === "string" ? rawFireSummary.sensor : undefined,
          days: typeof rawFireSummary.days === "number" ? rawFireSummary.days : undefined,
          place_label: typeof rawFireSummary.place_label === "string" ? rawFireSummary.place_label : null,
          data_source: typeof rawFireSummary.data_source === "string" ? rawFireSummary.data_source : null,
          total_hotspots: typeof rawFireSummary.total_hotspots === "number" ? rawFireSummary.total_hotspots : hotspots.length,
          high_confidence_count: typeof rawFireSummary.high_confidence_count === "number" ? rawFireSummary.high_confidence_count : 0,
          max_frp_mw: typeof rawFireSummary.max_frp_mw === "number" ? rawFireSummary.max_frp_mw : 0,
          latest_detection_utc: typeof rawFireSummary.latest_detection_utc === "string" ? rawFireSummary.latest_detection_utc : undefined,
          cluster_bbox: Array.isArray(rawFireSummary.cluster_bbox) ? rawFireSummary.cluster_bbox.filter((n): n is number => typeof n === "number") : null,
          query_bbox: Array.isArray(rawFireSummary.query_bbox) ? rawFireSummary.query_bbox.filter((n): n is number => typeof n === "number") : null,
        }
      : null;
    return {
      type: "spatial_overlay",
      imagery_id: imageryId,
      mask_filename: typeof candidate.mask_filename === "string" ? candidate.mask_filename : null,
      buffer_radius_m: typeof candidate.buffer_radius_m === "number" ? candidate.buffer_radius_m : null,
      evaluated_hotspot_count: typeof candidate.evaluated_hotspot_count === "number" ? candidate.evaluated_hotspot_count : null,
      asset_source: typeof candidate.asset_source === "string" ? candidate.asset_source : "osm",
      fallback_note: typeof candidate.fallback_note === "string" ? candidate.fallback_note : null,
      geojson_url,
      affected_geojson,
      hotspots: hotspots.length > 0 ? hotspots : undefined,
      active_fires_summary,
      map_target: candidate.map_target && typeof candidate.map_target === "object" ? (candidate.map_target as Record<string, unknown>) : null,
      bounds,
      total_assets_checked: typeof candidate.total_assets_checked === "number" ? candidate.total_assets_checked : 0,
      affected_count: typeof candidate.affected_count === "number" ? candidate.affected_count : 0,
      affected_area_m2: typeof candidate.affected_area_m2 === "number" ? candidate.affected_area_m2 : 0,
      class_breakdown,
      top_affected: Array.isArray(candidate.top_affected)
        ? candidate.top_affected.filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
        : [],
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
  }
  if (candidate.type === "active_fires") {
    const top_hotspots = parseHotspotList(candidate.top_hotspots);
    const hotspots = parseHotspotList(candidate.hotspots);
    return {
      type: "active_fires",
      sensor: typeof candidate.sensor === "string" ? candidate.sensor : "VIIRS",
      days: typeof candidate.days === "number" ? candidate.days : 1,
      place_label: typeof candidate.place_label === "string" ? candidate.place_label : null,
      data_source: typeof candidate.data_source === "string" ? candidate.data_source : null,
      query_bbox: Array.isArray(candidate.query_bbox) ? candidate.query_bbox.filter((n): n is number => typeof n === "number") : null,
      map_target: candidate.map_target && typeof candidate.map_target === "object" ? (candidate.map_target as Record<string, unknown>) : null,
      total_hotspots: typeof candidate.total_hotspots === "number" ? candidate.total_hotspots : 0,
      high_confidence_count: typeof candidate.high_confidence_count === "number" ? candidate.high_confidence_count : 0,
      max_frp_mw: typeof candidate.max_frp_mw === "number" ? candidate.max_frp_mw : 0,
      mean_frp_mw: typeof candidate.mean_frp_mw === "number" ? candidate.mean_frp_mw : 0,
      latest_detection_utc: typeof candidate.latest_detection_utc === "string" ? candidate.latest_detection_utc : "",
      cluster_bbox: Array.isArray(candidate.cluster_bbox) ? candidate.cluster_bbox.filter((n): n is number => typeof n === "number") : null,
      top_hotspots,
      hotspots: hotspots.length > 0 ? hotspots : top_hotspots,
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
  }
  if (candidate.type === "change_detection") {
    if (typeof candidate.imagery_id !== "string" || !isSafeSameOriginUrl(candidate.result_url)) return undefined;
    const bounds = candidate.bounds == null ? null : isBounds(candidate.bounds) ? candidate.bounds : null;
    const rawClasses = Array.isArray(candidate.classes) ? candidate.classes : [];
    return {
      type: "change_detection",
      mode: typeof candidate.mode === "string" ? candidate.mode : "dnbr",
      imagery_id: candidate.imagery_id,
      after_imagery_id: typeof candidate.after_imagery_id === "string" ? candidate.after_imagery_id : "",
      result_url: candidate.result_url,
      tif_url: isSafeSameOriginUrl(candidate.tif_url) ? candidate.tif_url : null,
      mask_filename: typeof candidate.mask_filename === "string" ? candidate.mask_filename : null,
      bounds,
      changed_area_ha: typeof candidate.changed_area_ha === "number" ? candidate.changed_area_ha : 0,
      changed_ratio: typeof candidate.changed_ratio === "number" ? candidate.changed_ratio : 0,
      classes: rawClasses
        .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
        .map((item) => ({
          code: typeof item.code === "number" ? item.code : undefined,
          label: typeof item.label === "string" ? item.label : "变化类别",
          pixels: typeof item.pixels === "number" ? item.pixels : undefined,
          area_ha: typeof item.area_ha === "number" ? item.area_ha : 0,
          ratio: typeof item.ratio === "number" ? item.ratio : 0,
          color: typeof item.color === "string" ? item.color : undefined,
        })),
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
  }
  if (candidate.type === "eo_foundation_segment") {
    if (typeof candidate.imagery_id !== "string" || !isSafeSameOriginUrl(candidate.result_url)) return undefined;
    const bounds = candidate.bounds == null ? null : isBounds(candidate.bounds) ? candidate.bounds : null;
    return {
      type: "eo_foundation_segment",
      task: typeof candidate.task === "string" ? candidate.task : "flood",
      model_name: typeof candidate.model_name === "string" ? candidate.model_name : "Prithvi-EO-2.0",
      imagery_id: candidate.imagery_id,
      result_url: candidate.result_url,
      tif_url: isSafeSameOriginUrl(candidate.tif_url) ? candidate.tif_url : null,
      mask_filename: typeof candidate.mask_filename === "string" ? candidate.mask_filename : null,
      bounds,
      positive_ratio: typeof candidate.positive_ratio === "number" ? candidate.positive_ratio : 0,
      positive_pixels: typeof candidate.positive_pixels === "number" ? candidate.positive_pixels : 0,
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
  }
  if (
    candidate.type !== "preview" &&
    candidate.type !== "ndvi" &&
    candidate.type !== "spectral_index" &&
    candidate.type !== "water_mask" &&
    candidate.type !== "cloud_mask" &&
    candidate.type !== "composite" &&
    candidate.type !== "detection" &&
    candidate.type !== "segmentation" &&
    candidate.type !== "instance_segmentation"
  ) {
    return undefined;
  }
  if (typeof candidate.imagery_id !== "string") return undefined;
  if (!isSafeSameOriginUrl(candidate.result_url)) return undefined;
  const bounds = candidate.bounds;
  if (bounds !== null && !isBounds(bounds)) return undefined;

  const base = {
    imagery_id: candidate.imagery_id,
    result_url: candidate.result_url,
    bounds,
  };
  if (candidate.type === "preview") {
    return { type: "preview", ...base };
  }
  if (candidate.type === "composite") {
    if (typeof candidate.mode !== "string") return undefined;
    if (!Array.isArray(candidate.bands_used) || !candidate.bands_used.every((item) => typeof item === "number")) {
      return undefined;
    }
    return {
      type: "composite",
      ...base,
      mode: candidate.mode,
      bands_used: candidate.bands_used,
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
  }
  if (candidate.type === "detection") {
    return {
      type: "detection",
      ...base,
      model_name: typeof candidate.model_name === "string" ? candidate.model_name : null,
      device: typeof candidate.device === "string" ? candidate.device : null,
      bands_used: Array.isArray(candidate.bands_used) && candidate.bands_used.every((b) => typeof b === "number") ? candidate.bands_used : null,
      vector_url: typeof candidate.vector_url === "string" ? candidate.vector_url : null,
      detections_url: typeof candidate.detections_url === "string" ? candidate.detections_url : null,
      detection_count: typeof candidate.detection_count === "number" ? candidate.detection_count : 0,
      score_threshold: typeof candidate.score_threshold === "number" ? candidate.score_threshold : 0,
      classes: parseDetectionClasses(candidate.classes),
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
  }
  if (candidate.type === "segmentation") {
    return {
      type: "segmentation",
      target_class: candidate.target_class === "building" ? "building" : "all",
      raster_url: typeof candidate.raster_url === "string" ? candidate.raster_url : null,
      building_mask_url: typeof candidate.building_mask_url === "string" ? candidate.building_mask_url : null,
      ...base,
      total_pixels: typeof candidate.total_pixels === "number" ? candidate.total_pixels : 0,
      classes: parseSegmentationClasses(candidate.classes),
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
  }
  if (candidate.type === "instance_segmentation") {
    const rawCounts = candidate.counts && typeof candidate.counts === "object"
      ? (candidate.counts as Record<string, unknown>)
      : {};
    const counts = Object.fromEntries(
      Object.entries(rawCounts).filter((entry): entry is [string, number] => typeof entry[1] === "number"),
    );
    return {
      type: "instance_segmentation",
      ...base,
      resampled: candidate.resampled === true,
      inference_grid: candidate.inference_grid && typeof candidate.inference_grid === "object"
        && typeof (candidate.inference_grid as Record<string, unknown>).width === "number"
        && typeof (candidate.inference_grid as Record<string, unknown>).height === "number"
        ? candidate.inference_grid as { width: number; height: number } : null,
      model_name: typeof candidate.model_name === "string" ? candidate.model_name : "SAM3",
      device: typeof candidate.device === "string" ? candidate.device : null,
      concepts: Array.isArray(candidate.concepts) ? candidate.concepts.filter((item): item is string => typeof item === "string") : [],
      instance_count: typeof candidate.instance_count === "number" ? candidate.instance_count : 0,
      counts,
      union_pixels: typeof candidate.union_pixels === "number" ? candidate.union_pixels : 0,
      area_m2: typeof candidate.area_m2 === "number" ? candidate.area_m2 : null,
      mask_url: typeof candidate.mask_url === "string" ? candidate.mask_url : null,
      instance_raster_url: typeof candidate.instance_raster_url === "string" ? candidate.instance_raster_url : null,
      vector_url: typeof candidate.vector_url === "string" ? candidate.vector_url : null,
      instances_url: typeof candidate.instances_url === "string" ? candidate.instances_url : null,
      metrics_url: typeof candidate.metrics_url === "string" ? candidate.metrics_url : null,
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    };
  }
  if (candidate.type === "water_mask" || candidate.type === "cloud_mask") {
    const stats = parseMaskStats(candidate.stats);
    if (!stats) return undefined;
    return { type: candidate.type, ...base, stats,
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
      legend: parseMaskLegend(candidate.legend) };
  }
  if (!isStats(candidate.stats)) return undefined;
  if (candidate.type === "spectral_index") {
    if (typeof candidate.index_type !== "string") return undefined;
    const stats = candidate.stats as {
      min: number;
      max: number;
      mean: number;
      std: number;
      nodata_pct?: number;
      index_type?: string;
    };
    return {
      type: "spectral_index",
      ...base,
      index_type: candidate.index_type,
      stats: {
        min: stats.min, max: stats.max, mean: stats.mean, std: stats.std,
        ...parseAnalysisProvenance(candidate.stats as Record<string, unknown>),
        index_type: typeof stats.index_type === "string" ? stats.index_type : candidate.index_type,
      },
      execution: isExecution(candidate.execution) ? candidate.execution : undefined,
      legend: parseLegend(candidate.legend),
    };
  }
  return {
    type: "ndvi",
    ...base,
    stats: { min: candidate.stats.min, max: candidate.stats.max, mean: candidate.stats.mean, std: candidate.stats.std,
      ...parseAnalysisProvenance(candidate.stats as Record<string, unknown>) },
    execution: isExecution(candidate.execution) ? candidate.execution : undefined,
    legend: parseLegend(candidate.legend),
  };
}

export function parseToolResult(value: unknown): ToolResult | undefined {
  if (!value || typeof value !== "object") return undefined;
  const candidate = value as Record<string, unknown>;
  if (candidate.type !== "raster_inspect") return undefined;
  if (typeof candidate.imagery_id !== "string") return undefined;
  if (typeof candidate.width !== "number") return undefined;
  if (typeof candidate.height !== "number") return undefined;
  if (typeof candidate.band_count !== "number") return undefined;
  const bounds = candidate.bounds;
  if (bounds != null && !isBounds(bounds)) return undefined;
  const pixelSize = candidate.pixel_size;
  if (pixelSize != null && !isPixelSize(pixelSize)) return undefined;
  return {
    type: "raster_inspect",
    source_grid: parseRasterGrid(candidate.source_grid),
    analysis_grid: parseRasterGrid(candidate.analysis_grid),
    resampled: candidate.resampled === true,
    bounds_wgs84: isBounds(candidate.bounds_wgs84) ? candidate.bounds_wgs84 : null,
    center_wgs84: isPixelSize(candidate.center_wgs84) ? candidate.center_wgs84 : null,
    imagery_id: candidate.imagery_id,
    width: candidate.width,
    height: candidate.height,
    band_count: candidate.band_count,
    crs: typeof candidate.crs === "string" ? candidate.crs : null,
    bounds: bounds ?? null,
    dtype: typeof candidate.dtype === "string" ? candidate.dtype : null,
    pixel_size: pixelSize ?? null,
    nodata:
      typeof candidate.nodata === "number" || typeof candidate.nodata === "string"
        ? candidate.nodata
        : null,
    capabilities: parseCapabilities(candidate.capabilities),
    per_band_stats: parseBandStats(candidate.per_band_stats),
    execution: isExecution(candidate.execution) ? candidate.execution : undefined,
  };
}

export function parseTaskFailure(value: unknown): TaskFailure | undefined {
  if (!value || typeof value !== "object") return undefined;
  const { tool_name, error_code, label } = value as Record<string, unknown>;
  if (typeof tool_name !== "string" || !tool_name.trim() ||
      typeof error_code !== "string" || !error_code.trim() ||
      typeof label !== "string" || !label.trim()) return undefined;
  return { tool_name, error_code, label };
}

function parseHotspotList(value: unknown) {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"))
    .filter((item) => typeof item.lat === "number" && typeof item.lon === "number")
    .map((item) => ({
      lat: item.lat as number,
      lon: item.lon as number,
      frp_mw: typeof item.frp_mw === "number" ? item.frp_mw : 0,
      confidence: typeof item.confidence === "string" ? item.confidence : undefined,
      acq_utc: typeof item.acq_utc === "string" ? item.acq_utc : undefined,
      daynight: typeof item.daynight === "string" ? item.daynight : undefined,
    }));
}

function parseRasterGrid(value: unknown) {
  if (!value || typeof value !== "object") return null;
  const grid = value as Record<string, unknown>;
  if (typeof grid.width !== "number" || typeof grid.height !== "number") return null;
  return { width: grid.width, height: grid.height,
    pixel_size: isPixelSize(grid.pixel_size) ? grid.pixel_size : null,
    crs: typeof grid.crs === "string" ? grid.crs : null };
}

function isBounds(value: unknown): value is [number, number, number, number] {
  return Array.isArray(value) && value.length === 4 && value.every((item) => typeof item === "number" && Number.isFinite(item));
}

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isPixelSize(value: unknown): value is [number, number] {
  return Array.isArray(value) && value.length === 2 && value.every((item) => typeof item === "number" && Number.isFinite(item));
}

function isStats(value: unknown): value is { min: number; max: number; mean: number; std: number } {
  if (!value || typeof value !== "object") return false;
  const stats = value as Record<string, unknown>;
  return ["min", "max", "mean", "std"].every((key) => typeof stats[key] === "number" && Number.isFinite(stats[key]));
}

function isExecution(value: unknown): value is ToolExecutionInfo {
  if (!value || typeof value !== "object") return false;
  const execution = value as Record<string, unknown>;
  return (
    typeof execution.mode === "string" &&
    typeof execution.fallback_used === "boolean" &&
    (execution.error_code === undefined ||
      execution.error_code === null ||
      typeof execution.error_code === "string")
  );
}

function parseDetectionClasses(value: unknown) {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    .map((item) => ({
      name: typeof item.name === "string" ? item.name : "",
      label: typeof item.label === "string" ? item.label : "",
      count: typeof item.count === "number" ? item.count : 0,
      color: typeof item.color === "string" ? item.color : "#888888",
    }));
}

function parseSegmentationClasses(value: unknown) {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    .map((item) => ({
      name: typeof item.name === "string" ? item.name : "",
      label: typeof item.label === "string" ? item.label : "",
      pixel_count: typeof item.pixel_count === "number" ? item.pixel_count : 0,
      percentage: typeof item.percentage === "number" ? item.percentage : 0,
      color: typeof item.color === "string" ? item.color : "#888888",
    }));
}

function parseLegend(value: unknown): LegendInfo | undefined {
  if (!value || typeof value !== "object") return undefined;
  const legend = value as Record<string, unknown>;
  if (typeof legend.label !== "string") return undefined;
  if (typeof legend.min !== "number" || typeof legend.max !== "number") return undefined;
  if (typeof legend.palette !== "string") return undefined;
  return {
    label: legend.label,
    min: legend.min,
    max: legend.max,
    palette: legend.palette,
  };
}

function parseCapabilities(value: unknown): RasterCapabilities {
  const capabilities = value && typeof value === "object" ? (value as Record<string, unknown>) : {};
  return {
    has_blue: capabilities.has_blue === true,
    has_green: capabilities.has_green === true,
    has_red: capabilities.has_red === true,
    has_nir: capabilities.has_nir === true,
    has_swir: capabilities.has_swir === true,
  };
}

function parseBandStats(value: unknown) {
  if (!Array.isArray(value)) return [];
  return value
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    .filter((item) => typeof item.band === "number")
    .map((item) => ({
      band: item.band as number,
      min: typeof item.min === "number" ? item.min : null,
      max: typeof item.max === "number" ? item.max : null,
      mean: typeof item.mean === "number" ? item.mean : null,
      std: typeof item.std === "number" ? item.std : null,
    }));
}

export function applyRequestError(setTurns: SetTurns, assistantId: string, shouldStream: boolean, err: unknown) {
  const message = err instanceof Error ? err.message : String(err);
  if (shouldStream) {
    setTurns((prev) =>
      prev.map((turn) =>
        turn.id === assistantId
          ? {
              ...turn,
              content: turn.content ? `${turn.content}\n\n${message}` : message,
              error: true,
            }
          : turn,
      ),
    );
    return;
  }

  setTurns((prev) => [
    ...prev,
    {
      id: uid(),
      role: "assistant",
      content: message,
      error: true,
    },
  ]);
}
