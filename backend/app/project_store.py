# 文件职责：创建、打开、校验和切换当前项目，维护项目清单与最近记录。
"""项目生命周期：创建、打开、关闭、最近项目和完整性校验。"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any

from .config import APP_VERSION, SCHEMA_VERSION, USER_HOME
from .db import Database, now_iso
from .errors import AppError, bad_request, conflict, not_found
from .models import (
    ProjectSummary,
    RecentProject,
    ValidationIssue,
    ValidationReport,
)

log = logging.getLogger(__name__)

MANIFEST_NAME = "project.fireproj"
DB_NAME = "project.db"
SUBDIRS = ("media", "analysis", "cache", "reports", "logs")

RECENT_LIMIT = 12


# 先在同目录写临时文件再替换目标，避免进程中断时留下半份项目清单。
def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise bad_request(f"项目文件无法解析：{path.name} ({exc})", "manifest_invalid") from exc
    # MODIFY: JSON values such as null and arrays are not project manifests.
    if not isinstance(payload, dict):
        raise bad_request("项目文件必须是 JSON 对象", "manifest_invalid")
    return payload


# 保存当前项目目录、清单与数据库入口。
# 后台任务持有自身的项目上下文。
class ProjectContext:
    def __init__(self, root: Path, manifest: dict[str, Any], db: Database):
        self.root = root
        self.manifest = manifest
        self.db = db
        self.log_handler: logging.Handler | None = None

    @property
    def id(self) -> str:
        return self.manifest["project_id"]

    @property
    def name(self) -> str:
        return self.manifest.get("name", self.root.name)

    def attach_file_logging(self) -> None:
        log_dir = self.root / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_dir / "app.log", encoding="utf-8")
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        )
        handler.setLevel(logging.INFO)
        logging.getLogger().addHandler(handler)
        self.log_handler = handler

    def detach_file_logging(self) -> None:
        if self.log_handler is not None:
            logging.getLogger().removeHandler(self.log_handler)
            self.log_handler.close()
            self.log_handler = None


class ProjectStore:
    """Owns the single project that this backend process currently serves."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._current: ProjectContext | None = None
        self._recent_path = USER_HOME / "recent.json"

    # ---------------------------------------------------------------- current
    def current(self) -> ProjectContext:
        with self._lock:
            if self._current is None:
                raise AppError(409, "尚未打开项目", "no_project")
            return self._current

    def maybe_current(self) -> ProjectContext | None:
        with self._lock:
            return self._current

    @property
    def is_open(self) -> bool:
        return self._current is not None

    # ----------------------------------------------------------------- create
    # 初始化项目清单与数据库。
    # 创建前验证目标目录，避免覆盖已有非空目录。
    def create(self, path: str, name: str, description: str = "") -> ProjectContext:
        root = Path(path).expanduser().resolve()
        name = name.strip()
        if not name:
            raise bad_request("项目名称不能为空", "invalid_name")
        if root.exists() and not root.is_dir():
            raise bad_request(f"目标路径不是文件夹：{root}", "not_a_directory")
        if root.exists() and any(root.iterdir()):
            raise conflict(f"目标文件夹非空，请选择其他位置：{root}", "folder_not_empty")

        root.mkdir(parents=True, exist_ok=True)
        for sub in SUBDIRS:
            (root / sub).mkdir(exist_ok=True)

        project_id = str(uuid.uuid4())
        created = now_iso()
        manifest = {
            "format": "flamesense-project",
            "schema_version": SCHEMA_VERSION,
            "project_id": project_id,
            "name": name,
            "description": description.strip(),
            "created_at": created,
            "updated_at": created,
            "app_version": APP_VERSION,
        }
        _atomic_write(root / MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))

        db = Database(root / DB_NAME)
        db.initialize()
        db.execute(
            "INSERT INTO project (id, name, description, root_path, created_at, updated_at, schema_version)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                project_id,
                name,
                manifest["description"],
                str(root),
                created,
                created,
                SCHEMA_VERSION,
            ),
        )
        log.info("created project %s at %s", name, root)
        return self._activate(root, manifest, db)

    # ------------------------------------------------------------------- open
    # 读取磁盘清单，检查项目结构并初始化兼容数据库后激活。
    def open(self, path: str) -> ProjectContext:
        target = Path(path).expanduser()
        if target.suffix.lower() == ".fireproj":
            root = target.parent
        else:
            root = target
        root = root.resolve()
        manifest_path = root / MANIFEST_NAME
        if not manifest_path.is_file():
            raise not_found(
                f"未找到项目文件 {MANIFEST_NAME}：{root}。"
                "请选择包含该文件的项目文件夹，或新建项目。",
                "manifest_missing",
            )
        manifest = _read_json(manifest_path)
        if manifest.get("format") != "flamesense-project":
            raise bad_request("所选文件不是 FlameSense 项目", "manifest_invalid")
        if not isinstance(manifest.get("project_id"), str) or not manifest["project_id"].strip():
            raise bad_request("项目文件缺少 project_id", "manifest_invalid")
        # 旧清单可能没有版本。出现更高版本时在创建或初始化数据库之前退出。
        version = manifest.get("schema_version", 1)
        if type(version) is not int or version < 1:
            raise bad_request("项目文件的 schema_version 必须是正整数", "manifest_invalid")
        if version > SCHEMA_VERSION:
            raise conflict("项目由更新版本的 FlameSense 创建，请升级软件后打开。", "project_schema_too_new")
        # MODIFY: Validate types before passing manifest fields to SQLite.
        for field in ("name", "description", "created_at", "updated_at"):
            if field in manifest and not isinstance(manifest[field], str):
                raise bad_request(f"项目文件字段 {field} 必须是文本", "manifest_invalid")

        db_path = root / DB_NAME
        db = Database(db_path)
        db.initialize()

        row = db.query_one("SELECT * FROM project WHERE id = ?", (manifest["project_id"],))
        if row is None:
            # Manifest survived but the database was recreated/copied.
            created = manifest.get("created_at", now_iso())
            db.execute(
                "INSERT INTO project (id, name, description, root_path, created_at, updated_at, schema_version)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    manifest["project_id"],
                    manifest.get("name", root.name),
                    manifest.get("description", ""),
                    str(root),
                    created,
                    now_iso(),
                    SCHEMA_VERSION,
                ),
            )
            log.warning("recreated missing project row for %s", manifest["project_id"])

        return self._activate(root, manifest, db)

    # 切换当前项目，更新文件日志和最近项目记录。
    # 调用者已完成目录与数据库校验。
    def _activate(self, root: Path, manifest: dict[str, Any], db: Database) -> ProjectContext:
        with self._lock:
            # 同一进程只服务一个当前项目；切换时先摘除旧项目日志，避免后续日志写入错误目录。
            if self._current is not None:
                self._current.detach_file_logging()
            ctx = ProjectContext(root, manifest, db)
            manifest["schema_version"] = SCHEMA_VERSION
            ctx.attach_file_logging()

            row = db.query_one("SELECT id, name, description, root_path FROM project LIMIT 1")
            if row:
                manifest["name"] = row["name"]
                manifest["description"] = row["description"]
                if row.get("root_path") != str(root):
                    # 项目目录可被移动或复制；打开后将数据库记录修正为当前实际路径。
                    db.execute(
                        "UPDATE project SET root_path = ?, updated_at = ? WHERE id = ?",
                        (str(root), now_iso(), row["id"]),
                    )
            self._current = ctx
            self._touch_recent(ctx, root)
        self._touch_updated_at(ctx)
        log.info("opened project %s (%s)", ctx.name, root)
        return ctx

    def close(self) -> None:
        with self._lock:
            if self._current is not None:
                # 关闭只解除后端当前项目和日志绑定，不删除磁盘上的项目数据。
                self._current.detach_file_logging()
                self._current = None
                log.info("project closed")

    # ---------------------------------------------------------------- summary
    def summary(self, ctx: ProjectContext | None = None) -> ProjectSummary:
        ctx = ctx or self.current()
        media_count = int(ctx.db.scalar("SELECT COUNT(*) FROM media_assets") or 0)
        group_count = int(ctx.db.scalar("SELECT COUNT(*) FROM experiment_groups") or 0)
        row = ctx.db.query_one("SELECT * FROM project LIMIT 1") or {}
        return ProjectSummary(
            id=ctx.id,
            name=row.get("name", ctx.name),
            description=row.get("description", ""),
            root_path=str(ctx.root),
            created_at=row.get("created_at", ""),
            updated_at=row.get("updated_at", ""),
            schema_version=int(row.get("schema_version", SCHEMA_VERSION)),
            media_count=media_count,
            group_count=group_count,
            db_path=str(ctx.root / DB_NAME),
            manifest_path=str(ctx.root / MANIFEST_NAME),
        )

    def update(self, name: str | None, description: str | None) -> ProjectSummary:
        ctx = self.current()
        if name is not None:
            name = name.strip()
            if not name:
                raise bad_request("项目名称不能为空", "invalid_name")
        with ctx.db.connect() as conn:
            if name is not None:
                conn.execute("UPDATE project SET name = ? WHERE id = ?", (name, ctx.id))
                ctx.manifest["name"] = name
            if description is not None:
                conn.execute(
                    "UPDATE project SET description = ? WHERE id = ?", (description, ctx.id)
                )
                ctx.manifest["description"] = description
            conn.execute(
                "UPDATE project SET updated_at = ? WHERE id = ?", (now_iso(), ctx.id)
            )
        self._persist_manifest(ctx)
        if name is not None:
            self._rename_recent(ctx.root, name)
        return self.summary(ctx)

    def _rename_recent(self, root: Path, name: str) -> None:
        entries = self._load_recent()
        changed = False
        for entry in entries:
            try:
                if Path(entry.get("path", "")).resolve() == root:
                    entry["name"] = name
                    changed = True
            except OSError:
                continue
        if changed:
            self._save_recent(entries)

    def _touch_updated_at(self, ctx: ProjectContext) -> None:
        stamp = now_iso()
        ctx.db.execute("UPDATE project SET updated_at = ? WHERE id = ?", (stamp, ctx.id))
        ctx.manifest["updated_at"] = stamp
        self._persist_manifest(ctx)

    def _persist_manifest(self, ctx: ProjectContext) -> None:
        ctx.manifest["updated_at"] = now_iso()
        _atomic_write(
            ctx.root / MANIFEST_NAME,
            json.dumps(ctx.manifest, ensure_ascii=False, indent=2),
        )

    # ----------------------------------------------------------------- recent
    def _touch_recent(self, ctx: ProjectContext, root: Path) -> None:
        entries = self._load_recent()
        entries = [e for e in entries if Path(e.get("path", "")).resolve() != root]
        entries.insert(
            0,
            {
                "id": ctx.id,
                "name": ctx.name,
                "path": str(root),
                "opened_at": now_iso(),
            },
        )
        self._save_recent(entries[:RECENT_LIMIT])

    # 移除启动页中的一条历史记录。
    # 项目目录和数据仍留在磁盘。
    def remove_recent(self, path: str) -> None:
        target = Path(path).expanduser().resolve()
        entries = [e for e in self._load_recent() if Path(e["path"]).resolve() != target]
        self._save_recent(entries)

    def recent(self) -> list[RecentProject]:
        out: list[RecentProject] = []
        for entry in self._load_recent():
            p = Path(entry.get("path", ""))
            exists = (p / MANIFEST_NAME).is_file()
            out.append(
                RecentProject(
                    id=entry.get("id", ""),
                    name=entry.get("name", p.name),
                    path=str(p),
                    opened_at=entry.get("opened_at", ""),
                    exists=exists,
                )
            )
        return out

    def _load_recent(self) -> list[dict[str, Any]]:
        if not self._recent_path.exists():
            return []
        try:
            data = json.loads(self._recent_path.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return []
            # MODIFY: Ignore corrupt entries without losing valid history.
            entries = []
            for entry in data:
                if not isinstance(entry, dict):
                    continue
                path = entry.get("path")
                if not isinstance(path, str) or not path.strip() or "\x00" in path:
                    continue
                if any(not isinstance(entry.get(key, ""), str)
                       for key in ("id", "name", "opened_at")):
                    continue
                entries.append(entry)
            return entries
        except (OSError, UnicodeError, json.JSONDecodeError):
            return []

    def _save_recent(self, entries: list[dict[str, Any]]) -> None:
        _atomic_write(
            self._recent_path, json.dumps(entries, ensure_ascii=False, indent=2)
        )

    # --------------------------------------------------------------- validate
    # 检查项目目录和媒体引用，返回可供前端定位的校验结果。
    def validate(self) -> ValidationReport:
        ctx = self.current()
        rows = ctx.db.query_all("SELECT id, file_path, display_name, status FROM media_assets")
        issues: list[ValidationIssue] = []
        missing = 0
        for row in rows:
            p = Path(row["file_path"])
            if not p.is_file():
                missing += 1
                issues.append(
                    ValidationIssue(
                        level="error",
                        code="media_missing",
                        message=f"视频文件不可访问：{row['display_name']}",
                        media_id=row["id"],
                        path=row["file_path"],
                    )
                )
        if not rows:
            issues.append(
                ValidationIssue(
                    level="info", code="no_media", message="项目尚无视频素材，可通过“导入视频”添加。"
                )
            )
        manifest_ok = (ctx.root / MANIFEST_NAME).is_file()
        if not manifest_ok:
            issues.append(
                ValidationIssue(
                    level="error", code="manifest_missing", message="项目清单文件缺失，保存可能失败。"
                )
            )
        return ValidationReport(
            ok=not any(i.level == "error" for i in issues),
            project_id=ctx.id,
            media_total=len(rows),
            media_missing=missing,
            issues=issues,
            checked_at=now_iso(),
        )

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def suggest_project_dir(base: str | None, name: str) -> str:
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip().rstrip(".")
        safe = safe or "新项目"
        base_path = Path(base) if base else Path.home() / "Documents"
        return str((base_path / safe).resolve())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
