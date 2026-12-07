from typing import Literal

from pydantic import BaseModel, Field


class EOFoundationArguments(BaseModel):
    model_config = {"extra": "forbid"}

    imagery_id: str = Field(pattern=r"^[a-f0-9]{12}$", description="已上传的 6 波段及以上 HLS/Sentinel-2 多光谱影像 ID")
    task: Literal["flood", "burn_scars", "crop_landcover"] = Field(
        description="基础模型专向解译任务：flood（洪涝淹没分割）、burn_scars（野火过火区分割）、crop_landcover（农作物/地物分类）"
    )
    bands: list[int] | None = Field(
        default=None,
        min_length=6,
        max_length=6,
        description="可选 6 波段索引 [Blue, Green, Red, NIR, SWIR1, SWIR2]；省略时自动按元数据波段角色解析",
    )
    reason: str = Field(default="使用 Prithvi-EO-2.0 地理空间基础模型执行专向解译", description="调用原因")


EO_FOUNDATION_TOOL_NAME = "eo_foundation_segment"
EO_FOUNDATION_TOOL_DESCRIPTION = (
    "调用本地部署的 IBM/NASA Prithvi-EO-2.0（TerraTorch）地理空间基础模型微调推理服务，"
    "对 6 波段多光谱影像执行洪涝淹没（Sen1Floods11）、野火火烧迹地（BurnScars）或农作物/地物专向分割。"
)
