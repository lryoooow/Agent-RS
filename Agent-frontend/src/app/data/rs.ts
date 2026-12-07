// Domain catalog for the Agent-RS remote-sensing workbench.
// 真实工具目录 + 图例配色常量（展示资产）。
// 注意：这里只放静态展示数据，绝不含意图路由 / 预设回复（意图识别由后端 LLM 负责）。

import type { LucideIcon } from "lucide-react";
import {
  Leaf,
  Droplets,
  Layers3,
  Crosshair,
  Map as MapIcon,
  Gauge,
  Building2,
  Sprout,
  Route,
  Ship,
  Car,
  Plane,
  Flame,
  GitCompareArrows,
  BrainCircuit,
  Boxes,
  FileScan,
  CloudOff,
  Crop,
  Radar,
} from "lucide-react";

export interface LegendStop {
  label: string;
  color: string;
}

export interface ToolDef {
  id: string;
  name: string;
  cn: string;
  desc: string;
  icon: LucideIcon;
  color: string;
  subagent: "基础" | "指数分析" | "地物分类" | "目标检测" | "灾害变化" | "空间资产";
}

export const TOOLS: ToolDef[] = [
  {
    id: "qc",
    name: "Image QC",
    cn: "影像质检",
    desc: "读取元数据：尺寸、波段、坐标系、像素统计",
    icon: Gauge,
    color: "#94a3b8",
    subagent: "基础",
  },
  {
    id: "bandcomb",
    name: "Band Composite",
    cn: "波段合成",
    desc: "真彩 / 假彩自定义渲染",
    icon: MapIcon,
    color: "#a78bfa",
    subagent: "基础",
  },
  {
    id: "ndvi",
    name: "NDVI",
    cn: "植被指数",
    desc: "归一化植被指数，评估长势与覆盖",
    icon: Leaf,
    color: "#a3e635",
    subagent: "指数分析",
  },
  {
    id: "ndwi",
    name: "NDWI / MNDWI",
    cn: "水体提取",
    desc: "归一化水体指数，提取河流与水面",
    icon: Droplets,
    color: "#38bdf8",
    subagent: "指数分析",
  },
  {
    id: "detect",
    name: "YOLO11s-OBB",
    cn: "目标检测",
    desc: "DOTA 15 类旋转框：飞机 / 船舶 / 车辆…",
    icon: Crosshair,
    color: "#fbbf24",
    subagent: "目标检测",
  },
  {
    id: "segment",
    name: "SAM3",
    cn: "开放词汇分割",
    desc: "文本指定目标，输出实例掩膜、边界与数量",
    icon: Layers3,
    color: "#fb7185",
    subagent: "地物分类",
  },
  {
    id: "active-fires",
    name: "NASA FIRMS",
    cn: "近实时活跃火点",
    desc: "VIIRS 热异常火点监测、FRP 功率统计与地图联动定位",
    icon: Flame,
    color: "#f97316",
    subagent: "灾害变化",
  },
  {
    id: "change-detection",
    name: "dNBR / dNDVI / dNDWI",
    cn: "多时相变化检测",
    desc: "双期影像自动对齐差分：火烧严重度、植被退化、洪涝扩张",
    icon: GitCompareArrows,
    color: "#ef4444",
    subagent: "灾害变化",
  },
  {
    id: "eo-foundation",
    name: "Prithvi-EO-2.0",
    cn: "地理空间基础模型",
    desc: "IBM/NASA 300M 专向分割：洪涝 / 野火过火区 / 农作物",
    icon: BrainCircuit,
    color: "#c084fc",
    subagent: "地物分类",
  },
  {
    id: "spatial-overlay",
    name: "Overture GERS Overlay",
    cn: "受灾建筑空间叠置",
    desc: "掩膜 × Overture/OSM 建筑矢量求交，统计受影响栋数与面积",
    icon: Boxes,
    color: "#2dd4bf",
    subagent: "空间资产",
  },
];

/**
 * Model catalog shown on the 「模型工具」 page (opened from the task bar).
 * 每张卡片的 `prompt` 是发给后端的自然语言任务描述——由后端 LLM 识别意图并规划工具调用，
 * 前端不做任何关键词路由。
 */
export interface ModelTool {
  id: string;
  category: "基础处理" | "指数分析" | "地物分类" | "目标检测" | "灾害与变化分析" | "空间资产与三维";
  cn: string;
  model: string;
  framework: string;
  desc: string;
  icon: LucideIcon;
  color: string;
  /** 点击「运行」时发送给后端的自然语言任务描述。 */
  prompt: string;
}

export const MODELS: ModelTool[] = [
  {
    id: "m-qc",
    category: "基础处理",
    cn: "影像质检",
    model: "Metadata QC",
    framework: "GDAL / MCP",
    desc: "读取尺寸、波段、坐标系与像素统计",
    icon: Gauge,
    color: "#94a3b8",
    prompt: "对当前影像做质检，读取尺寸、波段、坐标系与像素统计。",
  },
  {
    id: "m-band",
    category: "基础处理",
    cn: "波段合成",
    model: "Band Composite",
    framework: "Rasterio / MCP",
    desc: "真彩 / 假彩自定义渲染",
    icon: MapIcon,
    color: "#a78bfa",
    prompt: "对当前影像做假彩色波段合成（NIR-Red-Green）。",
  },
  {
    id: "m-cloud",
    category: "基础处理",
    cn: "云与云阴影掩膜",
    model: "Cloud Mask",
    framework: "Rasterio / MCP",
    desc: "识别影像云层与云阴影并输出有效区占比",
    icon: CloudOff,
    color: "#cbd5e1",
    prompt: "对当前影像执行去云与云阴影掩膜检测。",
  },
  {
    id: "m-clip",
    category: "基础处理",
    cn: "裁剪与重投影",
    model: "GDAL Warp",
    framework: "GDAL / MCP",
    desc: "按经纬度范围裁剪并重投影为目标坐标系 GeoTIFF",
    icon: Crop,
    color: "#94a3b8",
    prompt: "请将当前影像按当前选区裁剪并重投影为 EPSG:4326。",
  },
  {
    id: "m-ocr",
    category: "基础处理",
    cn: "影像文字识别",
    model: "PaddleOCR",
    framework: "Docker MCP",
    desc: "提取遥感图件/地图标注中的中英文文字与坐标框",
    icon: FileScan,
    color: "#38bdf8",
    prompt: "识别当前影像中的文字标注信息。",
  },
  {
    id: "m-ndvi",
    category: "指数分析",
    cn: "植被指数",
    model: "NDVI / EVI / SAVI",
    framework: "NumPy / MCP",
    desc: "归一化植被指数，评估长势与覆盖度",
    icon: Leaf,
    color: "#a3e635",
    prompt: "计算当前影像的 NDVI 植被指数，评估长势。",
  },
  {
    id: "m-ndwi",
    category: "指数分析",
    cn: "水体提取",
    model: "MNDWI / Otsu",
    framework: "NumPy / MCP",
    desc: "归一化水体指数，自动阈值提取河流与水面掩膜",
    icon: Droplets,
    color: "#38bdf8",
    prompt: "用 MNDWI 提取当前影像的水体范围与掩膜。",
  },
  {
    id: "m-nbr",
    category: "指数分析",
    cn: "火烧指数 NBR",
    model: "NBR / NDBI / BSI",
    framework: "NumPy / MCP",
    desc: "十种光谱指数一键计算（含过火区 NBR、建筑 NDBI、裸土 BSI）",
    icon: Radar,
    color: "#fb923c",
    prompt: "计算当前影像的 NBR 归一化燃烧指数。",
  },
  {
    id: "m-building",
    category: "地物分类",
    cn: "建筑提取",
    model: "SAM3",
    framework: "PyTorch / GPU",
    desc: "开放词汇建筑实例、掩膜与矢量轮廓",
    icon: Building2,
    color: "#fb7185",
    prompt: "对当前影像做地物语义分割，提取建筑物轮廓。",
  },
  {
    id: "m-farmland",
    category: "地物分类",
    cn: "农田识别",
    model: "SAM3",
    framework: "PyTorch / GPU",
    desc: "以 farmland 概念提取农田实例与掩膜",
    icon: Sprout,
    color: "#84cc16",
    prompt: "对当前影像做语义分割，识别耕地与农田地块。",
  },
  {
    id: "m-road",
    category: "地物分类",
    cn: "道路提取",
    model: "SAM3",
    framework: "PyTorch / GPU",
    desc: "以 road 概念提取道路目标与掩膜",
    icon: Route,
    color: "#f59e0b",
    prompt: "对当前影像做语义分割，提取道路路网。",
  },
  {
    id: "m-prithvi-flood",
    category: "地物分类",
    cn: "基础模型洪涝分割",
    model: "Prithvi-EO-2.0-300M",
    framework: "IBM/NASA TerraTorch",
    desc: "6 波段多光谱洪涝淹没专向分割（Sen1Floods11 微调权重）",
    icon: BrainCircuit,
    color: "#a855f7",
    prompt: "使用 Prithvi-EO-2.0 基础模型（eo_foundation_segment, task=flood）提取当前影像的洪涝淹没区。",
  },
  {
    id: "m-prithvi-burn",
    category: "地物分类",
    cn: "基础模型火烧迹地",
    model: "Prithvi-EO-2.0-300M",
    framework: "IBM/NASA TerraTorch",
    desc: "6 波段多光谱野火过火区专向分割（BurnScars 微调权重）",
    icon: Flame,
    color: "#ec4899",
    prompt: "使用 Prithvi-EO-2.0 基础模型（eo_foundation_segment, task=burn_scars）提取当前影像的火烧迹地。",
  },
  {
    id: "m-ship",
    category: "目标检测",
    cn: "船舶检测",
    model: "YOLO11s-OBB",
    framework: "Ultralytics YOLO",
    desc: "DOTA 旋转框：港口船舶识别",
    icon: Ship,
    color: "#fbbf24",
    prompt: "对当前影像做目标检测，识别港口船舶。",
  },
  {
    id: "m-vehicle",
    category: "目标检测",
    cn: "车辆检测",
    model: "YOLO11s-OBB",
    framework: "Ultralytics YOLO",
    desc: "停车场 / 道路车辆计数",
    icon: Car,
    color: "#f97316",
    prompt: "对当前影像做目标检测，统计道路与停车场车辆。",
  },
  {
    id: "m-plane",
    category: "目标检测",
    cn: "飞机检测",
    model: "YOLO11s-OBB",
    framework: "Ultralytics YOLO",
    desc: "机场停机坪飞机识别",
    icon: Plane,
    color: "#22d3ee",
    prompt: "对当前影像做目标检测，识别机场停机坪的飞机。",
  },
  {
    id: "m-firms",
    category: "灾害与变化分析",
    cn: "近实时活跃火点",
    model: "NASA FIRMS VIIRS",
    framework: "Remote API",
    desc: "检索全球任意区域近 1–10 天卫星热异常火点与 FRP 功率并飞至火场",
    icon: Flame,
    color: "#f97316",
    prompt: "调用 query_active_fires 查询当前地图视野或指定地区近 3 天的卫星活跃火点与热异常。",
  },
  {
    id: "m-dnbr",
    category: "灾害与变化分析",
    cn: "野火过火严重度",
    model: "dNBR Multi-Temporal",
    framework: "Rasterio / USGS",
    desc: "双期灾前/灾后影像自动对齐，输出 USGS 四级过火严重度与面积",
    icon: GitCompareArrows,
    color: "#ef4444",
    prompt: "使用 change_detection（mode=dnbr）对灾前与灾后两期影像进行过火严重度变化检测。",
  },
  {
    id: "m-dndvi",
    category: "灾害与变化分析",
    cn: "植被变化监测",
    model: "dNDVI Multi-Temporal",
    framework: "Rasterio",
    desc: "前后两期影像差分，量化植被退化（毁林/受灾）与恢复面积",
    icon: Sprout,
    color: "#22c55e",
    prompt: "使用 change_detection（mode=dndvi）对比两期影像的植被退化与恢复变化。",
  },
  {
    id: "m-dndwi",
    category: "灾害与变化分析",
    cn: "洪涝扩张监测",
    model: "dNDWI Multi-Temporal",
    framework: "Rasterio",
    desc: "前后两期水体指数差分，提取新增淹没区与退水面积",
    icon: Droplets,
    color: "#0ea5e9",
    prompt: "使用 change_detection（mode=dndwi）对比两期影像的洪涝淹没扩张范围。",
  },
  {
    id: "m-overlay",
    category: "空间资产与三维",
    cn: "受灾建筑叠置统计",
    model: "Overture GERS × Mask",
    framework: "DuckDB / Shapely",
    desc: "将洪涝/过火/变化掩膜与 Overture GERS/OSM 建筑求交，统计受影响栋数",
    icon: Boxes,
    color: "#2dd4bf",
    prompt: "调用 spatial_overlay_assets 将当前影像最新分析掩膜与建筑矢量做空间叠置，统计受影响建筑栋数与面积。",
  },
  {
    id: "m-nearby3d",
    category: "空间资产与三维",
    cn: "周边三维建筑视图",
    model: "OSM / Overture 3D",
    framework: "MapLibre GL 3D",
    desc: "加载指定地名或选区 100–2000 米立体建筑白模与楼高来源",
    icon: Building2,
    color: "#14b8a6",
    prompt: "帮我打开当前地图中心周边 1000 米的三维建筑视图（look_at_location, view=buildings_3d）。",
  },
];

export const MODEL_CATEGORIES = [
  "基础处理",
  "指数分析",
  "地物分类",
  "目标检测",
  "灾害与变化分析",
  "空间资产与三维",
] as const;

export const SPECTRAL_INDICES = [
  "NDVI", "EVI", "SAVI", "MSAVI", "GNDVI",
  "NDWI", "MNDWI", "NDBI", "BSI", "NDMI", "NBR",
];

export const DETECTION_CLASSES: LegendStop[] = [
  { label: "ship 船舶", color: "#fbbf24" },
  { label: "small-vehicle 车辆", color: "#f97316" },
  { label: "harbor 港口", color: "#22d3ee" },
  { label: "storage-tank 储罐", color: "#a78bfa" },
];

export const LANDCOVER_CLASSES: LegendStop[] = [
  { label: "building 建筑", color: "#fb7185" },
  { label: "woodland 林地", color: "#22c55e" },
  { label: "water 水体", color: "#38bdf8" },
  { label: "background 背景", color: "#64748b" },
];

export const NDVI_RAMP: LegendStop[] = [
  { label: "< 0.0 裸地/水", color: "#5b4636" },
  { label: "0.0 – 0.2", color: "#d9c97e" },
  { label: "0.2 – 0.4", color: "#a3c34a" },
  { label: "0.4 – 0.6", color: "#5fae2e" },
  { label: "> 0.6 茂盛", color: "#1f7a1f" },
];

export const WATER_RAMP: LegendStop[] = [
  { label: "open water 明水面", color: "#0ea5e9" },
  { label: "mixed 混合像元", color: "#7dd3fc" },
];

/** 输入框/欢迎页的任务建议——纯自然语言，发给后端由 LLM 处理。 */
export const SUGGESTIONS = [
  { label: "计算 NDVI 评估长势" },
  { label: "提取水体范围" },
  { label: "检测港口船舶与车辆" },
  { label: "地物语义分类" },
];
