"""Task record operations shared with the analysis and event workers."""

# 任务记录的数据库读写与运行记录关联辅助函数，供调度器及工作线程复用。
from __future__ import annotations

import uuid

from ..db import now_iso
from ..errors import not_found
from ..json_utils import dumps

TERMINAL = {"completed", "failed", "cancelled", "interrupted", "skipped"}


def record(ctx, kind, payload, *, parent=None, status="queued", run_id=None, connection=None):
    if connection is None:
        with ctx.db.connect() as conn:
            return record(ctx, kind, payload, parent=parent, status=status, run_id=run_id, connection=conn)
    task_id = str(uuid.uuid4())
    stamp = now_iso()
    inserted = connection.execute(
        "INSERT OR IGNORE INTO tasks(id,task_type,parent_task_id,status,payload_json,run_id,created_at,started_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (task_id, kind, parent, status, dumps(payload), run_id, stamp, stamp if status == "running" else None),
    )
    if not inserted.rowcount and run_id:
        return connection.execute("SELECT id FROM tasks WHERE task_type=? AND run_id=?", (kind, run_id)).fetchone()["id"]
    return task_id


def get(ctx, task_id):
    row = ctx.db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
    if row is None:
        raise not_found("任务不存在")
    return row


def update(ctx, task_id, status, stage, error=None, *, connection=None):
    executor = ctx.db if connection is None else connection
    executor.execute(
        "UPDATE tasks SET status=?,current_stage=?,error_message=?,finished_at=? WHERE id=?",
        (status, stage, error, now_iso() if status in TERMINAL else None, task_id),
    )


def link_running(conn, task_id, run_id, *, retry=False):
    conn.execute(
        "UPDATE tasks SET status='running',run_id=?,started_at=?,error_message=NULL,finished_at=NULL,"
        "retry_count=retry_count+? WHERE id=?",
        (run_id, now_iso(), int(retry), task_id),
    )


def finish_linked_run(conn, kind, run_id, status, error, stamp, *, progress=None, stage=None):
    conn.execute(
        "UPDATE tasks SET status=?,progress=COALESCE(?,progress),error_message=?,finished_at=?,"
        "current_stage=COALESCE(?,current_stage) WHERE task_type=? AND run_id=?",
        (status, progress, error, stamp, stage, kind, run_id),
    )
