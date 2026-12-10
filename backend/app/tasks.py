# 文件职责：持久化任务队列、依赖、重试和检查点恢复。视觉任务与云端任务分别调度。
"""Durable queues. Local vision shares the existing process-wide worker slot.

Queue records contain frozen configuration; changing a media's saved settings
cannot silently alter queued or resumed work. A failed child never aborts siblings.
"""
from __future__ import annotations
import json
import threading
import uuid
from .db import now_iso
from .errors import AppError, conflict, not_found
from .task_models import BatchRequest, ProcessingOptions

_managers: dict[str, "TaskManager"] = {}
_lock = threading.RLock()
_cloud_slot = threading.Lock()
TERMINAL = {"completed", "failed", "cancelled", "interrupted", "skipped"}


def record(ctx, kind, payload, *, parent=None, status="queued", run_id=None):
    task_id = str(uuid.uuid4())
    inserted = ctx.db.execute("INSERT OR IGNORE INTO tasks(id,task_type,parent_task_id,status,payload_json,run_id,created_at) VALUES(?,?,?,?,?,?,?)",
                   (task_id, kind, parent, status, json.dumps(payload, ensure_ascii=False, allow_nan=False), run_id, now_iso()))
    if not inserted and run_id:
        return ctx.db.query_one("SELECT id FROM tasks WHERE task_type=? AND run_id=?", (kind, run_id))["id"]
    if status == "running":
        ctx.db.execute("UPDATE tasks SET started_at=? WHERE id=?", (now_iso(), task_id))
    return task_id


def manager(ctx):
    with _lock:
        key = str(ctx.root.resolve())
        if key not in _managers:
            _managers[key] = TaskManager(ctx)
        return _managers[key]


# 在项目数据库中维护任务、依赖和重试状态。
# 线程只负责执行，任务记录可在进程退出后恢复。
class TaskManager:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.threads: dict[str, threading.Thread] = {}
        # No automatic upload/restart after a crash. Recovery is an explicit action.
        ctx.db.execute("UPDATE tasks SET status='interrupted',current_stage='进程已中断，等待恢复',finished_at=? WHERE (status IN ('running','cancelling') OR (status='queued' AND task_type='cloud')) AND task_type NOT IN ('analysis','events','batch')", (now_iso(),))

        # Existing projects retain their earlier analysis/event history in the
        # unified view; original runs and review records are never rewritten.
        for kind, table in (("analysis", "analysis_runs"), ("events", "event_passes")):
            for run in ctx.db.query_all(f"SELECT r.*,a.display_name FROM {table} r JOIN media_assets a ON a.id=r.media_id WHERE NOT EXISTS(SELECT 1 FROM tasks t WHERE t.task_type=? AND t.run_id=r.id)", (kind,)):
                frozen = json.loads(run["config_json"])
                payload = {"media_id": run["media_id"], "name": run["display_name"]}
                if kind == "analysis":
                    payload.update({"config": frozen.get("geometry", {}), "source": frozen.get("source", {}), "options": frozen.get("processing", {})})
                else:
                    payload.update({"analysis_run_id": run["analysis_run_id"], "rules": frozen.get("rules", {})})
                task_id = record(ctx, kind, payload, status=run["status"], run_id=run["id"])
                ctx.db.execute("UPDATE tasks SET created_at=?,started_at=?,finished_at=?,progress=?,error_message=?,current_stage=? WHERE id=?", (run["created_at"], run.get("started_at"), run.get("finished_at"), run["progress"], run["error_message"], "历史分析" if kind == "analysis" else "历史事件检测", task_id))

    def get(self, task_id):
        row = self.ctx.db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if row is None:
            raise not_found("任务不存在")
        return row

    def update(self, task_id, status, stage, error=None):
        self.ctx.db.execute("UPDATE tasks SET status=?,current_stage=?,error_message=?,finished_at=? WHERE id=?",
                            (status, stage, error, now_iso() if status in TERMINAL else None, task_id))

    def synchronize(self):
        with self.lock:
            self._synchronize()

    # 把领域运行状态同步到任务记录，随后推进已满足前置条件的任务。
    def _synchronize(self):
        from .analysis import analysis_manager
        from .events import event_manager
        analysis_manager(self.ctx)
        event_manager(self.ctx)
        for task in self.ctx.db.query_all(
                "SELECT * FROM tasks WHERE task_type IN ('analysis','events') AND run_id IS NOT NULL "
                "AND (status IN ('running','pausing','cancelling','interrupted') "
                "OR (task_type='analysis' AND status<>'queued' AND checkpoint IS NULL))"):
            table = "analysis_runs" if task["task_type"] == "analysis" else "event_passes"
            run = self.ctx.db.query_one(f"SELECT * FROM {table} WHERE id=?", (task["run_id"],))
            if not run:
                self.update(task["id"], "failed", "关联记录已移除", "关联记录不存在")
                continue
            checkpoint = self.ctx.db.query_one("SELECT state_json FROM analysis_checkpoints WHERE run_id=?", (run["id"],)) if table == "analysis_runs" else None
            summary = None
            if checkpoint:
                state = json.loads(checkpoint["state_json"])
                summary = json.dumps({"next_frame": state["next_index"], "progress": state["progress"]})
            stage = "候选事件检测"
            if table == "analysis_runs":
                stage = {"pausing": "正在保存检查点", "paused": "检查点已保存"}.get(run["status"], "分段分析")
            self.ctx.db.execute("UPDATE tasks SET status=?,progress=?,current_stage=?,error_message=?,checkpoint=?,finished_at=? WHERE id=?",
                                (run["status"], run["progress"], stage, run["error_message"], summary, run.get("finished_at"), task["id"]))
        for blocked in self.ctx.db.query_all("SELECT * FROM tasks WHERE status='blocked'"):
            dependency = json.loads(blocked["payload_json"]).get("depends_on")
            predecessor = self.get(dependency)
            if predecessor["status"] == "completed":
                self.update(blocked["id"], "queued", "等待事件检测")
            elif predecessor["status"] in TERMINAL:
                self.update(blocked["id"], "skipped", "前序分析未完成", "请先恢复前序分析，再重试事件检测")
        for parent in self.ctx.db.query_all("SELECT id FROM tasks WHERE task_type='batch'"):
            children = self.ctx.db.query_all("SELECT status,progress FROM tasks WHERE parent_task_id=?", (parent["id"],))
            if not children:
                continue
            done = sum(c["status"] in TERMINAL for c in children)
            unfinished = {child["status"] for child in children if child["status"] not in TERMINAL}
            if not unfinished:
                status = "completed"
            elif "paused" in unfinished and unfinished <= {"paused", "blocked"}:
                status = "paused"
            else:
                status = "running"
            stage = f"{done}/{len(children)} 已结束；{sum(c['status'] in ('failed','skipped') for c in children)} 项失败或跳过"
            self.update(parent["id"], status, stage)
            self.ctx.db.execute("UPDATE tasks SET progress=? WHERE id=?", (sum(1 if c["status"] in TERMINAL else c["progress"] for c in children)/len(children), parent["id"]))

    def list(self):
        from .analysis import analysis_manager

        self.synchronize()
        if self.ctx.db.scalar("SELECT COUNT(*) FROM tasks WHERE status='queued' AND task_type IN ('analysis','events')"):
            self.wake("local")
        rows = self.ctx.db.query_all("SELECT * FROM tasks ORDER BY created_at DESC,rowid DESC LIMIT 1000")
        analysis = analysis_manager(self.ctx)
        for row in rows:
            row["payload"] = json.loads(row.pop("payload_json"))
            if row["task_type"] == "analysis" and row["status"] == "running":
                live = analysis.live_for(row["run_id"])
                if live:
                    row.update(progress=live.progress, processed_frames=live.processed_frames,
                               analysis_phase=live.phase, remaining_seconds=live.remaining_seconds)
            result = self.ctx.db.query_one("SELECT response_text,usage_json,created_at FROM cloud_results WHERE task_id=?", (row["id"],))
            row["result"] = result
        return rows

    # 按素材检查配置与来源，返回批处理能否运行及跳过原因。
    def preflight(self, request: BatchRequest):
        from .analysis import config_payload, source_identity, validate_config
        from .media import MediaService
        from .vision.config import AnalysisConfig
        output = []
        for media_id in dict.fromkeys(request.media_ids):
            item = {"media_id": media_id, "ready": False, "warnings": []}
            try:
                row = MediaService(self.ctx).get_row(media_id)
                item["name"] = row["display_name"]
                payload = config_payload(self.ctx, media_id)
                if not payload["saved"] or not payload["source_matches"]:
                    raise conflict("请先在分析页检查并保存当前视频的轴线、ROI 和标定")
                config = AnalysisConfig.model_validate(payload["config"])
                validate_config(row, config)
                item["source"] = source_identity(row)
                item["config"] = config.model_dump()
                model = payload["model"]
                item["algorithm_version"] = model["version"]
                label = model.get("label") or ("SAM 3" if model["mode"] == "sam3_flame" else "OpenCV 基线")
                if model["mode"] == "sam3_flame" and not model.get("fixed_parameters") and model.get("device") in ("cpu", "cuda"):
                    label += " " + model["device"].upper()
                item["algorithm_label"] = label
                if config.calibration is None:
                    item["warnings"].append("未标定，将保留 px 单位")
                item["warnings"].append("识别结果需人工复核")
                item["ready"] = True
            except (AppError, OSError, ValueError) as exc:
                item["error"] = exc.message if isinstance(exc, AppError) else "文件或配置不可用"
            output.append(item)
        return output

    # 保存批次、子任务和依赖关系。
    # 入队时保存配置和来源快照，避免排队期间表单修改改变任务含义。
    def batch(self, request: BatchRequest):
        checks = self.preflight(request)
        with self.lock:
            parent = record(self.ctx, "batch", {"count": len(checks)})
            for item in checks:
                task_id = record(self.ctx, "analysis", {**item, "options": request.options.model_dump(), "detect_events": request.detect_events}, parent=parent, status="queued" if item["ready"] else "skipped")
                if not item["ready"]:
                    self.update(task_id, "skipped", "启动检查未通过", item["error"])
                elif request.detect_events:
                    record(self.ctx, "events", {"media_id": item["media_id"], "depends_on": task_id, "rules": {}}, parent=parent, status="blocked")
        self.wake("local")
        return {"parent_task_id": parent, "checks": checks}

    # 在锁内保证每条队列只启动一个分发线程。
    def wake(self, lane):
        with self.lock:
            if self.threads.get(lane) and self.threads[lane].is_alive():
                return
            if self.stop.is_set():
                return
            thread = threading.Thread(target=self._loop, args=(lane,), daemon=True, name=f"tasks-{lane}")
            self.threads[lane] = thread
            thread.start()

    # 分发本地视觉与云端队列。
    # 已占用的执行槽等待后重试，工作线程结束后同步持久状态。
    def _loop(self, lane):
        from .analysis import analysis_manager, source_matches
        from .media import MediaService
        from .vision.config import AnalysisConfig
        from .events import event_manager
        from .vision.events import EventRules
        while not self.stop.is_set():
            if lane == "cloud":
                with self.lock:
                    task = self.ctx.db.query_one("SELECT * FROM tasks WHERE status='queued' AND task_type='cloud' ORDER BY created_at,rowid LIMIT 1")
                    if not task:
                        self.threads.pop(lane, None)
                        return
                if not _cloud_slot.acquire(blocking=False):
                    self.stop.wait(.2)
                    continue
                try:
                    from .cloud import execute_cloud
                    execute_cloud(self, task, json.loads(task["payload_json"]))
                finally:
                    _cloud_slot.release()
                continue
            with self.lock:
                task = self.ctx.db.query_one("SELECT * FROM tasks WHERE status='queued' AND task_type IN ('analysis','events') ORDER BY created_at,rowid LIMIT 1")
                if not task:
                    self.threads.pop(lane, None)
                    return
                payload = json.loads(task["payload_json"])
                try:
                    media = MediaService(self.ctx).get_row(payload["media_id"])
                    if task["task_type"] == "events":
                        dependency = self.get(payload["depends_on"])
                        if dependency["status"] != "completed":
                            raise conflict("前序分析尚未完成")
                        payload["analysis_run_id"] = dependency["run_id"]
                        self.ctx.db.execute("UPDATE tasks SET payload_json=? WHERE id=?", (json.dumps(payload), task["id"]))
                        run = event_manager(self.ctx).start(media["id"], dependency["run_id"], EventRules.model_validate(payload["rules"]), task_id=task["id"])
                        worker = event_manager(self.ctx).thread
                    else:
                        if not source_matches(media, payload["source"]):
                            raise conflict("排队期间原视频已变化，请重新检查后新建批次")
                        analysis = analysis_manager(self.ctx)
                        if task["run_id"]:
                            run = analysis.resume(media["id"], task["run_id"])
                        else:
                            run = analysis.start(media["id"], AnalysisConfig.model_validate(payload["config"]), ProcessingOptions.model_validate(payload.get("options", {})), task_id=task["id"], algorithm_version=payload.get("algorithm_version"))
                        worker = analysis.thread
                    self.ctx.db.execute("UPDATE tasks SET status='running',run_id=?,started_at=?,error_message=NULL WHERE id=?", (run["id"], now_iso(), task["id"]))
                except AppError as exc:
                    if exc.code == "analysis_busy":
                        self.stop.wait(.2)
                        continue
                    self.update(task["id"], "failed", "任务失败", exc.message)
                    continue
                except Exception:
                    self.update(task["id"], "failed", "任务失败", "任务未能启动，请检查文件与配置")
                    continue
            while worker and worker.is_alive():
                worker.join(.2)
                if self.stop.is_set():
                    if task["task_type"] == "events":
                        event_manager(self.ctx).cancel.set()
                    else:
                        analysis.cancel(media["id"], run["id"])
            self.synchronize()
    # 执行取消、重试或续跑。
    # 分派规则取决于任务类型及其持久化状态。
    def resume_analysis(self, media_id, run_id):
        from .analysis import analysis_manager

        with self.lock:
            self.synchronize()
            analysis = analysis_manager(self.ctx)
            row = analysis._row(media_id, run_id)
            if row["status"] not in ("paused", "interrupted", "cancelled", "failed"):
                raise conflict("该分析当前不能继续", "invalid_resume")
            status = analysis.public(row)
            if status["resume_queued"]:
                return status
            if not status["source_matches"]:
                raise conflict("原视频已变化，不能继续旧分析", "source_changed")
            if not status["can_resume"]:
                raise conflict("没有有效检查点，请新建分析", "checkpoint_missing")
            task = self.ctx.db.query_one("SELECT id FROM tasks WHERE task_type='analysis' AND run_id=?", (run_id,))
            if not task:
                raise not_found("没有找到对应的分析任务")
            self.action(task["id"], "resume")
            return analysis.public(analysis._row(media_id, run_id))

    def action(self, task_id, action):
        from .analysis import analysis_manager
        from .events import event_manager
        with self.lock:
            self.synchronize()
            task = self.get(task_id)
            if task["task_type"] == "batch":
                children = self.ctx.db.query_all("SELECT id FROM tasks WHERE parent_task_id=?", (task_id,))
                for child in children:
                    self.action(child["id"], action)
                return {"ok": True}
            payload = json.loads(task["payload_json"])
            if task["task_type"] == "proxy":
                from .state import proxy_manager
                from .media import MediaService
                if action == "cancel":
                    proxy_manager(self.ctx).cancel(payload["media_id"])
                else:
                    if task["status"] not in ("failed", "cancelled", "interrupted"):
                        raise conflict("该代理任务不能继续")
                    self.ctx.db.execute("UPDATE tasks SET status='running',retry_count=retry_count+1,finished_at=NULL,error_message=NULL WHERE id=?", (task_id,))
                    try:
                        proxy_manager(self.ctx).start(payload["media_id"], MediaService(self.ctx).get_row(payload["media_id"]), task_id=task_id)
                    except Exception:
                        self.update(task_id, "failed", "代理未能恢复", "检查原视频或 ffmpeg 后重试")
                        raise
                return {"ok": True}
            if action == "cancel":
                if task["status"] in TERMINAL:
                    return {"ok": True}
                if task["task_type"] == "analysis" and task["run_id"] and task["status"] in ("running", "pausing", "paused"):
                    analysis_manager(self.ctx).cancel(payload["media_id"], task["run_id"])
                elif task["task_type"] == "events" and task["status"] == "running":
                    event_manager(self.ctx).stop(payload["media_id"], payload["analysis_run_id"], task["run_id"])
                elif task["task_type"] == "cloud" and task["status"] == "running":
                    raise conflict("请求已发送，请等待返回；取消无法撤回已发送的信息")
                else:
                    self.update(task_id, "cancelled", "已取消")
            else:
                if task["status"] not in ("paused", "failed", "cancelled", "interrupted", "waiting", "skipped"):
                    raise conflict("该任务当前不能重试或恢复")
                if task["task_type"] == "events" and not payload.get("depends_on"):
                    from .vision.events import EventRules
                    run = event_manager(self.ctx).start(payload["media_id"], payload["analysis_run_id"], EventRules.model_validate(payload["rules"]), task_id=task_id)
                    self.ctx.db.execute("UPDATE tasks SET status=?,run_id=?,retry_count=retry_count+1,error_message=NULL,finished_at=NULL WHERE id=?", (run["status"], run["id"], task_id))
                    return {"ok": True}
                if task["task_type"] == "cloud":
                    # Every retry gets a new explicit send confirmation in the UI.
                    from .cloud import validate_draft
                    validate_draft(self.ctx, payload["draft_id"])
                self.ctx.db.execute("UPDATE tasks SET status='queued',retry_count=retry_count+1,error_message=NULL,finished_at=NULL WHERE id=?", (task_id,))
                self.wake("cloud" if task["task_type"] == "cloud" else "local")
        return {"ok": True}


def shutdown_tasks():
    with _lock:
        managers = list(_managers.values())
        _managers.clear()
    for item in managers:
        item.stop.set()
    for item in managers:
        for worker in list(item.threads.values()):
            worker.join(timeout=5)
