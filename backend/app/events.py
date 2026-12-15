# 文件职责：协调检测批次、候选证据与人工复核记录。检测规则本身位于 vision/events.py。
"""本地事件检测批次、候选证据和追加式人工复核历史。"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from time import monotonic
from typing import Literal

import cv2
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .analysis import analysis_manager
from .json_utils import dumps
from .runtime.worker_slot import worker_slot
from .tasks.records import finish_linked_run, link_running, record
from .video.frame_reader import read_frame
from .video.source import source_matches
from .db import now_iso
from .errors import AppError, bad_request, conflict, not_found
from .media import MediaService, ProbeError
from .project_store import ProjectContext
from .vision.config import AnalysisConfig
from .vision.events import (BrightBlob, ContourDropletObserver, DROPLET_OBSERVATION_VERSION, DropletTracker,
                            EventRules, EventType, IMPORTANT, detect_events, droplet_events, exclude_inside_main_flame)
from .runtime.video_runtime import MemoryGuard

log = logging.getLogger(__name__)
_lock = threading.RLock()
_managers: dict[str, "EventManager"] = {}
FINAL_FIELDS = ("review_status", "final_type", "final_start_s", "final_end_s", "note")


class EventEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: int = Field(ge=0)
    action: Literal["edit", "confirm", "reject", "undo"]
    final_type: EventType | None = None
    final_start_s: float | None = Field(default=None, ge=0)
    final_end_s: float | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def valid_action(self):
        if self.action == "undo" and self.model_fields_set - {"version", "action"}:
            raise ValueError("撤销不能同时修改字段")
        for field in self.model_fields_set - {"version", "action"}:
            if getattr(self, field) is None:
                raise ValueError("复核字段不能设为空值")
        return self


class BatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=100)
    version: int = Field(ge=0)


class BatchReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["confirm", "reject"]
    items: list[BatchItem] = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=2000)


def event_manager(ctx: ProjectContext) -> "EventManager":
    with _lock:
        key = str(ctx.root.resolve())
        if key not in _managers:
            _managers[key] = EventManager(ctx)
        return _managers[key]


def assert_events_idle(ctx: ProjectContext, media_id: str):
    with _lock:
        manager = _managers.get(str(ctx.root.resolve()))
    if manager and manager.active_media == media_id and manager.thread and manager.thread.is_alive():
        raise conflict("事件检测尚未停止，请先取消并等待后再更换素材", "events_busy")


def shutdown_events():
    with _lock:
        managers = list(_managers.values())
    for manager in managers:
        manager.cancel.set()
    for manager in managers:
        if manager.thread and manager.thread.is_alive():
            manager.thread.join(timeout=5)


# 以视频和分析运行定位检测历史。
# 候选证据来自冻结结果，人工判定通过独立记录追溯。
class EventManager:
    def __init__(self, ctx: ProjectContext):
        self.ctx = ctx
        self.thread: threading.Thread | None = None
        self.active_media: str | None = None
        self.active_pass: str | None = None
        self.cancel = threading.Event()
        self.lock = threading.RLock()
        ctx.db.execute("UPDATE event_passes SET status='interrupted',error_message=?,finished_at=? WHERE status IN ('running','cancelling')",
                       ("上次进程已结束，请重新检测；未发布不完整候选", now_iso()))

    def passes(self, media_id: str, run_id: str):
        analysis_manager(self.ctx)._row(media_id, run_id)
        # 等待任务收尾释放工作槽，再向轮询客户端返回终态。
        with self.lock:
            rows = self.ctx.db.query_all("SELECT * FROM event_passes WHERE media_id=? AND analysis_run_id=? ORDER BY created_at DESC,rowid DESC", (media_id, run_id))
        for row in rows:
            row["config"] = json.loads(row.pop("config_json"))
        return rows

    # 校验分析记录和源视频身份，冻结检测规则，创建独立检测批次。
    def start(self, media_id: str, run_id: str, rules: EventRules, parent_task_id: str | None = None,
              task_id: str | None = None, *, retry=False):
        run = analysis_manager(self.ctx)._row(media_id, run_id)
        if run["status"] != "completed":
            raise conflict("请先完成阶段三分析", "analysis_not_completed")
        frozen = json.loads(run["config_json"])
        media = MediaService(self.ctx).get_row(media_id)
        if not source_matches(media, frozen["source"]):
            raise conflict("原视频已变化，请重新分析后检测事件", "source_changed")
        pass_config = {
            "rules": rules.model_dump(), "algorithm": "observation-events-0.5.5",
            "geometry": frozen["geometry"], "source": frozen["source"], "input": "analysis_observations",
            "droplet_data_available": (frozen.get("droplet_observation_version") == DROPLET_OBSERVATION_VERSION
                                       or frozen.get("algorithm", {}).get("mode") == "sam3_flame"),
        }
        if not worker_slot.acquire(blocking=False):
            raise conflict("本地视觉分析或事件检测正在运行", "analysis_busy")
        pass_id = str(uuid.uuid4())
        try:
            with self.lock:
                with self.ctx.db.connect() as conn:
                    conn.execute("INSERT INTO event_passes(id,analysis_run_id,media_id,config_json,status,created_at) VALUES(?,?,?,?,'running',?)",
                                 (pass_id, run_id, media_id, dumps(pass_config), now_iso()))
                    if task_id is None:
                        record(self.ctx, "events", {"media_id": media_id, "analysis_run_id": run_id,
                               "rules": rules.model_dump()}, status="running", run_id=pass_id,
                               parent=parent_task_id, connection=conn)
                    else:
                        link_running(conn, task_id, pass_id, retry=retry)
                self.cancel = threading.Event()
                self.active_media, self.active_pass = media_id, pass_id
                self.thread = threading.Thread(target=self._detect, args=(pass_id, run_id, media, frozen, rules), daemon=True, name=f"events-{pass_id[:8]}")
                self.thread.start()
        except Exception:
            try:
                with self.ctx.db.connect() as conn:
                    stamp = now_iso()
                    error = "事件检测未能启动，请重试"
                    conn.execute("UPDATE event_passes SET status='failed',error_message=?,finished_at=? WHERE id=?", (error, stamp, pass_id))
                    finish_linked_run(conn, "events", pass_id, "failed", error, stamp)
            finally:
                self.active_media = self.active_pass = None
                worker_slot.release()
            raise
        return next(row for row in self.passes(media_id, run_id) if row["id"] == pass_id)

    def stop(self, media_id: str, run_id: str, pass_id: str):
        if not any(row["id"] == pass_id for row in self.passes(media_id, run_id)):
            raise not_found("事件检测记录不存在")
        with self.lock:
            if self.active_pass == pass_id and self.thread and self.thread.is_alive():
                self.cancel.set()
                with self.ctx.db.connect() as conn:
                    changed = conn.execute("UPDATE event_passes SET status='cancelling' WHERE id=? AND status='running'", (pass_id,))
                    if changed.rowcount:
                        finish_linked_run(conn, "events", pass_id, "cancelling", None, None)
        return {"ok": True}

    # 从分析阶段保存的观测生成候选。证据只保存帧索引，打开证据时才解码。
    def _detect(self, pass_id: str, run_id: str, media: dict, frozen: dict, rules: EventRules):
        started = monotonic()
        status, error = "failed", None
        try:
            memory = MemoryGuard()
            memory.check()
            geometry = AnalysisConfig.model_validate(frozen["geometry"])
            fps = media["fps"]
            sample_interval = max(geometry.sample_interval_s, 1 / fps)
            contour_observer = (ContourDropletObserver(DropletTracker(geometry, rules, fps, contour_interval=sample_interval))
                                if frozen.get("algorithm", {}).get("mode") == "sam3_flame" else None)
            contour_tracks = []
            frames = []
            # Event rules need compact observations, not all stored contours.
            with self.ctx.db.connect() as conn:
                for raw, final in conn.execute("SELECT ai_json,final_json FROM analysis_frames WHERE run_id=? ORDER BY frame_index", (run_id,)):
                    if self.cancel.is_set():
                        status = "cancelled"
                        return
                    memory.check()
                    sample = json.loads(raw)
                    contours = sample["flame"].pop("contours", [])
                    sample["flame"].pop("blue_contours", None)
                    sample["flame"].pop("combined_contours", None)
                    if rules.include_shape_changes and contours:
                        points = [point for contour in contours for point in contour]
                        if points:
                            xs, ys = zip(*points)
                            sample["aspect"] = (max(xs)-min(xs)+1)/(max(ys)-min(ys)+1)
                    if final and json.loads(final)["flame"]["status"] == "occluded":
                        sample["flame"]["status"] = "occluded"
                    if contour_observer:
                        contour_tracks.extend(contour_observer.update(sample["frame_index"], contours,
                                                                      visible=sample["flame"]["status"] != "occluded"))
                    sample.pop("original", None)
                    frames.append(sample)
            bottom_available = any("flame_bottom" in frame["metrics_px"] for frame in frames)
            if self.cancel.is_set():
                status = "cancelled"
                return
            candidates = detect_events(frames, rules, sample_interval)
            if contour_observer:
                contour_tracks.extend(contour_observer.tracker.flush())
            bright_tracks = []
            if frozen.get("droplet_observation_version") == DROPLET_OBSERVATION_VERSION:
                self.ctx.db.execute("UPDATE event_passes SET progress=? WHERE id=?", (.5, pass_id))
                bright_tracks.extend(self._track_droplets(run_id, frames, geometry, rules, fps, memory))
                if contour_observer:
                    bright_tracks = list(exclude_inside_main_flame(bright_tracks, frames, geometry, rules, fps))
            candidates.extend(droplet_events(bright_tracks, contour_tracks, fps, rules.cooldown_s))
            if self.cancel.is_set():
                status = "cancelled"
            else:
                candidates.sort(key=lambda event: (event["ai_start_s"], event["ai_type"]))
                if not source_matches(media, frozen["source"]):
                    raise ProbeError("原视频在检测期间发生变化")
                # Publish a complete pass atomically. Existing passes and human reviews survive reruns.
                with self.lock:
                    if self.cancel.is_set():
                        status = "cancelled"
                    else:
                        with self.ctx.db.connect() as conn:
                            conn.execute("UPDATE event_passes SET config_json=json_set(config_json,'$.bottom_data_available',json(?)) WHERE id=?",
                                         (json.dumps(bottom_available), pass_id))
                            for candidate in candidates:
                                event_id, stamp = str(uuid.uuid4()), now_iso()
                                evidence = [dict(item, media_id=media["id"], source=frozen["source"]) for item in candidate["evidence"]]
                                conn.execute("INSERT INTO events(id,analysis_run_id,media_id,ai_type,ai_start_s,ai_end_s,ai_confidence,ai_description,evidence_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                             (event_id, run_id, media["id"], candidate["ai_type"], candidate["ai_start_s"], candidate["ai_end_s"], None, candidate["ai_description"], dumps(evidence), stamp, stamp))
                                conn.execute("INSERT INTO event_metadata(event_id,pass_id,important) VALUES(?,?,?)", (event_id, pass_id, int(candidate["important"])))
                        status = "completed"
                        log.info("Event pass %s: %d candidates from saved observations in %.2fs",
                                 pass_id, len(candidates), monotonic()-started)
        except AppError as exc:
            log.warning("Event pass %s stopped: %s", pass_id, exc.message)
            error = exc.message
        except Exception:
            log.exception("Event pass %s failed", pass_id)
            error = "事件检测失败：无法读取分析数据或保存候选，请检查日志后重试"
        finally:
            with self.lock:
                try:
                    stamp = now_iso()
                    progress = 1 if status == "completed" else None
                    with self.ctx.db.connect() as conn:
                        conn.execute("UPDATE event_passes SET status=?,progress=COALESCE(?,progress),error_message=?,finished_at=? WHERE id=?", (status, progress, error, stamp, pass_id))
                        finish_linked_run(conn, "events", pass_id, status, error, stamp, progress=progress)
                finally:
                    self.active_media = self.active_pass = None
                    worker_slot.release()

    def _track_droplets(self, run_id: str, frames: list[dict], geometry: AnalysisConfig,
                        rules: EventRules, fps: float, memory: MemoryGuard):
        tracker = DropletTracker(geometry, rules, fps)
        occluded = {frame["frame_index"] for frame in frames if frame["flame"].get("status") == "occluded"}
        with self.ctx.db.connect() as conn:
            observations = conn.execute("SELECT frame_index,blobs_json FROM droplet_observations WHERE run_id=? ORDER BY frame_index", (run_id,))
            # 遮挡采样即使没有亮斑也会截断旧轨迹。
            blocked = iter(sorted(occluded))
            next_blocked = next(blocked, None)
            for index, raw in observations:
                if self.cancel.is_set():
                    return
                memory.check()
                while next_blocked is not None and next_blocked <= index:
                    yield from tracker.update(next_blocked, [], previous_visible=False)
                    next_blocked = next(blocked, None)
                if index in occluded:
                    continue
                blobs = [BrightBlob(*parts) for parts in json.loads(raw)]
                yield from tracker.update(index, blobs, previous_visible=index-1 not in occluded)
        yield from tracker.flush()

    def _event(self, conn, media_id: str, event_id: str):
        row = conn.execute("SELECT e.*,m.pass_id,m.important,m.version FROM events e JOIN event_metadata m ON m.event_id=e.id WHERE e.id=? AND e.media_id=?", (event_id, media_id)).fetchone()
        if row is None:
            raise not_found("事件不存在", "event_not_found")
        return dict(row)

    def _public(self, conn, row: dict):
        result = dict(row)
        result["evidence"] = json.loads(result.pop("evidence_json"))
        result["viewed_evidence"] = [r[0] for r in conn.execute("SELECT evidence_index FROM event_evidence_views WHERE event_id=? ORDER BY evidence_index", (row["id"],))]
        result["type"] = row["final_type"] or row["ai_type"]
        result["start_s"] = row["final_start_s"] if row["final_start_s"] is not None else row["ai_start_s"]
        result["end_s"] = row["final_end_s"] if row["final_end_s"] is not None else row["ai_end_s"]
        result["important"] = bool(row["important"] or result["type"] in IMPORTANT)
        result["review_count"] = conn.execute("SELECT COUNT(*) FROM review_records WHERE event_id=?", (row["id"],)).fetchone()[0]
        return result

    def events(self, media_id: str, run_id: str, pass_id: str):
        if not any(row["id"] == pass_id for row in self.passes(media_id, run_id)):
            raise not_found("事件检测记录不存在")
        with self.ctx.db.connect() as conn:
            rows = conn.execute("SELECT e.*,m.pass_id,m.important,m.version FROM events e JOIN event_metadata m ON m.event_id=e.id WHERE m.pass_id=? ORDER BY COALESCE(e.final_start_s,e.ai_start_s),e.id", (pass_id,)).fetchall()
            return [self._public(conn, dict(row)) for row in rows]

    # 原视频发生变化后仍可浏览历史元数据，但不允许使用现有文件作为旧事件证据。
    def _source_guard(self, row: dict):
        run = self.ctx.db.query_one("SELECT config_json FROM analysis_runs WHERE id=?", (row["analysis_run_id"],))
        media = MediaService(self.ctx).get_row(row["media_id"])
        if not source_matches(media, json.loads(run["config_json"])["source"]):
            raise conflict("原视频已变化，证据与复核被锁定；请重新分析", "source_changed")
        return media

    # 获取某张证据。
    # 缩略图读取与显式查看分开，只有后者满足重要事件复核的查看门槛。
    def evidence(self, media_id: str, event_id: str, index: int, viewed: bool = False):
        with self.ctx.db.connect() as conn:
            row = self._event(conn, media_id, event_id)
            media = self._source_guard(row)
            evidence = json.loads(row["evidence_json"])
            if index < 0 or index >= len(evidence):
                raise not_found("事件证据不存在")
            image = read_frame(media, evidence[index]["frame_index"])
            if not source_matches(media, evidence[index]["source"]):
                raise conflict("原视频已变化", "source_changed")
            ok, encoded = cv2.imencode(".jpg", image)
            if not ok:
                raise ProbeError("证据图片编码失败")
            if viewed:
                conn.execute("INSERT OR IGNORE INTO event_evidence_views VALUES(?,?,?)", (event_id, index, now_iso()))
            return encoded.tobytes()

    def history(self, media_id: str, event_id: str):
        with self.ctx.db.connect() as conn:
            self._event(conn, media_id, event_id)
            rows = conn.execute("SELECT * FROM review_records WHERE event_id=? ORDER BY rowid", (event_id,)).fetchall()
            return [dict(row, before=json.loads(row["before_json"]), after=json.loads(row["after_json"])) for row in rows]

    # 在调用方事务中校验版本和时间范围，再写入复核及审计记录。
    # 版本冲突由调用方刷新处理。
    def _edit(self, conn, media_id: str, event_id: str, edit: EventEdit, batch=False):
        row = self._event(conn, media_id, event_id)
        media = self._source_guard(row)
        if row["version"] != edit.version:
            raise conflict("事件已被其他操作修改，请刷新后重试", "event_version_conflict")
        before = {key: row[key] for key in FINAL_FIELDS}
        after = dict(before)
        if edit.action == "undo":
            latest = conn.execute("SELECT * FROM review_records WHERE event_id=? ORDER BY rowid DESC LIMIT 1", (event_id,)).fetchone()
            if latest is None or latest["action"] == "undo":
                raise conflict("没有可撤销的最近操作", "nothing_to_undo")
            after = json.loads(latest["before_json"])
        else:
            for key in edit.model_fields_set - {"action", "version"}:
                after[key] = getattr(edit, key)
            start = after["final_start_s"] if after["final_start_s"] is not None else row["ai_start_s"]
            end = after["final_end_s"] if after["final_end_s"] is not None else row["ai_end_s"]
            if start > end or end > media["duration_s"]:
                raise bad_request("事件区间必须按起止顺序位于视频范围内", "invalid_event_range")
            important = row["important"] or (after["final_type"] or row["ai_type"]) in IMPORTANT
            if batch and important:
                raise conflict("重要事件需要逐条复核", "important_event")
            if edit.action in ("confirm", "reject"):
                after["review_status"] = "confirmed" if edit.action == "confirm" else "rejected"
                # Freeze the effective final decision, even when no manual edits were needed.
                after["final_type"] = after["final_type"] or row["ai_type"]
                after["final_start_s"], after["final_end_s"] = start, end
            elif after != before:
                after["review_status"] = "pending"  # Editing an accepted result requires re-review.
        if after == before:
            raise conflict("没有可保存的变更", "no_event_change")
        stamp = now_iso()
        conn.execute("UPDATE events SET review_status=?,final_type=?,final_start_s=?,final_end_s=?,note=?,updated_at=? WHERE id=?", (*(after[key] for key in FINAL_FIELDS), stamp, event_id))
        conn.execute("UPDATE event_metadata SET version=version+1 WHERE event_id=?", (event_id,))
        conn.execute("INSERT INTO review_records(id,event_id,action,before_json,after_json,note,created_at) VALUES(?,?,?,?,?,?,?)", (str(uuid.uuid4()), event_id, edit.action, dumps(before), dumps(after), edit.note or "", stamp))
        return self._public(conn, self._event(conn, media_id, event_id))

    def edit(self, media_id: str, event_id: str, edit: EventEdit):
        with self.ctx.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return self._edit(conn, media_id, event_id, edit)

    # 在同一事务内完成整批人工判定，任一候选不满足约束则拒绝整个操作。
    def batch(self, media_id: str, request: BatchReview):
        if len({item.id for item in request.items}) != len(request.items):
            raise bad_request("批量复核不能包含重复事件")
        with self.ctx.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return [self._edit(conn, media_id, item.id, EventEdit(version=item.version, action=request.action, note=request.note), batch=True) for item in request.items]
