from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class SpatialOverlayArguments(BaseModel):
    model_config = {"extra": "forbid"}

    imagery_id: str | None = Field(
        default=None,
        pattern=r"^[a-f0-9]{12}$",
        description="已上传影像的 12 位十六进制 ID（栅格掩膜模式）；若做火点/坐标缓冲区评估可省略",
    )
    mask_filename: str | None = Field(
        default=None,
        max_length=160,
        description="results 目录下的结果掩膜文件名（如 water_mask.tif、change_dnbr.tif）；省略时自动选用最新掩膜产物",
    )
    hotspots: list[dict[str, Any]] | None = Field(
        default=None,
        max_length=50,
        description="活跃火点或事件点坐标列表，每项含 lat、lon（及可选 frp_mw/confidence/acq_utc），无需上传影像即可按缓冲半径评估周边建筑",
    )
    center: tuple[float, float] | None = Field(
        default=None,
        description="单点评估中心坐标 [lon, lat]，与 buffer_radius_m 配合评估周边受影响建筑",
    )
    buffer_radius_m: int = Field(
        default=500,
        ge=100,
        le=2000,
        description="火点/中心点缓冲区评估半径（米，100–2000，默认 500 米）",
    )
    asset_source: Literal["osm", "overture", "geojson"] = Field(
        default="osm",
        description="参考资产数据源：osm（OpenStreetMap，默认免依赖可用）、overture（Overture Maps GERS，不可用时自动降级 osm）、geojson（自定义要素集合）",
    )
    assets_geojson: dict[str, Any] | None = Field(
        default=None,
        description="当 asset_source='geojson' 时传入的 GeoJSON FeatureCollection 参考资产",
    )
    max_assets: int = Field(default=2000, ge=1, le=4000, description="最多统计的资产要素数量上限")
    reason: str = Field(default="统计受影响建筑与基础设施", description="调用原因")

    @model_validator(mode="after")
    def check_mode(self) -> "SpatialOverlayArguments":
        if not self.imagery_id and not self.hotspots and self.center is None:
            raise ValueError("imagery_id、hotspots 或 center 必须至少提供一项。")
        if self.center is not None:
            lon, lat = self.center
            if not (-180.0 <= lon <= 180.0 and -85.0 <= lat <= 85.0):
                raise ValueError("center 必须为合法 WGS84 坐标 [lon, lat]，且纬度在 [-85, 85] 之间。")
        if self.hotspots is not None:
            normalized: list[dict[str, Any]] = []
            for item in self.hotspots:
                if not isinstance(item, dict):
                    continue
                try:
                    lat = float(item["lat"])
                    lon = float(item["lon"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not (-85.0 <= lat <= 85.0 and -180.0 <= lon <= 180.0):
                    continue
                entry: dict[str, Any] = {"lat": lat, "lon": lon}
                if item.get("frp_mw") is not None:
                    try:
                        entry["frp_mw"] = max(0.0, float(item["frp_mw"]))
                    except (TypeError, ValueError):
                        pass
                if isinstance(item.get("confidence"), str):
                    entry["confidence"] = item["confidence"][:32]
                if isinstance(item.get("acq_utc"), str):
                    entry["acq_utc"] = item["acq_utc"][:64]
                if isinstance(item.get("label"), str):
                    entry["label"] = item["label"][:120]
                normalized.append(entry)
            if not normalized and not self.imagery_id and self.center is None:
                raise ValueError("hotspots 中未包含有效的 lat/lon 坐标（纬度 -85..85，经度 -180..180）。")
            self.hotspots = normalized or None
        return self


SPATIAL_OVERLAY_TOOL_NAME = "spatial_overlay_assets"
SPATIAL_OVERLAY_TOOL_DESCRIPTION = (
    "统计受影响建筑与基础设施，支持两种模式："
    "（1）栅格掩膜模式：传入 imagery_id，将洪涝水体/火烧迹地/变化检测/分割掩膜与 OSM 或 Overture Maps 建筑矢量求交；"
    "（2）火点/坐标缓冲区模式（无需上传影像）：直接传入 query_active_fires 返回的 hotspots 列表（每项含 lat、lon、可选 frp_mw）或单点 center + buffer_radius_m（100–2000m），"
    "自动拉取周边 OSM 建筑矢量并统计缓冲区内受影响建筑栋数、占地面积及设施清单。"
)
