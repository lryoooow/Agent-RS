import { LngLat, LngLatBounds, type Map as MapLibreMap } from "maplibre-gl";
import type { FeatureCollection, MultiPolygon, Polygon } from "geojson";
import { apiJson } from "./http";
import type { GeoRoi } from "./roi";
import type { MapTarget } from "../types";

export type Place = { center: [number, number]; label: string };
export type NearbyRequest =
  | { mode: "radius"; center: [number, number]; radius_m: number; label: string }
  | { mode: "bbox"; bbox: GeoRoi["bbox"]; label: string };
export type BuildingSource = "auto" | "osm" | "overture";

export type Building = {
  osm_id: string; gers_id?: string; name: string; building_class?: string;
  kind: "tagged" | "estimated" | "footprint";
  height_m: number | null; height_tag?: string; levels?: number;
};
export type BuildingResult = {
  buildings: FeatureCollection<Polygon | MultiPolygon, Building>; boundary: Polygon;
  counts: Record<Building["kind"], number>; skipped: number; cache_age_minutes?: number;
  coverage?: "bbox_only"; source?: string;
};

function coordinate(value: unknown): value is [number, number] {
  return Array.isArray(value) && value.length === 2 && value.every(Number.isFinite)
    && Math.abs(value[0]) <= 180 && Math.abs(value[1]) <= 90;
}

export function readMapTarget(raw: Record<string, unknown>): MapTarget | null {
  if (raw.view === "buildings_3d") {
    if (!coordinate(raw.center)) return null;
    const radius = raw.radius_m ?? 1000;
    if (typeof radius !== "number" || !Number.isInteger(radius) || radius < 100 || radius > 2000) return null;
    return { view: "buildings_3d", center: raw.center, radius_m: radius,
      label: typeof raw.label === "string" ? raw.label : "对话定位" };
  }
  const corners = raw.bbox;
  const bbox: [[number, number], [number, number]] | undefined =
    Array.isArray(corners) && corners.length === 2 && coordinate(corners[0]) && coordinate(corners[1])
      ? [corners[0], corners[1]] : undefined;
  const center: [number, number] | undefined = coordinate(raw.center) ? raw.center : bbox
    ? [(bbox[0][0] + bbox[1][0]) / 2, (bbox[0][1] + bbox[1][1]) / 2] : undefined;
  if (!center) return null;
  return { center, ...(bbox ? { bbox } : {}),
    ...(typeof raw.zoom === "number" && Number.isFinite(raw.zoom) ? { zoom: raw.zoom } : {}) };
}

export function areaError(request: NearbyRequest): string | null {
  const metresPerDegree = Math.PI * 6371008.8 / 180;
  if (request.mode === "radius") {
    const [lon, lat] = request.center;
    const latSpan = request.radius_m / metresPerDegree;
    const lonSpan = Math.asin(Math.sin(latSpan * Math.PI / 180) / Math.cos(lat * Math.PI / 180)) * 180 / Math.PI;
    return Math.abs(lat) + latSpan > 85 || Math.abs(lon) + lonSpan > 180
      ? "请将范围移至日期变更线一侧、南北纬 85° 之间。" : null;
  }
  const [w, s, e, n] = request.bbox;
  if (!(w < e && s < n && w >= -180 && e <= 180 && s >= -85 && n <= 85))
    return "请选择有面积且不跨日期变更线的地理选区。";
  const nearestEquator = s * n > 0 ? Math.min(Math.abs(n), Math.abs(s)) : 0;
  const width = (e - w) * Math.cos(nearestEquator * Math.PI / 180);
  return Math.max(width, n - s) * metresPerDegree > 4000 ? "选区每条边最多 4 公里，请缩小后重新框选。" : null;
}

export function fetchBuildings(
  request: NearbyRequest,
  signal: AbortSignal,
  options?: { source?: BuildingSource; fast?: boolean },
) {
  const { label: _label, ...area } = request;
  const params = new URLSearchParams({ allow_partial: "true" });
  if (options?.source && options.source !== "auto") params.set("source", options.source);
  if (options?.fast) params.set("fast", "true");
  // The server may make bounded upstream queries across Overpass mirrors or Overture fallback.
  return apiJson<BuildingResult>(`/map/buildings?${params.toString()}`, { method: "POST", json: area, signal, timeoutMs: 65000 },
    (raw) => {
      const data = raw as BuildingResult | null;
      if (data?.buildings?.type !== "FeatureCollection" || !Array.isArray(data.buildings.features) ||
          data.boundary?.type !== "Polygon" || !data.counts || !Number.isInteger(data.skipped) ||
          (data.coverage !== undefined && data.coverage !== "bbox_only")) return undefined;
      return data;
    });
}

export function focusBuildings(map: MapLibreMap, request: NearbyRequest) {
  const bounds = request.mode === "bbox" ? request.bbox : LngLatBounds.fromLngLat(new LngLat(...request.center), request.radius_m);
  map.fitBounds(bounds, { padding: 42, maxZoom: 18, pitch: 52, bearing: map.getBearing(), duration: 550 });
}

const SOURCE = "rs-buildings";
const BOUNDARY = "rs-buildings-area";
export const PICK_LAYERS = ["rs-buildings-3d", "rs-buildings-footprints"];
const OUTLINE = "rs-buildings-outline";

export function addBuildingLayers(
  map: MapLibreMap,
  result: BuildingResult,
  options?: { extrudeFootprints?: boolean },
) {
  const extrudeFootprints = options?.extrudeFootprints ?? true;
  const style = map.getStyle();
  if (!style) return;
  const boundaryData = { type: "Feature" as const, properties: {}, geometry: result.boundary };
  const existingBoundary = map.getSource(BOUNDARY) as { setData?: (d: unknown) => void } | undefined;
  const existingSource = map.getSource(SOURCE) as { setData?: (d: unknown) => void } | undefined;
  if (
    existingBoundary?.setData &&
    existingSource?.setData &&
    [...PICK_LAYERS, OUTLINE, BOUNDARY].every((id) => Boolean(map.getLayer(id)))
  ) {
    existingBoundary.setData(boundaryData);
    existingSource.setData(result.buildings);
    if (map.getLayer(PICK_LAYERS[1])) {
      try {
        map.setPaintProperty(PICK_LAYERS[1], "fill-extrusion-height", extrudeFootprints ? 9 : 0.4);
        map.setPaintProperty(PICK_LAYERS[1], "fill-extrusion-opacity", extrudeFootprints ? 0.72 : 0.28);
      } catch {
        // Fallback when mock map in unit tests does not implement setPaintProperty
      }
    }
    return;
  }
  removeBuildingLayers(map);
  // Keep the user's ROI, annotations and drawing handles above the buildings.
  const before = style.layers.find(layer => /^rs-(roi|anno|draft)/.test(layer.id))?.id;
  map.addSource(BOUNDARY, { type: "geojson", data: boundaryData });
  map.addSource(SOURCE, { type: "geojson", data: result.buildings,
    attribution: '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>' });
  // Extrude unheighted footprints with a clear default massing height (9m) so cities render
  // as complete 3D blocks instead of half-3D / half-flat outlines, while keeping distinct cool-slate coloring.
  map.addLayer({ id: PICK_LAYERS[1], type: "fill-extrusion", source: SOURCE,
    filter: ["==", ["get", "kind"], "footprint"],
    paint: {
      "fill-extrusion-height": extrudeFootprints ? 9 : 0.4,
      "fill-extrusion-base": 0,
      "fill-extrusion-color": "#7c90a8",
      "fill-extrusion-opacity": extrudeFootprints ? 0.72 : 0.28,
      "fill-extrusion-vertical-gradient": true,
    } }, before);
  map.addLayer({ id: OUTLINE, type: "line", source: SOURCE, filter: ["==", ["get", "kind"], "footprint"],
    paint: { "line-color": "#cbd5e1", "line-width": 0.9, "line-opacity": 0.65 } }, before);
  map.addLayer({ id: PICK_LAYERS[0], type: "fill-extrusion", source: SOURCE,
    filter: ["!=", ["get", "kind"], "footprint"],
    paint: {
      "fill-extrusion-height": ["get", "height_m"],
      "fill-extrusion-base": 0,
      "fill-extrusion-opacity": 0.88,
      "fill-extrusion-vertical-gradient": true,
      "fill-extrusion-color": ["match", ["get", "kind"], "tagged", "#29b8ab", "#e7a658"],
    } }, before);
  map.addLayer({ id: BOUNDARY, type: "line", source: BOUNDARY,
    paint: { "line-color": "#70e4fa", "line-width": 2, "line-dasharray": [3, 2] } }, before);
}

export function removeBuildingLayers(map: MapLibreMap) {
  if (!map.getStyle()) return;
  for (const id of [...PICK_LAYERS, OUTLINE, BOUNDARY]) if (map.getLayer(id)) map.removeLayer(id);
  for (const id of [SOURCE, BOUNDARY]) if (map.getSource(id)) map.removeSource(id);
}
