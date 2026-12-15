from __future__ import annotations

# 将分析运行、事件批次和子任务的状态同步到持久化任务队列及批次父任务。
import json

from ..project_store import ProjectContext
from .records import TERMINAL, update


def synchronize(ctx: ProjectContext) -> None:
    from ..analysis import analysis_manager
    from ..events import event_manager
    analysis_manager(ctx)
    event_manager(ctx)
    with ctx.db.connect() as conn:
        # Keep a worker's atomic status commit from being overwritten by a stale snapshot.
        conn.execute("BEGIN IMMEDIATE")
        for task in conn.execute(
                "SELECT * FROM tasks WHERE task_type IN ('analysis','events') AND run_id IS NOT NULL "
                "AND (status IN ('running','pausing','cancelling','interrupted') "
                "OR (task_type='analysis' AND status<>'queued' AND checkpoint IS NULL))").fetchall():
            table = "analysis_runs" if task["task_type"] == "analysis" else "event_passes"
            run = conn.execute(f"SELECT * FROM {table} WHERE id=?", (task["run_id"],)).fetchone()
            if not run:
                update(ctx, task["id"], "failed", "关联记录已移除", "关联记录不存在", connection=conn)
                continue
            checkpoint = conn.execute("SELECT state_json FROM analysis_checkpoints WHERE run_id=?", (run["id"],)).fetchone() if table == "analysis_runs" else None
            summary = None
            if checkpoint:
                state = json.loads(checkpoint["state_json"])
                summary = json.dumps({"next_frame": state["next_index"], "progress": state["progress"]})
            stage = "候选事件检测"
            if table == "analysis_runs":
                stage = {"pausing": "正在保存检查点", "paused": "检查点已保存"}.get(run["status"], "分段分析")
            conn.execute("UPDATE tasks SET status=?,progress=?,current_stage=?,error_message=?,checkpoint=?,finished_at=? WHERE id=?",
                                (run["status"], run["progress"], stage, run["error_message"], summary, run["finished_at"], task["id"]))
        for blocked in conn.execute("SELECT * FROM tasks WHERE status='blocked'").fetchall():
            dependency = json.loads(blocked["payload_json"]).get("depends_on")
            predecessor = conn.execute("SELECT status FROM tasks WHERE id=?", (dependency,)).fetchone()
            if predecessor is None:
                update(ctx, blocked["id"], "skipped", "前置分析不存在", connection=conn)
                continue
            if predecessor["status"] == "completed":
                update(ctx, blocked["id"], "queued", "等待事件检测", connection=conn)
            elif predecessor["status"] in TERMINAL:
                update(ctx, blocked["id"], "skipped", "前序分析未完成", "请先恢复前序分析，再重试事件检测", connection=conn)
        for parent in conn.execute("SELECT id FROM tasks WHERE task_type='batch'").fetchall():
            children = conn.execute("SELECT status,progress FROM tasks WHERE parent_task_id=?", (parent["id"],)).fetchall()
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
            update(ctx, parent["id"], status, stage, connection=conn)
            conn.execute("UPDATE tasks SET progress=? WHERE id=?", (sum(1 if c["status"] in TERMINAL else c["progress"] for c in children)/len(children), parent["id"]))
