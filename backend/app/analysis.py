# 文件职责：管理分析运行、顺序采样、检查点、测量持久化与人工修订。计算规则位于 vision 包。
"""Stage-three asynchronous analysis runs, original evidence and review history.

The local queue shares one worker; checkpoint state is committed with each batch.
One batch can be prepared while the current sample is processed.
"""

from __future__ import annotations

import copy
import csv
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import logging
import math
import os
from pathlib import Path
import shutil
import tempfile
import threading
from time import perf_counter
from typing import Iterator
import uuid

import cv2
import numpy as np

from .db import now_iso
from .errors import AppError, bad_request, conflict, not_found
from .media import MediaService, ProbeError
from .project_store import ProjectContext
from .vision.baseline import BaselineAnalyzer, suggest_geometry
from .vision.config import AnalysisConfig, ReviewRequest
from .vision.events import BrightBlob, DROPLET_OBSERVATION_VERSION, DropletObserver
from .task_models import ProcessingOptions
from .vision.geometry import METRICS, apply_units, axial_position, derive_rates, metric_unit
from .vision.sam3 import Sam3Segmenter, configured_segmenter, release_idle_sam3
from .video_runtime import MemoryGuard, choose_decode_threads, open_capture, reduce_capture_threads

log = logging.getLogger(__name__)
_worker_slot = threading.Lock()
_managers_lock = threading.RLock()
_managers: dict[str, "AnalysisManager"] = {}


@dataclass
class FrameBatch:
    index: int
    sample: np.ndarray | None
    droplets: list[tuple[int, list[BrightBlob]]]
    dense_until: int


@dataclass(frozen=True)
class LiveAnalysis:
    run_id: str
    processed_frames: int
    progress: float
    phase: str
    remaining_seconds: int | None = None


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


# 提取分析所用原视频的身份快照。
# 后续恢复和人工修正用该快照判断原文件是否变化。
def source_identity(row: dict) -> dict:
    path = Path(row["file_path"])
    if not path.is_file():
        raise not_found("原视频文件不可访问，请先重新关联", "file_missing")
    stat = path.stat()
    return {"path": str(path.resolve()), "size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "width": row["width"], "height": row["height"], "fps": row["fps"]}


def source_matches(row: dict, source: dict) -> bool:
    try:
        return source_identity(row) == source
    except (OSError, AppError):
        return False


# 检查几何参数是否与原视频尺寸及时间范围一致。
# 所有点使用原始像素坐标，时间单位为秒。
def validate_config(row: dict, config: AnalysisConfig) -> None:
    if (config.width, config.height) != (row["width"], row["height"]):
        raise bad_request("几何配置尺寸与原视频不一致，请重新检查轴线、ROI 和标定", "geometry_mismatch")
    fps = row["fps"]
    if fps is None or not math.isfinite(fps) or fps <= 0 or not row["frame_count"]:
        raise bad_request("分析需要有效帧率和帧数，请先重新探测素材", "metadata_required")
    duration = row["frame_count"] / fps
    if config.start_s >= duration or config.end_s is not None and config.end_s > duration + 1/fps:
        raise bad_request("分析时间区间超出视频范围", "invalid_analysis_range")
    if config.ignition_time_s > duration:
        raise bad_request("点火时间超出视频范围", "invalid_ignition_time")


# 按原视频帧索引解码，供证据和测量共用。
# 读取完成或失败时都释放解码器。
def read_frame(row: dict, frame_index: int):
    if frame_index < 0 or frame_index >= (row["frame_count"] or 0):
        raise bad_request("帧索引超出视频范围", "invalid_frame")
    source_identity(row)
    capture = open_capture(row["file_path"])
    try:
        if not capture.isOpened():
            raise ProbeError("原视频无法解码")
        capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        ok, frame = capture.read()
        if not ok or frame is None:
            raise ProbeError(f"无法解码原视频第 {frame_index} 帧")
        if (frame.shape[1], frame.shape[0]) != (row["width"], row["height"]):
            raise bad_request("视频画面尺寸已变化，请重新探测素材", "geometry_mismatch")
        return frame
    except cv2.error as exc:
        raise ProbeError(f"原视频抽帧失败：{exc}") from exc
    finally:
        capture.release()


# 将秒数映射到合法的原视频帧索引，返回索引和解码图像。
def frame_at_time(row: dict, time_s: float) -> tuple[int, object]:
    fps = row["fps"] or 0
    if fps <= 0 or not row["frame_count"]:
        raise bad_request("原视频缺少有效帧率或帧数", "metadata_required")
    index = min(row["frame_count"] - 1, max(0, round(time_s * fps)))
    return index, read_frame(row, index)


def default_config(row: dict) -> AnalysisConfig:
    # Explicit initial geometry, not an automatic detection claim.
    w, h = row["width"], row["height"]
    if not w or not h:
        raise bad_request("请先重新探测视频尺寸", "metadata_required")
    return AnalysisConfig(width=w, height=h,
        axis_start={"x": w*.5, "y": h*.85}, axis_end={"x": w*.5, "y": h*.15},
        zero_point={"x": w*.5, "y": h*.85}, roi={"x": 0, "y": 0, "width": w, "height": h})


def config_payload(ctx: ProjectContext, media_id: str) -> dict:
    row = MediaService(ctx).get_row(media_id)
    saved = ctx.db.query_one("SELECT * FROM media_analysis_configs WHERE media_id = ?", (media_id,))
    return {"config": json.loads(saved["config_json"]) if saved else default_config(row).model_dump(),
            "saved": saved is not None,
            "source_matches": source_matches(row, json.loads(saved["source_json"])) if saved else True,
            "model": configured_segmenter().status()}


def save_config(ctx: ProjectContext, media_id: str, config: AnalysisConfig) -> dict:
    row = MediaService(ctx).get_row(media_id)
    validate_config(row, config)
    source = source_identity(row)
    ctx.db.execute("INSERT INTO media_analysis_configs(media_id,config_json,source_json,updated_at) VALUES(?,?,?,?) "
                   "ON CONFLICT(media_id) DO UPDATE SET config_json=excluded.config_json,source_json=excluded.source_json,updated_at=excluded.updated_at",
                   (media_id, dumps(config.model_dump()), dumps(source), now_iso()))
    return config_payload(ctx, media_id)


def save_sam3_prompt(ctx: ProjectContext, media_id: str, prompt: str) -> dict:
    row = MediaService(ctx).get_row(media_id)
    stamp = now_iso()
    # 单独写提示词，避免保存工作区还在编辑的几何参数或重置其原视频快照。
    with ctx.db.connect() as conn:
        updated = conn.execute(
            "UPDATE media_analysis_configs SET config_json=json_set(config_json,'$.sam3_prompt',?),updated_at=? WHERE media_id=?",
            (prompt, stamp, media_id),
        )
        if not updated.rowcount:
            config = default_config(row).model_copy(update={"sam3_prompt": prompt})
            conn.execute(
                "INSERT INTO media_analysis_configs(media_id,config_json,source_json,updated_at) VALUES(?,?,?,?)",
                (media_id, dumps(config.model_dump()), dumps(source_identity(row)), stamp),
            )
    return config_payload(ctx, media_id)


def suggest(ctx: ProjectContext, media_id: str, time_s: float) -> dict:
    row = MediaService(ctx).get_row(media_id)
    index, frame = frame_at_time(row, time_s)
    config, detected = suggest_geometry(frame)
    return {"config": config.model_dump(), "frame_index": index,
            "axis_detected": detected,
            "message": "边缘直线建议，必须检查是否为电缆并校正零点" if detected else "未检出可靠直线，已提供画面中央初始轴线，请手动调整"}


# 对单帧应用当前表单中的配置，用于调试标线和分割；结果不进入正式分析历史。
def preview(ctx: ProjectContext, media_id: str, config: AnalysisConfig, time_s: float) -> dict:
    row = MediaService(ctx).get_row(media_id)
    validate_config(row, config)
    index, frame = frame_at_time(row, time_s)
    _, reference = frame_at_time(row, config.start_s)
    segmenter = configured_segmenter()
    if not _worker_slot.acquire(blocking=False):
        raise conflict("本地视觉任务正在运行，请稍后预览", "analysis_busy")
    succeeded = False
    try:
        MemoryGuard().check()
        segmenter.load()
        result = BaselineAnalyzer(config, reference, segmenter).process(frame, index, row["fps"])
        succeeded = True
        return result
    finally:
        try:
            if isinstance(segmenter, Sam3Segmenter):
                segmenter.close(reuse=succeeded)
        finally:
            _worker_slot.release()


def analysis_manager(ctx: ProjectContext) -> "AnalysisManager":
    with _managers_lock:
        key = str(ctx.root.resolve())
        if key not in _managers:
            _managers[key] = AnalysisManager(ctx)
        return _managers[key]


def assert_media_idle(ctx: ProjectContext, media_id: str) -> None:
    from .events import assert_events_idle
    assert_events_idle(ctx, media_id)
    # Queued tasks freeze file identities; prevent destructive media changes.
    for task in ctx.db.query_all("SELECT payload_json FROM tasks WHERE status IN ('queued','running','cancelling','waiting') AND task_type IN ('analysis','events','cloud')"):
        payload = json.loads(task["payload_json"])
        if payload.get("draft_id"):
            draft = ctx.db.query_one("SELECT payload_json FROM cloud_drafts WHERE id=?", (payload["draft_id"],))
            if draft and any(image["media_id"] == media_id for image in json.loads(draft["payload_json"])["images"]):
                raise conflict("该素材有待完成的云端请求，请先在任务中心取消或等待完成", "analysis_busy")
        if payload.get("media_id") == media_id:
            raise conflict("该素材有未结束任务，请先在任务中心取消", "analysis_busy")
    with _managers_lock:
        manager = _managers.get(str(ctx.root.resolve()))
    if manager and manager.active_media == media_id and manager.thread and manager.thread.is_alive():
        raise conflict("该素材仍在分析，请先取消分析并等待停止后再更换或移除", "analysis_busy")


def _measurement_rows(run_id: str, frames: list[dict], source: str):
    for frame in frames:
        for metric in METRICS:
            # 历史记录可能缺少后来加入的指标。
            if metric not in frame["metrics"]:
                continue
            yield (str(uuid.uuid4()), run_id, metric, frame["time_s"], frame["frame_index"],
                   frame["metrics"][metric], metric_unit(metric, frame["unit"]), source, now_iso())


INSERT_MEASUREMENT = "INSERT INTO measurements(id,analysis_run_id,metric,time_s,frame_index,value,unit,source,created_at) VALUES(?,?,?,?,?,?,?,?,?)"


# 负责单项目的分析记录、工作线程和采样提交。
# 全局视觉工作槽由分析与事件任务共用。
class AnalysisManager:
    def __init__(self, ctx: ProjectContext):
        self.ctx = ctx
        self.lock = threading.RLock()
        self.thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.active_media: str | None = None
        self.active_run: str | None = None
        self.live: LiveAnalysis | None = None
        # The previous process cannot still own this process's worker slot.
        ctx.db.execute("UPDATE analysis_runs SET status='interrupted',error_message=?,finished_at=? "
                       "WHERE status IN ('running','pending','pausing','cancelling')",
                       ("上次进程中断；结果保留。可从有效检查点继续。", now_iso()))

    def _row(self, media_id: str, run_id: str) -> dict:
        row = self.ctx.db.query_one("SELECT * FROM analysis_runs WHERE id=? AND media_id=?", (run_id, media_id))
        if row is None:
            raise not_found("分析记录不存在", "analysis_not_found")
        return row

    def live_for(self, run_id: str | None) -> LiveAnalysis | None:
        snapshot = self.live
        return snapshot if snapshot and snapshot.run_id == run_id else None

    def public(self, row: dict, media: dict | None = None) -> dict:
        output = dict(row)
        config = json.loads(output.pop("config_json"))
        output["config"] = config["geometry"]
        if media is None:
            media = MediaService(self.ctx).get_row(row["media_id"])
        output["source_matches"] = source_matches(media, config["source"])
        output["pause_supported"] = True
        if row["status"] in ("paused", "interrupted", "cancelled", "failed"):
            checkpoint = self.ctx.db.query_one("SELECT 1 FROM analysis_checkpoints WHERE run_id=?", (row["id"],))
            task = self.ctx.db.query_one("SELECT status,error_message FROM tasks WHERE task_type='analysis' AND run_id=?", (row["id"],))
            output["resume_queued"] = bool(task and task["status"] == "queued")
            output["can_resume"] = bool(checkpoint and output["source_matches"] and not output["resume_queued"])
            if output["can_resume"] and output["error_message"] == "上次进程中断；结果保留。可在任务中心从有效检查点继续。":
                output["error_message"] = "上次进程中断，已保存的结果可以继续分析。"
            if task and task["status"] == "failed" and task["error_message"]:
                output["error_message"] = task["error_message"]
        output["mode"] = config.get("algorithm", {}).get("mode", "opencv_baseline")
        algorithm = config.get("algorithm", {})
        output["algorithm_name"] = algorithm.get("label") or ("SAM 3" if output["mode"] == "sam3_flame" else "OpenCV 基线")
        output["droplet_data_available"] = (row["status"] == "completed" and
                                            (config.get("droplet_observation_version") == DROPLET_OBSERVATION_VERSION
                                             or output["mode"] == "sam3_flame"))
        # 进度可以领先于检查点，曲线仍只读取可从数据库取回的采样。
        output["persisted_frames"] = row["processed_frames"]
        live = self.live_for(row["id"]) if row["status"] == "running" else None
        if live:
            output.update(processed_frames=live.processed_frames, progress=live.progress,
                          analysis_phase=live.phase, remaining_seconds=live.remaining_seconds)
        return output

    def runs(self, media_id: str) -> list[dict]:
        media = MediaService(self.ctx).get_row(media_id)
        # 与任务收尾使用同一把锁，避免界面显示完成时本地工作槽尚未释放。
        with self.lock:
            rows = self.ctx.db.query_all("SELECT * FROM analysis_runs WHERE media_id=? ORDER BY created_at DESC", (media_id,))
            return [self.public(row, media) for row in rows]

    def delete(self, media_id: str, run_id: str) -> dict:
        """删除一次运行的派生结果。文件先移入隔离目录，数据库失败时恢复。"""
        from .tasks import manager as task_manager

        with task_manager(self.ctx).lock:
            if not _worker_slot.acquire(blocking=False):
                raise conflict("请等待当前分析或事件检测结束后再删除", "analysis_busy")
            try:
                with self.lock:
                    row = self._row(media_id, run_id)
                    assert_media_idle(self.ctx, media_id)
                    self._delete_results(row)
            finally:
                _worker_slot.release()
        return {"ok": True}

    def _delete_results(self, row: dict) -> None:
        run_id = row["id"]
        root = self.ctx.root.resolve() / "analysis"
        directory = None
        if row["result_dir"]:
            directory = (self.ctx.root / row["result_dir"]).resolve()
            expected = root / row["media_id"] / run_id
            if directory != expected or directory.parent.parent != root:
                raise bad_request("分析结果目录不在预期位置，无法安全删除", "invalid_result_path")

        staging = None
        committed = False
        try:
            if directory is not None and directory.exists():
                try:
                    staging = Path(tempfile.mkdtemp(prefix=".deleted-run-", dir=root))
                    directory.rename(staging / "results")
                except OSError as exc:
                    raise conflict("分析结果文件正在使用或无法写入，请检查后重试", "analysis_files_busy") from exc
            with self.ctx.db.connect() as conn:
                # 在级联删除事件批次之前清理任务中心引用及其依赖。
                event_tasks = conn.execute(
                    """DELETE FROM tasks WHERE task_type='events' AND
                       (run_id IN (SELECT id FROM event_passes WHERE analysis_run_id=?)
                        OR json_extract(payload_json,'$.analysis_run_id')=?
                        OR json_extract(payload_json,'$.depends_on') IN
                            (SELECT id FROM tasks WHERE task_type='analysis' AND run_id=?))
                       RETURNING parent_task_id""",
                    (run_id, run_id, run_id),
                ).fetchall()
                analysis_tasks = conn.execute("DELETE FROM tasks WHERE task_type='analysis' AND run_id=? RETURNING parent_task_id",
                                              (run_id,)).fetchall()
                for parent_id in {task[0] for task in event_tasks + analysis_tasks if task[0]}:
                    conn.execute("DELETE FROM tasks WHERE id=? AND task_type='batch' AND NOT EXISTS "
                                 "(SELECT 1 FROM tasks WHERE parent_task_id=?)", (parent_id, parent_id))
                conn.execute("DELETE FROM analysis_runs WHERE id=?", (run_id,))
            committed = True
        except Exception:
            if staging is not None and (staging / "results").exists():
                (staging / "results").rename(directory)
            raise
        finally:
            # 仅清理本次创建的隔离目录。若回滚时恢复失败，保留文件便于恢复。
            if staging is not None and staging.resolve().parent == root:
                if committed or not (staging / "results").exists():
                    try:
                        shutil.rmtree(staging)
                    except OSError:
                        log.warning("Could not clean up staged analysis results at %s", staging, exc_info=True)

    # 冻结视频身份和分析配置后创建运行记录。
    # 后续修改表单只会影响下一次分析。
    def start(self, media_id: str, config: AnalysisConfig, options: ProcessingOptions | None = None, task_id: str | None = None, algorithm_version: str | None = None) -> dict:
        row = MediaService(self.ctx).get_row(media_id)
        validate_config(row, config)
        source = source_identity(row)
        if not _worker_slot.acquire(blocking=False):
            raise conflict("已有本地视觉分析正在运行，请等待完成或取消后再开始", "analysis_busy")
        try:
            with self.lock:
                run_id = str(uuid.uuid4())
                relative = str(Path("analysis") / media_id / run_id)
                analysis_root = (self.ctx.root / "analysis").resolve()
                media_root = (analysis_root / media_id).resolve()
                if media_root.parent != analysis_root:
                    raise bad_request("素材 ID 包含非法路径", "invalid_media_id")
                directory = media_root / run_id
                directory.mkdir(parents=True, exist_ok=False)
                segmenter = configured_segmenter(algorithm_version)
                algorithm = segmenter.status()
                if algorithm_version is not None and algorithm["version"] != algorithm_version:
                    raise conflict("排队模型版本已变化，请重新创建任务", "algorithm_changed")
                if algorithm["mode"] == "sam3_flame" and not algorithm.get("fixed_parameters"):
                    algorithm.update(prompt=config.sam3_prompt, threshold=config.sam3_score_threshold,
                                     mask_threshold=config.sam3_mask_threshold)
                payload = {"processing": (options or ProcessingOptions()).model_dump(), "geometry": config.model_dump(), "source": source,
                           "algorithm": algorithm, "coordinate_system": "original_pixels_x_right_y_down",
                           "sampling_grid": "nearest_frame", "droplet_observation_version": DROPLET_OBSERVATION_VERSION}
                (directory / "config.json").write_text(dumps(payload), encoding="utf-8")
                stamp = now_iso()
                self.ctx.db.execute("INSERT INTO analysis_runs(id,media_id,status,algo_version,config_json,result_dir,started_at,created_at) "
                                    "VALUES(?,?,'running',?,?,?,?,?)",
                                    (run_id, media_id, algorithm["version"], dumps(payload), relative, stamp, stamp))
                from .tasks import record
                if task_id is None:
                    record(self.ctx, "analysis", {"media_id": media_id, "config": config.model_dump(), "source": source, "options": (options or ProcessingOptions()).model_dump()}, status="running", run_id=run_id)
                self.cancel_event = threading.Event()
                self.active_media, self.active_run = media_id, run_id
                self.thread = threading.Thread(target=self._run, args=(run_id, row, config, source, directory, options or ProcessingOptions(), segmenter), daemon=True,
                                               name=f"analysis-{run_id[:8]}")
                self.thread.start()
        except Exception:
            _worker_slot.release()
            raise
        return self.public(self._row(media_id, run_id))

    # 沿用旧运行的配置和已提交检查点。
    # 恢复游标、上一采样和候选状态，保持时序计算连续。
    def resume(self, media_id: str, run_id: str) -> dict:
        with self.lock:
            run = self._row(media_id, run_id)
            if run["status"] not in ("paused", "interrupted", "cancelled", "failed"):
                raise conflict("该分析当前不能恢复", "invalid_resume")
            payload = json.loads(run["config_json"])
            row = MediaService(self.ctx).get_row(media_id)
            if not source_matches(row, payload["source"]):
                raise conflict("原视频已变化，不能继续旧分析", "source_changed")
            segmenter = configured_segmenter(run["algo_version"])
            algorithm = segmenter.status()
            if run["algo_version"] != algorithm["version"]:
                raise conflict("算法版本已变化，请新建分析", "algorithm_changed")
            config = AnalysisConfig.model_validate(payload["geometry"])
            blue_method = algorithm.get("blue_flame_method")
            if (config.detect_blue_flame and blue_method
                    and payload.get("algorithm", {}).get("blue_flame_method") != blue_method):
                raise conflict("蓝焰识别方式已更新，请新建分析", "algorithm_changed")
            saved = self.ctx.db.query_one("SELECT state_json FROM analysis_checkpoints WHERE run_id=?", (run_id,))
            if not saved:
                raise conflict("没有有效检查点，请新建分析", "checkpoint_missing")
            directory = (self.ctx.root / run["result_dir"]).resolve()
            if not directory.is_relative_to((self.ctx.root / "analysis").resolve()):
                raise bad_request("分析路径无效")
            if not _worker_slot.acquire(blocking=False):
                raise conflict("本地分析繁忙", "analysis_busy")
            try:
                self.cancel_event = threading.Event()
                self.active_media, self.active_run = media_id, run_id
                self.ctx.db.execute("UPDATE analysis_runs SET status='running',error_message=NULL,finished_at=NULL WHERE id=?", (run_id,))
                self.thread = threading.Thread(target=self._run, args=(run_id, row, config,
                    payload["source"], directory, ProcessingOptions.model_validate(payload.get("processing", {})), segmenter, json.loads(saved["state_json"])),
                    kwargs={"nearest_frame": payload.get("sampling_grid") == "nearest_frame",
                            "observe_droplets": payload.get("droplet_observation_version") == DROPLET_OBSERVATION_VERSION}, daemon=True)
                self.thread.start()
            except Exception:
                _worker_slot.release()
                raise
        return self.public(self._row(media_id, run_id))

    # 请求工作线程协作停止。
    # 终止状态由线程完成提交和资源释放后写入。
    def pause(self, media_id: str, run_id: str) -> dict:
        with self.lock:
            row = self._row(media_id, run_id)
            if row["status"] == "pausing":
                return self.public(row)
            if row["status"] != "running" or self.active_run != run_id:
                raise conflict("只有正在运行的分析可以暂停", "invalid_pause")
            with self.ctx.db.connect() as conn:
                conn.execute("UPDATE analysis_runs SET status='pausing' WHERE id=?", (run_id,))
                conn.execute("UPDATE tasks SET status='pausing',current_stage='正在保存检查点' "
                             "WHERE task_type='analysis' AND run_id=?", (run_id,))
            self.cancel_event.set()
            return self.public(self._row(media_id, run_id))

    def cancel(self, media_id: str, run_id: str) -> dict:
        with self.lock:
            row = self._row(media_id, run_id)
            if row["status"] == "paused":
                with self.ctx.db.connect() as conn:
                    stamp = now_iso()
                    conn.execute("UPDATE analysis_runs SET status='cancelled',finished_at=? WHERE id=?", (stamp, run_id))
                    conn.execute("UPDATE tasks SET status='cancelled',current_stage='已取消',finished_at=? "
                                 "WHERE task_type='analysis' AND run_id=?", (stamp, run_id))
            elif row["status"] in ("running", "cancelling") and self.active_run == run_id:
                self.cancel_event.set()
                self.ctx.db.execute("UPDATE analysis_runs SET status='cancelling' WHERE id=? AND status='running'", (run_id,))
            return self.public(self._row(media_id, run_id))

    # 在同一数据库事务内写入采样、测量、进度和检查点。
    # 提交后才清空内存批次，避免进度领先于数据。
    def _flush(self, run_id: str, batch: list[dict], droplet_batch: list[tuple[int, list[BrightBlob]]],
               progress: float, state: dict):
        with self.ctx.db.connect() as conn:
            conn.executemany("INSERT INTO analysis_frames(run_id,frame_index,time_s,ai_json) VALUES(?,?,?,?)",
                             [(run_id, f["frame_index"], f["time_s"], dumps(f)) for f in batch])
            conn.executemany(INSERT_MEASUREMENT, _measurement_rows(run_id, batch, "ai"))
            conn.executemany("INSERT INTO droplet_observations(run_id,frame_index,blobs_json) VALUES(?,?,?)",
                             ((run_id, index, dumps(blobs)) for index, blobs in droplet_batch))
            conn.execute("UPDATE analysis_runs SET progress=?,processed_frames=processed_frames+? WHERE id=?", (progress, len(batch), run_id))
            conn.execute("INSERT INTO analysis_checkpoints(run_id,state_json,updated_at) VALUES(?,?,?) ON CONFLICT(run_id) DO UPDATE SET state_json=excluded.state_json,updated_at=excluded.updated_at", (run_id, dumps(state), now_iso()))
        batch.clear()
        droplet_batch.clear()

    # 顺序解码，遇到采样帧或达到小批次上限便交给测量线程。
    # 每批至多持有一张原图，未采样帧只传递亮斑坐标。
    def _prepare_frames(self, row: dict, config: AnalysisConfig, options: ProcessingOptions,
                        span: range, state: dict, memory: MemoryGuard, stop_reading: threading.Event,
                        *, nearest_frame: bool, observe_droplets: bool, profile: dict | None = None) -> Iterator[FrameBatch]:
        profile = profile if profile is not None else {}
        def add(name, elapsed):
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
        decode_threads = choose_decode_threads(config.width, config.height)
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
                if self.cancel_event.is_set() or stop_reading.is_set():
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

    # 视频读取与采样测量重叠执行。检查点只提交已完成测量和亮斑处理的区间。
    def _run(self, run_id: str, row: dict, config: AnalysisConfig, source: dict, directory: Path,
             options: ProcessingOptions, segmenter, saved: dict | None = None, *,
             nearest_frame: bool = True, observe_droplets: bool = True):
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
                self._flush(*args)
            finally:
                flush_seconds += perf_counter()-started
        try:
            saved_samples = self._row(row["id"], run_id)["processed_frames"] if saved else 0
            self.live = LiveAnalysis(run_id, saved_samples, min(progress, .999), "loading")
            memory = MemoryGuard()
            memory.check()
            segmenter.load()
            if isinstance(segmenter, Sam3Segmenter):
                # 模型版本仍按入队时冻结；设备在子进程加载后才确定，单独记录。
                record = self._row(row["id"], run_id)
                payload = json.loads(record["config_json"])
                payload["execution"] = segmenter.runtime_status()
                (directory / "config.json").write_text(dumps(payload), encoding="utf-8")
                self.ctx.db.execute("UPDATE analysis_runs SET config_json=? WHERE id=?", (dumps(payload), run_id))
            load_seconds = perf_counter()-started_at
            fps = row["fps"]
            start = round(config.start_s * fps)
            stop = min(row["frame_count"], math.ceil((config.end_s or row["frame_count"] / fps) * fps))
            if start >= stop:
                raise bad_request("分析区间内没有可采样帧", "invalid_analysis_range")
            self.live = LiveAnalysis(run_id, saved_samples, min(progress, .999), "processing")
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
                    with self.ctx.db.connect() as conn:
                        for record in conn.execute("SELECT ai_json FROM analysis_frames WHERE run_id=? ORDER BY frame_index", (run_id,)):
                            evidence.write(record[0] + "\n")
                checkpoint_index = state["next_index"]
                stop_reading = threading.Event()
                frames = self._prepare_frames(row, config, options, range(start, stop), state, memory, stop_reading,
                                              nearest_frame=nearest_frame, observe_droplets=observe_droplets, profile=producer_profile)
                with ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis-decode") as reader:
                    pending = reader.submit(next, frames, None)
                    try:
                        while not self.cancel_event.is_set():
                            wait_started = perf_counter()
                            prepared = pending.result()
                            wait_seconds += perf_counter()-wait_started
                            if prepared is None or self.cancel_event.is_set():
                                break
                            pending = reader.submit(next, frames, None)
                            if prepared.sample is not None:
                                measurement_started = perf_counter()
                                if analyzer is None:
                                    # 新分析复用首个采样作为参考。续跑才单独读取起始参考帧。
                                    analyzer = BaselineAnalyzer(config, prepared.sample, segmenter)
                                result = analyzer.process(prepared.sample, prepared.index, fps)
                                derive_rates([previous, result] if previous else [result], config)
                                evidence.write(dumps(result) + "\n")
                                batch.append(result)
                                previous = copy.deepcopy(result)
                                segmentation_seconds += result["elapsed_ms"] / 1000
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
                            self.live = LiveAnalysis(run_id, saved_samples+sample_count, min(progress, .999),
                                                     "processing", remaining)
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
            self.live = LiveAnalysis(run_id, saved_samples+sample_count, min(progress, .999), "finalizing")
            flush(run_id, batch, droplet_batch, progress, state)
            if not source_matches(row, source):
                raise ProbeError("原视频在分析期间发生变化，已停止")
            csv_started = perf_counter()
            self._write_csv(row["id"], run_id)
            csv_seconds = perf_counter()-csv_started
            final_status = "cancelled" if self.cancel_event.is_set() else "completed"
        except Exception as exc:
            log.exception("analysis failed for run %s", run_id)
            error_message = str(exc)
            try:
                if state is not None:
                    flush(run_id, batch, droplet_batch, progress, state)
            except Exception:
                log.exception("could not persist analysis failure")
        finally:
            if isinstance(segmenter, Sam3Segmenter):
                try:
                    segmenter.close(reuse=final_status in ("completed", "cancelled"))
                except OSError:
                    log.exception("could not release SAM 3 worker")
            log.info("Analysis %s %s: %.2fs total, model startup %.2fs, frame wait %.2fs, "
                     "%d samples in %.2fs (segmentation %.2fs)", run_id, final_status, perf_counter()-started_at,
                     load_seconds, wait_seconds, sample_count, measurement_seconds, segmentation_seconds)
            # 解码/亮斑线程与分割线程重叠执行，各阶段耗时不能简单相加。
            profile = dict(wall_seconds=perf_counter()-started_at, model_startup_seconds=load_seconds,
                           main_thread_frame_wait_seconds=wait_seconds, sample_count=sample_count,
                           segmentation_pipeline_seconds=segmentation_seconds,
                           measurement_and_staging_seconds=max(0, measurement_seconds-segmentation_seconds),
                           database_checkpoint_seconds=flush_seconds, final_csv_seconds=csv_seconds,
                           producer=producer_profile, status=final_status,
                           timing_note="producer overlaps segmentation; segmentation includes IPC and mask postprocessing")
            try:
                (directory / "performance.json").write_text(dumps(profile), encoding="utf-8")
                log.info("Analysis performance %s: %s", run_id, dumps(profile))
            except OSError:
                log.warning("无法写入分析性能记录 %s", run_id)
            with self.lock:
                try:
                    # A cooperative stop requested by pause is only committed as
                    # paused after the final checkpoint flush above.  A regular
                    # cancel remains cancelled; failures always stay failed.
                    if final_status != "failed":
                        requested = self._row(row["id"], run_id)["status"]
                        if requested == "pausing":
                            final_status = "paused"
                        elif requested == "cancelling":
                            final_status = "cancelled"
                    result = (final_status, 1 if final_status == "completed" else progress, error_message,
                              None if final_status == "paused" else now_iso(), run_id)
                    with self.ctx.db.connect() as conn:
                        conn.execute("UPDATE analysis_runs SET status=?,progress=?,error_message=?,finished_at=? WHERE id=?", result)
                        conn.execute("UPDATE tasks SET status=?,progress=?,error_message=?,finished_at=? WHERE task_type='analysis' AND run_id=?", result)
                        if final_status == "paused":
                            conn.execute("UPDATE tasks SET current_stage='检查点已保存' WHERE task_type='analysis' AND run_id=?", (run_id,))
                finally:
                    self.live = None
                    _worker_slot.release()

    # 读取指定运行的采样窗口，时间单位为秒。
    # 每帧同时提供可显示的最终值和可追溯的原始值。
    def frames(self, media_id: str, run_id: str, start_s: float = 0, end_s: float | None = None,
               limit: int | None = None, *, overview: bool = False) -> list[dict]:
        row = self._row(media_id, run_id)
        config = AnalysisConfig.model_validate(json.loads(row["config_json"])["geometry"])
        end = end_s if end_s is not None else 1e20
        if overview and limit is not None and limit > 1:
            return self._overview_frames(run_id, config, start_s, end, limit)
        records = self.ctx.db.query_all("SELECT * FROM analysis_frames WHERE run_id=? AND time_s>=? AND time_s<=? ORDER BY frame_index LIMIT ?", (run_id, start_s, end, limit if limit is not None else -1))
        previous = self.ctx.db.query_one("SELECT * FROM analysis_frames WHERE run_id=? AND time_s<? ORDER BY frame_index DESC LIMIT 1", (run_id, start_s))
        if previous:
            records.insert(0, previous)
        effective = [self._effective_frame(record) for record in records]
        derived = derive_rates(effective, config)
        return derived[1:] if previous else derived

    @staticmethod
    def _effective_frame(record: dict) -> dict:
        raw = json.loads(record["ai_json"])
        final = json.loads(record["final_json"]) if record["final_json"] else copy.deepcopy(raw)
        final["original"] = raw
        final["reviewed"] = record["final_json"] is not None
        return final

    def _overview_frames(self, run_id: str, config: AnalysisConfig, start: float, end: float, limit: int) -> list[dict]:
        # 从可见区间均匀选取采样序号，保留首尾。速率始终使用紧邻原始采样，避免缩放改变数值。
        records = self.ctx.db.query_all("""
            WITH ranked AS (
                SELECT frame_index,
                       ROW_NUMBER() OVER (ORDER BY frame_index) AS position,
                       COUNT(*) OVER () AS total,
                       LAG(frame_index) OVER (ORDER BY frame_index) AS previous_index
                FROM analysis_frames WHERE run_id=:run AND time_s BETWEEN :start AND :end
            )
            SELECT current.ai_json, current.final_json, COALESCE(prior.final_json, prior.ai_json) AS previous_json
            FROM ranked JOIN analysis_frames current USING (frame_index)
            LEFT JOIN analysis_frames prior ON prior.run_id=:run AND prior.frame_index=COALESCE(
                ranked.previous_index,
                (SELECT frame_index FROM analysis_frames WHERE run_id=:run AND time_s<:start
                 ORDER BY time_s DESC LIMIT 1))
            WHERE current.run_id=:run AND (total<=:limit OR position=1 OR
                (position-1)*(:limit-1)/(total-1) > (position-2)*(:limit-1)/(total-1))
            ORDER BY current.frame_index
        """, {"run": run_id, "start": start, "end": end, "limit": limit})
        frames = []
        for record in records:
            frame = self._effective_frame(record)
            before = json.loads(record["previous_json"]) if record["previous_json"] else None
            derive_rates([before, frame] if before else [frame], config)
            frames.append(frame)
        return frames

    # 应用单帧人工修正并写入审计。
    # 以运行冻结的几何与标定重新推导相关测量，保留原始算法证据。
    def review(self, media_id: str, run_id: str, frame_index: int, request: ReviewRequest) -> dict:
        with self.lock:
            row = self._row(media_id, run_id)
            if row["status"] != "completed":
                raise conflict("请等待分析完成后再修正前锋", "analysis_not_completed")
            if not self.public(row)["source_matches"]:
                raise conflict("原视频已变化，不能将旧分析修正应用到当前视频", "source_changed")
            config = AnalysisConfig.model_validate(json.loads(row["config_json"])["geometry"])
            if request.point and not (0 <= request.point.x < config.width and 0 <= request.point.y < config.height):
                raise bad_request("修正位置超出原视频范围", "invalid_point")
            frames = self.frames(media_id, run_id)
            before = next((frame for frame in frames if frame["frame_index"] == frame_index), None)
            if before is None:
                raise not_found("该采样帧不存在，请先选择曲线上的采样点", "analysis_frame_missing")
            after = copy.deepcopy(before)
            after.pop("original", None)
            after["reviewed"] = True
            target = after[request.target]
            target["status"] = request.status
            target["point"] = [request.point.x, request.point.y] if request.status == "manual" and request.point else None
            if target["point"] is not None:
                after["metrics_px"][f"{request.target}_axial_distance"] = axial_position(target["point"], config)
            else:
                for key in METRICS:
                    if key.startswith(request.target) and key in after["metrics_px"]:
                        after["metrics_px"][key] = None
            apply_units(after, config)
            with self.ctx.db.connect() as conn:
                conn.execute("UPDATE analysis_frames SET final_json=? WHERE run_id=? AND frame_index=?", (dumps(after), run_id, frame_index))
                conn.execute("INSERT INTO measurement_reviews(id,run_id,frame_index,before_json,after_json,note,created_at) VALUES(?,?,?,?,?,?,?)",
                             (str(uuid.uuid4()), run_id, frame_index, dumps(before), dumps(after), request.note, now_iso()))
                for index, frame in enumerate(frames):
                    if frame["frame_index"] == frame_index:
                        frames[index] = after
                derive_rates(frames, config)
                conn.execute("DELETE FROM measurements WHERE analysis_run_id=? AND source='final'", (run_id,))
                conn.executemany(INSERT_MEASUREMENT, _measurement_rows(run_id, frames, "final"))
            self._write_csv(media_id, run_id)
            return {"frame": next(frame for frame in frames if frame["frame_index"] == frame_index),
                    "review_count": self.ctx.db.scalar("SELECT COUNT(*) FROM measurement_reviews WHERE run_id=?", (run_id,))}

    # 将持久化的测量结果按游标写出，供项目内结果查阅。
    # 数据库仍是人工复核与历史追溯的来源。
    def _write_csv(self, media_id: str, run_id: str):
        row = self._row(media_id, run_id)
        root = (self.ctx.root / "analysis").resolve()
        directory = (self.ctx.root / row["result_dir"]).resolve()
        if not directory.is_relative_to(root):
            raise bad_request("分析结果路径无效", "invalid_result_path")
        fd, name = tempfile.mkstemp(dir=directory, prefix=".measurements-", suffix=".csv")
        try:
            with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["frame_index", "time_s", "relative_time_s", "source", "metric", "value", "unit", "status"])
                config = AnalysisConfig.model_validate(json.loads(row["config_json"])["geometry"])
                previous = None
                with self.ctx.db.connect() as conn:
                    for record in conn.execute("SELECT ai_json,final_json FROM analysis_frames WHERE run_id=? ORDER BY frame_index", (run_id,)):
                        raw = json.loads(record["ai_json"])
                        final = json.loads(record["final_json"]) if record["final_json"] else copy.deepcopy(raw)
                        derive_rates([previous, final] if previous else [final], config)
                        for source, sample in (("ai", raw), ("final", final)):
                            for metric in METRICS:
                                if metric not in sample["metrics"]:
                                    continue
                                target = "pyrolysis" if metric.startswith("pyrolysis") else "flame"
                                writer.writerow([sample["frame_index"], sample["time_s"], sample["relative_time_s"], source,
                                                 metric, sample["metrics"][metric], metric_unit(metric, sample["unit"]), sample[target]["status"]])
                        previous = final
            os.replace(name, directory / "measurements.csv")
        finally:
            Path(name).unlink(missing_ok=True)


def shutdown_analysis() -> None:
    """Graceful shutdown keeps partial results and requests worker cancellation."""
    with _managers_lock:
        managers = list(_managers.values())
    for manager in managers:
        manager.cancel_event.set()
    for manager in managers:
        if manager.thread and manager.thread.is_alive():
            manager.thread.join(timeout=5)
    release_idle_sam3()
