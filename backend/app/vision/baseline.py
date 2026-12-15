# 文件职责：从原始帧提取火焰与表面变化候选，并维护单次运行的参考帧和连续性状态。
"""Axis suggestions and conservative cable-surface change candidates."""

from __future__ import annotations

import cv2
import numpy as np

from .config import AnalysisConfig, Point, ROI
from .geometry import axial_position, flame_metrics, apply_units
from .segmenter import Segmenter


# 基于图像边缘和直线检测生成轴线建议。
# 建议只用于辅助标注，需要用户核对。
def suggest_geometry(frame: np.ndarray) -> tuple[AnalysisConfig, bool]:
    height, width = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=max(20, min(width, height) // 8),
                            minLineLength=max(10, min(width, height) // 4), maxLineGap=20)
    detected = lines is not None and len(lines) > 0
    if detected:
        x1, y1, x2, y2 = max(lines[:, 0], key=lambda line: float(np.linalg.norm(line[2:] - line[:2])))
        if y1 < y2:
            x1, y1, x2, y2 = x2, y2, x1, y1
    else:
        x1, y1, x2, y2 = width * .5, height * .85, width * .5, height * .15
    margin = max(width, height) * .15
    left, top = max(0, min(x1, x2) - margin), max(0, min(y1, y2) - margin)
    right, bottom = min(width, max(x1, x2) + margin), min(height, max(y1, y2) + margin)
    config = AnalysisConfig(width=width, height=height,
        axis_start=Point(x=float(x1), y=float(y1)), axis_end=Point(x=float(x2), y=float(y2)),
        zero_point=Point(x=float(x1), y=float(y1)),
        roi=ROI(x=left, y=top, width=right-left, height=bottom-top))
    return config, bool(detected)


# 分析单个运行中的原视频采样。
# 参考帧和候选连续性状态随运行保存，用于区分火焰与表面变化。
class BaselineAnalyzer:
    def __init__(self, config: AnalysisConfig, reference: np.ndarray, segmenter: Segmenter):
        self.config, self.reference, self.segmenter = config, reference.copy(), segmenter
        self.last_candidate: float | None = None
        self.confirmations = 0

    # 处理原始 BGR 图像，按帧索引和 fps 计算秒数。
    # 火焰轮廓、前锋和几何测量均基于原始像素。
    def process(self, frame: np.ndarray, frame_index: int, fps: float) -> dict:
        return self.measure(frame, frame_index, fps, self.segmenter.segment(frame, self.config))

    def measure(self, frame, frame_index, fps, segmentation):
        ys, xs = np.nonzero(segmentation.mask)
        metrics, front = flame_metrics(np.column_stack((xs, ys)), self.config)
        # A missing blue ring is a valid observation, not a zero-width ring.
        # Keep it nullable so the curve and exports can leave that sample blank.
        if self.config.detect_blue_flame:
            metrics["blue_flame_width"] = segmentation.blue_flame_width_px
        pyrolysis = self._surface_change(frame, segmentation.mask)
        if pyrolysis["point"] is not None:
            metrics["pyrolysis_axial_distance"] = axial_position(pyrolysis["point"], self.config)
        result = {"frame_index": frame_index, "time_s": frame_index / fps,
                  "relative_time_s": frame_index / fps - self.config.ignition_time_s,
                  "flame": {"status": "candidate" if front else "unknown", "point": front,
                            "class_label": segmentation.label, "confidence": segmentation.confidence,
                            "contours": segmentation.contours, "area_px": segmentation.area_px,
                            "main_area_px": segmentation.main_area_px if segmentation.main_area_px is not None else segmentation.area_px,
                            "main_bottom_px": segmentation.main_bottom_px if segmentation.main_bottom_px is not None else metrics["flame_bottom"],
                            "heuristic_score": segmentation.score},
                  "pyrolysis": pyrolysis, "metrics_px": metrics,
                  "elapsed_ms": round(segmentation.elapsed_ms, 3), "reviewed": False}
        if segmentation.blue_contours:
            result["flame"]["blue_contours"] = segmentation.blue_contours
            result["flame"]["combined_contours"] = segmentation.combined_contours
        result["coordinate_system"] = "original_pixels_x_right_y_down"
        return apply_units(result, self.config)

    # 沿电缆轴线比较当前图像与参考帧。
    # 火焰遮挡不视为热解，表面变化仅作为候选。
    def _surface_change(self, frame: np.ndarray, flame_mask: np.ndarray) -> dict:
        c = self.config
        a = np.array([c.axis_start.x, c.axis_start.y])
        b = np.array([c.axis_end.x, c.axis_end.y])
        length = np.linalg.norm(b - a)
        direction = (b - a) / length
        normal = np.array([-direction[1], direction[0]])
        # Up to 500 axial stations, each sampled across the actual cable band.
        stations = np.linspace(0, length, min(500, max(3, int(length))))
        offsets = np.linspace(-c.cable_band_px, c.cable_band_px, 7)
        grid = a + stations[:, None, None] * direction + offsets[None, :, None] * normal
        x = np.clip(np.rint(grid[..., 0]).astype(int), 0, c.width - 1)
        y = np.clip(np.rint(grid[..., 1]).astype(int), 0, c.height - 1)
        inside = ((grid[..., 0] >= c.roi.x) & (grid[..., 0] < c.roi.x + c.roi.width) &
                  (grid[..., 1] >= c.roi.y) & (grid[..., 1] < c.roi.y + c.roi.height))
        covered = flame_mask[y, x] > 0
        visible = inside & ~covered
        if np.count_nonzero(covered & inside) > max(1, np.count_nonzero(inside)) * .45:
            self.last_candidate, self.confirmations = None, 0
            return {"status": "occluded", "point": None, "reason": "轴线带被火焰大面积遮挡"}
        difference = np.mean(np.abs(frame[y, x].astype(float) - self.reference[y, x].astype(float)), axis=-1)
        changed = (difference > c.pyrolysis_change_threshold) & visible
        station_changed = (changed.sum(axis=1) >= 3) & (visible.sum(axis=1) >= 4)
        # Isolated changed pixels do not establish a surface front.
        contiguous = np.convolve(station_changed.astype(int), np.ones(3, int), mode="same") >= 3
        indices = np.flatnonzero(contiguous)
        if not len(indices):
            self.last_candidate, self.confirmations = None, 0
            return {"status": "unknown", "point": None, "reason": "没有持续的可见表面变化证据"}
        points = a + stations[indices, None] * direction
        positions = [axial_position(p.tolist(), c) for p in points]
        idx = int(np.argmax(positions))
        value = positions[idx]
        self.confirmations = self.confirmations + 1 if self.last_candidate is not None and abs(value-self.last_candidate) < max(15, length*.1) else 1
        self.last_candidate = value
        if self.confirmations < 2:
            return {"status": "unknown", "point": None, "reason": "表面变化候选等待相邻采样帧确认"}
        return {"status": "candidate", "point": points[idx].tolist(),
                "reason": "相对参考帧的表面外观变化候选，未经专用模型验证"}
