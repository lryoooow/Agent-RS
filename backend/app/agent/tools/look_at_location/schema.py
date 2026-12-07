from typing import Literal

from pydantic import BaseModel, Field, model_validator


class LookAtLocationArguments(BaseModel):
    model_config = {"extra": "forbid"}

    query: str = Field(min_length=1, max_length=200, description="要定位的地名")
    zoom: int | None = Field(default=None, ge=0, le=20, description="可选缩放级别 0-20")
    view: Literal["map", "buildings_3d"] = Field(default="map", description="用户明确要求看周边三维建筑时选 buildings_3d")
    radius_m: int | None = Field(default=None, ge=100, le=2000, description="三维建筑查询半径，单位米，默认 1000")

    @model_validator(mode="after")
    def check_radius(self):
        if self.radius_m is not None and self.view != "buildings_3d":
            raise ValueError("半径仅用于周边三维建筑视图。")
        return self


LOOK_AT_LOCATION_TOOL_NAME = "look_at_location"
LOOK_AT_LOCATION_TOOL_DESCRIPTION = (
    "定位到用户提到的地名并让地图跳转过去。当用户想查看/前往某个地点"
    "（如“带我去深圳南山”“看一下长江流域”“定位到北京天安门”）时调用。"
    "也可应用户要求打开该地周边的 3D 建筑视图，范围用 radius_m 指定。"
    "返回地图指令，建筑的覆盖和高度以地图实际加载结果为准。"
)
