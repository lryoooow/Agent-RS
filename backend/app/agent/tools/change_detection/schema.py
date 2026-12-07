from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ChangeDetectionArguments(BaseModel):
    model_config = {"extra": "forbid"}

    imagery_id: str = Field(pattern=r"^[a-f0-9]{12}$", description="前期（灾前/基准期）影像 ID")
    after_imagery_id: str = Field(pattern=r"^[a-f0-9]{12}$", description="后期（灾后/对比期）影像 ID")
    mode: Literal["dnbr", "dndvi", "dndwi", "rgb_diff"] = Field(
        default="dnbr",
        description="变化检测模式：dnbr（火烧严重度分级）、dndvi（植被退化/恢复）、dndwi（洪涝扩张/退水）、rgb_diff（通用辐射变化）",
    )
    red_band: int | None = Field(default=None, ge=1, description="红光波段号（省略时自动按元数据角色解析）")
    green_band: int | None = Field(default=None, ge=1, description="绿光波段号（省略时自动按元数据角色解析）")
    blue_band: int | None = Field(default=None, ge=1, description="蓝光波段号（省略时自动按元数据角色解析）")
    nir_band: int | None = Field(default=None, ge=1, description="近红外波段号（省略时自动按元数据角色解析）")
    swir2_band: int | None = Field(default=None, ge=1, description="短波红外2波段号（dNBR 必需；省略时自动解析）")
    reason: str = Field(default="执行双期多时相遥感变化检测", description="分析原因")

    @model_validator(mode="after")
    def distinct_imagery(self) -> "ChangeDetectionArguments":
        if self.imagery_id == self.after_imagery_id:
            raise ValueError("前期影像与后期影像不能是同一幅影像。")
        return self


CHANGE_DETECTION_TOOL_NAME = "change_detection"
CHANGE_DETECTION_TOOL_DESCRIPTION = (
    "对同一区域的前后两期遥感影像自动重投影对齐并执行多时相变化检测："
    "支持 dNBR（USGS 野火过火严重度分级）、dNDVI（植被退化与恢复）、dNDWI（洪涝淹没扩张与退水）和通用辐射变化，"
    "输出彩色分级叠加图 PNG、变化掩膜 GeoTIFF（可直接接 spatial_overlay_assets 统计受灾建筑）及面积统计。"
)
