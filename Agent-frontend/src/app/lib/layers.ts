import type { ActiveFireHotspot, GeospatialActiveFiresResult, GeospatialOcrResult, GeospatialReportResult, GeospatialResult,
  GeospatialSceneSearchResult, GeospatialSpatialOverlayResult, ChatTurn, LegendInfo } from "../types";
import { maskLegend, maskRows, maskTitle } from "./analysis-results";
import { DETECTION_CLASSES, LANDCOVER_CLASSES, NDVI_RAMP, WATER_RAMP } from "../data/rs";

// 图层视图模型：地图叠加 + 右侧图层面板共用。
// 全部由对话中的真实 geospatial_result 派生，不含任何 mock。
export type LayerKind = "imagery" | "index" | "water" | "detection" | "segmentation";

export interface LegendStop {
  label: string;
  color: string;
}

export interface RSLayer {
  id: string;
  name: string;
  sublabel: string;
  kind: LayerKind;
  visible: boolean;
  opacity: number; // 0..1
  color: string;
  legend?: LegendStop[];
  /** 真实结果图片 URL（相对 /api，地图用 image source 叠加）。 */
  url?: string;
  /** 矢量叠加数据（活跃火点 / 受影响建筑 GeoJSON，地图用 geojson source 叠加）。 */
  vectorData?: GeoJSON.FeatureCollection;
  vectorStyle?: "active_fires" | "spatial_overlay";
  /** [west, south, east, north]，地图据此 fitBounds + 四角定位。 */
  bounds?: [number, number, number, number] | null;
  imageryId: string;
  meta?: Record<string, string>;
}

type LayerOverride = { visible?: boolean; opacity?: number; removed?: boolean };

const KIND_COLOR: Record<LayerKind, string> = {
  imagery: "#2dd4bf",
  index: "#a3e635",
  water: "#38bdf8",
  detection: "#fbbf24",
  segmentation: "#fb7185",
};

function backendLegend(legend: LegendInfo | null | undefined): LegendStop[] | undefined {
  if (!legend) return undefined;
  return [
    { label: `${legend.label} ${fmt(legend.min)}`, color: rampLow(legend.palette) },
    { label: `${fmt(legend.max)}`, color: rampHigh(legend.palette) },
  ];
}

/** 把一条 geospatial 结果转成一个图层视图模型（id 用 imagery_id + 类型，保证同图同类可替换）。 */
// 报告、影像检索、OCR、矢量叠置与火点列表没有栅格 PNG 图层，由 layersFromTurns 提前排除。
function layerFromResult(
  result: Exclude<
    GeospatialResult,
    | GeospatialReportResult
    | GeospatialSceneSearchResult
    | GeospatialOcrResult
    | GeospatialSpatialOverlayResult
    | GeospatialActiveFiresResult
  >,
): RSLayer {
  const idShort = result.imagery_id.slice(0, 8);
  const base = {
    url: result.result_url || undefined,
    bounds: result.bounds,
    imageryId: result.imagery_id,
    visible: true,
    opacity: 1,
  };
  switch (result.type) {
    case "clip_reproject":
      return {
        ...base,
        id: `clip-${result.imagery_id}`,
        name: "裁剪与重投影",
        sublabel: result.stats.dst_crs ?? "坐标系未知",
        kind: "imagery",
        color: KIND_COLOR.imagery,
      };
    case "preview":
      return {
        ...base,
        id: `imagery-${result.imagery_id}`,
        name: "影像预览",
        sublabel: `GeoTIFF · ${idShort}`,
        kind: "imagery",
        color: KIND_COLOR.imagery,
      };
    case "composite":
      return {
        ...base,
        id: `composite-${result.imagery_id}`,
        name: result.mode === "false_color" ? "假彩色合成" : result.mode === "true_color" ? "真彩色合成" : "波段合成",
        sublabel: `波段 ${result.bands_used.join("-")}`,
        kind: "imagery",
        color: KIND_COLOR.imagery,
      };
    case "ndvi":
      return {
        ...base,
        id: `ndvi-${result.imagery_id}`,
        name: "NDVI",
        sublabel: `植被指数 · 均值 ${fmt(result.stats.mean)}`,
        kind: "index",
        opacity: 0.78,
        color: KIND_COLOR.index,
        legend: backendLegend(result.legend) ?? NDVI_RAMP,
      };
    case "spectral_index": {
      const isWater = /ndwi|mndwi/i.test(result.index_type);
      return {
        ...base,
        id: `index-${result.index_type}-${result.imagery_id}`,
        name: result.index_type.toUpperCase(),
        sublabel: `光谱指数 · 均值 ${fmt(result.stats.mean)}`,
        kind: isWater ? "water" : "index",
        opacity: 0.75,
        color: isWater ? KIND_COLOR.water : KIND_COLOR.index,
        legend: backendLegend(result.legend) ?? (isWater ? WATER_RAMP : NDVI_RAMP),
      };
    }
    case "water_mask":
    case "cloud_mask":
      return { ...base, id: `${result.type}-${result.imagery_id}`,
        name: maskTitle(result), sublabel: result.type === "cloud_mask" && result.stats.method !== "quality_mask" ? "未验证 · 请结合原始影像复核" : "分类标记 · 请结合原始影像复核",
        kind: result.type === "water_mask" ? "water" : "segmentation", opacity: .75,
        color: result.type === "water_mask" ? KIND_COLOR.water : "#ffa500",
        legend: maskLegend(result), meta: Object.fromEntries(maskRows(result).map(row => [row.label, row.value])) };
    case "detection":
      return {
        ...base,
        id: `detect-${result.imagery_id}`,
        name: "目标检测",
        sublabel: `${result.detection_count} 个目标`,
        kind: "detection",
        color: KIND_COLOR.detection,
        legend: result.classes.length
          ? result.classes.map((c) => ({ label: `${c.label || c.name} ${c.count}`, color: c.color }))
          : DETECTION_CLASSES,
      };
    case "segmentation":
      return {
        ...base,
        id: `segment-${result.imagery_id}`,
        name: "地物分类",
        sublabel: `${result.classes.length} 类`,
        kind: "segmentation",
        opacity: 0.62,
        color: KIND_COLOR.segmentation,
        legend: result.classes.length
          ? result.classes.map((c) => ({ label: `${c.label || c.name} ${fmt(c.percentage)}%`, color: c.color }))
          : LANDCOVER_CLASSES,
      };
    case "instance_segmentation":
      return {
        ...base,
        id: `sam3-${result.imagery_id}-${result.concepts.join("-")}`,
        name: "SAM3 实例分割",
        sublabel: `${result.instance_count} 个实例 · ${result.concepts.join(" / ")}`,
        kind: "segmentation",
        opacity: 0.72,
        color: KIND_COLOR.segmentation,
        legend: Object.entries(result.counts).map(([concept, count]) => ({
          label: `${concept} ${count}`,
          color: KIND_COLOR.segmentation,
        })),
      };
    case "change_detection":
      return {
        ...base,
        id: `change-${result.mode}-${result.imagery_id}-${result.after_imagery_id.slice(0, 6)}`,
        name: `变化检测 · ${result.mode.toUpperCase()}`,
        sublabel: `变化面积 ${fmt(result.changed_area_ha)} 公顷（${fmt(result.changed_ratio * 100)}%）`,
        kind: "segmentation",
        opacity: 0.78,
        color: "#f97316",
        legend: result.classes.map((c) => ({
          label: `${c.label} ${fmt(c.area_ha)} ha`,
          color: c.color || "#f97316",
        })),
      };
    case "eo_foundation_segment":
      return {
        ...base,
        id: `prithvi-${result.task}-${result.imagery_id}`,
        name: `${result.model_name} · ${result.task}`,
        sublabel: `检出占比 ${fmt(result.positive_ratio * 100)}%`,
        kind: "segmentation",
        opacity: 0.75,
        color: "#a855f7",
      };
  }
}

function toBoundsTuple(raw: number[] | null | undefined): [number, number, number, number] | null {
  if (!Array.isArray(raw) || raw.length !== 4 || !raw.every((n) => typeof n === "number" && Number.isFinite(n))) {
    return null;
  }
  return [raw[0], raw[1], raw[2], raw[3]];
}

function hotspotsToGeoJson(hotspots: ActiveFireHotspot[]): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    features: hotspots.map((h, idx) => ({
      type: "Feature",
      id: idx,
      geometry: { type: "Point", coordinates: [h.lon, h.lat] },
      properties: {
        frp_mw: h.frp_mw ?? 0,
        confidence: h.confidence ?? "",
        acq_utc: h.acq_utc ?? "",
        daynight: h.daynight ?? "",
        lat: h.lat,
        lon: h.lon,
      },
    })),
  };
}

function boundsFromHotspots(hotspots: ActiveFireHotspot[]): [number, number, number, number] | null {
  if (!hotspots.length) return null;
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  for (const h of hotspots) {
    if (h.lon < w) w = h.lon;
    if (h.lon > e) e = h.lon;
    if (h.lat < s) s = h.lat;
    if (h.lat > n) n = h.lat;
  }
  if (!Number.isFinite(w)) return null;
  // 单点时加微小包络避免 fitBounds 报错或拉得过近
  if (e - w < 0.01) { w -= 0.02; e += 0.02; }
  if (n - s < 0.01) { s -= 0.02; n += 0.02; }
  return [w, s, e, n];
}

function buildActiveFiresLayer(
  hotspots: ActiveFireHotspot[],
  info: {
    idSuffix: string;
    placeLabel?: string | null;
    sensor?: string;
    days?: number;
    total: number;
    highConf: number;
    maxFrp: number;
    latestUtc?: string;
    bounds: [number, number, number, number] | null;
  },
): RSLayer {
  return {
    id: `active-fires-${info.idSuffix}`,
    name: info.placeLabel ? `活跃火点 · ${info.placeLabel}` : "NASA FIRMS 活跃火点",
    sublabel: `${info.total} 处 · 峰值 ${fmt(info.maxFrp)} MW`,
    kind: "detection",
    visible: true,
    opacity: 0.92,
    color: "#f97316",
    imageryId: "",
    bounds: info.bounds ?? boundsFromHotspots(hotspots),
    vectorStyle: "active_fires",
    vectorData: hotspotsToGeoJson(hotspots),
    legend: [
      { label: "高辐射 ≥20 MW", color: "#ef4444" },
      { label: "中辐射 5–20 MW", color: "#f97316" },
      { label: "一般热异常 <5 MW", color: "#fbbf24" },
    ],
    meta: {
      ...(info.sensor ? { 传感器: info.sensor } : {}),
      ...(info.days ? { 回溯窗口: `近 ${info.days} 天` } : {}),
      高置信度: `${info.highConf} 处`,
      ...(info.latestUtc ? { 最新探测: info.latestUtc } : {}),
    },
  };
}

function layersFromActiveFires(result: GeospatialActiveFiresResult): RSLayer[] {
  const pts = result.hotspots && result.hotspots.length > 0 ? result.hotspots : result.top_hotspots;
  if (!pts || pts.length === 0) return [];
  const bounds = toBoundsTuple(result.cluster_bbox) ?? toBoundsTuple(result.query_bbox);
  return [
    buildActiveFiresLayer(pts, {
      idSuffix: encodeURIComponent((result.place_label || result.sensor || "global").slice(0, 32)),
      placeLabel: result.place_label,
      sensor: result.sensor,
      days: result.days,
      total: result.total_hotspots,
      highConf: result.high_confidence_count,
      maxFrp: result.max_frp_mw,
      latestUtc: result.latest_detection_utc,
      bounds,
    }),
  ];
}

function layersFromSpatialOverlay(result: GeospatialSpatialOverlayResult): RSLayer[] {
  const out: RSLayer[] = [];
  if (result.hotspots && result.hotspots.length > 0) {
    const fs = result.active_fires_summary;
    out.push(
      buildActiveFiresLayer(result.hotspots, {
        idSuffix: encodeURIComponent((fs?.place_label || result.imagery_id || "overlay").slice(0, 32)),
        placeLabel: fs?.place_label,
        sensor: fs?.sensor,
        days: fs?.days,
        total: fs?.total_hotspots ?? result.hotspots.length,
        highConf: fs?.high_confidence_count ?? 0,
        maxFrp: fs?.max_frp_mw ?? Math.max(...result.hotspots.map((h) => h.frp_mw ?? 0), 0),
        latestUtc: fs?.latest_detection_utc,
        bounds: toBoundsTuple(fs?.cluster_bbox) ?? toBoundsTuple(fs?.query_bbox) ?? result.bounds,
      }),
    );
  }
  if (result.affected_geojson && result.affected_geojson.features.length > 0) {
    const breakdownEntries = Object.entries(result.class_breakdown || {});
    out.push({
      id: `spatial-overlay-${result.imagery_id || "hotspots"}`,
      name: result.buffer_radius_m ? `受影响建筑（${result.buffer_radius_m}m 缓冲）` : "受影响建筑叠置",
      sublabel: `${result.affected_count} 栋受影响 · 核查 ${result.total_assets_checked} 栋 (${result.asset_source.toUpperCase()})`,
      kind: "segmentation",
      visible: true,
      opacity: 0.88,
      color: "#ef4444",
      imageryId: result.imagery_id || "",
      bounds: result.bounds,
      vectorStyle: "spatial_overlay",
      vectorData: result.affected_geojson,
      legend: [
        { label: `受影响建筑轮廓 (${result.affected_count} 栋)`, color: "#ef4444" },
        ...(result.buffer_radius_m ? [{ label: `火点 ${result.buffer_radius_m}m 评估缓冲区`, color: "#fb923c" }] : []),
      ],
      meta: {
        数据源: result.asset_source.toUpperCase(),
        重叠面积: `${fmt(result.affected_area_m2)} ㎡`,
        ...(breakdownEntries.length ? { 建筑分类: breakdownEntries.slice(0, 3).map(([k, v]) => `${k}:${v}`).join(" / ") } : {}),
      },
    });
  }
  return out;
}

/**
 * 从对话 turns 中收集所有 geospatial 结果，派生图层列表。
 * 同 id 后出现的覆盖先出现的（最新结果优先）；imagery 预览置于列表底部作为底图。
 * layerOverrides 提供用户在右侧面板的显隐/透明度/删除覆盖。
 */
export function layersFromTurns(
  turns: ChatTurn[],
  overrides: Record<string, LayerOverride>,
): RSLayer[] {
  const byId = new Map<string, RSLayer>();
  for (const turn of turns) {
    if (!turn.geospatialResult) continue;
    // 无地图叠加层的类型直接跳过，避免渲染异常。
    if (
      turn.geospatialResult.type === "report" ||
      turn.geospatialResult.type === "scene_search" ||
      turn.geospatialResult.type === "ocr"
    ) continue;
    if (turn.geospatialResult.type === "active_fires") {
      for (const layer of layersFromActiveFires(turn.geospatialResult)) {
        byId.delete(layer.id);
        byId.set(layer.id, layer);
      }
      continue;
    }
    if (turn.geospatialResult.type === "spatial_overlay") {
      for (const layer of layersFromSpatialOverlay(turn.geospatialResult)) {
        byId.delete(layer.id);
        byId.set(layer.id, layer);
      }
      continue;
    }
    const layer = layerFromResult(turn.geospatialResult);
    if (turn.geospatialResult.type !== "preview" && layer.url) {
      layer.id += `-${encodeURIComponent(layer.url.split("/").pop()!)}`;
    }
    byId.delete(layer.id);
    byId.set(layer.id, layer);
  }
  const layers = [...byId.values()]
    .map((layer) => {
      const ov = overrides[layer.id];
      if (!ov) return layer;
      return {
        ...layer,
        visible: ov.visible ?? layer.visible,
        opacity: ov.opacity ?? layer.opacity,
        removed: ov.removed,
      } as RSLayer & { removed?: boolean };
    })
    .filter((layer) => !(layer as RSLayer & { removed?: boolean }).removed);

  // imagery 类置底（先渲染，作为其它结果图层的底图）。
  return layers.sort((a, b) => {
    const rank = (l: RSLayer) => (l.kind === "imagery" ? 0 : 1);
    return rank(a) - rank(b);
  });
}

function fmt(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value)) return "N/A";
  if (Math.abs(value) >= 100) return value.toFixed(1);
  return value.toFixed(3).replace(/\.?0+$/, "");
}

// 后端 palette 名 → 取两端代表色（仅用于图例两端示意，真实渲染由结果 PNG 自带配色）。
function rampLow(palette: string): string {
  if (/ndvi|rdylgn|greens/i.test(palette)) return "#5b4636";
  if (/blue|water/i.test(palette)) return "#7dd3fc";
  return "#475569";
}
function rampHigh(palette: string): string {
  if (/ndvi|rdylgn|greens/i.test(palette)) return "#1f7a1f";
  if (/blue|water/i.test(palette)) return "#0ea5e9";
  return "#e2e8f0";
}
