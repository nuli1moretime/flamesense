# 文件职责：校验原视频坐标中的几何、标定和采样范围，定义预览与人工修订请求。
"""All analysis geometry uses the original image's x-right/y-down pixels."""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Sam3Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Point(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    x: float
    y: float


class ROI(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    x: float = Field(ge=0)
    y: float = Field(ge=0)
    width: float = Field(ge=2)
    height: float = Field(ge=2)


class Calibration(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    pixel_length: float = Field(gt=0)
    real_length: float = Field(gt=0)
    unit: Literal["mm", "cm", "m"] = "mm"
    points: tuple[Point, Point] | None = None

    @model_validator(mode="after")
    def check_points(self):
        if self.points:
            a, b = self.points
            length = math.hypot(b.x - a.x, b.y - a.y)
            if length < 1:
                raise ValueError("标尺两点间距至少为 1 像素")
            self.pixel_length = length
        ratio = self.mm_per_pixel
        if not math.isfinite(ratio) or not 1e-12 <= ratio <= 1e12:
            raise ValueError("标定比例超出可计算范围，请检查像素和实际尺寸")
        return self

    @property
    # 将标尺实际长度换算成毫米，再除以像素长度。测量结果统一用这个比例完成换算。
    def mm_per_pixel(self) -> float:
        return self.real_length * {"mm": 1, "cm": 10, "m": 1000}[self.unit] / self.pixel_length


class AnalysisConfig(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    width: int = Field(ge=2, le=20000)
    height: int = Field(ge=2, le=20000)
    axis_start: Point
    axis_end: Point
    roi: ROI
    zero_point: Point
    propagation_direction: Literal[-1, 1] = 1
    ignition_time_s: float = Field(default=0, ge=0)
    gravity: Point = Field(default_factory=lambda: Point(x=0, y=1))
    gravity_basis: Literal["image_vertical", "manual"] = "image_vertical"
    calibration: Calibration | None = None
    sample_interval_s: float = Field(default=0.25, ge=0.04, le=60)
    start_s: float = Field(default=0, ge=0)
    end_s: float | None = Field(default=None, gt=0)
    sam3_prompt: Sam3Prompt = "flame"
    sam3_score_threshold: float = Field(default=0.5, ge=0, le=1)
    sam3_mask_threshold: float = Field(default=0.5, ge=0, le=1)
    # Native SAM 3 can optionally run a second, gated prompt at the flame
    # base.  It is deliberately opt-in because blue rings are intermittent.
    detect_blue_flame: bool = False
    observe_droplets: bool = False
    flame_hue_max: int = Field(default=45, ge=0, le=90)
    flame_saturation_min: int = Field(default=65, ge=0, le=255)
    flame_value_min: int = Field(default=120, ge=0, le=255)
    min_flame_area_px: int = Field(default=20, ge=1, le=1000000)
    pyrolysis_change_threshold: float = Field(default=35, ge=5, le=200)
    cable_band_px: float = Field(default=6, ge=1, le=100)

    @model_validator(mode="after")
    # 验证标线、区域及方向等参数在可计算范围内，避免轴线重合或几何超出原始画面。
    def validate_geometry(self):
        points = [self.axis_start, self.axis_end, self.zero_point]
        if self.calibration and self.calibration.points:
            points.extend(self.calibration.points)
        if any(not 0 <= p.x <= self.width - 1 or not 0 <= p.y <= self.height - 1 for p in points):
            raise ValueError("坐标必须位于原视频画面内")
        if math.hypot(self.axis_end.x - self.axis_start.x, self.axis_end.y - self.axis_start.y) < 2:
            raise ValueError("轴线长度至少为 2 像素")
        if self.roi.x + self.roi.width > self.width or self.roi.y + self.roi.height > self.height:
            raise ValueError("分析区域不能超出原视频画面")
        gravity_length = math.hypot(self.gravity.x, self.gravity.y)
        if not math.isfinite(gravity_length) or gravity_length < 1e-6:
            raise ValueError("重力方向向量不能为零")
        if self.end_s is not None and self.end_s <= self.start_s:
            raise ValueError("分析结束时间必须大于开始时间")
        return self


class Sam3PromptSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sam3_prompt: Sam3Prompt


class PreviewRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    config: AnalysisConfig
    time_s: float = Field(default=0, ge=0)


class ReviewRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")
    target: Literal["flame", "pyrolysis"]
    point: Point | None = None
    status: Literal["manual", "unknown", "occluded"] = "manual"
    note: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def check_point(self):
        if self.status == "manual" and self.point is None:
            raise ValueError("人工前锋修正需要一个位置")
        return self
