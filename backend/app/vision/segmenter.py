# 文件职责：定义分割接口与 OpenCV 基线实现，输出原始像素坐标中的掩膜和轮廓。
"""Replaceable segmentation contract and a real CPU OpenCV baseline.

Scores describe heuristic mask compactness, not validated class probabilities.
No generic model is represented as trained for this laboratory's materials.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Protocol

import cv2
import numpy as np

from .config import AnalysisConfig

ALGORITHM_VERSION = "opencv-baseline-0.3.0"


@dataclass
class Segmentation:
    mask: np.ndarray
    contours: list[list[list[float]]]
    area_px: int
    score: float | None
    elapsed_ms: float
    label: str = "flame_candidate"
    confidence: float | None = None
    main_area_px: int | None = None
    main_bottom_px: float | None = None
    blue_flame_width_px: float | None = None
    blue_contours: list[list[list[float]]] | None = None
    combined_contours: list[list[list[float]]] | None = None


class Segmenter(Protocol):
    def load(self, weights: Path | None = None) -> None: ...
    def status(self) -> dict: ...
    # 在原图 ROI 内生成火焰掩膜和轮廓，输出坐标仍对应原图。
    def segment(self, frame: np.ndarray, config: AnalysisConfig) -> Segmentation: ...


# 使用 OpenCV 颜色与连通区域规则生成基线火焰分割。
# 反光和曝光变化可能影响结果。
class OpenCVSegmenter:
    def load(self, weights: Path | None = None) -> None:
        if weights is not None:
            raise ValueError("OpenCV 基线不加载模型权重，请使用实现 Segmenter 接口的专用适配器")

    def status(self) -> dict:
        return {"mode": "opencv_baseline", "available": True, "version": ALGORITHM_VERSION,
                "trained_weights_available": False, "weight_status": "not_configured", "device": "cpu",
                "message": "颜色与亮度基线；未配置经验证的专用分割权重；分割质量需人工检查"}

    # 在原图 ROI 内生成火焰掩膜和轮廓，输出坐标仍对应原图。
    def segment(self, frame: np.ndarray, config: AnalysisConfig) -> Segmentation:
        started = perf_counter()
        roi = config.roi
        x, y = int(roi.x), int(roi.y)
        right = min(config.width, int(np.ceil(roi.x + roi.width)))
        bottom = min(config.height, int(np.ceil(roi.y + roi.height)))
        crop = frame[y:bottom, x:right]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        hue, saturation, value = cv2.split(hsv)
        candidate = (((hue <= config.flame_hue_max) | (hue >= 170)) &
                     (saturation >= config.flame_saturation_min) & (value >= config.flame_value_min)).astype(np.uint8)
        candidate = cv2.morphologyEx(candidate, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        candidate = cv2.morphologyEx(candidate, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(candidate, connectivity=8)
        mask = np.zeros(frame.shape[:2], dtype=np.uint8)
        contours_out = []
        area, score = 0, None
        if count > 1:
            index = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
            area = int(stats[index, cv2.CC_STAT_AREA])
            if area >= config.min_flame_area_px:
                local = (labels == index).astype(np.uint8)
                mask[y:bottom, x:right] = local
                contours, _ = cv2.findContours(local, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                for contour in contours:
                    simplified = cv2.approxPolyDP(contour, max(0.5, cv2.arcLength(contour, True) * .002), True)
                    points = simplified.reshape(-1, 2)
                    if len(points) > 200:
                        points = points[np.linspace(0, len(points) - 1, 200).astype(int)]
                    contours_out.append((points + [x, y]).astype(float).tolist())
                rect_area = int(stats[index, cv2.CC_STAT_WIDTH] * stats[index, cv2.CC_STAT_HEIGHT])
                score = round(area / max(1, rect_area), 4)
            else:
                area = 0
        return Segmentation(mask, contours_out, area, score, (perf_counter() - started) * 1000)
