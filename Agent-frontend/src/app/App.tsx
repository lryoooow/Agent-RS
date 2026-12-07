import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { AnimatePresence } from "motion/react";
import type { Map as MapLibreMap } from "maplibre-gl";
import { MapView } from "./components/MapView";
import { AgentChat } from "./components/AgentChat";
import { RightPanel } from "./components/RightPanel";
import { OntologyPage } from "./components/OntologyPage";
import { MessageSquare } from "lucide-react";
import { TopBar } from "./components/TopBar";
import { TaskBar } from "./components/TaskBar";
import { ToolsPage } from "./components/ToolsPage";
import { DataPanel } from "./components/DataPanel";
import {
  SatelliteWorkspace,
  type SatelliteWorkspaceMode,
  type ScenePreviewRequest,
} from "./components/SatelliteWorkspace";
import { TaskQueuePanel } from "./components/TaskQueuePanel";
import { AnalysisReportPanel } from "./components/AnalysisReportPanel";
import { AuthGate } from "./components/AuthGate";
import { SplashScreen } from "./components/SplashScreen";
import { useSettings } from "./hooks/useSettings";
import { DEFAULT_ENDPOINT } from "./config";
import { useChatController } from "./hooks/useChatController";
import { useImageryUpload, type ImageryMeta } from "./hooks/useImageryUpload";
import { useAuth } from "./hooks/useAuth";
import { layersFromTurns, type RSLayer } from "./lib/layers";
import { tasksFromTurns } from "./lib/tasks";
import { reportsFromTurns } from "./lib/reports";
import { resolveAppGate } from "./lib/app-gate";
import { importScene } from "./lib/imagery-search-api";
import type { MapAnnotation, MapTarget, SceneCardInfo } from "./types";
import { readMapTarget } from "./lib/nearby-buildings";
import { roiIntersectsBounds, type Roi } from "./lib/roi";
import { getImagery, listAvailableImagery } from "./lib/imagery-api";
import {
  fetchConversationDetail,
  listConversations,
  saveConversationWorkspaceState,
  type ConversationItem,
  type ConversationWorkspaceState,
  type LayerOverrideState,
} from "./lib/conversations-api";
import {
  clearWorkspaceSession,
  loadWorkspaceSession,
  saveWorkspaceSession,
} from "./lib/workspace-session";
import { RoiAnalysisPanel, type RoiAnalysisSource } from "./components/RoiAnalysisPanel";

export default function App() {
  const auth = useAuth(DEFAULT_ENDPOINT);
  const settings = useSettings(
    auth.user?.authenticated === true,
    auth.user?.authenticated ? auth.user.id : null,
  );
  // 框选的分析聚焦区（ROI）：geo（经纬度 bbox）或 pixel（影像内相对 0..1）。
  const [roi, setRoi] = useState<Roi | null>(null);
  const [roiSource, setRoiSource] = useState<RoiAnalysisSource>("current_map");
  const [searchRoiVersion, setSearchRoiVersion] = useState(0);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [mapCommand, setMapCommand] = useState<MapTarget | null>(null);
  const [annotations, setAnnotations] = useState<MapAnnotation[]>([]);

  const chat = useChatController({
    endpoint: settings.endpoint,
    systemPrompt: settings.systemPrompt,
    streamEnabled: settings.streamEnabled,
    useRag: settings.useRag,
    model: settings.model,
    providerConfig: settings.providerConfig,
    thinkingStrength: settings.thinkingStrength,
    tavilyApiKey: settings.tavilyApiKey,
    onMapControl: (raw) => {
      const target = readMapTarget(raw);
      if (!target) return;
      setAppSection("workspace");
      if (target.view === "buildings_3d" && window.matchMedia("(max-width: 799px)").matches) {
        setChatOpen(false);
      }
      setMapCommand(target);
    },
    roi,
    analysisSource: roiSource,
    getMapContext: () => {
      const map = mapRef.current;
      if (!map) return null;
      const center = map.getCenter().wrap();
      const zoom = map.getZoom();
      return {
        center: [center.lng, center.lat],
        zoom: Math.round(zoom),
        annotations: annotations.length > 0 ? annotations : undefined,
      };
    },
  });
  const imagery = useImageryUpload(settings.endpoint);

  const [chatOpen, setChatOpen] = useState(true);
  const [chatWidth, setChatWidth] = useState(420);
  const [layerPanelOpen, setLayerPanelOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [dataOpen, setDataOpen] = useState(false);
  const [tasksOpen, setTasksOpen] = useState(false);
  const [reportsOpen, setReportsOpen] = useState(false);
  const [appSection, setAppSection] = useState<"workspace" | "satellite" | "ontology">(() =>
    window.location.hash === "#ontology"
      ? "ontology"
      : window.location.hash === "#satellite"
        ? "satellite"
        : "workspace",
  );
  useEffect(() => {
    window.history.replaceState(null, "", `#${appSection}`);
  }, [appSection]);
  useEffect(() => {
    const navigate = () =>
      setAppSection(
        window.location.hash === "#ontology"
          ? "ontology"
          : window.location.hash === "#satellite"
            ? "satellite"
            : "workspace",
      );
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);
  const [satelliteMode, setSatelliteMode] = useState<SatelliteWorkspaceMode>("orbit");
  const [scenePreviewRequest, setScenePreviewRequest] = useState<ScenePreviewRequest | null>(null);
  const [layerOverrides, setLayerOverrides] = useState<Record<string, LayerOverrideState>>({});
  const [recentConversations, setRecentConversations] = useState<ConversationItem[]>([]);
  const [recentLoading, setRecentLoading] = useState(false);
  const [openingConversationId, setOpeningConversationId] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const [availableImagery, setAvailableImagery] = useState<ImageryMeta[]>([]);
  const [selectionError, setSelectionError] = useState<string | null>(null);
  const activationVersion = useRef(0);
  const principalKey = auth.user?.id ?? "local-default";
  const ownerRef = useRef(auth.user?.id);
  ownerRef.current = auth.user?.id;
  const initializedPrincipalRef = useRef<string | null>(null);
  const sessionHydratedRef = useRef(false);
  const pendingViewportRef = useRef<{ center: [number, number]; zoom: number } | null>(null);
  const pendingFitBoundsRef = useRef<[number, number, number, number] | null>(null);

  const selectedImage = availableImagery.find((m) => m.imagery_id === chat.activeImageryId);
  const roiMismatch = roiIntersectsBounds(roi, selectedImage?.bounds) === false;
  const rememberImage = useCallback(
    (meta: ImageryMeta) =>
      setAvailableImagery((prev) => [meta, ...prev.filter((m) => m.imagery_id !== meta.imagery_id)]),
    [],
  );

  const refreshRecentConversations = useCallback(async () => {
    setRecentLoading(true);
    try {
      const items = await listConversations(20);
      setRecentConversations(items);
    } catch {
      // Keep quiet on transient error
    } finally {
      setRecentLoading(false);
    }
  }, []);

  // 初始化与账号切换：
  // 1) 同账号首次挂载：恢复 sessionStorage（切页/刷新零丢失，关闭标签页才清空）并拉取本地 SQLite 影像与历史列表；
  // 2) 账号真正切换时才清空工作台，杜绝在本地单机免登录模式下误清空任务状态。
  useEffect(() => {
    if (auth.loading) return;
    const prevPrincipal = initializedPrincipalRef.current;
    const principalChanged = prevPrincipal !== null && prevPrincipal !== principalKey;
    initializedPrincipalRef.current = principalKey;

    if (principalChanged) {
      setAnnotations([]);
      setMapCommand(null);
      setAvailableImagery([]);
      setSelectionError(null);
      chat.resetConversation();
      chat.selectImagery(null);
      setLayerOverrides({});
      setLayerPanelOpen(false);
      setRoi(null);
      setRoiSource("current_map");
      ++activationVersion.current;
    }

    if (!sessionHydratedRef.current || principalChanged) {
      sessionHydratedRef.current = true;
      const saved = loadWorkspaceSession(principalKey);
      if (saved) {
        chat.restoreSessionSnapshot({
          conversationId: saved.conversationId,
          turns: saved.turns,
          activeImageryId: saved.activeImageryId,
        });
        setLayerOverrides(saved.layerOverrides);
        setLayerPanelOpen(saved.layerPanelOpen);
        if (saved.mapViewport) {
          pendingViewportRef.current = saved.mapViewport;
        }
      }
    }

    let alive = true;
    listAvailableImagery()
      .then((items) => {
        if (alive) setAvailableImagery(items);
      })
      .catch((err) => {
        if (alive) setSelectionError(String(err));
      });
    void refreshRecentConversations();
    return () => {
      alive = false;
    };
  }, [auth.loading, principalKey]);

  // 刷新最近对话列表：每当会话结束或回到首页视图时同步最新 SQLite 历史。
  const wasLoadingRef = useRef(false);
  useEffect(() => {
    if (wasLoadingRef.current && !chat.loading) {
      void refreshRecentConversations();
    }
    wasLoadingRef.current = chat.loading;
  }, [chat.loading, refreshRecentConversations]);

  // 当前分析影像按需拉取元数据（重开历史会话时也自动补齐底图预览）
  useEffect(() => {
    if (!chat.activeImageryId || selectedImage) return;
    let alive = true;
    getImagery(chat.activeImageryId)
      .then((meta) => {
        if (alive) rememberImage(meta);
      })
      .catch(() => {
        if (alive) setSelectionError("当前影像不可用，请重新选择或上传。");
      });
    return () => {
      alive = false;
    };
  }, [chat.activeImageryId, selectedImage, rememberImage]);

  // Agent 导入产生的预览也进入同一个选择状态；报告或旧影像分析结果不会切换选择。
  const seenPreviews = useRef(new Set<string>());
  useEffect(() => {
    for (const turn of chat.turns) {
      const selected =
        turn.selectedImageryId ??
        (turn.geospatialResult?.type === "preview" ? turn.geospatialResult.imagery_id : null);
      const key = `${turn.id}:${selected}`;
      if (!turn.restored && turn.role === "assistant" && selected && !seenPreviews.current.has(key)) {
        seenPreviews.current.add(key);
        chat.selectImagery(selected);
        setRoi((prev) => (prev?.kind === "pixel" ? null : prev));
      }
    }
  }, [chat.turns]);

  const activateImage = (meta: ImageryMeta) => {
    rememberImage(meta);
    setSelectionError(null);
    chat.selectImagery(meta.imagery_id);
    setRoiSource("selected_imagery");
    setLayerOverrides((prev) => ({ ...prev, [`imagery-${meta.imagery_id}`]: { visible: true } }));
    setRoi((prev) => (prev?.kind === "pixel" ? null : prev));
  };
  const selectImage = async (id: string) => {
    const version = ++activationVersion.current;
    if (!id) {
      chat.selectImagery(null);
      setRoi(null);
      return;
    }
    try {
      const meta = await getImagery(id);
      if (version === activationVersion.current) activateImage(meta);
    } catch (err) {
      setSelectionError(String(err));
    }
  };
  const importOnly = async (key: string, bbox?: number[]): Promise<string | null> => {
    const owner = ownerRef.current;
    try {
      const result = await importScene(key, bbox);
      const meta = await getImagery(result.imagery_id);
      if (owner !== ownerRef.current) return null;
      rememberImage(meta);
      chat.addSystemNote(
        `卫星影像已导入 · ${meta.filename} · ${meta.imagery_id}。需要分析时请明确选择“设为分析影像”。`,
      );
      return meta.imagery_id;
    } catch (err) {
      chat.addSystemNote(`场景导入失败：${err instanceof Error ? err.message : String(err)}`);
      return null;
    }
  };

  const openWorkspace = () => setAppSection("workspace");
  const openSatellite = () => {
    setToolsOpen(false);
    setDataOpen(false);
    setTasksOpen(false);
    setReportsOpen(false);
    setAppSection("satellite");
  };

  const previewScene = (scene: SceneCardInfo) => {
    setSatelliteMode("imagery");
    setScenePreviewRequest({ token: Date.now(), scene });
    openSatellite();
  };

  // 当前预览独立于对话历史，新对话仍可使用已选择的上传影像。
  const layers = useMemo(
    () =>
      layersFromTurns(
        [
          ...chat.turns,
          ...(selectedImage
            ? [
                {
                  id: `selected-${selectedImage.imagery_id}`,
                  role: "system" as const,
                  content: "",
                  geospatialResult: {
                    type: "preview" as const,
                    imagery_id: selectedImage.imagery_id,
                    result_url: selectedImage.preview_url ?? "",
                    bounds: selectedImage.bounds as [number, number, number, number] | null,
                  },
                },
              ]
            : []),
        ],
        layerOverrides,
      ),
    [chat.turns, layerOverrides, selectedImage],
  );

  // 新增衍生分析图层（NDVI/水体/变化检测/火点/目标检测等）时自动展开图层控制，让用户立即可开关
  const prevDerivedIdsRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const derivedIds = layers.filter((l) => l.kind !== "imagery").map((l) => l.id);
    const hasNewDerived = derivedIds.some((id) => !prevDerivedIdsRef.current.has(id));
    prevDerivedIdsRef.current = new Set(derivedIds);
    if (hasNewDerived) {
      setLayerPanelOpen(true);
    }
  }, [layers]);

  // 地图视口恢复（重开历史会话或刷新恢复时自动定位到对应影像/NDVI 图层）
  useEffect(() => {
    if (appSection !== "workspace") return;
    const map = mapRef.current;
    if (!map) return;
    if (pendingViewportRef.current) {
      const vp = pendingViewportRef.current;
      pendingViewportRef.current = null;
      try {
        map.jumpTo({ center: vp.center, zoom: vp.zoom });
      } catch {
        // Ignore if map style not yet loaded
      }
      return;
    }
    if (pendingFitBoundsRef.current) {
      const b = pendingFitBoundsRef.current;
      pendingFitBoundsRef.current = null;
      try {
        map.fitBounds(b, { padding: 64, maxZoom: 15, duration: 700 });
      } catch {
        // Ignore
      }
    }
  }, [appSection, layers, selectedImage]);

  // 第 1 层持久化：当前会话与图层实时写入 sessionStorage（切页/刷新永不丢失，关闭标签页才清除）
  useEffect(() => {
    if (!sessionHydratedRef.current) return;
    const map = mapRef.current;
    const vp = map
      ? (() => {
          const c = map.getCenter().wrap();
          return { center: [c.lng, c.lat] as [number, number], zoom: Number(map.getZoom().toFixed(2)) };
        })()
      : null;
    saveWorkspaceSession(principalKey, {
      conversationId: chat.conversationId,
      turns: chat.turns,
      activeImageryId: chat.activeImageryId,
      layerOverrides,
      layerPanelOpen,
      mapViewport: vp,
    });
  }, [principalKey, chat.conversationId, chat.turns, chat.activeImageryId, layerOverrides, layerPanelOpen]);

  // 第 2 层持久化：工作台状态防抖写入本地 SQLite（下次打开历史会话完整还原影像、图层开关与地图位置）
  useEffect(() => {
    if (!chat.conversationId || chat.loading) return;
    const cid = chat.conversationId;
    const timer = window.setTimeout(() => {
      const map = mapRef.current;
      const vp = map
        ? (() => {
            const c = map.getCenter().wrap();
            return { center: [c.lng, c.lat] as [number, number], zoom: Number(map.getZoom().toFixed(2)) };
          })()
        : null;
      void saveConversationWorkspaceState(cid, {
        active_imagery_id: chat.activeImageryId,
        layer_overrides: layerOverrides,
        map_viewport: vp,
      }).catch(() => {
        // Non-fatal background sync
      });
    }, 650);
    return () => window.clearTimeout(timer);
  }, [chat.conversationId, chat.loading, chat.activeImageryId, layerOverrides]);

  const tasks = useMemo(
    () => tasksFromTurns(chat.turns, chat.activeStream ? chat.turns[chat.turns.length - 1]?.id : null),
    [chat.turns, chat.activeStream],
  );
  const reports = useMemo(() => reportsFromTurns(chat.turns), [chat.turns]);
  const hasImagery = !!selectedImage;

  const triggerUpload = () => fileRef.current?.click();

  const handleFile = async (file: File | undefined) => {
    if (!file) return;
    const version = ++activationVersion.current;
    const owner = ownerRef.current;
    let meta: ImageryMeta;
    try {
      meta = await imagery.upload(file);
    } catch (err) {
      chat.addSystemNote(`影像上传失败：${err instanceof Error ? err.message : String(err)}`);
      return;
    }
    if (owner !== ownerRef.current) return;
    rememberImage(meta);
    if (version === activationVersion.current) activateImage(meta);
    chat.addSystemNote(`影像已上传 · ${meta.filename} · ${meta.imagery_id}`);
  };

  // ---- session navigation -------------------------------------------------
  const startSession = (firstText?: string) => {
    chat.resetConversation();
    setLayerOverrides({});
    clearWorkspaceSession(principalKey);
    if (!firstText?.trim()) setRoi(null);
    setChatOpen(true);
    void refreshRecentConversations();
    if (firstText?.trim()) {
      setTimeout(() => chat.sendMessage(firstText), 0);
    }
  };

  const openConversation = (
    id: string,
    messages: { role: string; content: string; metadata?: Record<string, unknown> | null }[],
    workspaceState?: ConversationWorkspaceState,
  ) => {
    seenPreviews.current = new Set();
    chat.loadConversation(id, messages, workspaceState);
    const savedOverrides = workspaceState?.layer_overrides ?? {};
    setLayerOverrides(savedOverrides);
    setRoi(null);
    setDataOpen(false);
    setAppSection("workspace");
    setChatOpen(true);

    // 还原地图视角与图层面板：优先用持久化的视口，其次自动定位到该会话最后一个带边界的结果图层
    const restoredLayers = layersFromTurns(
      messages.map((m, idx) => ({
        id: `probe-${idx}`,
        role: (m.role === "assistant" || m.role === "system" ? m.role : "user") as "user" | "assistant" | "system",
        content: m.content,
        geospatialResult: (m.metadata?.geospatial_result as never) ?? undefined,
      })),
      savedOverrides,
    );
    const hasRestoredLayers =
      restoredLayers.length > 0 || Boolean(workspaceState?.active_imagery_id);
    if (hasRestoredLayers) {
      setLayerPanelOpen(true);
    }
    if (workspaceState?.map_viewport?.center?.length === 2) {
      pendingViewportRef.current = workspaceState.map_viewport;
      if (mapRef.current) {
        try {
          mapRef.current.jumpTo({
            center: workspaceState.map_viewport.center,
            zoom: workspaceState.map_viewport.zoom,
          });
          pendingViewportRef.current = null;
        } catch {
          // Will apply in effect once map is ready
        }
      }
    } else {
      const layerWithBounds = [...restoredLayers]
        .reverse()
        .find((l) => l.bounds && l.bounds.length === 4);
      if (layerWithBounds?.bounds) {
        pendingFitBoundsRef.current = layerWithBounds.bounds;
        if (mapRef.current) {
          try {
            mapRef.current.fitBounds(layerWithBounds.bounds, {
              padding: 64,
              maxZoom: 15,
              duration: 700,
            });
            pendingFitBoundsRef.current = null;
          } catch {
            // Will apply in effect once map is ready
          }
        }
      }
    }
  };

  const openRecentConversationById = async (conversationId: string) => {
    if (openingConversationId) return;
    setOpeningConversationId(conversationId);
    try {
      const detail = await fetchConversationDetail(conversationId);
      openConversation(
        conversationId,
        detail.messages.map((m) => ({
          role: m.role,
          content: m.content,
          metadata: m.metadata,
        })),
        detail.workspace_state,
      );
    } catch (err) {
      chat.addSystemNote(`载入历史对话失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setOpeningConversationId(null);
    }
  };

  const handleActiveConversationDeleted = () => {
    chat.resetConversation();
    setLayerOverrides({});
    clearWorkspaceSession(principalKey);
    setRoi(null);
    void refreshRecentConversations();
  };

  const launchModelPrompt = (prompt: string) => {
    if (chat.loading) return;
    setToolsOpen(false);
    setAppSection("workspace");
    setChatOpen(true);
    chat.sendMessage(prompt);
  };

  const locateLayer = (layer: RSLayer) => {
    if (layer.bounds && layer.bounds.length === 4) {
      mapRef.current?.fitBounds(layer.bounds, { padding: 64, maxZoom: 15, duration: 600 });
    }
  };

  const toggleAllLayers = (visible: boolean) => {
    setLayerOverrides((prev) => {
      const next = { ...prev };
      for (const l of layers) {
        next[l.id] = { ...next[l.id], visible };
      }
      return next;
    });
  };

  const gate = resolveAppGate({
    bootstrapConfig: settings.bootstrapConfig,
    authLoading: auth.loading,
    authed: auth.user?.authenticated === true,
  });
  if (settings.configError && (gate !== "login" || !settings.bootstrapConfig))
    return (
      <div role="alert" className="flex h-screen flex-col items-center justify-center gap-4 bg-background text-foreground">
        <h1>工作台配置加载失败</h1>
        <p>{settings.configError}</p>
        <button onClick={settings.retryConfig} className="rounded bg-primary px-4 py-2 text-primary-foreground">
          重新加载
        </button>
      </div>
    );
  if (gate === "splash") return <SplashScreen />;
  if (gate === "login") return <AuthGate auth={auth} />;

  return (
    <div className="fixed inset-0 overflow-clip bg-background text-foreground">
      <TopBar
        settings={settings}
        auth={auth}
        navigation={
          <TaskBar
            activeSection={appSection}
            onOpenWorkspace={openWorkspace}
            onOpenTools={() => setToolsOpen(true)}
            onOpenData={() => setDataOpen(true)}
            onOpenTasks={() => setTasksOpen(true)}
            onOpenReports={() => setReportsOpen(true)}
            onOpenSearch={openSatellite}
            onOpenOntology={() => setAppSection("ontology")}
          />
        }
      />
      <div
        className="absolute inset-y-0 right-0 left-[var(--nav-width)]"
        style={{ "--conversation-space": chatOpen ? `${chatWidth + 32}px` : "0px" } as CSSProperties}
      >
        <MapView
          key={auth.user?.id ?? "anonymous"}
          principalId={auth.user?.id ?? null}
          mapRef={mapRef}
          mapCommand={mapCommand}
          layers={layers}
          activeImageryId={chat.activeImageryId}
          roi={roi}
          onSelectRegion={(region) => {
            setRoi(region);
            const bounds = selectedImage?.bounds;
            const useSelected =
              region.kind === "pixel" ||
              (region.kind === "geo" &&
                bounds?.length === 4 &&
                region.bbox[0] >= bounds[0] &&
                region.bbox[1] >= bounds[1] &&
                region.bbox[2] <= bounds[2] &&
                region.bbox[3] <= bounds[3] &&
                layers.some((layer) => layer.kind === "imagery" && layer.imageryId === chat.activeImageryId && layer.visible));
            setRoiSource(useSelected ? "selected_imagery" : "current_map");
          }}
          onClearRegion={() => setRoi(null)}
          onClassifyRegion={() => launchModelPrompt("请对框选区域进行地物分类。")}
          onAnnotationsChange={setAnnotations}
        />

        <OntologyPage key={`ontology:${auth.user?.id ?? "anonymous"}`} active={appSection === "ontology"} />

        <SatelliteWorkspace
          active={appSection === "satellite"}
          mode={satelliteMode}
          onModeChange={setSatelliteMode}
          onSceneImport={importOnly}
          onActivateImagery={selectImage}
          onOpenWorkspace={openWorkspace}
          roi={roi}
          roiSelectionVersion={searchRoiVersion}
          previewRequest={scenePreviewRequest}
        />

        <DataPanel
          open={dataOpen}
          onOpenChange={setDataOpen}
          onOpenConversation={openConversation}
          activeConversationId={chat.conversationId}
          onActiveConversationDeleted={handleActiveConversationDeleted}
        />

        <TaskQueuePanel open={tasksOpen} onOpenChange={setTasksOpen} tasks={tasks} />
        <AnalysisReportPanel open={reportsOpen} onOpenChange={setReportsOpen} entries={reports} />

        <input
          ref={fileRef}
          type="file"
          accept=".tif,.tiff"
          className="hidden"
          onChange={(e) => {
            handleFile(e.target.files?.[0]);
            e.target.value = "";
          }}
        />

        {/* 保持挂载并用 CSS 隐藏，切页返回时图层面板展开状态与大小 100% 保留 */}
        <RightPanel
          layers={layers}
          open={layerPanelOpen}
          onOpenChange={setLayerPanelOpen}
          hidden={appSection !== "workspace"}
          onLocateLayer={locateLayer}
          onToggleAll={toggleAllLayers}
          onToggle={(id) =>
            setLayerOverrides((prev) => ({
              ...prev,
              [id]: { ...prev[id], visible: !(prev[id]?.visible ?? true) },
            }))
          }
          onOpacity={(id, v) =>
            setLayerOverrides((prev) => ({ ...prev, [id]: { ...prev[id], opacity: v } }))
          }
          onRemove={(id) =>
            setLayerOverrides((prev) => ({ ...prev, [id]: { ...prev[id], removed: true } }))
          }
        />

        <AnimatePresence>
          {toolsOpen && <ToolsPage onClose={() => setToolsOpen(false)} onRun={launchModelPrompt} />}
        </AnimatePresence>

        <div style={{ display: appSection === "workspace" && chatOpen ? "contents" : "none" }}>
          <AgentChat
            key={auth.user?.id ?? "anonymous"}
            turns={chat.turns}
            loading={chat.loading}
            activeStream={chat.activeStream}
            hasImagery={hasImagery}
            imageryOptions={availableImagery}
            activeImageryId={chat.activeImageryId}
            onSelectImagery={selectImage}
            imageryNotice={
              roi && roiSource === "current_map"
                ? "本次选区使用地图卫星底图，可直接提取建筑或进行地物分类。"
                : roiMismatch
                  ? "框选区域与当前影像不相交，请切换分析数据或重新框选。"
                  : selectionError
            }
            onLocateImagery={() => {
              if (selectedImage?.bounds?.length === 4)
                mapRef.current?.fitBounds(selectedImage.bounds as [number, number, number, number], { padding: 64 });
            }}
            uploading={imagery.uploading}
            onSend={chat.sendMessage}
            onUpload={triggerUpload}
            onBack={() => startSession()}
            onMinimize={() => setChatOpen(false)}
            onWidthChange={setChatWidth}
            onGenerateReport={chat.generateReport}
            reportPending={chat.reportPending}
            thinkingStrength={settings.thinkingStrength}
            onThinkingChange={settings.setThinkingStrength}
            onScenePreview={previewScene}
            onSceneImport={importOnly}
            recentConversations={recentConversations}
            recentLoading={recentLoading}
            openingConversationId={openingConversationId}
            onOpenRecentConversation={openRecentConversationById}
            onViewAllHistory={() => setDataOpen(true)}
          />
        </div>
        {appSection === "workspace" && !chatOpen && (
          <button
            type="button"
            aria-label="展开对话"
            onClick={() => setChatOpen(true)}
            className="absolute right-4 top-4 z-[40] flex items-center gap-2 rounded-xl border border-border bg-sidebar/95 px-4 py-3 text-sm shadow-lg"
          >
            <MessageSquare className="size-4 text-primary" />
            对话
          </button>
        )}
        {appSection === "workspace" && roi && (
          <RoiAnalysisPanel
            roi={roi}
            source={roiSource}
            activeImageryId={chat.activeImageryId}
            loading={chat.loading || imagery.uploading}
            onSourceChange={setRoiSource}
            onClear={() => setRoi(null)}
            onRun={(target) =>
              launchModelPrompt(target === "building" ? "提取框选区域内的建筑物。" : "请对框选区域进行地物分类。")
            }
            onSearch={() => {
              setSearchRoiVersion((v) => v + 1);
              setSatelliteMode("imagery");
              openSatellite();
            }}
          />
        )}
      </div>
    </div>
  );
}
