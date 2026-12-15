# 文件职责：维护项目 SQLite 表、迁移、连接和事务约定。上层服务通过这里访问数据库。
"""SQLite 持久化层。

The app deliberately avoids an ORM: the schema is small, the queries are
explicit, and a plain sqlite3 connection keeps the Windows bundle dependency
free. Every public helper opens its own short-lived connection so FastAPI's
threadpool cannot share a connection across threads.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from .config import SCHEMA_VERSION
from .errors import conflict

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS project (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    root_path     TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS experiment_groups (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conditions (
    id          TEXT PRIMARY KEY,
    group_id    TEXT NOT NULL REFERENCES experiment_groups(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    params_json TEXT NOT NULL DEFAULT '{}',
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conditions_group ON conditions(group_id);

CREATE TABLE IF NOT EXISTS media_assets (
    id            TEXT PRIMARY KEY,
    display_name  TEXT NOT NULL,
    file_path     TEXT NOT NULL,
    file_name     TEXT NOT NULL,
    size_bytes    INTEGER NOT NULL DEFAULT 0,
    mtime_ns      INTEGER NOT NULL DEFAULT 0,
    duration_s    REAL,
    fps           REAL,
    width         INTEGER,
    height        INTEGER,
    frame_count   INTEGER,
    codec         TEXT,
    container     TEXT,
    status        TEXT NOT NULL DEFAULT 'online',
    probe_error   TEXT,
    group_id      TEXT REFERENCES experiment_groups(id) ON DELETE SET NULL,
    condition_id  TEXT REFERENCES conditions(id) ON DELETE SET NULL,
    imported_at   TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_group ON media_assets(group_id);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id            TEXT PRIMARY KEY,
    media_id      TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    status        TEXT NOT NULL DEFAULT 'pending',
    algo_version  TEXT NOT NULL DEFAULT '',
    config_json   TEXT NOT NULL DEFAULT '{}',
    result_dir    TEXT NOT NULL DEFAULT '',
    started_at    TEXT,
    finished_at   TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_media ON analysis_runs(media_id);

CREATE TABLE IF NOT EXISTS tasks (
    id            TEXT PRIMARY KEY,
    task_type     TEXT NOT NULL,
    parent_task_id TEXT,
    status        TEXT NOT NULL DEFAULT 'queued',
    progress      REAL NOT NULL DEFAULT 0,
    current_stage TEXT NOT NULL DEFAULT '',
    checkpoint    TEXT,
    retry_count   INTEGER NOT NULL DEFAULT 0,
    payload_json  TEXT NOT NULL DEFAULT '{}',
    error_message TEXT,
    run_id        TEXT,
    created_at    TEXT NOT NULL,
    started_at    TEXT,
    finished_at   TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id            TEXT PRIMARY KEY,
    analysis_run_id TEXT REFERENCES analysis_runs(id) ON DELETE CASCADE,
    media_id      TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    ai_type       TEXT,
    ai_start_s    REAL,
    ai_end_s      REAL,
    ai_confidence REAL,
    ai_description TEXT,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    review_status TEXT NOT NULL DEFAULT 'pending',
    final_type    TEXT,
    final_start_s REAL,
    final_end_s   REAL,
    note          TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_media ON events(media_id);

CREATE TABLE IF NOT EXISTS review_records (
    id            TEXT PRIMARY KEY,
    event_id      TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    action        TEXT NOT NULL,
    before_json   TEXT NOT NULL DEFAULT '{}',
    after_json    TEXT NOT NULL DEFAULT '{}',
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS measurements (
    id            TEXT PRIMARY KEY,
    analysis_run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    metric        TEXT NOT NULL,
    time_s        REAL NOT NULL,
    frame_index   INTEGER,
    value         REAL,
    unit          TEXT NOT NULL DEFAULT 'px',
    source        TEXT NOT NULL DEFAULT 'ai',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_analysis_configs (
    media_id TEXT PRIMARY KEY REFERENCES media_assets(id) ON DELETE CASCADE,
    config_json TEXT NOT NULL,
    source_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS analysis_frames (
    run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    frame_index INTEGER NOT NULL,
    time_s REAL NOT NULL,
    ai_json TEXT NOT NULL,
    final_json TEXT,
    PRIMARY KEY (run_id, frame_index)
);
CREATE TABLE IF NOT EXISTS droplet_observations (
    run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    frame_index INTEGER NOT NULL,
    blobs_json TEXT NOT NULL,
    PRIMARY KEY (run_id, frame_index)
);
CREATE TABLE IF NOT EXISTS measurement_reviews (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    frame_index INTEGER NOT NULL,
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_measurements_run ON measurements(analysis_run_id, time_s);

CREATE TABLE IF NOT EXISTS event_passes (
    id TEXT PRIMARY KEY,
    analysis_run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    media_id TEXT NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    config_json TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0,
    error_message TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS event_metadata (
    event_id TEXT PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
    pass_id TEXT NOT NULL REFERENCES event_passes(id) ON DELETE CASCADE,
    important INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS event_evidence_views (
    event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    evidence_index INTEGER NOT NULL,
    viewed_at TEXT NOT NULL,
    PRIMARY KEY(event_id,evidence_index)
);
CREATE INDEX IF NOT EXISTS idx_event_pass_run ON event_passes(analysis_run_id,created_at);
CREATE INDEX IF NOT EXISTS idx_analysis_time ON analysis_frames(run_id,time_s);
CREATE TABLE IF NOT EXISTS analysis_checkpoints (
 run_id TEXT PRIMARY KEY REFERENCES analysis_runs(id) ON DELETE CASCADE,
 state_json TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cloud_settings (
 id INTEGER PRIMARY KEY CHECK(id=1), config_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cloud_drafts (
 id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, created_at TEXT NOT NULL, task_id TEXT
);
CREATE TABLE IF NOT EXISTS cloud_results (
 task_id TEXT PRIMARY KEY REFERENCES tasks(id), draft_id TEXT NOT NULL,
 response_text TEXT NOT NULL, usage_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_run ON tasks(task_type,run_id) WHERE run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status,created_at);

"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Database:
    """Thin wrapper around one project's SQLite file."""

    def __init__(self, path: Path):
        self.path = Path(path)

    # 每次调用创建独立 SQLite 连接。
    # 上下文正常退出时提交，异常时回滚，最后关闭连接。
    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            # MODIFY: Close the connection even when initialization fails.
            # SQLite 外键开关作用于单个连接。每次开启，确保删除项目引用时按定义处理关联记录。
            # 事务边界与连接生命周期绑定：调用方只需负责 SQL，异常会在离开上下文前回滚并向上抛出。
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # 初始化表结构并执行已有版本的升级。
    # 外键关联和迁移顺序关系到项目历史的完整性。
    def initialize(self) -> None:
        with self.connect() as conn:
            current = conn.execute("PRAGMA user_version").fetchone()[0]
            # 新软件可以逐版升级旧项目；反向打开较新数据库则拒绝，避免旧代码误改未知结构。
            if current > SCHEMA_VERSION:
                raise conflict("项目数据库由更新版本的 FlameSense 创建，请升级软件后打开。", "project_schema_too_new")
            has_project = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project'").fetchone()
            if current < 2 and has_project:
                backup_path = self.path.with_name("project.db.pre-v2.bak")
                if not backup_path.exists():
                    backup = sqlite3.connect(backup_path)
                    copied = False
                    try:
                        conn.backup(backup)
                        copied = True
                    finally:
                        backup.close()
                        if not copied:
                            backup_path.unlink(missing_ok=True)
            if current == 2 and has_project:
                backup_path = self.path.with_name("project.db.pre-v3.bak")
                if not backup_path.exists():
                    backup = sqlite3.connect(backup_path)
                    try:
                        conn.backup(backup)
                    except Exception:
                        backup.close()
                        backup_path.unlink(missing_ok=True)
                        raise
                    finally:
                        backup.close()
            if current == 3 and has_project:
                backup_path = self.path.with_name("project.db.pre-v4.bak")
                if not backup_path.exists():
                    backup = sqlite3.connect(backup_path)
                    try:
                        conn.backup(backup)
                    finally:
                        backup.close()
            # 升级前保留一份原库备份，再应用幂等建表和列迁移，降低项目数据升级失败的恢复成本。
            conn.executescript(SCHEMA)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(analysis_runs)")}
            for name, definition in (("progress", "REAL NOT NULL DEFAULT 0"),
                                     ("error_message", "TEXT"), ("processed_frames", "INTEGER NOT NULL DEFAULT 0")):
                if name not in columns:
                    conn.execute(f"ALTER TABLE analysis_runs ADD COLUMN {name} {definition}")
            if current < SCHEMA_VERSION:
                conn.execute("UPDATE project SET schema_version = ?", (SCHEMA_VERSION,))
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def query_all(self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self.connect() as conn:
            cur = conn.execute(sql, params)
            return cur.rowcount

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        with self.connect() as conn:
            row = conn.execute(sql, params).fetchone()
            return row[0] if row else None
