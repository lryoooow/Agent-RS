"""Curated external Geospatial MCP server presets aligned with GeoNeMo / open GeoAI ecosystems.

These presets are read-only metadata templates for administrators registering
external FastMCP services via `/api/mcp/servers` (all security gates in
`http_client.py`—host allowlist, HTTPS, SSRF check, Bearer token encryption—still apply).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GeospatialMCPPreset:
    slug: str
    name: str
    category: str
    description: str
    upstream_repo: str
    recommended_transport: str
    example_capabilities: tuple[str, ...]
    cuda_required: bool = False


GEOSPATIAL_MCP_PRESETS: tuple[GeospatialMCPPreset, ...] = (
    GeospatialMCPPreset(
        slug="stac_catalog",
        name="STAC Satellite Catalog MCP",
        category="earth_observation",
        description="检索全球 STAC 卫星目录（Sentinel-1 SAR / Sentinel-2 / Landsat / Copernicus DEM），补充平台内置检索。",
        upstream_repo="https://github.com/BnJam/stac-mcp",
        recommended_transport="streamable_http",
        example_capabilities=("search_collections", "search_items", "inspect_stac_asset"),
    ),
    GeospatialMCPPreset(
        slug="gis_vector",
        name="GIS Spatial Analysis MCP",
        category="gis_analysis",
        description="基于 Shapely/GeoPandas/PySAL/Rasterio 提供矢量缓冲、叠置、空间自相关与坐标变换。",
        upstream_repo="https://github.com/mahdin75/gis-mcp",
        recommended_transport="streamable_http",
        example_capabilities=("buffer_geometry", "spatial_join", "reproject_vector"),
    ),
    GeospatialMCPPreset(
        slug="open_earth_rs",
        name="MCP4RS Open Earth Explorer",
        category="remote_sensing",
        description="遥感专用开源 MCP 服务，支持夜光遥感、SAR 元数据检查与开放地球观测工作流。",
        upstream_repo="https://github.com/MCP4RemoteSensing/mcp4rs-open-earth",
        recommended_transport="streamable_http",
        example_capabilities=("nightlights_stats", "sar_metadata", "open_earth_search"),
    ),
    GeospatialMCPPreset(
        slug="nvidia_cugeo",
        name="NVIDIA cuGeo GPU Accelerator (Preview)",
        category="gpu_acceleration",
        description="基于 NVIDIA GeoNeMo/cuGeo 的可选 CUDA 加速算子（cugeo-geometry / cugeo-proj / cugeo-raster），仅限 NVIDIA GPU 节点。",
        upstream_repo="https://github.com/NVIDIA/cugeo",
        recommended_transport="streamable_http",
        example_capabilities=("gpu_spatial_join", "gpu_reproject", "gpu_raster_decode"),
        cuda_required=True,
    ),
)
