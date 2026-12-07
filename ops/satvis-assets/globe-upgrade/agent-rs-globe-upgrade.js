/**
 * Agent-RS SatVis 3D Globe & Spacecraft Upgrade (G4 + S2)
 * - G4: 4K NASA Blue Marble Day + Real-Time Local Sunset-Progressive NASA Black Marble
 *       ("万家灯火") + 4K Transparent Weather Clouds + Original Layers Preserved
 * - S2: Classified HD Satellite Sprites (60 FPS global) + Real 3D .glb Spacecraft Models
 *       (Flowm/satvis-3d-models MIT: Tianhe, BeiDou-3, GuoWang, QianFan, ISS, Landsat-8, ICEYE, etc.)
 */
import {
  m as ImageryProviders,
  it as ImageryLayer,
  Lt as JulianDate,
  ft as ModelGraphics,
  Dt as DistanceDisplayCondition,
  Et as NearFarScalar,
  Vt as Color,
  Wt as Cartesian3,
} from "./assets/cesium-DYnvi41x.js";

const SPRITES = {
  station: "./data/sprites/station.svg",
  sar: "./data/sprites/sar.svg",
  optical: "./data/sprites/optical.svg",
  gnss: "./data/sprites/gnss.svg",
};

// Verified local MIT .glb models downloaded under ./data/models/
const MODEL_RULES = [
  [/TIANHE|CSS\b|TIANGONG|MENGTIAN|WENTIAN/i, "./data/models/CSS-(TIANHE).glb"],
  [/ISS|ZARYA/i, "./data/models/ISS-(ZARYA).glb"],
  [/BEIDOU-3.*SECM/i, "./data/models/BEIDOU-3-SECM.glb"],
  [/BEIDOU|COMPASS/i, "./data/models/BEIDOU-3-CAST.glb"],
  [/GUOWANG|HULIANWANG/i, "./data/models/GUOWANG.glb"],
  [/QIANFAN|G60/i, "./data/models/QIANFAN.glb"],
  [/LANDSAT/i, "./data/models/LANDSAT-8.glb"],
  [/SENTINEL/i, "./data/models/SENTINEL-6A.glb"],
  [/ICEYE/i, "./data/models/ICEYE.glb"],
  [/SKYSAT/i, "./data/models/SKYSAT.glb"],
  [/DOVE|FLOCK|PLANET/i, "./data/models/SUPERDOVE.glb"],
  [/TERRA\b/i, "./data/models/TERRA.glb"],
  [/SUOMI|NOAA-20|NOAA-21|JPSS/i, "./data/models/SUOMI-NPP.glb"],
  [/GOES/i, "./data/models/GOES-16-low.glb"],
  [/CLOUDSAT/i, "./data/models/CLOUDSAT.glb"],
  [/GPM/i, "./data/models/GPM-CORE.glb"],
  [/GRACE/i, "./data/models/GRACE-FO-1.glb"],
  [/ICESAT/i, "./data/models/ICESAT-2.glb"],
  [/JASON/i, "./data/models/JASON-3.glb"],
  [/OCO-2|OCO-3/i, "./data/models/OCO-2.glb"],
  [/AURA|AQUA/i, "./data/models/AURA-low.glb"],
  [/GPS|NAVSTAR/i, "./data/models/GPS-III.glb"],
  [/GALILEO|GSAT/i, "./data/models/GALILEO-FOC.glb"],
  [/GLONASS|COSMOS/i, "./data/models/GLONASS-M.glb"],
  [/IRIDIUM/i, "./data/models/IRIDIUM-NEXT.glb"],
  [/ONEWEB/i, "./data/models/ONEWEB.glb"],
  [/STARLINK/i, "./data/models/STARLINK-V2-MINI.glb"],
];

function classifySatellite(name) {
  const n = String(name || "");
  if (/ISS|ZARYA|CSS\b|TIANHE|TIANGONG|STATION|SHENZHOU|SOYUZ|DRAGON/i.test(n)) return "station";
  if (/SAR|ICEYE|SENTINEL-1|GAOFEN-3|GF-3|RADARSAT|ALOS|TERRASAR|COSMO-SKYMED|CAPELLA|UMBRA|LT-1/i.test(n)) return "sar";
  if (/LANDSAT|SENTINEL|GAOFEN|GF-|ZIYUAN|ZY-|JILIN|JL-|PLANET|DOVE|SKYSAT|WORLDVIEW|PLEIADES|SPOT|TERRA|AQUA|SUOMI|NOAA|FY-|FENGYUN|HY-|HAIYANG|GOES|HIMAWARI|METEOSAT|CLOUDSAT|ICESAT|AURA|OCO|GPM/i.test(n)) return "optical";
  return "gnss";
}

function resolveModelUri(name, kind) {
  const n = String(name || "");
  for (const [re, uri] of MODEL_RULES) {
    if (re.test(n)) return uri;
  }
  if (kind === "station") return "./data/models/ISS-(ZARYA)-low.glb";
  if (kind === "sar") return "./data/models/ICEYE.glb";
  if (kind === "optical") return "./data/models/LANDSAT-8-low.glb";
  return "./data/models/ONEWEB.glb";
}

let TMSClassPromise = null;
async function getTMSClass() {
  if (!TMSClassPromise) {
    TMSClassPromise = Promise.resolve(ImageryProviders.NaturalEarth.create()).then(
      (provider) => provider.constructor,
    );
  }
  return TMSClassPromise;
}

async function createLocalTMSLayer(dirPath, maxLevel, opts = {}) {
  const TMS = await getTMSClass();
  const providerPromise = TMS.fromUrl(dirPath, {
    maximumLevel: maxLevel,
    fileExtension: "webp",
  });
  const layer = ImageryLayer.fromProviderAsync(providerPromise, {});
  if (opts.alpha !== undefined) layer.alpha = opts.alpha;
  if (opts.dayAlpha !== undefined) layer.dayAlpha = opts.dayAlpha;
  if (opts.nightAlpha !== undefined) layer.nightAlpha = opts.nightAlpha;
  if (opts.brightness !== undefined) layer.brightness = opts.brightness;
  if (opts.contrast !== undefined) layer.contrast = opts.contrast;
  if (opts.saturation !== undefined) layer.saturation = opts.saturation;
  if (opts.gamma !== undefined) layer.gamma = opts.gamma;
  if (opts.show !== undefined) layer.show = opts.show;
  layer._agentRsManaged = true;
  return layer;
}

function isSatelliteEntity(entity) {
  if (!entity || !entity.billboard) return false;
  const name = String(entity.name || "");
  if (!name || /ground\s*station|地面站/i.test(name)) return false;
  // Ground station pins clamp to ground; orbital satellites do not
  const hr = entity.billboard.heightReference;
  if (hr !== undefined && hr !== null) {
    const val = typeof hr.getValue === "function" ? hr.getValue() : hr;
    if (val === 1) return false; // CLAMP_TO_GROUND === 1
  }
  return true;
}

function bootUpgrade(cc) {
  const viewer = cc.viewer;
  const scene = viewer.scene;
  const globe = scene.globe;

  const state = {
    style: "daynight", // daynight | day | night | dark | native
    clouds: true,
    models3d: true,
    sunsetDemo: false,
    dockCollapsed: false,
    cloudLayer: null,
    applyingCustom: false,
  };

  // --- 1. Configure CesiumJS solar lighting & twilight atmosphere ---
  function configureGlobeLighting(mode) {
    globe.showGroundAtmosphere = true;
    globe.atmosphereLightIntensity = 15.0;
    globe.lightingFadeOutDistance = 350000.0;
    globe.lightingFadeInDistance = 1600000.0;
    globe.nightFadeOutDistance = 350000.0;
    globe.nightFadeInDistance = 2200000.0;

    if (mode === "daynight") {
      globe.enableLighting = true;
      globe.dynamicAtmosphereLighting = true;
      globe.dynamicAtmosphereLightingFromSun = true;
    } else if (mode === "day" || mode === "dark" || mode === "night") {
      globe.enableLighting = false;
      globe.dynamicAtmosphereLighting = false;
      globe.dynamicAtmosphereLightingFromSun = false;
    } else {
      // Native SatVis behavior
      globe.enableLighting = true;
      globe.dynamicAtmosphereLighting = true;
      globe.dynamicAtmosphereLightingFromSun = true;
    }
  }

  // --- 2. Apply selected Earth texture preset ---
  let styleToken = 0;
  async function applyGlobeStyle(styleKey) {
    const token = ++styleToken;
    state.style = styleKey;
    state.cloudLayer = null;
    configureGlobeLighting(styleKey);

    if (styleKey === "native") {
      cc.imageryLayers = ["NaturalEarth"];
      syncDockUI();
      scene.requestRender();
      return;
    }

    state.applyingCustom = true;
    try {
      const layers = scene.imageryLayers;
      layers.removeAll();

      if (styleKey === "daynight") {
        // Day sunlit Blue Marble 4K (dims softly after local sunset)
        const dayLayer = await createLocalTMSLayer("./data/imagery/BlueMarble", 3, {
          dayAlpha: 1.0,
          nightAlpha: 0.08,
          saturation: 1.1,
          contrast: 1.06,
          brightness: 1.05,
        });
        // Progressive Sunset-to-Night Black Marble 4K ("万家灯火" follows solar terminator!)
        // Calibrated for Cesium ACES HDR + dark-side lighting so golden cities glow vividly at night
        const nightLayer = await createLocalTMSLayer("./data/imagery/BlackMarble", 3, {
          dayAlpha: 0.0,
          nightAlpha: 1.0,
          brightness: 3.4,
          contrast: 1.18,
          saturation: 1.32,
          gamma: 0.72,
        });
        // 4K Transparent Weather Clouds (bright white in sun, subtle translucent veil at night)
        const cloudLayer = await createLocalTMSLayer("./data/imagery/Clouds4K", 3, {
          dayAlpha: 0.68,
          nightAlpha: 0.08,
          show: state.clouds,
        });
        if (token !== styleToken) return;
        layers.add(dayLayer);
        layers.add(nightLayer);
        layers.add(cloudLayer);
        state.cloudLayer = cloudLayer;
      } else if (styleKey === "day") {
        const dayLayer = await createLocalTMSLayer("./data/imagery/BlueMarble", 3, {
          alpha: 1.0,
          saturation: 1.1,
          contrast: 1.06,
          brightness: 1.04,
        });
        const cloudLayer = await createLocalTMSLayer("./data/imagery/Clouds4K", 3, {
          alpha: 0.68,
          show: state.clouds,
        });
        if (token !== styleToken) return;
        layers.add(dayLayer);
        layers.add(cloudLayer);
        state.cloudLayer = cloudLayer;
      } else if (styleKey === "night") {
        const nightLayer = await createLocalTMSLayer("./data/imagery/BlackMarble", 3, {
          alpha: 1.0,
          brightness: 1.25,
          contrast: 1.08,
          saturation: 1.15,
          gamma: 0.92,
        });
        if (token !== styleToken) return;
        layers.add(nightLayer);
      } else if (styleKey === "dark") {
        const darkLayer = await createLocalTMSLayer("./data/imagery/DarkTelemetry", 2, {
          alpha: 1.0,
          brightness: 1.12,
        });
        if (token !== styleToken) return;
        layers.add(darkLayer);
      }

      scene.requestRender();
    } catch (err) {
      console.warn("[Agent-RS SatVis] Globe texture setup fallback:", err);
    } finally {
      state.applyingCustom = false;
      syncDockUI();
    }
  }

  // Respect manual base-layer changes made via SatVis's own left drawer (e.g. ArcGIS / VersaTiles)
  const origClear = cc.clearImageryLayers?.bind(cc);
  if (origClear) {
    cc.clearImageryLayers = function () {
      if (!state.applyingCustom) {
        state.style = "native";
        state.cloudLayer = null;
        configureGlobeLighting("native");
        syncDockUI();
      }
      return origClear();
    };
  }

  // --- 3. S2 Dual-Mode Satellite Upgrade (Classified HD Sprites + Real 3D .glb Models) ---
  const spriteNearFar = new NearFarScalar(5e5, 0.82, 6e7, 0.44);
  const spriteFarOnly = new DistanceDisplayCondition(1.8e6, 8e7);
  const spriteAllRange = new DistanceDisplayCondition(2e3, 8e7);
  const modelCloseRange = new DistanceDisplayCondition(0.0, 2.4e6);
  const modelSelectedRange = new DistanceDisplayCondition(0.0, 8e7);

  function enhanceSatelliteEntity(entity) {
    if (!isSatelliteEntity(entity)) return;
    const kind = classifySatellite(entity.name);
    const spriteUrl = SPRITES[kind];
    const isFocused =
      viewer.selectedEntity === entity || viewer.trackedEntity === entity;

    if (entity.billboard) {
      entity.billboard.image = spriteUrl;
      entity.billboard.color = Color.WHITE;
      entity.billboard.scaleByDistance = spriteNearFar;
      entity.billboard.distanceDisplayCondition = state.models3d
        ? isFocused
          ? new DistanceDisplayCondition(8e7, 9e7) // hide 2D icon when focused 3D model is shown
          : spriteFarOnly
        : spriteAllRange;
    }

    if (state.models3d) {
      const uri = resolveModelUri(entity.name, kind);
      if (!entity.model) {
        entity.model = new ModelGraphics({
          uri,
          minimumPixelSize: isFocused ? 76 : 52,
          maximumScale: isFocused ? 28000 : 18000,
          distanceDisplayCondition: isFocused ? modelSelectedRange : modelCloseRange,
          silhouetteColor: isFocused ? Color.fromCssColorString("#2bb8c2") : undefined,
          silhouetteSize: isFocused ? 1.2 : 0.0,
        });
      } else {
        entity.model.show = true;
        entity.model.minimumPixelSize = isFocused ? 76 : 52;
        entity.model.maximumScale = isFocused ? 28000 : 18000;
        entity.model.distanceDisplayCondition = isFocused ? modelSelectedRange : modelCloseRange;
        entity.model.silhouetteColor = isFocused ? Color.fromCssColorString("#2bb8c2") : undefined;
        entity.model.silhouetteSize = isFocused ? 1.2 : 0.0;
      }
    } else if (entity.model) {
      entity.model.show = false;
    }
  }

  function enhanceAllSatellites() {
    const list = viewer.entities.values;
    for (let i = 0; i < list.length; i += 1) {
      enhanceSatelliteEntity(list[i]);
    }
    scene.requestRender();
  }

  viewer.entities.collectionChanged.addEventListener((_col, added) => {
    if (!added || added.length === 0) return;
    for (let i = 0; i < added.length; i += 1) {
      enhanceSatelliteEntity(added[i]);
    }
    scene.requestRender();
  });

  viewer.selectedEntityChanged.addEventListener(() => enhanceAllSatellites());
  viewer.trackedEntityChanged.addEventListener(() => enhanceAllSatellites());

  // --- 4. Local Sunset "万家灯火" Time Demo & Real-Time Reset ---
  function startSunsetLightsDemo() {
    if (state.style !== "daynight") {
      void applyGlobeStyle("daynight");
    }
    // Position clock at ~17:40 Beijing Time (09:40 UTC) today so sunset sweeps across East Asia & China!
    const now = new Date();
    const sunsetUtc = new Date(
      Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 9, 35, 0),
    );
    viewer.clock.currentTime = JulianDate.fromDate(sunsetUtc);
    viewer.clock.multiplier = 720; // 12 minutes per second -> full twilight lights sweep in ~10s
    viewer.clock.shouldAnimate = true;
    state.sunsetDemo = true;
    // Gently frame China & East Asia from orbital perspective
    viewer.camera.flyTo({
      destination: Cartesian3.fromDegrees(112.0, 31.5, 9200000),
      duration: 1.4,
    });
    syncDockUI();
    scene.requestRender();
  }

  function restoreRealTime() {
    viewer.clock.currentTime = JulianDate.fromDate(new Date());
    viewer.clock.multiplier = 1;
    viewer.clock.shouldAnimate = true;
    state.sunsetDemo = false;
    syncDockUI();
    scene.requestRender();
  }

  // --- 5. Sleek Compact Floating Control Dock inside SatVis ---
  const styleEl = document.createElement("style");
  styleEl.textContent = `
    #agent-rs-satvis-dock {
      position: fixed;
      top: 8px;
      left: 50%;
      transform: translateX(-50%);
      z-index: 40;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
      font-family: "Microsoft YaHei", "PingFang SC", system-ui, sans-serif;
      color: #ececed;
      user-select: none;
    }
    #agent-rs-satvis-dock .ars-bar {
      display: flex;
      flex-wrap: nowrap;
      align-items: center;
      gap: 4px;
      padding: 5px 7px;
      border-radius: 11px;
      background: rgba(15, 17, 22, 0.86);
      border: 1px solid rgba(255, 255, 255, 0.11);
      backdrop-filter: blur(12px);
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
      max-width: calc(100vw - 24px);
      overflow-x: auto;
    }
    #agent-rs-satvis-dock .ars-sep {
      width: 1px;
      height: 14px;
      background: rgba(255, 255, 255, 0.12);
      margin: 0 2px;
      flex-shrink: 0;
    }
    #agent-rs-satvis-dock .ars-lbl {
      font-size: 11px;
      color: #8f95a0;
      padding: 0 3px;
      white-space: nowrap;
      flex-shrink: 0;
    }
    #agent-rs-satvis-dock button {
      appearance: none;
      border: 1px solid rgba(255, 255, 255, 0.10);
      background: rgba(28, 31, 38, 0.85);
      color: #d5d8de;
      font-size: 11px;
      line-height: 1;
      padding: 5px 7px;
      border-radius: 7px;
      cursor: pointer;
      white-space: nowrap;
      flex-shrink: 0;
      transition: all 0.15s ease;
    }
    #agent-rs-satvis-dock button:hover {
      border-color: rgba(43, 184, 194, 0.55);
      color: #ffffff;
    }
    #agent-rs-satvis-dock button.active {
      background: rgba(43, 184, 194, 0.22);
      border-color: rgba(43, 184, 194, 0.65);
      color: #7ee8e3;
      font-weight: 600;
    }
    #agent-rs-satvis-dock button.accent {
      background: rgba(245, 158, 11, 0.18);
      border-color: rgba(245, 158, 11, 0.52);
      color: #fcd34d;
    }
    #agent-rs-satvis-dock button.accent:hover {
      background: rgba(245, 158, 11, 0.28);
    }
  `;
  document.head.appendChild(styleEl);

  const dock = document.createElement("div");
  dock.id = "agent-rs-satvis-dock";
  dock.innerHTML = `
    <div class="ars-bar" id="ars-dock-expanded">
      <span class="ars-lbl">地球样式</span>
      <button type="button" data-style="daynight">昼夜万家灯火</button>
      <button type="button" data-style="day">高清昼景</button>
      <button type="button" data-style="night">全球夜景</button>
      <button type="button" data-style="dark">暗黑态势</button>
      <button type="button" data-style="native">原生底图</button>
      <span class="ars-sep"></span>
      <button type="button" id="ars-btn-clouds">云层</button>
      <button type="button" id="ars-btn-models">3D卫星</button>
      <span class="ars-sep"></span>
      <button type="button" id="ars-btn-sunset" class="accent" title="一键演示东亚日落后城市万家灯火次第点亮">日落灯火演示</button>
      <button type="button" id="ars-btn-realtime" title="恢复当前真实本地太阳时间">实时</button>
      <button type="button" id="ars-btn-collapse" title="收起样式栏">×</button>
    </div>
    <div class="ars-bar" id="ars-dock-mini" style="display:none;padding:4px 6px;">
      <button type="button" id="ars-btn-expand" class="active">地球与卫星样式</button>
    </div>
  `;
  document.body.appendChild(dock);

  function syncDockUI() {
    dock.querySelectorAll("button[data-style]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-style") === state.style);
    });
    const btnClouds = document.getElementById("ars-btn-clouds");
    if (btnClouds) {
      btnClouds.classList.toggle("active", state.clouds);
      btnClouds.textContent = state.clouds ? "云层 ✓" : "云层";
    }
    const btnModels = document.getElementById("ars-btn-models");
    if (btnModels) {
      btnModels.classList.toggle("active", state.models3d);
      btnModels.textContent = state.models3d ? "3D卫星 ✓" : "3D卫星";
    }
    const btnSunset = document.getElementById("ars-btn-sunset");
    if (btnSunset) {
      btnSunset.classList.toggle("active", state.sunsetDemo);
    }
    const expanded = document.getElementById("ars-dock-expanded");
    const mini = document.getElementById("ars-dock-mini");
    if (expanded && mini) {
      expanded.style.display = state.dockCollapsed ? "none" : "flex";
      mini.style.display = state.dockCollapsed ? "flex" : "none";
    }
  }

  dock.querySelectorAll("button[data-style]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.getAttribute("data-style");
      if (key) void applyGlobeStyle(key);
    });
  });

  document.getElementById("ars-btn-clouds")?.addEventListener("click", () => {
    state.clouds = !state.clouds;
    if (state.cloudLayer) {
      state.cloudLayer.show = state.clouds;
      scene.requestRender();
    } else if (state.clouds && (state.style === "daynight" || state.style === "day")) {
      void applyGlobeStyle(state.style);
    }
    syncDockUI();
  });

  document.getElementById("ars-btn-models")?.addEventListener("click", () => {
    state.models3d = !state.models3d;
    enhanceAllSatellites();
    syncDockUI();
  });

  document.getElementById("ars-btn-sunset")?.addEventListener("click", () => {
    startSunsetLightsDemo();
  });

  document.getElementById("ars-btn-realtime")?.addEventListener("click", () => {
    restoreRealTime();
  });

  document.getElementById("ars-btn-collapse")?.addEventListener("click", () => {
    state.dockCollapsed = true;
    syncDockUI();
  });

  document.getElementById("ars-btn-expand")?.addEventListener("click", () => {
    state.dockCollapsed = false;
    syncDockUI();
  });

  // Apply default G4 (4K Day/Night Sunset Lights + 4K Clouds) + S2 satellite upgrade cleanly
  // Wait one animation frame after SatVis mounts its initial imagery so we supersede NaturalEarth cleanly
  setTimeout(() => {
    void applyGlobeStyle("daynight");
    enhanceAllSatellites();
    syncDockUI();
  }, 350);

  // Also periodically catch asynchronously-loaded TLE satellite batches for the first few seconds
  setTimeout(() => enhanceAllSatellites(), 1500);
  setTimeout(() => enhanceAllSatellites(), 3500);

  window.__agentRsGlobeUpgrade = {
    applyGlobeStyle,
    startSunsetLightsDemo,
    restoreRealTime,
    enhanceAllSatellites,
    state,
  };
}

function waitForSatvis(attempt = 0) {
  if (window.cc && window.cc.viewer && window.cc.viewer.scene) {
    bootUpgrade(window.cc);
    return;
  }
  if (attempt < 160) {
    setTimeout(() => waitForSatvis(attempt + 1), 100);
  }
}

waitForSatvis();
