export type Role = "user" | "assistant" | "system";

export type ChatMessage = {
  role: Role;
  content: string;
};

export type MapAnnotation = {
  type: "Feature";
  id?: string;
  geometry: {
    type: "Polygon" | "Point" | "LineString";
    coordinates: number[] | number[][] | number[][][];
  };
  properties?: Record<string, unknown>;
};

export type MapContext = {
  center: [number, number];
  zoom: number;
  annotations?: MapAnnotation[];
};

export type Usage = {
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
};

export type AnalysisStatus = "analyzing" | "preparing" | "answering" | "complete";
export type ThinkingSummaryStage =
  | "context"
  | "routing"
  | "planning"
  | "tool"
  | "verification"
  | "answer";
export type ThinkingSummaryItem = {
  stage: ThinkingSummaryStage;
  status: "active" | "complete";
};
export type AgentStatus =
  | "context_assembled"
  | "routing_selected"
  | "agent_selected"
  | "tool_requested"
  | "child_agent_running"
  | "tool_execution_started"
  | "tool_execution_progress"
  | "tool_execution_completed"
  | "tool_execution_failed"
  | "tool_context_ready"
  | "geospatial_result_ready"
  | "final_answering";

export type ToolExecutionInfo = {
  mode: "docker_mcp" | "local_service" | "local_subprocess" | "local_fallback" | "failed";
  fallback_used: boolean;
  error_code?: string | null;
};

export type LegendInfo = {
  label: string;
  min: number;
  max: number;
  palette: string;
};

// 统计与逐波段定标的来源随新结果及历史恢复一起保留，不从像素值域猜测定标。
export type BandCalibrationInfo = {
  band_index?: number; scale?: number; offset?: number; source?: string;
  applied?: boolean; input_applied?: boolean; quantity?: string; input_quantity?: string;
};
export type CalibrationInfo = {
  method: string; method_version?: string; sensor?: string;
  bands?: Record<string, BandCalibrationInfo>;
};
export type AnalysisProvenance = {
  total_pixels?: number; valid_pixels?: number; nodata_pixels?: number;
  percentage_denominator?: "total_pixels" | "valid_pixels";
  nodata_pct?: number | null; calibrated?: boolean;
  calibration?: CalibrationInfo | string; band_calibration?: Record<string, BandCalibrationInfo>;
  calibration_method_version?: string; method?: string; method_version?: string;
  method_validation?: string; resolved_bands?: Record<string, number>;
  warning?: string; threshold_method?: string; threshold_value?: number; ndwi_threshold?: number;
  cloud_vis_threshold?: number; shadow_nir_threshold?: number;
  quality_type?: string; quality_sensor?: string; quality_source?: string; quality_item_id?: string;
  cloud_policy?: string; clear_semantics?: string; uncertainty_policy?: string;
};
export type IndexStats = AnalysisProvenance & { min: number; max: number; mean: number; std: number };
export type MaskClass = "water" | "non_water" | "clear" | "cloud" | "shadow" | "nodata" | "unknown" | "snow" | "terrain_shadow" | "candidate_bright" | "candidate_dark" | "candidate_other";
export type MaskStats = AnalysisProvenance & Partial<Record<`${MaskClass}_${"pct" | "valid_pct" | "pixel_count"}`, number | null>>;
export type MaskLegendInfo = { label: string; classes: { code: number; name: string }[] };

type GeospatialBaseResult = {
  imagery_id: string;
  result_url: string;
  bounds: [number, number, number, number] | null;
};

export type GeospatialPreviewResult = GeospatialBaseResult & {
  type: "preview";
};

export type GeospatialNdviResult = GeospatialBaseResult & {
  type: "ndvi";
  stats: IndexStats;
  execution?: ToolExecutionInfo | null;
  legend?: LegendInfo | null;
};

export type GeospatialSpectralIndexResult = GeospatialBaseResult & {
  type: "spectral_index";
  index_type: string;
  stats: IndexStats & { index_type: string };
  execution?: ToolExecutionInfo | null;
  legend?: LegendInfo | null;
};

export type GeospatialMaskResult = GeospatialBaseResult & {
  stats: MaskStats;
  execution?: ToolExecutionInfo | null;
  legend?: MaskLegendInfo;
} & ({ type: "water_mask" } | { type: "cloud_mask" });

export type GeospatialCompositeResult = GeospatialBaseResult & {
  type: "composite";
  mode: string;
  bands_used: number[];
  execution?: ToolExecutionInfo | null;
};

export type DetectionClassInfo = {
  name: string;
  label: string;
  count: number;
  color: string;
};

export type GeospatialDetectionResult = GeospatialBaseResult & {
  type: "detection";
  model_name?: string | null;
  device?: string | null;
  bands_used?: number[] | null;
  vector_url?: string | null;
  detections_url?: string | null;
  detection_count: number;
  score_threshold: number;
  classes: DetectionClassInfo[];
  execution?: ToolExecutionInfo | null;
};

export type SegmentationClassInfo = {
  name: string;
  label: string;
  pixel_count: number;
  percentage: number;
  color: string;
};

export type GeospatialSegmentationResult = GeospatialBaseResult & {
  type: "segmentation";
  target_class?: "all" | "building";
  raster_url?: string | null;
  building_mask_url?: string | null;
  total_pixels: number;
  classes: SegmentationClassInfo[];
  execution?: ToolExecutionInfo | null;
};

export type GeospatialInstanceSegmentationResult = GeospatialBaseResult & {
  type: "instance_segmentation";
  inference_grid?: { width: number; height: number } | null;
  resampled?: boolean;
  model_name: "SAM3" | string;
  device?: string | null;
  concepts: string[];
  instance_count: number;
  counts: Record<string, number>;
  union_pixels: number;
  area_m2?: number | null;
  mask_url?: string | null;
  instance_raster_url?: string | null;
  vector_url?: string | null;
  instances_url?: string | null;
  metrics_url?: string | null;
  execution?: ToolExecutionInfo | null;
};

// 报告结果：不是地图图层，而是一份可下载的 Word 文档（独立形态，无 result_url/bounds）。
export type GeospatialReportResult = {
  type: "report";
  imagery_id: string;
  filename: string;
  download_url: string;
};

// 影像检索结果：不是图层，是一组可预览/下载/导入的场景卡片（独立形态）。
// preview/download_url 是平台自身的相对路径（服务端从免账号公共 COG 生成）。
export type SceneCardInfo = {
  key: string;
  satellite: string;
  item_id: string;
  datetime: string;
  cloud_cover: number | null;
  bbox: number[];
  resolution_m: number | null;
  display_name: string;
  preview_url: string;
  download_url: string;
};

export type GeospatialSceneSearchResult = {
  type: "scene_search";
  scenes: SceneCardInfo[];
  notes?: string[];
};

export type GeospatialOcrResult = {
  type: "ocr";
  download_url?: string;
  imagery_id: string;
  bounds: [number, number, number, number] | null;
  stats: {
    block_count: number;
    char_count: number;
    avg_confidence: number | null;
    min_confidence_seen: number | null;
    grayscale: boolean;
  };
  execution?: ToolExecutionInfo;
};

export type GeospatialClipReprojectResult = GeospatialBaseResult & {
  type: "clip_reproject";
  download_url: string;
  stats: {
    src_crs: string | null;
    dst_crs: string | null;
    width: number | null;
    height: number | null;
    band_count: number | null;
    clipped: boolean;
    reprojected: boolean;
  };
  execution?: ToolExecutionInfo;
};

export type GeospatialChangeDetectionResult = GeospatialBaseResult & {
  type: "change_detection";
  mode: string;
  after_imagery_id: string;
  tif_url?: string | null;
  mask_filename?: string | null;
  changed_area_ha: number;
  changed_ratio: number;
  classes: { code?: number; label: string; pixels?: number; area_ha: number; ratio: number; color?: string }[];
  execution?: ToolExecutionInfo | null;
};

export type ActiveFireHotspot = {
  lat: number;
  lon: number;
  frp_mw: number;
  confidence?: string;
  acq_utc?: string;
  daynight?: string;
};

export type ActiveFiresSummaryMeta = {
  sensor?: string;
  days?: number;
  place_label?: string | null;
  data_source?: string | null;
  total_hotspots: number;
  high_confidence_count: number;
  max_frp_mw: number;
  latest_detection_utc?: string;
  cluster_bbox?: number[] | null;
  query_bbox?: number[] | null;
};

export type GeospatialSpatialOverlayResult = {
  type: "spatial_overlay";
  imagery_id: string | null;
  mask_filename?: string | null;
  buffer_radius_m?: number | null;
  evaluated_hotspot_count?: number | null;
  asset_source: string;
  fallback_note?: string | null;
  geojson_url?: string | null;
  affected_geojson?: GeoJSON.FeatureCollection | null;
  hotspots?: ActiveFireHotspot[];
  active_fires_summary?: ActiveFiresSummaryMeta | null;
  map_target?: Record<string, unknown> | null;
  bounds: [number, number, number, number] | null;
  total_assets_checked: number;
  affected_count: number;
  affected_area_m2: number;
  class_breakdown: Record<string, number>;
  top_affected: { id?: string; name?: string; class?: string; height_m?: number | null; affected_area_m2?: number }[];
  execution?: ToolExecutionInfo | null;
};

export type GeospatialActiveFiresResult = {
  type: "active_fires";
  sensor: string;
  days: number;
  place_label?: string | null;
  data_source?: string | null;
  query_bbox?: number[] | null;
  map_target?: Record<string, unknown> | null;
  total_hotspots: number;
  high_confidence_count: number;
  max_frp_mw: number;
  mean_frp_mw: number;
  latest_detection_utc: string;
  cluster_bbox?: number[] | null;
  top_hotspots: ActiveFireHotspot[];
  hotspots?: ActiveFireHotspot[];
  execution?: ToolExecutionInfo | null;
};

export type GeospatialEOFoundationResult = GeospatialBaseResult & {
  type: "eo_foundation_segment";
  task: string;
  model_name: string;
  tif_url?: string | null;
  mask_filename?: string | null;
  positive_ratio: number;
  positive_pixels: number;
  execution?: ToolExecutionInfo | null;
};

export type GeospatialResult =
  | GeospatialPreviewResult
  | GeospatialNdviResult
  | GeospatialSpectralIndexResult
  | GeospatialMaskResult
  | GeospatialCompositeResult
  | GeospatialDetectionResult
  | GeospatialSegmentationResult
  | GeospatialInstanceSegmentationResult
  | GeospatialReportResult
  | GeospatialSceneSearchResult
  | GeospatialOcrResult
  | GeospatialClipReprojectResult
  | GeospatialChangeDetectionResult
  | GeospatialSpatialOverlayResult
  | GeospatialActiveFiresResult
  | GeospatialEOFoundationResult;

export type RasterBandStats = {
  band: number;
  min?: number | null;
  max?: number | null;
  mean?: number | null;
  std?: number | null;
};

export type RasterCapabilities = {
  has_blue: boolean;
  has_green: boolean;
  has_red: boolean;
  has_nir: boolean;
  has_swir: boolean;
};

export type RasterGrid = {
  width: number;
  height: number;
  pixel_size: [number, number] | null;
  crs?: string | null;
};

export type RasterInspectResult = {
  source_grid?: RasterGrid | null;
  analysis_grid?: RasterGrid | null;
  resampled?: boolean;
  bounds_wgs84?: [number, number, number, number] | null;
  center_wgs84?: [number, number] | null;
  type: "raster_inspect";
  imagery_id: string;
  width: number;
  height: number;
  band_count: number;
  crs?: string | null;
  bounds?: [number, number, number, number] | null;
  dtype?: string | null;
  pixel_size?: [number, number] | null;
  nodata?: number | string | null;
  capabilities: RasterCapabilities;
  per_band_stats: RasterBandStats[];
  execution?: ToolExecutionInfo | null;
};

export type ToolResult = RasterInspectResult;

export type TaskFailure = { tool_name: string; error_code: string; label: string };

export type ToolRunStatus = {
  runId: string;
  label: string;
  status: "running" | "done" | "error";
  progress?: { percent?: number };
};

export type ChatTurn = ChatMessage & {
  historyExcluded?: boolean;
  selectedImageryId?: string;
  restored?: boolean;
  id: string;
  analysisStatus?: AnalysisStatus;
  analysisLabel?: string;
  model?: string;
  provider?: string;
  thinkingSummary?: ThinkingSummaryItem[];
  usage?: Usage;
  finishReason?: string;
  retrievedChunks?: number;
  ragTrace?: Record<string, unknown> | null;
  agentStatus?: AgentStatus;
  agentLabel?: string;
  toolRuns?: ToolRunStatus[];
  agentTrace?: Record<string, unknown> | null;
  geospatialResult?: GeospatialResult;
  toolResult?: ToolResult;
  taskFailure?: TaskFailure;
  error?: boolean;
};

export type ChatResponse = {
  map_target?: MapTarget | null;
  active_imagery_id?: string | null;
  content: string;
  model: string;
  provider: string;
  usage?: Usage;
  finish_reason?: string;
  conversation_id?: string;
  user_message_id?: string;
  assistant_message_id?: string;
  retrieved_chunks?: number;
  rag_trace?: Record<string, unknown> | null;
  agent_trace?: Record<string, unknown> | null;
  geospatial_result?: GeospatialResult;
  tool_result?: ToolResult;
  task_failure?: TaskFailure | null;
};

export type BootstrapConfigResponse = {
  auth_required: boolean;
  invite_required: boolean;
};

export type ConfigResponse = {
  provider: string;
  base_url_configured: boolean;
  api_key_configured: boolean;
  default_model?: string;
  allow_client_provider_config: boolean;
  prompt_profile: string;
  prompt_dynamic_modules_enabled: boolean;
  system_prompt_language: string;
  allow_user_extra_instructions: boolean;
  web_search_enabled: boolean;
  web_search_configured: boolean;
  // 强制登录：未登录时前端全屏拦截到 AuthGate。
  auth_required: boolean;
  // 注册需邀请码：前端预留字段，当前后端已移除邀请码逻辑，恒为 false。
  invite_required: boolean;
  agent_framework: "autogen";
  available_flows: string[];
  auto_flow_enabled: boolean;
};

export type ThinkingStrength = "low" | "medium" | "max";

// 对话控图目标：agent 调 look_at_location 后经 map_control 事件下发，前端命令式应用到 mapRef。
export type MapTarget = {
  view: "buildings_3d";
  center: [number, number];
  radius_m: number;
  label: string;
} | {
  view?: "map";
  center: [number, number]; // [lng, lat]
  zoom?: number;
  bbox?: [[number, number], [number, number]]; // [[swLng, swLat], [neLng, neLat]] → fitBounds
};

export type StoredConfig = {
  endpoint?: string;
  systemPrompt?: string;
  streamEnabled?: boolean;
  useRag?: boolean;
  model?: string;
  thinkingStrength?: ThinkingStrength;
};

export type ProviderConfig = {
  base_url?: string;
  api_key?: string;
  model?: string;
};

export type AvailableModel = {
  id: string;
  created?: number | null;
  owned_by?: string | null;
};

export type ModelListResponse = {
  models: AvailableModel[];
  current_model: string;
};

export type ChatRequestBody = {
  messages: ChatMessage[];
  stream: boolean;
  model?: string;
  system_prompt?: string;
  conversation_id?: string;
  use_memory?: boolean;
  use_rag?: boolean;
  provider_config?: ProviderConfig;
  search_config?: { api_key: string };
  analysis_roi?:
    | { kind: "geo"; bbox: [number, number, number, number] }
    | { kind: "pixel"; rel: [number, number, number, number] };
  metadata?: Record<string, unknown>;
  thinking_strength?: ThinkingStrength;
};

export type KnowledgeDocument = {
  id: string;
  title: string;
  source_url?: string | null;
  doc_type?: string | null;
  metadata?: Record<string, unknown> | null;
  chunk_count: number;
  latest_job_id?: string | null;
  latest_job_status?: string | null;
  created_at: string;
  updated_at: string;
};

export type DocumentJob = {
  id: string;
  status: string;
  progress: number;
  filename?: string | null;
  doc_type?: string | null;
  file_size?: number | null;
  text_length?: number | null;
  chunk_count?: number | null;
  embedding_batches?: number | null;
  document_id?: string | null;
  error_code?: string | null;
  error_message?: string | null;
  stage_timings?: Record<string, unknown> | null;
  metadata?: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
};

export type DocumentChunk = {
  id: string;
  document_id: string;
  chunk_index: number;
  content: string;
  char_count: number;
  token_count?: number | null;
  metadata?: Record<string, unknown> | null;
  created_at: string;
};

export type DocumentSearchResult = {
  id: string;
  document_id: string;
  content_preview: string;
  vector_score?: number | null;
  text_score?: number | null;
  rrf_score?: number | null;
  rerank_score?: number | null;
  selected_by_mmr: boolean;
};

export type DocumentSearchResponse = {
  results: DocumentSearchResult[];
  trace: Record<string, unknown>;
};
