import type { Map as MapLibreMap, ImageSource, ImageSourceSpecification, GeoJSONSource } from "maplibre-gl";
import type { RSLayer } from "./layers";
import { REFERENCE_PREFIX } from "./map-style";

const EMPTY_FC: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

export function syncVectorOverlays(map: MapLibreMap, vectorLayers: RSLayer[]) {
  const wantSourceIds = new Set<string>();
  const wantLayerIds = new Set<string>();

  for (const layer of vectorLayers) {
    if (!layer.vectorData) continue;
    const srcId = `rs-vec-src-${layer.id}`;
    wantSourceIds.add(srcId);
    if (layer.vectorStyle === "active_fires") {
      wantLayerIds.add(`rs-vec-halo-${layer.id}`);
      wantLayerIds.add(`rs-vec-core-${layer.id}`);
    } else {
      wantLayerIds.add(`rs-vec-buf-fill-${layer.id}`);
      wantLayerIds.add(`rs-vec-buf-line-${layer.id}`);
      wantLayerIds.add(`rs-vec-bldg-fill-${layer.id}`);
      wantLayerIds.add(`rs-vec-bldg-line-${layer.id}`);
    }
  }

  const style = map.getStyle();
  (style.layers ?? []).forEach((l) => {
    if (l.id.startsWith("rs-vec-") && !wantLayerIds.has(l.id) && map.getLayer(l.id)) {
      map.removeLayer(l.id);
    }
  });
  Object.keys(style.sources ?? {}).forEach((id) => {
    if (id.startsWith("rs-vec-src-") && !wantSourceIds.has(id) && map.getSource(id)) {
      map.removeSource(id);
    }
  });

  // 先渲染空间叠置面（缓冲区+建筑），再把火点压在最上方避免被遮挡
  const ordered = [...vectorLayers].sort((a, b) => {
    const rank = (l: RSLayer) => (l.vectorStyle === "active_fires" ? 1 : 0);
    return rank(a) - rank(b);
  });

  for (const layer of ordered) {
    if (!layer.vectorData) continue;
    const srcId = `rs-vec-src-${layer.id}`;
    const data = layer.vectorData ?? EMPTY_FC;
    try {
      const existingSrc = map.getSource(srcId) as GeoJSONSource | undefined;
      if (existingSrc) {
        existingSrc.setData(data);
      } else {
        map.addSource(srcId, { type: "geojson", data });
      }

      if (layer.vectorStyle === "active_fires") {
        const haloId = `rs-vec-halo-${layer.id}`;
        const coreId = `rs-vec-core-${layer.id}`;
        const colorExpr: unknown[] = [
          "step",
          ["coalesce", ["to-number", ["get", "frp_mw"]], 0],
          "#fbbf24",
          5,
          "#f97316",
          20,
          "#ef4444",
        ];
        if (!map.getLayer(haloId)) {
          map.addLayer({
            id: haloId,
            type: "circle",
            source: srcId,
            paint: {
              "circle-radius": [
                "interpolate", ["linear"], ["coalesce", ["to-number", ["get", "frp_mw"]], 0],
                0, 10,
                15, 16,
                50, 24,
              ],
              "circle-color": colorExpr as never,
              "circle-blur": 0.75,
              "circle-opacity": 0.48 * layer.opacity,
            },
          });
        } else {
          map.setPaintProperty(haloId, "circle-opacity", 0.48 * layer.opacity);
        }
        if (!map.getLayer(coreId)) {
          map.addLayer({
            id: coreId,
            type: "circle",
            source: srcId,
            paint: {
              "circle-radius": [
                "interpolate", ["linear"], ["coalesce", ["to-number", ["get", "frp_mw"]], 0],
                0, 4.5,
                15, 6.5,
                50, 9.5,
              ],
              "circle-color": colorExpr as never,
              "circle-opacity": layer.opacity,
              "circle-stroke-color": "#fff7ed",
              "circle-stroke-width": 1.5,
              "circle-stroke-opacity": layer.opacity,
            },
          });
        } else {
          map.setPaintProperty(coreId, "circle-opacity", layer.opacity);
          map.setPaintProperty(coreId, "circle-stroke-opacity", layer.opacity);
        }
        map.moveLayer(haloId);
        map.moveLayer(coreId);
      } else {
        const bufFillId = `rs-vec-buf-fill-${layer.id}`;
        const bufLineId = `rs-vec-buf-line-${layer.id}`;
        const bldgFillId = `rs-vec-bldg-fill-${layer.id}`;
        const bldgLineId = `rs-vec-bldg-line-${layer.id}`;

        if (!map.getLayer(bufFillId)) {
          map.addLayer({
            id: bufFillId,
            type: "fill",
            source: srcId,
            filter: ["==", ["get", "_role"], "buffer_zone"],
            paint: { "fill-color": "#f97316", "fill-opacity": 0.14 * layer.opacity },
          });
        } else {
          map.setPaintProperty(bufFillId, "fill-opacity", 0.14 * layer.opacity);
        }

        if (!map.getLayer(bufLineId)) {
          map.addLayer({
            id: bufLineId,
            type: "line",
            source: srcId,
            filter: ["==", ["get", "_role"], "buffer_zone"],
            paint: {
              "line-color": "#fb923c",
              "line-width": 1.8,
              "line-dasharray": [4, 2],
              "line-opacity": 0.9 * layer.opacity,
            },
          });
        } else {
          map.setPaintProperty(bufLineId, "line-opacity", 0.9 * layer.opacity);
        }

        if (!map.getLayer(bldgFillId)) {
          map.addLayer({
            id: bldgFillId,
            type: "fill",
            source: srcId,
            filter: ["!=", ["get", "_role"], "buffer_zone"],
            paint: { "fill-color": "#ef4444", "fill-opacity": 0.45 * layer.opacity },
          });
        } else {
          map.setPaintProperty(bldgFillId, "fill-opacity", 0.45 * layer.opacity);
        }

        if (!map.getLayer(bldgLineId)) {
          map.addLayer({
            id: bldgLineId,
            type: "line",
            source: srcId,
            filter: ["!=", ["get", "_role"], "buffer_zone"],
            paint: { "line-color": "#fca5a5", "line-width": 1.5, "line-opacity": layer.opacity },
          });
        } else {
          map.setPaintProperty(bldgLineId, "line-opacity", layer.opacity);
        }

        map.moveLayer(bufFillId);
        map.moveLayer(bufLineId);
        map.moveLayer(bldgFillId);
        map.moveLayer(bldgLineId);
      }
    } catch (err) {
      console.error(`[MapView] failed to sync vector layer ${layer.id}`, err);
    }
  }
}

export function syncRasterOverlays(map: MapLibreMap, geoLayers: (RSLayer & {bounds: [number,number,number,number]})[], absoluteUrl: (url: string)=>string) {
    const wantLayerIds = new Set(geoLayers.map((l) => `rs-img-${l.id}`));
    const wantSourceIds = new Set(geoLayers.map((l) => `rs-src-${l.id}`));

    // 清理不再需要的旧图层/源（id 前缀 rs-）。
    const style = map.getStyle();
    (style.layers ?? []).forEach((l) => {
      if (l.id.startsWith("rs-img-") && !wantLayerIds.has(l.id) && map.getLayer(l.id)) {
        map.removeLayer(l.id);
      }
    });
    Object.keys(style.sources ?? {}).forEach((id) => {
      if (id.startsWith("rs-src-") && !wantSourceIds.has(id) && map.getSource(id)) {
        map.removeSource(id);
      }
    });

    // 按 layers 顺序添加（imagery 在前作为底图）。
    for (const layer of geoLayers) {
      const srcId = `rs-src-${layer.id}`;
      const layerId = `rs-img-${layer.id}`;
      const [west, south, east, north] = layer.bounds;
      try {
        if (!map.getSource(srcId)) {
          map.addSource(srcId, {
            type: "image",
            url: absoluteUrl(layer.url!),
            coordinates: [
              [west, north],
              [east, north],
              [east, south],
              [west, south],
            ],
          });
        }
        else {
          const source = map.getSource(srcId) as ImageSource;
          const coordinates: [[number, number], [number, number], [number, number], [number, number]] = [[west,north],[east,north],[east,south],[west,south]];
          const previous = style.sources[srcId] as ImageSourceSpecification;
          if (previous.url !== absoluteUrl(layer.url!) || JSON.stringify(previous.coordinates) !== JSON.stringify(coordinates)) {
            source.updateImage({url: absoluteUrl(layer.url!), coordinates});
          }
        }
        if (!map.getLayer(layerId)) {
          map.addLayer({
            id: layerId,
            type: "raster",
            source: srcId,
            paint: { "raster-opacity": layer.opacity, "raster-fade-duration": 200 },
          });
        } else {
          map.setPaintProperty(layerId, "raster-opacity", layer.opacity);
        }
        map.moveLayer(layerId);
      } catch (err) {
        console.error(`[MapView] failed to add layer ${layerId}`, err);
      }
    }

    // Imagery/results < reference names/roads < user drawing/ROI/guides.
    // Explicit groups also handle future raster labels and labels added after a ROI.
    for (const overlay of map.getStyle().layers ?? []) {
      if (overlay.id.startsWith(REFERENCE_PREFIX)) map.moveLayer(overlay.id);
    }
    for (const overlay of map.getStyle().layers ?? []) {
      if (!overlay.id.startsWith(REFERENCE_PREFIX) && !["raster", "background"].includes(overlay.type)) map.moveLayer(overlay.id);
    }

}
