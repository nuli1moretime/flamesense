from __future__ import annotations

# 按任务队列分发本地分析/事件任务或云端任务，并等待工作线程完成。
import json
import threading
from typing import TYPE_CHECKING

from ..errors import AppError, conflict
from .models import ProcessingOptions

if TYPE_CHECKING:
    from .manager import TaskManager


_cloud_slot = threading.Lock()


def dispatch(queue: TaskManager, lane: str) -> None:
    from ..analysis import analysis_manager
    from ..video.source import source_matches
    from ..media import MediaService
    from ..vision.config import AnalysisConfig
    from ..events import event_manager
    from ..vision.events import EventRules
    while not queue.stop.is_set():
        if lane == "cloud":
            with queue.lock:
                task = queue.ctx.db.query_one("SELECT * FROM tasks WHERE status='queued' AND task_type='cloud' ORDER BY created_at,rowid LIMIT 1")
                if not task:
                    queue.threads.pop(lane, None)
                    return
            if not _cloud_slot.acquire(blocking=False):
                queue.stop.wait(.2)
                continue
            try:
                from ..cloud import execute_cloud
                execute_cloud(queue, task, json.loads(task["payload_json"]))
            finally:
                _cloud_slot.release()
            continue
        with queue.lock:
            queue.synchronize()
            task = queue.ctx.db.query_one("SELECT * FROM tasks WHERE status='queued' AND task_type IN ('analysis','events') ORDER BY created_at,rowid LIMIT 1")
            if not task:
                queue.threads.pop(lane, None)
                return
            payload = json.loads(task["payload_json"])
            try:
                media = MediaService(queue.ctx).get_row(payload["media_id"])
                if task["task_type"] == "events":
                    dependency = queue.get(payload["depends_on"])
                    if dependency["status"] != "completed":
                        raise conflict("前序分析尚未完成")
                    payload["analysis_run_id"] = dependency["run_id"]
                    queue.ctx.db.execute("UPDATE tasks SET payload_json=? WHERE id=?", (json.dumps(payload), task["id"]))
                    detection = event_manager(queue.ctx)
                    with detection.lock:
                        run = detection.start(media["id"], dependency["run_id"], EventRules.model_validate(payload["rules"]), task_id=task["id"])
                        worker = detection.thread
                else:
                    if not source_matches(media, payload["source"]):
                        raise conflict("排队期间原视频已变化，请重新检查后新建批次")
                    analysis = analysis_manager(queue.ctx)
                    with analysis.lock:
                        if task["run_id"]:
                            run = analysis.resume(media["id"], task["run_id"], task_id=task["id"])
                        else:
                            run = analysis.start(media["id"], AnalysisConfig.model_validate(payload["config"]), ProcessingOptions.model_validate(payload.get("options", {})), task_id=task["id"], algorithm_version=payload.get("algorithm_version"))
                        worker = analysis.thread
            except AppError as exc:
                if exc.code == "analysis_busy":
                    queue.stop.wait(.2)
                    continue
                queue.update(task["id"], "failed", "任务失败", exc.message)
                continue
            except Exception:
                queue.update(task["id"], "failed", "任务失败", "任务未能启动，请检查文件与配置")
                continue
        while worker and worker.is_alive():
            worker.join(.2)
            if queue.stop.is_set():
                if task["task_type"] == "events":
                    detection.stop(media["id"], payload["analysis_run_id"], run["id"])
                else:
                    analysis.cancel(media["id"], run["id"])
