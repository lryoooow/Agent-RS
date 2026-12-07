# Agent-RS 遥感与地理空间能力扩展指南（本地开发与推理框接入）

本文档说明 2026 年 12 月新增的四大遥感能力模块，均遵循“本地开发验证、服务器仅作运行时启动与推理框”的边界原则：

## 1. Overture Maps（GERS）参考数据与空间叠置统计
- **三维建筑多数据源**：`POST /api/map/buildings?source=auto|osm|overture`
  - 需可选安装 `duckdb`（启用 `spatial` 与 `httpfs` 扩展），即可按 bbox 流式查询云端或本地镜像的 Overture Maps Buildings GeoParquet（含持久化 **GERS ID**、`height`、`num_floors`、`class`）。
  - 环境变量：`OVERTURE_RELEASE=2026-11-18.0`、`OVERTURE_PARQUET_URI=`（可选本地镜像）、`OVERTURE_FALLBACK_ENABLED=true`（Overpass 超时时自动回退）。
- **受影响设施空间叠置算子（`spatial_overlay_assets`）**：
  - 将洪涝水体、野火过火区、多时相变化检测或基础模型分割掩膜 GeoTIFF 与 Overture/OSM/自定义 GeoJSON 建筑矢量求交，输出受影响建筑栋数、分类占比、重叠面积（㎡）及带 GERS ID 的重点设施清单。

## 2. 近实时野火监测（NASA FIRMS）与多时相变化检测（`change_detection`）
- **NASA FIRMS 火点检索（`query_active_fires`）**：
  - 配置 `NASA_FIRMS_MAP_KEY` 后可按地名或经纬度 bbox 查询近 1–10 天 VIIRS 活跃火点与火辐射功率（FRP MW），并自动触发前端地图定位至火场聚集区。
- **双期多时相变化检测（`change_detection`）**：
  - 支持 `dnbr`（USGS 野火过火严重度四级分类）、`dndvi`（植被退化与恢复）、`dndwi`（洪涝淹没扩张与退水）、`rgb_diff`（通用辐射变化）。
  - 严格校验当前用户对前后两幅影像均拥有归属权，自动重投影对齐至重叠区域并输出叠加层 PNG 与变化掩膜 GeoTIFF（可直接接 `spatial_overlay_assets`）。

## 3. 地理空间基础模型本地推理服务（Prithvi-EO-2.0 / TerraTorch）
- 本地 NVIDIA CUDA（如 RTX 3060 12GB）启动独立推理服务：
  ```bash
  export PRITHVI_ALLOWED_ROOT=/path/to/imagery
  uvicorn ops.prithvi_service:app --host 127.0.0.1 --port 18083
  ```
- 后端 `.env` 配置 `PRITHVI_ENABLED=true`、`PRITHVI_SERVICE_URL=http://127.0.0.1:18083` 后，Agent 自动解锁 `eo_foundation_segment` 工具（支持 `flood` / `burn_scars` / `crop_landcover`）。

## 4. 外部地理空间 MCP 预设目录
- 管理员可通过 `GET /api/admin/mcp/servers/presets` 查看精选开源地理空间 MCP 预设（`stac-mcp`、`gis-mcp`、`mcp4rs-open-earth`、以及面向 NVIDIA GPU 节点的 `NVIDIA/cugeo` 预览位），按需经 FastMCP 热插拔接入。
