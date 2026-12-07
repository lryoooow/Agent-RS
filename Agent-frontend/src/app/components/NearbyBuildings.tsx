import { useEffect, useRef, useState, type FormEvent } from "react";
import { RotateCcw, RotateCw, X } from "lucide-react";
import type { Map as MapLibreMap, MapMouseEvent } from "maplibre-gl";
import { addBuildingLayers, areaError, fetchBuildings, focusBuildings, PICK_LAYERS, removeBuildingLayers,
  type Building, type BuildingResult, type NearbyRequest } from "../lib/nearby-buildings";
import type { GeoRoi } from "../lib/roi";

const BUTTON = "rounded-lg border border-border bg-background/70 px-2.5 py-1.5 text-xs font-medium transition-colors hover:border-primary/60 hover:text-primary focus-visible:outline-primary";
const RADIUS_PRESETS = [300, 500, 1000, 1500] as const;
type LoadState = { request: NearbyRequest; result?: BuildingResult; error?: string; refreshing?: boolean };

export function NearbyBuildings({ map, request, geoRoi, onChange, onClose }: {
  map: MapLibreMap; request: NearbyRequest; geoRoi: GeoRoi | null;
  onChange: (next: NearbyRequest) => void; onClose: () => void;
}) {
  const [radius, setRadius] = useState(String(request.mode === "radius" ? request.radius_m : 1000));
  const [fastMode, setFastMode] = useState(false);
  const [extrudeFootprints, setExtrudeFootprints] = useState(true);
  const [load, setLoad] = useState<LoadState | null>(null);
  const [picked, setPicked] = useState<Building | null>(null);
  const [attempt, setAttempt] = useState(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const state = load?.request === request ? load : null;
  const result = state?.result;
  const invalid = areaError(request);

  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, []);

  useEffect(() => {
    if (request.mode === "radius") setRadius(String(request.radius_m));
    if (!invalid) focusBuildings(map, request);
  }, [map, request, invalid]);

  useEffect(() => {
    const controller = new AbortController();
    setLoad(previous => previous?.request === request && previous.result
      ? { request, result: previous.result, refreshing: true } : null);
    setPicked(null);
    if (invalid) return;
    void fetchBuildings(request, controller.signal, { fast: fastMode }).then((data) => {
      if (controller.signal.aborted) return;
      setLoad({ request, result: data });
    }).catch((err: unknown) => {
      if (controller.signal.aborted) return;
      const error = err instanceof Error && !(err instanceof TypeError) ? err.message : "建筑加载失败，请检查网络后重试。";
      setLoad(previous => ({ request, result: previous?.request === request ? previous.result : undefined, error }));
    });
    return () => controller.abort();
  }, [request, attempt, invalid, fastMode]);

  useEffect(() => {
    if (!result) return;
    addBuildingLayers(map, result, { extrudeFootprints });
  }, [map, result, extrudeFootprints]);

  useEffect(() => () => removeBuildingLayers(map), [map]);

  useEffect(() => {
    if (!result) return;
    function pick(event: MapMouseEvent) {
      const activeLayers = PICK_LAYERS.filter((id) => Boolean(map.getLayer(id)));
      if (!activeLayers.length) return;
      const feature = map.queryRenderedFeatures(event.point, { layers: activeLayers })[0];
      setPicked(feature ? feature.properties as Building : null);
    }
    map.on("click", pick);
    return () => { map.off("click", pick); };
  }, [map, result]);

  function applyRadius(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const submitter = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
    const current = submitter?.value === "center" || request.mode === "bbox";
    const center = current ? map.getCenter().wrap().toArray() : request.center;
    onChange({ mode: "radius", radius_m: Number(radius), center, label: current ? "地图中心" : request.label });
  }

  return <section id="nearby-buildings-panel" aria-labelledby="nearby-buildings-title"
    className="mt-2.5 max-h-[55dvh] w-full overflow-y-auto rounded-2xl border border-border bg-sidebar/95 p-4 text-xs text-foreground shadow-2xl backdrop-blur-md sm:max-h-[min(64vh,32rem)]">
    <div className="flex items-center justify-between gap-2 border-b border-border/70 pb-2.5">
      <div>
        <h2 id="nearby-buildings-title" ref={heading} tabIndex={-1} className="text-sm font-semibold">周边三维建筑</h2>
        <p className="mt-0.5 break-words text-[11px] text-muted-foreground">{request.label}{request.mode === "radius" && " · 半径 " + request.radius_m + " 米"}</p>
      </div>
      <button type="button" onClick={onClose} aria-label="退出周边 3D" className="rounded-lg p-1.5 text-muted-foreground hover:bg-background/60 hover:text-primary"><X size={16} /></button>
    </div>
    <form aria-label="设置建筑范围" onSubmit={applyRadius} className="mt-3">
      <div className="flex items-center gap-2">
        <label htmlFor="nearby-radius" className="shrink-0 text-muted-foreground">半径（米）</label>
        <input id="nearby-radius" name="radius_m" type="number" inputMode="numeric" min="100" max="2000" step="1" required
          value={radius} onChange={e => setRadius(e.target.value)} aria-describedby="nearby-range-hint"
          className="w-[5.5rem] rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono focus-visible:outline-primary" />
        <button type="submit" value="apply" className={BUTTON + " ml-auto border-primary/50 text-primary"}>应用半径</button>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {RADIUS_PRESETS.map((preset) => (
          <button
            key={preset}
            type="button"
            onClick={() => {
              setRadius(String(preset));
              const center = request.mode === "radius" ? request.center : map.getCenter().wrap().toArray();
              onChange({ mode: "radius", radius_m: preset, center, label: request.mode === "radius" ? request.label : "地图中心" });
            }}
            className={`rounded-md border px-2 py-0.5 font-mono text-[11px] transition-colors ${
              request.mode === "radius" && request.radius_m === preset
                ? "border-primary bg-primary/15 text-primary"
                : "border-border/80 bg-background/40 text-muted-foreground hover:border-primary/50 hover:text-foreground"
            }`}
          >
            {preset}m
          </button>
        ))}
        <span id="nearby-range-hint" className="ml-auto text-[10px] text-muted-foreground">100–2000m</span>
      </div>
      <div className="my-3 flex flex-wrap gap-2">
        <button type="submit" value="center" className={BUTTON + " flex-1"}>以地图中心查看</button>
        {geoRoi && request.mode !== "bbox" && <button type="button" className={BUTTON + " flex-1"}
          onClick={() => onChange({ mode: "bbox", bbox: geoRoi.bbox, label: "地图框选区域" })}>使用地图框选</button>}
      </div>
    </form>
    <div role="status" className="border-t border-border/70 pt-2.5">
      {invalid ? <p className="text-amber-400">{invalid}</p> : state?.error && !result ? <div className="space-y-2"><p className="text-destructive">{state.error}</p>
        <div className="flex flex-wrap gap-1.5">
          <button type="button" className={BUTTON} onClick={() => { setFastMode(false); setAttempt(n => n + 1); }}>重试</button>
          <button type="button" className={BUTTON + " border-primary/50 text-primary"} onClick={() => { setFastMode(true); setAttempt(n => n + 1); }}>快速轮廓模式</button>
        </div></div>
        : !result ? "正在加载建筑（已启用多镜像自动切换）…" : <>
          {result.coverage === "bbox_only" && <p className="mb-2">完整查询超时。轻量查询可能漏掉完全包住选区的大型建筑。
            <button type="button" className="ml-1 text-primary underline" disabled={state?.refreshing}
              onClick={() => { setFastMode(false); setAttempt(n => n + 1); }}>{state?.refreshing ? "正在重试完整查询…" : "重试完整查询"}</button></p>}
          {result.cache_age_minutes !== undefined && <p className="mb-2">数据源暂时不可用，显示此范围 {result.cache_age_minutes} 分钟前的缓存。
            <button type="button" className="ml-1 text-primary underline" disabled={state?.refreshing} onClick={() => setAttempt(n => n + 1)}>重新查询</button></p>}
          {state?.error && <p>更新失败。{state.error}</p>}
          {result.buildings.features.length === 0 ? <p>{result.coverage === "bbox_only" ? "轻量查询未返回建筑轮廓。" : "范围内暂无可显示的建筑轮廓。"}</p> :
            <p>{result.coverage === "bbox_only" ? "已显示" : "共"} {result.buildings.features.length} 栋{result.source === "overture" ? "（Overture GERS）" : ""}，点选建筑可查看来源。</p>}
          {result.buildings.features.length > 0 && <ul className="my-1.5 space-y-1">
            <li><span className="text-[#29b8ab]">■</span> 标注高度 · {result.counts.tagged} 栋</li>
            <li><span className="text-[#e7a658]">■</span> 层数估算（每层 3 米）· {result.counts.estimated} 栋</li>
            <li><span className="text-[#7c90a8]">■</span> {extrudeFootprints ? "未标注高度（默认 9m 体块补全）" : "仅有轮廓"} · {result.counts.footprint} 栋</li>
          </ul>}
          {result.counts.footprint > 0 && <label className="mt-1 flex cursor-pointer items-center gap-1.5 text-[11px] text-muted-foreground">
            <input type="checkbox" checked={extrudeFootprints} onChange={e => setExtrudeFootprints(e.target.checked)} />
            未标注楼高按默认 3D 体块补全
          </label>}
          {result.skipped > 0 && <p>另有 {result.skipped} 条记录几何不完整，已略过。</p>}
        </>}
    </div>
    {picked && result && <div aria-live="polite" className="mt-2 rounded-lg border border-border/60 bg-background/80 p-2.5">
      <strong>{picked.name || "未命名建筑"}</strong>
      {picked.gers_id && <p className="mt-0.5 truncate font-mono text-[10px] text-primary">GERS: {picked.gers_id}</p>}
      <p className="mt-0.5">{picked.kind === "tagged" ? "标注高度 " + picked.height_m + " 米（原值 " + picked.height_tag + "）"
        : picked.kind === "estimated" ? picked.levels + " 层 × 3 米，估算高度 " + picked.height_m + " 米"
        : extrudeFootprints ? "数据源未标注高度，当前以默认 3D 体块（9 米）补全展示。" : "高度未知，仅显示建筑轮廓。"}</p>
      { /^(way|relation)\/\d+$/.test(picked.osm_id) && <a className="text-primary underline"
        href={"https://www.openstreetmap.org/" + picked.osm_id} target="_blank" rel="noreferrer">查看 OSM 原始记录</a>}
    </div>}
    <div className="mt-2 flex items-center justify-between gap-2">
      <a className="text-[11px] text-muted-foreground underline" href="https://www.openstreetmap.org/copyright"
        target="_blank" rel="noreferrer">© OpenStreetMap 贡献者 · ODbL</a>
      <div className="flex gap-1">
        <button type="button" aria-label="向左旋转" className={BUTTON} onClick={() => map.rotateTo(map.getBearing() - 30)}><RotateCcw size={14}/></button>
        <button type="button" aria-label="向右旋转" className={BUTTON} onClick={() => map.rotateTo(map.getBearing() + 30)}><RotateCw size={14}/></button>
      </div>
    </div>
  </section>;
}
