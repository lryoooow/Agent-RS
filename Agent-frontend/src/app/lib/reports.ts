import { maskNotice, maskRows, maskTitle, provenanceRows } from "./analysis-results";
import type {
  ChatTurn,
  GeospatialResult,
  RasterInspectResult,
  ToolExecutionInfo,
} from "../types";

// 分析报告：把对话中每个遥感结果投影成一条结构化报告项。纯函数、可单测、零 mock。
// 数据来源是真实的 turn.geospatialResult / turn.toolResult（后端 done 事件解析所得）。
// 不做任何意图判断，只把已有结果整理成「可读 + 可导出」的报告。

export type ReportStat = { label: string; value: string };

export type ReportEntry = {
  id: string;
  turnId: string;
  imageryId: string;
  kind: string; // 中文类型名
  title: string;
  stats: ReportStat[];
  execution?: ToolExecutionInfo | null;
};

function fmt(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "N/A";
  if (Math.abs(value) >= 100) return value.toFixed(1);
  return value.toFixed(3).replace(/\.?0+$/, "");
}

function entryFromGeospatial(turn: ChatTurn, r: GeospatialResult): ReportEntry | null {
  // 检索卡片不是分析结果（无 imagery_id），与 preview/report 一样不进报告项。
  if (r.type === "scene_search") return null;
  if (r.type === "active_fires") {
    return {
      id: `${turn.id}-geo`,
      turnId: turn.id,
      imageryId: r.sensor,
      kind: "活跃火点监测",
      title: `NASA FIRMS 火点 · ${r.total_hotspots} 处`,
      stats: [
        { label: "传感器", value: r.sensor },
        { label: "时间窗", value: `近 ${r.days} 天` },
        { label: "火点总数", value: String(r.total_hotspots) },
        { label: "高置信度", value: String(r.high_confidence_count) },
        { label: "峰值 FRP", value: `${fmt(r.max_frp_mw)} MW` },
      ],
      execution: r.execution,
    };
  }
  const base = { id: `${turn.id}-geo`, turnId: turn.id, imageryId: r.imagery_id ?? "hotspot-overlay" };
  switch (r.type) {
    case "ocr":
      return {
        ...base, kind: "文字识别", title: "OCR 文字识别",
        stats: [
          { label: "文字块", value: String(r.stats.block_count) },
          { label: "字符数", value: String(r.stats.char_count) },
          { label: "平均置信度", value: fmt(r.stats.avg_confidence) },
        ], execution: r.execution,
      };
    case "clip_reproject":
      return {
        ...base, kind: "裁剪与重投影", title: "裁剪与重投影",
        stats: [
          { label: "源坐标系", value: r.stats.src_crs ?? "未知" },
          { label: "目标坐标系", value: r.stats.dst_crs ?? "未知" },
          { label: "输出尺寸", value: `${r.stats.width ?? "?"} × ${r.stats.height ?? "?"}` },
          { label: "波段数", value: fmt(r.stats.band_count) },
        ], execution: r.execution,
      };
    case "preview":
      return null; // 预览不算分析结果
    case "report":
      return null; // 报告本身是导出成果物，不作为报告项再列入
    case "ndvi":
      return {
        ...base,
        kind: "NDVI 植被指数",
        title: "NDVI 计算",
        stats: [
          { label: "min", value: fmt(r.stats.min) },
          { label: "max", value: fmt(r.stats.max) },
          { label: "mean", value: fmt(r.stats.mean) },
          { label: "std", value: fmt(r.stats.std) },
          ...provenanceRows(r.stats),
        ],
        execution: r.execution,
      };
    case "spectral_index":
      return {
        ...base,
        kind: `光谱指数 · ${r.index_type.toUpperCase()}`,
        title: `${r.index_type.toUpperCase()} 计算`,
        stats: [
          { label: "min", value: fmt(r.stats.min) },
          { label: "max", value: fmt(r.stats.max) },
          { label: "mean", value: fmt(r.stats.mean) },
          { label: "std", value: fmt(r.stats.std) },
          ...provenanceRows(r.stats),
          ...(r.stats.nodata_pct != null
            ? [{ label: "nodata%", value: fmt(r.stats.nodata_pct) }]
            : []),
        ],
        execution: r.execution,
      };
    case "water_mask":
    case "cloud_mask":
      return { ...base, kind: maskTitle(r), title: maskTitle(r),
        stats: [...maskRows(r), { label: "使用边界", value: maskNotice(r) }], execution: r.execution };
    case "composite":
      return {
        ...base,
        kind: "波段组合",
        title: r.mode === "true_color" ? "真彩色合成" : r.mode === "false_color" ? "假彩色合成" : "波段组合",
        stats: [{ label: "波段", value: r.bands_used.join(" / ") }],
        execution: r.execution,
      };
    case "detection":
      return {
        ...base,
        kind: "目标检测",
        title: `目标检测 · ${r.detection_count} 个目标`,
        stats: [
          { label: "目标总数", value: String(r.detection_count) },
          { label: "阈值", value: fmt(r.score_threshold) },
          ...r.classes.map((c) => ({ label: c.label || c.name, value: `${c.count}` })),
        ],
        execution: r.execution,
      };
    case "segmentation":
      return {
        ...base,
        kind: "地物分类",
        title: `地物分类 · ${r.classes.length} 类`,
        stats: [
          { label: "总像元", value: String(r.total_pixels) },
          ...r.classes.map((c) => ({ label: c.label || c.name, value: `${fmt(c.percentage)}%` })),
        ],
        execution: r.execution,
      };
    case "instance_segmentation":
      return {
        ...base,
        kind: "SAM3 开放词汇实例分割",
        title: `SAM3 分割 · ${r.instance_count} 个实例`,
        stats: [
          { label: "实例总数", value: String(r.instance_count) },
          { label: "掩膜像素", value: String(r.union_pixels) },
          ...(r.area_m2 != null ? [{ label: "估算面积（m²）", value: fmt(r.area_m2) }] : []),
          ...Object.entries(r.counts).map(([concept, count]) => ({ label: concept, value: String(count) })),
        ],
        execution: r.execution,
      };
    case "change_detection":
      return {
        ...base,
        kind: `双期变化检测 · ${r.mode.toUpperCase()}`,
        title: `${r.mode.toUpperCase()} 变化检测 · ${fmt(r.changed_area_ha)} 公顷`,
        stats: [
          { label: "对比影像", value: r.after_imagery_id.slice(0, 8) },
          { label: "变化总面积", value: `${fmt(r.changed_area_ha)} 公顷` },
          { label: "变化占比", value: `${fmt(r.changed_ratio * 100)}%` },
          ...r.classes.map((c) => ({ label: c.label, value: `${fmt(c.area_ha)} 公顷` })),
        ],
        execution: r.execution,
      };
    case "spatial_overlay":
      return {
        ...base,
        kind: "空间叠置资产评估",
        title: `受影响建筑评估 · ${r.affected_count} 栋`,
        stats: [
          { label: "参考源", value: r.asset_source.toUpperCase() },
          { label: "核查总数", value: `${r.total_assets_checked} 栋` },
          { label: "受影响数", value: `${r.affected_count} 栋` },
          { label: "受影响面积", value: `${fmt(r.affected_area_m2)} m²` },
        ],
        execution: r.execution,
      };
    case "eo_foundation_segment":
      return {
        ...base,
        kind: `${r.model_name} 专向解译`,
        title: `${r.model_name} · ${r.task}`,
        stats: [
          { label: "检出占比", value: `${fmt(r.positive_ratio * 100)}%` },
          { label: "检出像元", value: String(r.positive_pixels) },
        ],
        execution: r.execution,
      };
  }
}

function entryFromToolResult(turn: ChatTurn, r: RasterInspectResult): ReportEntry {
  return {
    id: `${turn.id}-tool`,
    turnId: turn.id,
    imageryId: r.imagery_id,
    kind: "影像质检",
    title: "影像质检",
    stats: [
      { label: "分析网格", value: `${r.width} × ${r.height}` },
      ...(r.source_grid ? [{ label: "原图网格", value: `${r.source_grid.width} × ${r.source_grid.height}` }] : []),
      ...(r.resampled ? [{ label: "网格说明", value: "平台降采样，覆盖范围不变" }] : []),
      { label: "波段数", value: String(r.band_count) },
      { label: "坐标系", value: r.crs ?? "无" },
      { label: "数据类型", value: r.dtype ?? "N/A" },
    ],
    execution: r.execution,
  };
}

/** 汇总所有 turn 的分析结果为报告项列表（按出现顺序）。 */
export function reportsFromTurns(turns: ChatTurn[]): ReportEntry[] {
  const out: ReportEntry[] = [];
  for (const turn of turns) {
    if (turn.geospatialResult) {
      const entry = entryFromGeospatial(turn, turn.geospatialResult);
      if (entry) out.push(entry);
    }
    if (turn.toolResult) {
      out.push(entryFromToolResult(turn, turn.toolResult));
    }
  }
  return out;
}

/** 把报告项导出为 Markdown 文本（前端「复制为文本」用，不引依赖）。 */
export function reportsToMarkdown(entries: ReportEntry[]): string {
  if (entries.length === 0) return "（暂无分析结果）";
  const blocks = entries.map((e) => {
    const head = `## ${e.title}\n\n- 影像：${e.imageryId.slice(0, 8)}\n- 类型：${e.kind}`;
    const exec = e.execution
      ? `\n- 执行：${e.execution.mode}${e.execution.fallback_used ? "（本地回退）" : ""}`
      : "";
    const table =
      "\n\n| 指标 | 值 |\n| --- | --- |\n" +
      e.stats.map((s) => `| ${s.label} | ${s.value} |`).join("\n");
    return head + exec + table;
  });
  return blocks.join("\n\n");
}
