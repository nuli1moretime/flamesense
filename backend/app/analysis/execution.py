"""执行帧分析管线，并把进度、检查点和最终结果交回分析管理器。"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
import threading
from time import perf_counter
from typing import Callable

from ..db import Database
from ..errors import bad_request
from ..json_utils import dumps
from ..media import ProbeError
from ..runtime.performance import AnalysisCpuBudget, sam3_double_buffer_enabled
from ..runtime.video_runtime import MemoryGuard
from ..tasks.models import ProcessingOptions
from ..video.frame_reader import read_frame
from ..video.source import source_matches
from ..vision.baseline import BaselineAnalyzer
from ..vision.config import AnalysisConfig
from ..vision.events import BrightBlob
from ..vision.geometry import derive_rates
from ..vision.sam3 import Sam3Segmenter
from .checkpoint import commit_checkpoint
from .reporting import write_measurements_csv
from .sampling import prepare_frames

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LiveAnalysis:
    run_id: str
    processed_frames: int
    progress: float
    phase: str
    remaining_seconds: int | None = None


@dataclass(frozen=True)
class ExecutionResult:
    status: str
    progress: float
    error: str | None
    profile: dict


def execute(
    db: Database,
    project_root: Path,
    run: dict,
    row: dict,
    config: AnalysisConfig,
    source: dict,
    directory: Path,
    options: ProcessingOptions,
    segmenter,
    saved: dict | None,
    *,
    cancel_event: threading.Event,
    publish: Callable[[LiveAnalysis], None],
    nearest_frame: bool,
    observe_droplets: bool,
) -> ExecutionResult:
    run_id = run["id"]
    batch: list[dict] = []
    droplet_batch: list[tuple[int, list[BrightBlob]]] = []
    progress = float(saved.get("progress", 0)) if saved else 0.0
    state = saved
    final_status = "failed"
    error_message = None
    started_at = perf_counter()
    load_seconds = wait_seconds = measurement_seconds = segmentation_seconds = 0.0
    sample_count = 0
    producer_profile = {}
    flush_seconds = csv_seconds = 0.0
    def flush(*args):
        nonlocal flush_seconds
        started = perf_counter()
        try:
            commit_checkpoint(db, *args)
        finally:
            flush_seconds += perf_counter()-started
    cpu_budget = AnalysisCpuBudget()
    paired_count = 0
    try:
        saved_samples = run["processed_frames"] if saved else 0
        publish(LiveAnalysis(run_id, saved_samples, min(progress, .999), "loading"))
        memory = MemoryGuard()
        memory.check()
        segmenter.load()
        double_buffer = False
        if isinstance(segmenter, Sam3Segmenter):
            memory.worker_pid = segmenter.process.pid
            memory.next_check = 0.0
            memory.check()
            # 模型版本仍按入队时冻结；设备在子进程加载后才确定，单独记录。
            payload = json.loads(run["config_json"])
            payload["execution"] = segmenter.runtime_status()
            double_buffer = (segmenter.packed_masks and payload["execution"]["device"] == "cuda"
                             and sam3_double_buffer_enabled())
            payload["execution"]["double_buffer"] = double_buffer
            (directory / "config.json").write_text(dumps(payload), encoding="utf-8")
            db.execute("UPDATE analysis_runs SET config_json=? WHERE id=?", (dumps(payload), run_id))
        load_seconds = perf_counter()-started_at
        fps = row["fps"]
        start = round(config.start_s * fps)
        stop = min(row["frame_count"], math.ceil((config.end_s or row["frame_count"] / fps) * fps))
        if start >= stop:
            raise bad_request("分析区间内没有可采样帧", "invalid_analysis_range")
        publish(LiveAnalysis(run_id, saved_samples, min(progress, .999), "processing"))
        rate_start: tuple[int, float] | None = None
        analyzer = None
        previous = saved.get("previous") if saved else None
        if saved and saved["next_index"] > start:
            analyzer = BaselineAnalyzer(config, read_frame(row, start), segmenter)
            analyzer.last_candidate = saved.get("last_candidate")
            analyzer.confirmations = saved.get("confirmations", 0)
        if state is None:
            state = {"next_index": start, "previous": None, "last_candidate": None,
                     "confirmations": 0, "dense_until": -1, "progress": 0.0}
            flush(run_id, batch, droplet_batch, progress, state)

        # SQLite 的测量和检查点一起提交，恢复时由已提交数据重建 JSONL。
        with (directory / "frames.jsonl").open("w", encoding="utf-8") as evidence:
            if saved:
                with db.connect() as conn:
                    for record in conn.execute("SELECT ai_json FROM analysis_frames WHERE run_id=? ORDER BY frame_index", (run_id,)):
                        evidence.write(record[0] + "\n")
            checkpoint_index = state["next_index"]
            stop_reading = threading.Event()
            frames = prepare_frames(
                row, config, options, range(start, stop), state, memory, stop_reading,
                cancel_event=cancel_event, nearest_frame=nearest_frame,
                observe_droplets=observe_droplets, profile=producer_profile,
            )
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis-decode") as reader:
                pending = deque([reader.submit(next, frames, None)])
                if double_buffer and not memory.pressure:
                    pending.append(reader.submit(next, frames, None))
                next_segmentation = None
                try:
                    while not cancel_event.is_set():
                        cpu_budget.update()
                        wait_started = perf_counter()
                        prepared = pending.popleft().result()
                        wait_seconds += perf_counter()-wait_started
                        if prepared is None or cancel_event.is_set():
                            break
                        if not pending or (double_buffer and not memory.pressure):
                            pending.append(reader.submit(next, frames, None))
                        if prepared.sample is not None:
                            measurement_started = perf_counter()
                            if analyzer is None:
                                # 新分析复用首个采样作为参考。续跑才单独读取起始参考帧。
                                analyzer = BaselineAnalyzer(config, prepared.sample, segmenter)
                            segmentation, next_segmentation = next_segmentation, None
                            if (segmentation is None and double_buffer and not memory.pressure
                                    and pending[0].done()):
                                following = pending[0].result()
                                if following is not None and following.sample is not None and not memory.pressure:
                                    if cancel_event.is_set():
                                        break
                                    segmentation, next_segmentation = segmenter.segment_pair(
                                        prepared.sample, following.sample, config
                                    )
                                    paired_count += 1
                                    segmentation_seconds += (segmentation.elapsed_ms + next_segmentation.elapsed_ms) / 1000
                            if segmentation is None:
                                result = analyzer.process(prepared.sample, prepared.index, fps)
                                segmentation_seconds += result["elapsed_ms"] / 1000
                            else:
                                result = analyzer.measure(prepared.sample, prepared.index, fps, segmentation)
                            derive_rates([previous, result] if previous else [result], config)
                            evidence.write(dumps(result) + "\n")
                            batch.append(result)
                            previous = copy.deepcopy(result)
                            measurement_seconds += perf_counter()-measurement_started
                            sample_count += 1
                        droplet_batch.extend(prepared.droplets)
                        next_index = prepared.index+1
                        progress = (next_index-start) / max(1, stop-start)
                        # 按已处理的原视频区间估计耗时，排除首次加载和定位。自适应采样也适用。
                        current_time = perf_counter()
                        if rate_start is None and sample_count:
                            rate_start = next_index, current_time
                        remaining = None
                        if sample_count >= 3 and rate_start and next_index > rate_start[0]:
                            remaining = math.ceil((stop-next_index) * (current_time-rate_start[1]) / (next_index-rate_start[0]))
                        publish(LiveAnalysis(run_id, saved_samples+sample_count, min(progress, .999),
                                                 "processing", remaining))
                        state = {"next_index": next_index, "previous": previous,
                                 "last_candidate": analyzer.last_candidate if analyzer else None,
                                 "confirmations": analyzer.confirmations if analyzer else 0, "dense_until": prepared.dense_until,
                                 "progress": progress}
                        if len(batch) >= 10 or len(droplet_batch) >= 256 or next_index-checkpoint_index >= options.segment_s*fps:
                            if not source_matches(row, source):
                                raise ProbeError("原视频在分析期间发生变化，已停止")
                            flush(run_id, batch, droplet_batch, progress, state)
                            checkpoint_index = next_index
                finally:
                    # VideoCapture 由读取线程创建、使用和释放，取消后无需等待读完整批次。
                    stop_reading.set()
                    reader.submit(frames.close).result()
        publish(LiveAnalysis(run_id, saved_samples+sample_count, min(progress, .999), "finalizing"))
        flush(run_id, batch, droplet_batch, progress, state)
        if not source_matches(row, source):
            raise ProbeError("原视频在分析期间发生变化，已停止")
        csv_started = perf_counter()
        write_measurements_csv(db, project_root, run)
        csv_seconds = perf_counter()-csv_started
        final_status = "cancelled" if cancel_event.is_set() else "completed"
    except Exception as exc:
        log.exception("analysis failed for run %s", run_id)
        error_message = str(exc)
        try:
            if state is not None:
                flush(run_id, batch, droplet_batch, progress, state)
        except Exception:
            log.exception("could not persist analysis failure")
    finally:
        cpu_budget.restore()
        if isinstance(segmenter, Sam3Segmenter):
            try:
                segmenter.close(reuse=final_status in ("completed", "cancelled"))
            except OSError:
                log.exception("could not release SAM 3 worker")
    profile = {
        "wall_seconds": perf_counter() - started_at,
        "model_startup_seconds": load_seconds,
        "main_thread_frame_wait_seconds": wait_seconds,
        "sample_count": sample_count,
        "segmentation_pipeline_seconds": segmentation_seconds,
        "measurement_and_staging_seconds": max(0, measurement_seconds - segmentation_seconds),
        "database_checkpoint_seconds": flush_seconds,
        "final_csv_seconds": csv_seconds,
        "double_buffer_pairs": paired_count,
        "cpu_quota_changes": cpu_budget.changes,
        "producer": producer_profile,
        "timing_note": "producer overlaps segmentation; segmentation includes IPC and mask postprocessing",
    }
    return ExecutionResult(final_status, progress, error_message, profile)
