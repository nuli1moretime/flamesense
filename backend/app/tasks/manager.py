# 文件职责：持久化任务队列、依赖、重试和检查点恢复。视觉任务与云端任务分别调度。
"""Durable queues. Local vision shares the existing process-wide worker slot.

Queue records contain frozen configuration; changing a media's saved settings
cannot silently alter queued or resumed work. A failed child never aborts siblings.
"""
from __future__ import annotations
import json
import threading
from ..db import now_iso
from ..errors import conflict, not_found
from .models import BatchRequest
from .preflight import preflight
from .records import TERMINAL, get, record, update
from .scheduler import dispatch
from .synchronization import synchronize

_managers: dict[str, "TaskManager"] = {}
_lock = threading.RLock()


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
        return get(self.ctx, task_id)

    def update(self, task_id, status, stage, error=None):
        update(self.ctx, task_id, status, stage, error)

    def synchronize(self):
        with self.lock:
            synchronize(self.ctx)

    def activate(self):
        """Recover previously queued local work when its project is opened."""
        with self.lock:
            self.synchronize()
            if self.ctx.db.scalar("SELECT 1 FROM tasks WHERE status='queued' AND task_type IN ('analysis','events') LIMIT 1"):
                self.wake("local")

    def delete_analysis(self, media_id: str, run_id: str) -> dict:
        from ..analysis import analysis_manager

        with self.lock:
            result = analysis_manager(self.ctx).delete(media_id, run_id)
            self.synchronize()
            return result

    def list(self):
        from ..analysis.manager import live_analysis

        # 数据库任务记录是可恢复的权威状态；仅对正在运行的任务叠加内存进度供界面实时显示。
        rows = self.ctx.db.query_all(
            "SELECT t.*, e.progress AS event_progress FROM tasks t LEFT JOIN event_passes e "
            "ON t.task_type='events' AND t.run_id=e.id ORDER BY t.created_at DESC,t.rowid DESC LIMIT 1000"
        )
        for row in rows:
            event_progress = row.pop("event_progress")
            if row["task_type"] == "events" and row["status"] == "running" and event_progress is not None:
                row["progress"] = event_progress
            row["payload"] = json.loads(row.pop("payload_json"))
            if row["task_type"] == "analysis" and row["status"] == "running":
                live = live_analysis(self.ctx, row["run_id"])
                if live:
                    row.update(progress=live.progress, processed_frames=live.processed_frames,
                               analysis_phase=live.phase, remaining_seconds=live.remaining_seconds)
            result = self.ctx.db.query_one("SELECT response_text,usage_json,created_at FROM cloud_results WHERE task_id=?", (row["id"],))
            row["result"] = result
        return rows

    def preflight(self, request: BatchRequest):
        return preflight(self.ctx, request)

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
            self.synchronize()
        self.wake("local")
        return {"parent_task_id": parent, "checks": checks}

    # 在锁内保证每条队列只启动一个分发线程。
    def wake(self, lane):
        with self.lock:
            if self.threads.get(lane) and self.threads[lane].is_alive():
                return
            if self.stop.is_set():
                return
            thread = threading.Thread(target=dispatch, args=(self, lane), daemon=True, name=f"tasks-{lane}")
            self.threads[lane] = thread
            thread.start()

    # 执行取消、重试或续跑。
    # 分派规则取决于任务类型及其持久化状态。
    def resume_analysis(self, media_id, run_id):
        from ..analysis import analysis_manager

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
        with self.lock:
            self.synchronize()
            try:
                return self._action(task_id, action)
            finally:
                self.synchronize()

    def _action(self, task_id, action):
        from ..analysis import analysis_manager
        from ..events import event_manager
        task = self.get(task_id)
        if task["task_type"] == "batch":
            # 批次操作逐个委托给子任务处理，子任务自身继续执行类型专属的状态校验。
            children = self.ctx.db.query_all("SELECT id FROM tasks WHERE parent_task_id=?", (task_id,))
            for child in children:
                self.action(child["id"], action)
            return {"ok": True}
        payload = json.loads(task["payload_json"])
        if task["task_type"] == "proxy":
            from ..state import proxy_manager
            from ..media import MediaService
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
                from ..vision.events import EventRules
                event_manager(self.ctx).start(payload["media_id"], payload["analysis_run_id"],
                                              EventRules.model_validate(payload["rules"]), task_id=task_id, retry=True)
                return {"ok": True}
            if task["task_type"] == "cloud":
                # Every retry gets a new explicit send confirmation in the UI.
                from ..cloud import validate_draft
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
