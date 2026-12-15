"""Gate the optional SAM 3 prompt and measure supported blue arcs.

Blue flame is an intermittent, thin ring at the bottom of the main flame.
The colour gate is only a cheap candidate screen; the native SAM 3 prompt is
run only when two lateral arcs are present.  A candidate is accepted only when
the second-stage mask overlaps both arcs at a comparable height.
"""

# 蓝焰处理先筛查主火焰底部两侧的蓝色弧段，再校验模型掩膜是否覆盖这些证据。
from dataclasses import dataclass

import cv2
import numpy as np

from .config import AnalysisConfig
from .geometry import axes


@dataclass(frozen=True)
class BlueFlameRing:
    """Original-resolution blue evidence near the base of a native SAM 3 mask."""

    rows: slice
    columns: slice
    context_rows: slice
    context_columns: slice
    color: np.ndarray
    lateral: np.ndarray
    cable_band: float
    minimum: int

    @classmethod
    def find(cls, crop: np.ndarray, flame: np.ndarray, config: AnalysisConfig, x: int, y: int):
        contours, _ = cv2.findContours(flame, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None
        main = max(contours, key=cv2.contourArea)
        if cv2.contourArea(main) < config.min_flame_area_px:
            return None

        axis, normal, gravity = axes(config)
        points = main.reshape(-1, 2)
        across = points @ normal
        down = points @ gravity
        bottom = float(down.max())
        span = float(np.ptp(across))
        margin = max(12.0, .65 * span)
        near_base = points[down >= bottom - margin]
        left, top = np.floor(near_base.min(axis=0) - margin).astype(int)
        right, lower = np.ceil(near_base.max(axis=0) + margin + 1).astype(int)
        rows = slice(max(0, top), min(crop.shape[0], lower))
        columns = slice(max(0, left), min(crop.shape[1], right))
        if rows.start >= rows.stop or columns.start >= columns.stop:
            return None
        patch = crop[rows, columns]

        xs = np.arange(columns.start, columns.stop, dtype=np.float32)
        ys = np.arange(rows.start, rows.stop, dtype=np.float32)[:, None]
        lateral = ((xs + x - config.axis_start.x) * normal[0]
                   + (ys + y - config.axis_start.y) * normal[1])
        position = xs * gravity[0] + ys * gravity[1]
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        b, g, r = cv2.split(patch)
        blue = ((cv2.inRange(hsv, (85, 65, 12), (138, 255, 255)) != 0)
                & (cv2.subtract(b, g) >= 2) & (cv2.subtract(b, r) >= 5)
                & (position >= bottom - margin) & (position <= bottom + margin))
        cable_band = max(3., config.cable_band_px)
        minimum = max(10, round(.18 * span))
        sides = []
        for side in (lateral < -cable_band, lateral > cable_band):
            _, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(blue & side), connectivity=8)
            arcs = []
            for label in np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] >= minimum) + 1:
                component = labels == label
                if np.ptp(lateral[component]) >= max(3., .055 * span):
                    arcs.append((label, float(np.median(position[component]))))
            if not arcs:
                return None
            sides.append((labels, np.array(arcs)))
        (left_labels, left_arcs), (right_labels, right_arcs) = sides
        close_in_height = abs(left_arcs[:, None, 1] - right_arcs[None, :, 1]) <= max(6., .35 * span)
        if not close_in_height.any():
            return None
        support = (np.isin(left_labels, left_arcs[close_in_height.any(axis=1), 0])
                   | np.isin(right_labels, right_arcs[close_in_height.any(axis=0), 0]))

        # Keep enough of the main flame for the text prompt, while enlarging
        # the base in the model input compared with the full-height flame ROI.
        anchor = np.array([config.axis_start.x - x, config.axis_start.y - y])
        slope = float(axis @ gravity)
        if abs(slope) > .25:
            anchor += ((bottom - anchor @ gravity) / slope) * axis
        else:
            anchor = np.median(near_base, axis=0)
        side = np.array([gravity[1], -gravity[0]]) * max(.11 * config.width, 2.1 * span)
        upper = anchor - gravity * max(.146 * config.height, 5. * span)
        lower = anchor + gravity * max(.047 * config.height, 2. * span)
        corners = np.array([upper - side, upper + side, lower - side, lower + side])
        ctx_left, ctx_top = np.floor(corners.min(axis=0)).astype(int)
        ctx_right, ctx_bottom = np.ceil(corners.max(axis=0)).astype(int)
        context_rows = slice(max(0, min(ctx_top, rows.start)), min(crop.shape[0], max(ctx_bottom, rows.stop)))
        context_columns = slice(max(0, min(ctx_left, columns.start)), min(crop.shape[1], max(ctx_right, columns.stop)))
        if context_rows.start >= context_rows.stop or context_columns.start >= context_columns.stop:
            return None
        return cls(rows, columns, context_rows, context_columns, support, lateral, cable_band, minimum)

    def confirmed_mask(self, mask: np.ndarray) -> np.ndarray | None:
        row_offset = self.rows.start - self.context_rows.start
        column_offset = self.columns.start - self.context_columns.start
        height, width = self.color.shape
        local = mask[row_offset:row_offset + height, column_offset:column_offset + width] != 0
        if local.shape != self.color.shape:
            return None
        confirmed = local & self.color
        minimum = max(4, self.minimum // 2)
        if (np.count_nonzero(confirmed & (self.lateral < -self.cable_band)) < minimum
                or np.count_nonzero(confirmed & (self.lateral > self.cable_band)) < minimum):
            return None
        # Stay near the confirmed arc, even if SAM 3 also segmented a reflection.
        near_arc = cv2.dilate(confirmed.astype(np.uint8), np.ones((5, 5), np.uint8), 8)
        return local & (near_arc != 0)

    def width(self, mask: np.ndarray) -> float | None:
        confirmed = self.confirmed_mask(mask)
        return float(np.ptp(self.lateral[confirmed])) if confirmed is not None else None
