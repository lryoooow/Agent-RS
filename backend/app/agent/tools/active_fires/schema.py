from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ActiveFiresArguments(BaseModel):
    model_config = {"extra": "forbid"}

    place: str | None = Field(default=None, max_length=200, description="目标地名（如“加州洛杉矶”“凉山州”），与 bbox 二选一")
    bbox: tuple[float, float, float, float] | None = Field(
        default=None,
        description="WGS84 经纬度范围 [west, south, east, north]，单次跨度不超过 15°",
    )
    days: int = Field(default=3, ge=1, le=10, description="回溯天数（1–10 天，默认 3 天）")
    sensor: Literal["VIIRS_NOAA20_NRT", "VIIRS_SNPP_NRT", "VIIRS_NOAA21_NRT", "MODIS_NRT"] = Field(
        default="VIIRS_NOAA20_NRT",
        description="NASA FIRMS 近实时卫星传感器（推荐 VIIRS_NOAA20_NRT，也支持 VIIRS_NOAA21_NRT / VIIRS_SNPP_NRT / MODIS_NRT）",
    )
    min_frp_mw: float = Field(default=0.0, ge=0.0, le=10000.0, description="最小火辐射功率过滤阈值（MW）")

    @model_validator(mode="after")
    def check_target(self) -> "ActiveFiresArguments":
        if not self.place and self.bbox is None:
            raise ValueError("place 与 bbox 必须至少提供一项。")
        if self.bbox is not None:
            w, s, e, n = self.bbox
            if not (-180.0 <= w < e <= 180.0 and -90.0 <= s < n <= 90.0):
                raise ValueError("bbox 必须为合法 WGS84 范围且 west < east, south < north。")
            if (e - w) > 15.0 or (n - s) > 15.0:
                raise ValueError("单次火点检索跨度不能超过 15°×15°，请缩小范围。")
        return self


ACTIVE_FIRES_TOOL_NAME = "query_active_fires"
ACTIVE_FIRES_TOOL_DESCRIPTION = (
    "调用 NASA FIRMS 近实时 VIIRS/MODIS 卫星热异常数据源（无需提前上传影像，默认支持官方免密钥公开火点数据流），"
    "查询指定地名（如“北京”“凉山州”）或经纬度范围内近 1–10 天的活跃野火/热异常火点，"
    "返回火点总数、高置信度火点、火辐射功率（FRP MW）及火点坐标列表，并联动地图标注与飞至火场。"
    "获取火点坐标后可直接交给 spatial_overlay_assets 评估周边受影响建筑与设施。"
)
