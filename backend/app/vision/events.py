# 文件职责：依据连续采样和亮区域轨迹生成候选。候选需经事件复核流程确认。
"""用采样时序和原视频证据生成待复核的燃烧事件。"""
from __future__ import annotations

import math
from bisect import bisect_left
from collections import deque
from dataclasses import dataclass
from statistics import median
from typing import Literal, NamedTuple

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .config import AnalysisConfig

EventType = Literal["extinguishment", "reignition", "droplet", "strengthening", "weakening",
                    "morphology", "flame_jump", "flame_front", "pyrolysis_front"]
IMPORTANT = {"extinguishment", "reignition", "droplet", "flame_jump", "flame_front", "pyrolysis_front"}
DROPLET_OBSERVATION_VERSION = 1
MIN_DROPLET_AREA_PX = 3


class BrightBlob(NamedTuple):
    x: float
    y: float
    area: int
    touches_previous_main: bool


class EventRules(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    persistence_s: float = Field(default=1, ge=.1, le=60)
    min_frames: int = Field(default=3, ge=2, le=100)
    extinction_fraction: float = Field(default=.15, gt=0, lt=1)
    reignition_fraction: float = Field(default=.35, gt=0, le=1)
    min_main_area_px: int = Field(default=20, ge=1, le=1000000)
    include_shape_changes: bool = False
    area_ratio: float = Field(default=2, ge=1.2, le=20)
    # 兼容旧检测任务中保存的阈值。新批次不再使用此规则。
    front_jump_px: float | None = Field(default=None, ge=1, le=10000, exclude=True)
    jump_min_px: float = Field(default=20, ge=1, le=10000)
    jump_speed_px_s: float = Field(default=100, ge=1, le=10000)
    jump_hold_s: float = Field(default=.5, ge=.1, le=10)
    morphology_ratio: float = Field(default=2, ge=1.2, le=20)
    droplet_min_area_px: int = Field(default=6, ge=MIN_DROPLET_AREA_PX, le=100000)
    droplet_motion_px: float = Field(default=6, ge=1, le=1000)
    cooldown_s: float = Field(default=2, ge=0, le=300)

    @model_validator(mode="after")
    def validate_area_thresholds(self):
        if self.reignition_fraction <= self.extinction_fraction:
            raise ValueError("复燃面积比例必须大于熄灭面积比例")
        return self


def _bright_regions(frame: np.ndarray, geometry: AnalysisConfig, down: np.ndarray):
    """返回主亮区掩膜与其下方的独立亮区，供逐帧核对分离过程。"""
    roi = geometry.roi
    x, y = int(roi.x), int(roi.y)
    crop = frame[y:math.ceil(roi.y+roi.height), x:math.ceil(roi.x+roi.width)]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    # 两个色相区间沿用原阈值，用 OpenCV 直接比较 HSV，避免拆通道和创建多张布尔图。
    saturation, value = geometry.flame_saturation_min, geometry.flame_value_min
    mask = cv2.inRange(hsv, (0, saturation, value), (geometry.flame_hue_max, 255, 255))
    red = cv2.inRange(hsv, (170, saturation, value), (179, 255, 255))
    cv2.bitwise_or(mask, red, dst=mask)
    if cv2.countNonZero(mask) < geometry.min_flame_area_px:
        return [], None
    # 只压缩外围全零区域，不缩放、不删除任何前景像素。
    # 稀疏火焰可显著减少 int32 标签图的扫描和分配量。
    bx, by, bw, bh = cv2.boundingRect(mask)
    local = mask[by:by+bh, bx:bx+bw]
    count, labels, stats, centers = cv2.connectedComponentsWithStats(local, 8)
    if count < 2:
        return [], None
    main = 1+int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    main_area = stats[main, cv2.CC_STAT_AREA]
    if main_area < geometry.min_flame_area_px:
        return [], None
    # 用整数坐标和恢复质心，避免浮点加偏移改变原有判据边界。
    areas = stats[1:, cv2.CC_STAT_AREA].astype(np.int64)
    centers[1:] = (np.rint(centers[1:] * areas[:, None]).astype(np.int64)
                   + areas[:, None] * np.array([bx, by], dtype=np.int64)) / areas[:, None]
    eligible = [i for i in range(1, count) if i != main
                and MIN_DROPLET_AREA_PX <= stats[i, cv2.CC_STAT_AREA] <= main_area*.3
                and float((centers[i]-centers[main]) @ down) > 0]
    # OpenCV 的组件编号可能随裁剪变化。等面积会影响旧版主区选择或稳定排序，
    # 此时退回原尺寸标记，严格保留原有选择与前 50 个区域的顺序。
    if np.count_nonzero(areas == main_area) > 1 or len({int(stats[i, cv2.CC_STAT_AREA]) for i in eligible}) < len(eligible):
        count, labels, stats, centers = cv2.connectedComponentsWithStats(mask, 8)
        main = 1+int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        main_area = stats[main, cv2.CC_STAT_AREA]
        bx, by, bw, bh = 0, 0, mask.shape[1], mask.shape[0]
    out = []
    for index in range(1, count):
        area = stats[index, cv2.CC_STAT_AREA]
        if index == main or not MIN_DROPLET_AREA_PX <= area <= main_area*.3:
            continue
        if float((centers[index]-centers[main]) @ down) > 0:
            out.append((float(centers[index, 0]+x), float(centers[index, 1]+y), int(area)))
    # 后续面积阈值只会剔除更小区域。保留最大的 50 个，限制长视频的存储量。
    main_mask = np.zeros(mask.shape, dtype=bool)
    main_mask[by:by+bh, bx:bx+bw] = labels == main
    return sorted(out, key=lambda item: -item[2])[:50], main_mask


class DropletObserver:
    """分析时提取亮斑，仅在内存保留前一帧的局部主亮区掩膜。"""

    def __init__(self, geometry: AnalysisConfig):
        self.geometry = geometry
        self.origin = int(geometry.roi.x), int(geometry.roi.y)
        self.down = np.array([geometry.gravity.x, geometry.gravity.y], dtype=float)
        self.down /= np.linalg.norm(self.down)
        self.previous_main = None

    def observe(self, frame: np.ndarray) -> list[BrightBlob]:
        regions, main = _bright_regions(frame, self.geometry, self.down)
        blobs = []
        for x, y, area in regions:
            attached = False
            if self.previous_main is not None:
                col = round(x - self.origin[0])
                row = round(y - self.origin[1])
                attached = bool(self.previous_main[max(0, row-1):row+2, max(0, col-1):col+2].any())
            blobs.append(BrightBlob(x, y, area, attached))
        self.previous_main = main
        return blobs


@dataclass
class DropletTrack:
    first_index: int
    first: BrightBlob
    last_index: int
    last: BrightBlob
    count: int = 1
    continuous_release: bool = True
    confirmed_release: bool = False

    def append(self, index: int, blob: BrightBlob):
        self.last_index, self.last = index, blob
        self.count += 1


class DropletTracker:
    """从脱离开始跟踪到最后一次可信观测，允许短暂漏测。"""

    def __init__(self, geometry: AnalysisConfig, rules: EventRules, fps: float, *, contour_interval: float = 0):
        self.rules, self.fps = rules, fps
        self.down = np.array([geometry.gravity.x, geometry.gravity.y], dtype=float)
        self.down /= np.linalg.norm(self.down)
        self.previous_index: int | None = None
        self.previous_blobs: list[BrightBlob] = []
        self.contour_interval = contour_interval
        self.gap_frames = max(2, math.ceil(fps * max(.15, 1.6 * contour_interval)))
        self.tracks: list[DropletTrack] = []

    def _can_start(self, blob: BrightBlob) -> bool:
        radius = max(2, min(12, math.ceil(math.sqrt(blob.area / math.pi)) + 1))
        return blob.touches_previous_main and not any(
            math.dist(blob[:2], old[:2]) <= 2 * radius for old in self.previous_blobs)

    def _match_score(self, track: DropletTrack, index: int, blob: BrightBlob):
        last = track.last
        dx, dy = blob.x - last.x, blob.y - last.y
        down = dx * self.down[0] + dy * self.down[1]
        sideways = abs(dx * self.down[1] - dy * self.down[0])
        radius = math.sqrt(last.area / math.pi)
        elapsed = index - track.last_index
        if elapsed > 1 and track.count > 1:
            displacement = (last.x - track.first.x) * self.down[0] + (last.y - track.first.y) * self.down[1]
            expected = displacement * elapsed / (track.last_index - track.first_index)
            if down + max(2, radius) < expected * .35:
                return None
        limit = max(8, 3 * radius, 2 * self.rules.droplet_motion_px)
        if self.contour_interval:
            # 完整轮廓可跨过更长位移。亮度碎片仍使用较窄的搜索范围。
            limit = max(limit, 5.5 * radius)
            sideways_limit = max(4, radius, down * .45)
            min_ratio = .25
        else:
            limit *= math.sqrt(elapsed)
            sideways_limit = max(2, .5 * radius, down)
            min_ratio = .4
        ratio = blob.area / last.area
        if (-2 <= down and sideways <= sideways_limit and math.hypot(dx, dy) <= limit
                and min_ratio <= ratio <= 1 / min_ratio):
            continuous = (elapsed == 1 and down >= 0 and sideways <= max(2, down) and .5 <= ratio <= 2)
            return math.hypot(dx, dy) / limit + sideways / sideways_limit + abs(math.log(ratio)) / 4, continuous
        return None

    def _finish(self, track: DropletTrack):
        first, last = track.first, track.last
        travel = float((last.x - first.x) * self.down[0] + (last.y - first.y) * self.down[1])
        sideways = abs((last.x - first.x) * self.down[1] - (last.y - first.y) * self.down[0])
        required = self.rules.droplet_motion_px
        # 快速下落可能在画面中只有两个完整轮廓，须有远大于像素噪声的重力方向位移。
        fast_contour = (self.contour_interval and track.count >= max(2, self.rules.min_frames - 1)
                        and (track.last_index - track.first_index) / self.fps <= .15
                        and travel >= max(4 * required, 1.5 * math.sqrt(first.area / math.pi)))
        span = track.last_index - track.first_index
        duration = span / self.fps
        # 颜色分割会把摆动的主焰切碎。没有连续脱离证据时，须有较长且清晰的净下移。
        sustained = (duration >= .6 and track.count >= (span + 1) * .5
                     and travel >= max(3 * required, required * duration, math.sqrt(first.area / math.pi)))
        if (travel < max(required, sideways) or (track.count < self.rules.min_frames and not fast_contour)
                or (not self.contour_interval and not (track.confirmed_release or sustained))):
            return None
        return track

    def update(self, index: int, blobs: list[BrightBlob], *, previous_visible: bool = True) -> list[DropletTrack]:
        if self.previous_index is not None and index - self.previous_index > (self.gap_frames if self.contour_interval else 1):
            self.previous_blobs = []
        blobs = [blob for blob in blobs if blob.area >= self.rules.droplet_min_area_px]
        finished, active = [], []
        used_blobs = set()
        for track in self.tracks:
            # 已持续一段时间的目标可跨过更长的漏测，仍须通过重力方向、位移和面积匹配。
            gap = self.gap_frames
            if not self.contour_interval and track.last_index - track.first_index >= .6 * self.fps:
                gap = max(gap, math.ceil(.25 * self.fps))
            if previous_visible and index - track.last_index <= gap:
                active.append(track)
            else:
                closed = self._finish(track)
                if closed:
                    finished.append(closed)
        # 一个亮区同一帧只归属一条轨迹，先关联最匹配的目标，再判断是否有新脱离。
        matches = [(match[0], ti, bi, match[1]) for ti, track in enumerate(active) for bi, blob in enumerate(blobs)
                   if (match := self._match_score(track, index, blob)) is not None]
        used_tracks = set()
        for _, ti, bi, continuous in sorted(matches):
            if ti not in used_tracks and bi not in used_blobs:
                track, blob = active[ti], blobs[bi]
                track.append(index, blob)
                track.continuous_release &= continuous
                if track.continuous_release and not track.confirmed_release and track.count >= self.rules.min_frames:
                    down = (blob.x - track.first.x) * self.down[0] + (blob.y - track.first.y) * self.down[1]
                    track.confirmed_release = down >= self.rules.droplet_motion_px
                used_tracks.add(ti)
                used_blobs.add(bi)
        if previous_visible:
            for bi, blob in enumerate(blobs):
                if bi not in used_blobs and self._can_start(blob):
                    active.append(DropletTrack(index, blob, index, blob))
        self.tracks = active
        self.previous_index, self.previous_blobs = index, blobs
        return finished

    def flush(self) -> list[DropletTrack]:
        tracks, self.tracks = self.tracks, []
        return [accepted for track in tracks if (accepted := self._finish(track)) is not None]


class ContourDropletObserver:
    """从已保存的分割轮廓识别主焰下缘与可能脱离的大亮区。"""

    def __init__(self, tracker: DropletTracker):
        self.tracker = tracker
        self.side = np.array([tracker.down[1], -tracker.down[0]])
        self.previous_edge: tuple[int, float, float, float] | None = None

    def update(self, index: int, contours, *, visible: bool) -> list[DropletTrack]:
        candidates = []
        regions = [(points, cv2.contourArea(points)) for contour in contours
                   if len(contour) >= 3 and (points := np.asarray(contour, dtype=np.float32)).size]
        main, main_area = max(regions, key=lambda region: region[1], default=(None, 0))
        previous = self.previous_edge
        self.previous_edge = None
        if visible and main_area >= self.tracker.rules.min_main_area_px:
            down = self.tracker.down
            depth = main @ down
            bottom = float(depth.max())
            motion = self.tracker.rules.droplet_motion_px
            lower_edge = (main @ self.side)[depth >= bottom - 2 * motion]
            self.previous_edge = index, bottom, float(lower_edge.min()), float(lower_edge.max())
            for points, area in regions:
                if points is main or not self.tracker.rules.droplet_min_area_px <= area <= .35 * main_area:
                    continue
                moments = cv2.moments(points)
                center = (moments["m10"] / area, moments["m01"] / area)
                if center @ down <= bottom + motion:
                    continue
                radius = math.sqrt(area / math.pi)
                attached = False
                if previous and index - previous[0] <= self.tracker.gap_frames:
                    _, previous_bottom, left, right = previous
                    separation = float((points @ down).min()) - previous_bottom
                    across = points @ self.side
                    # 碎成多段的主焰与反光常和主焰高度重叠。要求小轮廓已经在下方，
                    # 并且靠近前一帧主焰下缘，才允许开启新轨迹。
                    attached = (-radius <= separation <= max(2 * motion, radius)
                                and across.max() >= left - radius and across.min() <= right + radius)
                candidates.append(BrightBlob(*center, round(area), attached))
        return self.tracker.update(index, candidates, previous_visible=visible)


def exclude_inside_main_flame(tracks: list[DropletTrack], frames: list[dict], geometry: AnalysisConfig, rules: EventRules, fps: float):
    """相邻分割都显示亮斑轨迹终点远高于主焰下缘时，排除主焰侧翼。"""
    gravity = geometry.gravity
    norm = math.hypot(gravity.x, gravity.y)
    down_x, down_y = gravity.x / norm, gravity.y / norm
    zero = geometry.zero_point
    # 保存的分割按采样间隔分布。证据不足时保留亮斑候选供复核。
    max_gap = max(1.6 * geometry.sample_interval_s * fps, 2)
    for track in tracks:
        position = bisect_left(frames, track.last_index, key=lambda frame: frame["frame_index"])
        neighbors = frames[max(0, position - 1):position + 1]
        bottom_positions = [frame["flame"].get("main_bottom_px") for frame in neighbors
                            if abs(frame["frame_index"] - track.last_index) <= max_gap
                            and frame["flame"].get("status") != "occluded"]
        last = track.last
        height = (zero.x - last.x) * down_x + (zero.y - last.y) * down_y
        margin = max(2 * rules.droplet_motion_px, 2 * math.sqrt(last.area / math.pi))
        if len(bottom_positions) == 2 and all(bottom is not None and height > bottom + margin for bottom in bottom_positions):
            continue
        yield track


def droplet_events(bright_tracks: list[DropletTrack], contour_tracks: list[DropletTrack], fps: float, cooldown_s: float):
    # 同一时间、同一空间的轮廓和亮斑描述的是同一个目标。分离的两次下落各自保留。
    tracks = list(contour_tracks)
    unconfirmed = []
    for track in bright_tracks:
        duplicate = next((other for other in contour_tracks
                          if track.first_index <= other.last_index + 1 and other.first_index <= track.last_index + 1
                          and min(math.dist(a[:2], b[:2]) for a in (track.first, track.last) for b in (other.first, other.last))
                          <= 2 * math.sqrt(other.first.area / math.pi)), None)
        if duplicate is None:
            unconfirmed.append(track)
        else:
            if track.first_index < duplicate.first_index:
                duplicate.first_index, duplicate.first = track.first_index, track.first
            if track.last_index > duplicate.last_index:
                duplicate.last_index, duplicate.last = track.last_index, track.last
    # 单靠颜色的轨迹保留原来的冷却规则，压掉主焰内部反复出现的亮斑。
    next_start = -math.inf
    for track in sorted(unconfirmed, key=lambda item: item.first_index):
        if track.first_index - 1 >= next_start:
            tracks.append(track)
            next_start = track.last_index + cooldown_s * fps
    for track in tracks:
        before = max(0, track.first_index - 1)
        yield {
            "ai_type": "droplet", "ai_start_s": before / fps, "ai_end_s": track.last_index / fps,
            "ai_confidence": None, "important": True,
            "ai_description": "检测到与主焰分离并沿重力方向移动的目标。区间结束于最后一次可信观测。",
            "evidence": [{"frame_index": frame, "time_s": frame / fps}
                         for frame in sorted({before, track.first_index, track.last_index})],
        }


# 从连续采样和亮区域跟踪中生成候选。
# 规则响应阈值变化，输出不等同于人工确认的事件。
def detect_events(frames: list[dict], rules: EventRules, sample_interval: float) -> list[dict]:
    """Detect only from immutable original observations; missing gaps reset history."""
    if not frames:
        return []
    output: list[dict] = []
    last_event: dict[str, float] = {}

    def emit(kind: str, indexes: list[int], description: str, *, end_index: int | None = None):
        indexes = sorted(set(indexes))
        start = frames[indexes[0]]["time_s"]
        end = frames[indexes[-1] if end_index is None else end_index]["time_s"]
        if start < last_event.get(kind, -math.inf)+rules.cooldown_s:
            return
        # 候选变短后，仍从验证完成的时刻计冷却时间，避免重复报警。
        last_event[kind] = frames[indexes[-1]]["time_s"]
        output.append({"ai_type": kind, "ai_start_s": start, "ai_end_s": end,
                       "ai_confidence": None, "ai_description": description,
                       "important": kind in IMPORTANT,
                       "evidence": [{"frame_index": frames[i]["frame_index"], "time_s": frames[i]["time_s"]}
                                    for i in sorted(set([indexes[0], indexes[len(indexes)//2], indexes[-1]]))]})

    # 用最近的可靠有焰面积建立参考，熄灭和复燃期间冻结参考值。
    stable = False
    has_extinguished = False
    burning_areas = deque(maxlen=5)
    previous_stable = 0
    segment_start = 0
    candidate: bool | None = None
    for i, frame in enumerate(frames):
        gap = i > 0 and frame["time_s"]-frames[i-1]["time_s"] > sample_interval*1.6
        flame = frame["flame"]
        obscured = flame.get("status") == "occluded"
        if gap:
            stable, has_extinguished, candidate = False, False, None
            burning_areas.clear()
        if obscured:
            candidate = None
            continue
        area = flame.get("main_area_px", flame["area_px"])
        reference = median(burning_areas) if burning_areas else 0
        low = reference * rules.extinction_fraction
        high = max(rules.min_main_area_px, reference * rules.reignition_fraction)
        # 迟滞区内的观测不算作连续低面积或高面积证据。
        transition = False if stable and area <= low else True if not stable and area >= high else None
        if transition != candidate:
            segment_start, candidate = i, transition
        duration = frame["time_s"] - frames[segment_start]["time_s"]
        if candidate is not None and i-segment_start+1 >= rules.min_frames and duration+1e-8 >= rules.persistence_s:
            if not candidate or has_extinguished:
                kind = "reignition" if candidate else "extinguishment"
                emit(kind, [previous_stable, segment_start, i],
                     f"主焰参考面积 {reference:.0f} px²，降至 {low:.1f} px² 以下判为熄灭候选，"
                     f"恢复至 {high:.1f} px² 以上判为复燃候选；连续证据 {duration:.2f}s。",
                     end_index=segment_start)
            stable, has_extinguished = candidate, not candidate
            candidate = None
            if stable:
                burning_areas.clear()
                burning_areas.append(area)
            previous_stable = i
        elif (stable and area >= high) or (has_extinguished and area <= low):
            if stable:
                burning_areas.append(area)
            previous_stable = i
        if i and not gap and frames[i-1]["flame"].get("status") != "occluded":
            before = frames[i-1]
            a, b = before["flame"].get("main_area_px", before["flame"]["area_px"]), area
            if rules.include_shape_changes and a > 0 and b > 0:
                if b/a >= rules.area_ratio:
                    emit("strengthening", [i-1, i], "相邻采样帧火焰候选面积明显增加；需排除曝光变化。")
                elif a/b >= rules.area_ratio:
                    emit("weakening", [i-1, i], "相邻采样帧火焰候选面积明显减小；需排除遮挡。")
                aa, bb = before.get("aspect"), frame.get("aspect")
                if aa and bb and max(aa/bb, bb/aa) >= rules.morphology_ratio:
                    emit("morphology", [i-1, i], "火焰候选外接形状宽高比明显变化。")
    # 跳跃候选须有持续的新底部位置，单帧速度尖峰和熄灭附近的下缘变化不单独报警。
    state_changes = [(event["ai_start_s"], event["evidence"][-1]["time_s"]) for event in output
                     if event["ai_type"] in ("extinguishment", "reignition")]
    for before, settled, confirmed, shift, speed in flame_jumps(frames, rules, sample_interval):
        times = frames[before]["time_s"], frames[confirmed]["time_s"]
        if not any(left <= times[1] and right >= times[0] for left, right in state_changes):
            emit("flame_jump", [before, settled, confirmed],
                 f"主焰底部相对近期位置抬升 {shift:.1f} px，起始移动速率 {speed:.1f} px/s，"
                 f"持续在较高位置至少 {rules.jump_hold_s:g}s。请核对下部火焰是否被遮挡或漏分。",
                 end_index=settled)
    return sorted(output, key=lambda event: (event["ai_start_s"], event["ai_type"]))


def flame_jumps(frames, rules: EventRules, sample_interval: float):
    recent = deque(maxlen=5)
    pending = None
    for index, frame in enumerate(frames):
        flame = frame["flame"]
        bottom = flame.get("main_bottom_px", frame["metrics_px"].get("flame_bottom"))
        height = frame["metrics_px"].get("flame_height")
        if (index and frame["time_s"] - frames[index-1]["time_s"] > sample_interval * 1.6):
            recent.clear()
            pending = None
        if flame.get("status") == "occluded" or bottom is None or height is None or flame.get("main_area_px", flame["area_px"]) < rules.min_main_area_px:
            recent.clear()
            pending = None
            continue
        if pending is not None:
            before, start, reference, minimum, speed, positions = pending
            shift = bottom - reference
            if shift < minimum:
                pending = None
            else:
                positions.append(bottom)
                if frame["time_s"] - frames[start]["time_s"] + 1e-8 < rules.jump_hold_s:
                    continue
                plateau = median(positions[len(positions)//2:])
                tolerance = max(2, .2 * (plateau - reference))
                end = max((i + 1 for i, height in enumerate(positions[:-1]) if abs(height - plateau) > tolerance), default=0)
                yield before, start + end, index, plateau - reference, speed
                recent.clear()
                pending = None
        elif len(recent) >= 3:
            before, previous, _ = recent[-1]
            dt = frame["time_s"] - frames[before]["time_s"]
            reference = median(item[1] for item in recent)
            threshold = max(rules.jump_min_px, .35 * median(item[2] for item in recent))
            speed = (bottom - previous) / dt if dt > 0 else 0
            if bottom - reference >= threshold or (speed >= rules.jump_speed_px_s and bottom - reference >= threshold * .6):
                pending = (before, index, reference, threshold * .6, speed, [bottom])
                continue
        recent.append((index, bottom, height))
