# 文件职责：在原视频像素坐标中计算轴向距离、伸展与速率，并按标定换算单位。
"""One coordinate implementation for original pixels, distances and units."""

from __future__ import annotations

import math
import numpy as np

from .config import AnalysisConfig

METRICS = ("flame_axial_distance", "flame_perpendicular_extent", "flame_height",
           "flame_spread_rate", "pyrolysis_axial_distance", "pyrolysis_spread_rate",
           "flame_top", "flame_bottom", "flame_width", "flame_area", "flame_bottom_rate",
           "blue_flame_width")


# 返回传播轴、垂直轴线和重力方向的单位向量。
# 输入坐标来自原图，屏幕旋转与镜像不参与计算。
def axes(config: AnalysisConfig):
    a = np.array([config.axis_start.x, config.axis_start.y], dtype=float)
    b = np.array([config.axis_end.x, config.axis_end.y], dtype=float)
    direction = (b - a) / np.linalg.norm(b - a)
    normal = np.array([-direction[1], direction[0]])
    gravity = np.array([config.gravity.x, config.gravity.y], dtype=float)
    return direction * config.propagation_direction, normal, gravity / math.hypot(config.gravity.x, config.gravity.y)


# 以点火零点为原点，将像素点投影到带符号的传播轴，返回像素距离。
def axial_position(point: list[float], config: AnalysisConfig) -> float:
    direction, _, _ = axes(config)
    zero = np.array([config.zero_point.x, config.zero_point.y])
    return float((np.asarray(point) - zero) @ direction)


# 由轮廓点计算最远传播位置、最大侧向距离和重力方向跨度。
# 无前景时掩膜面积为零，位置和跨度保留为缺测。
def flame_metrics(points: np.ndarray, config: AnalysisConfig) -> tuple[dict, list[float] | None]:
    # Blue width is supplied by the optional second-stage detector rather than
    # by the main flame mask.  Do not expose it when the option is disabled.
    empty = {name: None for name in METRICS if name != "blue_flame_width"}
    empty["flame_area"] = len(points)
    if not len(points):
        return empty, None
    direction, normal, gravity = axes(config)
    zero = np.array([config.zero_point.x, config.zero_point.y])
    start = np.array([config.axis_start.x, config.axis_start.y])
    axial = (points - zero) @ direction
    normal_distances = (points - start) @ normal
    # 顶部和底部相对本次标定的零点，沿反重力方向为正。
    elevation = zero @ gravity - points @ gravity
    top, bottom = float(elevation.max()), float(elevation.min())
    # 宽度取垂直于重力方向的完整跨度，火焰面积按前景像素计数。
    horizontal = points @ np.array([gravity[1], -gravity[0]])
    empty.update(flame_axial_distance=float(axial.max()),
                 flame_perpendicular_extent=float(np.abs(normal_distances).max()),
                 flame_top=top, flame_bottom=bottom, flame_height=top - bottom,
                 flame_width=float(np.ptp(horizontal)))
    return empty, points[int(np.argmax(axial))].astype(float).tolist()


# 保留像素测量，并换算距离、速率和投影面积。
def apply_units(frame: dict, config: AnalysisConfig) -> dict:
    factor = config.calibration.mm_per_pixel if config.calibration else 1.0
    frame["unit"] = "mm" if config.calibration else "px"
    frame["metrics"] = {key: None if value is None else float(value * (factor**2 if key == "flame_area" else factor))
                        for key, value in frame["metrics_px"].items()}
    return frame


def metric_unit(metric: str, length_unit: str) -> str:
    if metric == "flame_area":
        return f"{length_unit}²"
    return f"{length_unit}/s" if metric.endswith("rate") else length_unit


# 用相邻有效采样的距离差除以实际时间差。
# 缺测或无正时间差时不跨帧补算。
def derive_rates(frames: list[dict], config: AnalysisConfig) -> list[dict]:
    previous = None
    for frame in frames:
        values = frame["metrics_px"]
        before_values = previous["metrics_px"] if previous else {}
        dt = frame["time_s"] - previous["time_s"] if previous else 0
        for position, rate in (("flame_axial_distance", "flame_spread_rate"),
                               ("pyrolysis_axial_distance", "pyrolysis_spread_rate"),
                               ("flame_bottom", "flame_bottom_rate")):
            if position not in values:
                continue
            distance, before = values[position], before_values.get(position)
            # No interpolation or speed bridging across a missing/occluded sample.
            values[rate] = (distance - before) / dt if distance is not None and before is not None and dt > 0 else None
        apply_units(frame, config)
        previous = frame
    return frames
