"""Sequential video decoding and sampling for analysis runs."""

from __future__ import annotations

from dataclasses import dataclass
import math
import threading
from time import perf_counter
from typing import Iterator

import cv2
import numpy as np

from ..media import ProbeError
from ..tasks.models import ProcessingOptions
from ..runtime.video_runtime import MemoryGuard, choose_decode_threads, open_capture, reduce_capture_threads
from ..vision.config import AnalysisConfig
from ..vision.events import BrightBlob, DropletObserver


@dataclass
class FrameBatch:
    index: int
    sample: np.ndarray | None
    droplets: list[tuple[int, list[BrightBlob]]]
    dense_until: int


def prepare_frames(
    row: dict,
    config: AnalysisConfig,
    options: ProcessingOptions,
    span: range,
    state: dict,
    memory: MemoryGuard,
    stop_reading: threading.Event,
    *,
    cancel_event: threading.Event,
    nearest_frame: bool,
    observe_droplets: bool,
    profile: dict | None = None,
) -> Iterator[FrameBatch]:
    """Decode sequentially and yield batches holding at most one sampled image."""
    profile = profile if profile is not None else {}

    def add(name: str, elapsed: float) -> None:
        profile[name] = profile.get(name, 0) + elapsed

    start, stop = span.start, span.stop
    fps = row["fps"]
    interval_frames = max(1, config.sample_interval_s * fps)
    step = round(interval_frames)
    dense_step = max(1, round(options.dense_interval_s * fps))
    batch_limit = min(32, max(1, math.ceil(options.segment_s * fps)))
    cursor = state["next_index"]
    previous = state.get("previous")
    last_sample = previous["frame_index"] if previous else -1
    dense_until = state.get("dense_until", -1)
    observer = DropletObserver(config) if observe_droplets else None
    previous_gray = None
    worker_pid = getattr(memory, "worker_pid", None)
    decode_threads = (choose_decode_threads(config.width, config.height, worker_pid)
                      if worker_pid is not None else choose_decode_threads(config.width, config.height))
    capture = open_capture(row["file_path"], decode_threads)
    profile["decode_threads"] = decode_threads
    try:
        if not capture.isOpened():
            raise ProbeError("无法打开原视频进行分析")
        if (options.adaptive or observer is not None) and start < cursor < stop:
            capture.set(cv2.CAP_PROP_POS_FRAMES, cursor-1)
            ok, before = capture.read()
            if not ok or before is None or before.shape[:2] != (config.height, config.width):
                raise ProbeError("检查点前帧无法解码")
            if options.adaptive:
                previous_gray = cv2.cvtColor(cv2.resize(before, (96, 54)), cv2.COLOR_BGR2GRAY)
            if observer is not None:
                # 恢复亮斑与前一原帧的关系，检查点之前的观测已入库。
                observer.observe(before)
            del before
        capture.set(cv2.CAP_PROP_POS_FRAMES, cursor)
        droplets = []
        count = 0
        decode_buffer = None
        last_index = cursor-1
        for index in range(cursor, stop):
            if cancel_event.is_set() or stop_reading.is_set():
                break
            if memory.check() and decode_threads > 1:
                decode_threads //= 2
                capture = reduce_capture_threads(capture, row["file_path"], decode_threads, index)
            offset = index - start
            # 独立取每个采样时刻的最近帧。50 fps 下 0.25 秒交替跨过 12、13 帧。
            base_sample = (offset == round(round(offset / interval_frames) * interval_frames)
                           if nearest_frame else offset % step == 0)
            frame = None
            decode_started = perf_counter()
            if options.adaptive or observer is not None or base_sample:
                if not options.adaptive and not base_sample:
                    # 非采样帧只在读取线程观察，不交给推理线程。复用 BGR 缓冲可避免
                    # 4K 视频每帧分配约 24 MB；采样帧仍独立持有，防止预取覆盖。
                    ok, frame = capture.read(decode_buffer)
                    decode_buffer = frame
                else:
                    ok, frame = capture.read()
                if not ok or frame is None:
                    raise ProbeError(f"原视频第 {index} 帧无法解码，已保留此前结果")
                if frame.shape[:2] != (config.height, config.width):
                    raise ProbeError("分析过程中画面尺寸发生变化")
            elif not capture.grab():
                raise ProbeError(f"原视频在第 {index} 帧提前结束")
            add("decode_seconds", perf_counter()-decode_started)
            add("original_frames", 1)
            if options.adaptive:
                gray = cv2.cvtColor(cv2.resize(frame, (96, 54)), cv2.COLOR_BGR2GRAY)
                if previous_gray is not None and cv2.mean(cv2.absdiff(gray, previous_gray))[0] >= options.change_threshold:
                    dense_until = index + math.ceil(options.dense_window_s * fps)
                previous_gray = gray
            should_sample = base_sample or (options.adaptive and index <= dense_until and index-last_sample >= dense_step)
            if observer is not None:
                observation_started = perf_counter()
                blobs = observer.observe(frame)
                add("droplet_seconds", perf_counter()-observation_started)
                if blobs:
                    droplets.append((index, blobs))
            count += 1
            last_index = index
            if should_sample:
                last_sample = index
            if should_sample or count >= batch_limit:
                yield FrameBatch(index, frame if should_sample else None, droplets, dense_until)
                droplets, count = [], 0
        if count:
            yield FrameBatch(last_index, None, droplets, dense_until)
    finally:
        capture.release()
