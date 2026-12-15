# 文件职责：管理分析运行、顺序采样、检查点、测量持久化与人工修订。计算规则位于 vision 包。
"""Stage-three asynchronous analysis runs, original evidence and review history.

The local queue shares one worker; checkpoint state is committed with each batch.
One batch can be prepared while the current sample is processed.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import shutil
import tempfile
import threading
import uuid

from .results import read_frames
from ..db import now_iso
from ..json_utils import dumps
from ..errors import bad_request, conflict, not_found
from ..media import MediaService
from ..project_store import ProjectContext
from ..vision.config import AnalysisConfig, ReviewRequest
from ..vision.events import DROPLET_OBSERVATION_VERSION
from ..tasks.models import ProcessingOptions
from ..vision.sam3 import configured_segmenter, release_idle_sam3
from ..runtime.worker_slot import worker_slot
from ..video.source import source_identity, source_matches
from .config import validate_config
from .execution import ExecutionResult, LiveAnalysis, execute
from .reporting import write_performance
from .review import apply_review
from ..tasks.records import finish_linked_run, link_running, record

log = logging.getLogger(__name__)
_managers_lock = threading.RLock()
_managers: dict[str, "AnalysisManager"] = {}




def analysis_manager(ctx: ProjectContext) -> "AnalysisManager":
    with _managers_lock:
        key = str(ctx.root.resolve())
        if key not in _managers:
            _managers[key] = AnalysisManager(ctx)
        return _managers[key]


def live_analysis(ctx: ProjectContext, run_id: str | None) -> LiveAnalysis | None:
    with _managers_lock:
        active = _managers.get(str(ctx.root.resolve()))
    return active.live_for(run_id) if active else None


def assert_media_idle(ctx: ProjectContext, media_id: str) -> None:
    from ..events import assert_events_idle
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
            # “可恢复”不仅取决于有检查点，还要求原视频没变且没有同一运行已排队的恢复任务。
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
        output["has_frame_droplet_observations"] = config.get("droplet_observation_version") == DROPLET_OBSERVATION_VERSION
        output["droplet_data_available"] = (row["status"] == "completed" and
                                            (output["has_frame_droplet_observations"] or output["mode"] == "sam3_flame"))
        # 进度可以领先于检查点，曲线仍只读取可从数据库取回的采样。
        output["persisted_frames"] = row["processed_frames"]
        # 运行中的响应可叠加内存进度用于实时 UI；已持久化帧数仍保留为可安全读取的边界。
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
        if not worker_slot.acquire(blocking=False):
            raise conflict("请等待当前分析或事件检测结束后再删除", "analysis_busy")
        try:
            with self.lock:
                row = self._row(media_id, run_id)
                assert_media_idle(self.ctx, media_id)
                self._delete_results(row)
        finally:
            worker_slot.release()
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
        # 将文件身份写入运行配置，分析结束/恢复时可发现视频被替换或元数据发生变化。
        source = source_identity(row)
        if not worker_slot.acquire(blocking=False):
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
                # 批处理在入队时冻结算法版本；版本变化意味着实际算法已不同，不能静默执行旧任务。
                if algorithm_version is not None and algorithm["version"] != algorithm_version:
                    raise conflict("排队模型版本已变化，请重新创建任务", "algorithm_changed")
                if algorithm["mode"] == "sam3_flame" and not algorithm.get("fixed_parameters"):
                    algorithm.update(prompt=config.sam3_prompt, threshold=config.sam3_score_threshold,
                                     mask_threshold=config.sam3_mask_threshold)
                payload = {"processing": (options or ProcessingOptions()).model_dump(), "geometry": config.model_dump(), "source": source,
                           "algorithm": algorithm, "coordinate_system": "original_pixels_x_right_y_down",
                           "sampling_grid": "nearest_frame"}
                if config.observe_droplets:
                    payload["droplet_observation_version"] = DROPLET_OBSERVATION_VERSION
                (directory / "config.json").write_text(dumps(payload), encoding="utf-8")
                stamp = now_iso()
                with self.ctx.db.connect() as conn:
                    conn.execute("INSERT INTO analysis_runs(id,media_id,status,algo_version,config_json,result_dir,started_at,created_at) "
                                 "VALUES(?,?,'running',?,?,?,?,?)",
                                 (run_id, media_id, algorithm["version"], dumps(payload), relative, stamp, stamp))
                    if task_id is None:
                        record(self.ctx, "analysis", {"media_id": media_id, "config": payload["geometry"],
                               "source": source, "options": payload["processing"]}, status="running",
                               run_id=run_id, connection=conn)
                    else:
                        link_running(conn, task_id, run_id)
                self.cancel_event = threading.Event()
                self.active_media, self.active_run = media_id, run_id
                self.thread = threading.Thread(target=self._run, args=(run_id, row, config, source, directory, options or ProcessingOptions(), segmenter),
                                               kwargs={"observe_droplets": config.observe_droplets}, daemon=True,
                                               name=f"analysis-{run_id[:8]}")
                self.thread.start()
        except Exception:
            worker_slot.release()
            raise
        return self.public(self._row(media_id, run_id))

    # 沿用旧运行的配置和已提交检查点。
    # 恢复游标、上一采样和候选状态，保持时序计算连续。
    def resume(self, media_id: str, run_id: str, *, task_id: str | None = None) -> dict:
        with self.lock:
            run = self._row(media_id, run_id)
            if run["status"] not in ("paused", "interrupted", "cancelled", "failed"):
                raise conflict("该分析当前不能恢复", "invalid_resume")
            payload = json.loads(run["config_json"])
            row = MediaService(self.ctx).get_row(media_id)
            # 续跑必须与原任务使用同一来源、算法和检查点，否则已有帧的时间/测量含义无法保证一致。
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
            if not worker_slot.acquire(blocking=False):
                raise conflict("本地分析繁忙", "analysis_busy")
            try:
                self.cancel_event = threading.Event()
                self.active_media, self.active_run = media_id, run_id
                with self.ctx.db.connect() as conn:
                    conn.execute("UPDATE analysis_runs SET status='running',error_message=NULL,finished_at=NULL WHERE id=?", (run_id,))
                    if task_id is not None:
                        link_running(conn, task_id, run_id)
                    else:
                        finish_linked_run(conn, "analysis", run_id, "running", None, None, stage="分段分析")
                self.thread = threading.Thread(target=self._run, args=(run_id, row, config,
                    payload["source"], directory, ProcessingOptions.model_validate(payload.get("processing", {})), segmenter, json.loads(saved["state_json"])),
                    kwargs={"nearest_frame": payload.get("sampling_grid") == "nearest_frame",
                            "observe_droplets": payload.get("droplet_observation_version") == DROPLET_OBSERVATION_VERSION}, daemon=True)
                self.thread.start()
            except Exception:
                worker_slot.release()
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
                finish_linked_run(conn, "analysis", run_id, "pausing", None, None, stage="正在保存检查点")
            self.cancel_event.set()
            return self.public(self._row(media_id, run_id))

    def cancel(self, media_id: str, run_id: str) -> dict:
        with self.lock:
            row = self._row(media_id, run_id)
            if row["status"] == "paused":
                with self.ctx.db.connect() as conn:
                    stamp = now_iso()
                    conn.execute("UPDATE analysis_runs SET status='cancelled',finished_at=? WHERE id=?", (stamp, run_id))
                    finish_linked_run(conn, "analysis", run_id, "cancelled", None, stamp, stage="已取消")
            elif row["status"] in ("running", "cancelling") and self.active_run == run_id:
                self.cancel_event.set()
                with self.ctx.db.connect() as conn:
                    changed = conn.execute("UPDATE analysis_runs SET status='cancelling' WHERE id=? AND status='running'", (run_id,))
                    if changed.rowcount:
                        finish_linked_run(conn, "analysis", run_id, "cancelling", None, None)
            return self.public(self._row(media_id, run_id))

    def _publish_live(self, snapshot: LiveAnalysis) -> None:
        self.live = snapshot

    def _run(self, run_id: str, row: dict, config: AnalysisConfig, source: dict, directory: Path,
             options: ProcessingOptions, segmenter, saved: dict | None = None, *,
             nearest_frame: bool = True, observe_droplets: bool):
        result = None
        try:
            try:
                run = self._row(row["id"], run_id)
                result = execute(
                    self.ctx.db, self.ctx.root, run, row, config, source, directory, options, segmenter, saved,
                    cancel_event=self.cancel_event, publish=self._publish_live,
                    nearest_frame=nearest_frame, observe_droplets=observe_droplets,
                )
            except Exception as exc:
                log.exception("Analysis worker could not finish %s", run_id)
                progress = float(saved.get("progress", 0)) if saved else 0.0
                result = ExecutionResult("failed", progress, str(exc), {})
        finally:
            with self.lock:
                try:
                    if result is not None:
                        self._finish_run(row["id"], run_id, directory, result)
                finally:
                    self.live = None
                    worker_slot.release()

    def _finish_run(self, media_id: str, run_id: str, directory: Path, result: ExecutionResult) -> None:
        status = result.status
        if status != "failed":
            requested = self._row(media_id, run_id)["status"]
            if requested == "pausing":
                status = "paused"
            elif requested == "cancelling":
                status = "cancelled"
        write_performance(directory, run_id, result.profile, status)
        stamp = None if status == "paused" else now_iso()
        progress = 1 if status == "completed" else result.progress
        with self.ctx.db.connect() as conn:
            conn.execute(
                "UPDATE analysis_runs SET status=?,progress=?,error_message=?,finished_at=? WHERE id=?",
                (status, progress, result.error, stamp, run_id),
            )
            finish_linked_run(conn, "analysis", run_id, status, result.error, stamp, progress=progress,
                              stage="检查点已保存" if status == "paused" else None)

    def frames(self, media_id: str, run_id: str, start_s: float = 0, end_s: float | None = None,
               limit: int | None = None, *, overview: bool = False) -> list[dict]:
        return read_frames(self.ctx.db, self._row(media_id, run_id), start_s, end_s, limit, overview=overview)

    # 应用单帧人工修正并写入审计。
    # 以运行冻结的几何与标定重新推导相关测量，保留原始算法证据。
    def review(self, media_id: str, run_id: str, frame_index: int, request: ReviewRequest) -> dict:
        with self.lock:
            row = self._row(media_id, run_id)
            if row["status"] != "completed":
                raise conflict("请等待分析完成后再修正前锋", "analysis_not_completed")
            if not self.public(row)["source_matches"]:
                raise conflict("原视频已变化，不能将旧分析修正应用到当前视频", "source_changed")
            return apply_review(self.ctx, row, frame_index, request)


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
