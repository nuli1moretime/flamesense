# 第一阶段代码审查与优化报告

范围：工程骨架、项目创建/打开/关闭、最近项目、SQLite、启动页面与本机 API 防护。不新增接口或后续阶段业务；已有后续阶段文件仅用于依赖核对和回归测试。

## ① 问题清单

| 编号 | 位置 | 问题描述 | 风险等级 | 影响说明 |
| --- | --- | --- | --- | --- |
| 1 | project_store.py create | 先遍历目录再判断是否为普通文件 | 中 | 文件路径触发未捕获的目录异常 |
| 2 | project_store.py _read_json/open | 未验证 JSON 顶层类型、字段类型及编码 | 中 | null、数组、无效字段进入数据库前引发异常 |
| 3 | project_store.py _load_recent | 最近项目列表未过滤非对象、非法路径和字段类型 | 中 | 一条坏记录可阻断读取、创建或打开项目 |
| 4 | App.tsx closeProject | finally 中无条件清空项目状态 | 中 | 后端关闭失败时前后端状态不一致 |
| 5 | main.py spa_fallback | 字符串前缀判断目录归属 | 中 | 与 dist 同前缀的相邻目录可能被读取 |
| 6 | main.py guard | 生产代码放行 testserver Host | 低 | 留有非本机域名例外，不符合回环 Host 白名单 |
| 7 | main.py unhandled_error_handler | 响应直接拼接异常内容 | 中 | 内部路径或诊断信息可能暴露给调用方 |
| 8 | db.py connect | 初始化 PRAGMA 在资源清理保护范围外 | 低 | 初始化失败时连接不能确定性释放 |
| 9 | system.py logs | 为读取日志尾部加载整个文件 | 低 | 项目日志越大，占用内存越高 |
| 10 | main.py MISSING_BUILD_HTML | 提示运行不存在的 build.ps1 | 低 | 用户无法按提示恢复缺失前端产物 |

## ② 优化方案说明

1. 调整已有目录检查顺序，保留非空目录拒绝和已有文件内容。
2. 清单先校验文本编码、JSON 对象和已有字段类型，再初始化数据库；不新增清单必填字段。
3. 跳过损坏历史条目，保留有效历史，并允许后续正常更新。
4. 只有后端关闭成功才清空前端项目；失败显示错误并保留当前界面。
5. 用 Path.is_relative_to 校验静态文件归属，阻止相邻目录前缀匹配。
6. 移除 testserver 特例，并拒绝空 Host；合法回环地址调用不变。
7. 500 响应保留 code/detail 结构，使用通用错误信息；完整异常仍留在日志。这是异常分支的有意修复。
8. 将数据库初始化放入 try/finally 的资源保护范围。
9. 使用有界 deque 流式读取日志尾部，保留行数上下限及响应结构；扫描时间仍为 O(文件大小)，内存为尾部行数规模。
10. 将错误页命令更正为已有 node scripts/build.mjs。

正常业务接口和成功输出结构保持不变。坏输入拒绝、错误脱敏与关闭失败保留状态属于 bug 修复，异常行为因此有意变化。

## 需求与静态检查结论

依据 handoff 第一阶段要求核对启动工程、前后端通信、项目创建/打开、数据库持久化和失败提示。目录中实际已有后续阶段实现，本轮不删除、不扩展这些代码，也不以它们作为本次交付内容。

没有发现第一阶段 SQL 通过用户输入拼接执行的情况；项目写操作使用参数化 SQL。前端未启用 Node 集成，Electron 已设置 contextIsolation 和 sandbox。未发现硬写云端 API 密钥；本机启动令牌属于现有进程鉴权机制。

仍存在的工程限制：Electron 二进制缺失，未实测 Electron 窗口；Python 路径及离线缓存路径带机器环境约定；前端 esbuild 替代 handoff 指定的 Vite 已有历史决策；这次不迁移工具链、不安装依赖。未做真实重启进程、系统文件选择框和浏览器交互验收。现有持久化测试通过重新创建应用实例并重开数据库验证，不等于完整操作系统进程重启。

## ③ 修改后的完整代码

以下为本次修改的源文件与测试文件完整快照。实际代码已写回对应文件；前端构建产物也已更新。为避免无意义注释噪声，仅关键修改处添加 MODIFY 注释。

### backend/app/project_store.py

```python
"""Project lifecycle: create, open, close, recent list, integrity checks."""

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

    def _activate(self, root: Path, manifest: dict[str, Any], db: Database) -> ProjectContext:
        with self._lock:
            if self._current is not None:
                self._current.detach_file_logging()
            ctx = ProjectContext(root, manifest, db)
            ctx.attach_file_logging()

            row = db.query_one("SELECT id, name, description, root_path FROM project LIMIT 1")
            if row:
                manifest["name"] = row["name"]
                manifest["description"] = row["description"]
                if row.get("root_path") != str(root):
                    # The folder was moved/copied; keep the stored location honest.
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
```

### backend/app/main.py

```python
"""FlameSense local backend.

Serves the React workspace from the same loopback origin as the JSON API so the
desktop shell needs no CORS exceptions, and guards every /api call with a
per-process token that the launcher passes to the renderer.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import config
from .api import library, project, system
from .config import (
    ALLOWED_HOSTS,
    API_TOKEN,
    APP_NAME,
    APP_VERSION,
    DEFAULT_PORT,
    FRONTEND_DIST,
    HOST,
    PORT_SCAN_LIMIT,
    RUNTIME_DIR,
    ensure_directories,
)
from .errors import AppError
from .state import store

log = logging.getLogger("flamesense")

MISSING_BUILD_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>FlameSense</title>
<style>
 body{font-family:"Segoe UI","Microsoft YaHei",sans-serif;background:#11141a;color:#e6e9ef;
      display:flex;align-items:center;justify-content:center;height:100vh;margin:0}
 .card{max-width:560px;padding:32px 36px;background:#1a1f27;border:1px solid #2b323d;border-radius:12px}
 h1{font-size:20px;margin:0 0 12px;color:#ff8a5c}
 code{background:#0d1015;padding:2px 6px;border-radius:4px;color:#ffd7a8}
 p{line-height:1.65;color:#aab3c0}
</style></head><body><div class="card">
<h1>前端资源尚未构建</h1>
<p>后端已经启动，但没有找到 <code>frontend/dist/app.js</code>。</p>
<p>请运行 <code>node scripts/build.mjs</code> 后刷新本页面。</p>
</div></body></html>"""


def setup_logging() -> None:
    ensure_directories()
    root = logging.getLogger()
    if any(getattr(h, "_flamesense", False) for h in root.handlers):
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    stream._flamesense = True  # type: ignore[attr-defined]
    root.addHandler(stream)

    from logging.handlers import RotatingFileHandler

    file_handler = RotatingFileHandler(
        config.USER_HOME / "logs" / "app.log",
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    file_handler._flamesense = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    log.info("%s backend %s starting on %s", APP_NAME, APP_VERSION, HOST)
    yield
    store.close()
    log.info("backend stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title=f"{APP_NAME} local API",
        version=APP_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    # ------------------------------------------------------------ middleware
    @app.middleware("http")
    async def guard(request: Request, call_next):
        raw_host = request.headers.get("host", "")
        hostname = raw_host.split(":")[0].strip().lower()
        if not hostname or hostname not in ALLOWED_HOSTS:
            return JSONResponse(status_code=403, content={"detail": "非本机访问已被拒绝", "code": "host_forbidden"})
        path = request.url.path
        if path.startswith("/api/") and path not in ("/api/health",):
            # Media elements (<video>, <img>) cannot attach headers, so the
            # same per-process token is also accepted as a query parameter.
            supplied = request.headers.get("x-flame-token", "") or request.query_params.get(
                "flame_token", ""
            )
            if supplied != API_TOKEN:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "访问令牌无效，请通过桌面启动器重新打开应用", "code": "unauthorized"},
                )
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    # ---------------------------------------------------------------- errors
    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        log.info("app error %s: %s", exc.code, exc.message)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "code": exc.code, "extra": exc.extra},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": str(exc.detail), "code": "http_error"},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        field = ".".join(str(p) for p in first.get("loc", [])[1:]) or "请求"
        return JSONResponse(
            status_code=422,
            content={"detail": f"参数校验失败：{field} {first.get('msg', '')}".strip(), "code": "validation_error"},
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "后端内部错误，请查看日志了解详情", "code": "internal_error"},
        )

    # ------------------------------------------------------------------ api
    app.include_router(system.router, prefix="/api")
    app.include_router(project.router, prefix="/api")
    app.include_router(library.router, prefix="/api")

    # -------------------------------------------------------------- statics
    def boot_payload(request: Request) -> str:
        payload = {
            "token": API_TOKEN,
            "appName": APP_NAME,
            "appVersion": APP_VERSION,
            "mode": request.headers.get("x-flame-shell", "browser"),
            "apiBase": "/api",
        }
        return json.dumps(payload, ensure_ascii=False)

    def render_index(request: Request) -> HTMLResponse:
        index_path = FRONTEND_DIST / "index.html"
        if not index_path.is_file():
            return HTMLResponse(MISSING_BUILD_HTML, status_code=503)
        html = index_path.read_text(encoding="utf-8")
        boot = f'<script>window.__FLAME_BOOT__ = {boot_payload(request)};</script>'
        html = html.replace("<!-- FLAME_BOOT -->", boot)
        return HTMLResponse(
            html,
            headers={"Cache-Control": "no-store, must-revalidate"},
        )

    if FRONTEND_DIST.is_dir():
        app.mount("/static", StaticFiles(directory=FRONTEND_DIST), name="static")

    @app.get("/", include_in_schema=False)
    def index(request: Request):
        return render_index(request)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        icon = FRONTEND_DIST / "favicon.svg"
        if icon.is_file():
            return Response(icon.read_bytes(), media_type="image/svg+xml")
        return Response(status_code=204)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str, request: Request):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "接口不存在", "code": "not_found"})
        candidate = (FRONTEND_DIST / full_path).resolve()
        if (
            full_path
            and candidate.is_file()
            and candidate.is_relative_to(FRONTEND_DIST.resolve())
        ):
            return Response(candidate.read_bytes())
        return render_index(request)

    return app


app = create_app()


# --------------------------------------------------------------------- entry
def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, port))
            return True
        except OSError:
            return False


def choose_port(preferred: int) -> int:
    if _port_free(preferred):
        return preferred
    for offset in range(1, PORT_SCAN_LIMIT + 1):
        if _port_free(preferred + offset):
            return preferred + offset
    raise SystemExit(f"no free port in {preferred}-{preferred + PORT_SCAN_LIMIT}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FlameSense local backend")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-write-runtime", action="store_true")
    args = parser.parse_args(argv)

    setup_logging()
    port = choose_port(args.port)
    url = f"http://{HOST}:{port}"
    if not args.no_write_runtime:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        runtime = {
            "url": url,
            "host": HOST,
            "port": port,
            "token": API_TOKEN,
            "pid": os.getpid(),
            "app_version": APP_VERSION,
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        (RUNTIME_DIR / "backend.json").write_text(
            json.dumps(runtime, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        log.info("runtime descriptor written to %s", RUNTIME_DIR / "backend.json")

    import uvicorn

    uvicorn.run(app, host=HOST, port=port, log_level="info", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### backend/app/db.py

```python
"""SQLite persistence layer.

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
from typing import Any, Iterator, Sequence

from .config import SCHEMA_VERSION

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
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Database:
    """Thin wrapper around one project's SQLite file."""

    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            # MODIFY: Close the connection even when initialization fails.
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            current = conn.execute("PRAGMA user_version").fetchone()[0]
            if current < SCHEMA_VERSION:
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def query_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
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
```

### backend/app/api/system.py

```python
"""System endpoints: health, environment info, native dialogs, log access."""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections import deque
from pathlib import Path

from fastapi import APIRouter

from ..config import (
    APP_NAME,
    APP_VERSION,
    FRONTEND_DIST,
    HOST,
    REPO_ROOT,
    RUNTIME_DIR,
    USER_HOME,
    VIDEO_EXTENSIONS,
)
from ..errors import AppError, bad_request
from ..models import (
    HealthResponse,
    PickFilesRequest,
    PickFolderRequest,
    PickResult,
    SystemInfo,
)
from ..state import store

router = APIRouter(tags=["system"])

_STARTED_AT = time.time()

_DIALOG_SCRIPT = Path(__file__).resolve().parents[1] / "resources" / "dialog.ps1"


def _powershell_path() -> Path | None:
    candidates = [
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32"
        / "WindowsPowerShell"
        / "v1.0"
        / "powershell.exe",
        shutil.which("pwsh") or "",
        shutil.which("powershell") or "",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def dialog_available() -> bool:
    return _powershell_path() is not None and _DIALOG_SCRIPT.is_file()


def opencv_version() -> str | None:
    try:
        import cv2

        return cv2.__version__
    except Exception:
        return None


def electron_available() -> bool:
    exe = REPO_ROOT / "node_modules" / "electron" / "dist" / "electron.exe"
    return exe.is_file()


def _video_filter() -> str:
    patterns = ";".join(f"*{ext}" for ext in sorted(VIDEO_EXTENSIONS))
    return f"视频文件|{patterns}|所有文件|*.*"


def _run_dialog(mode: str, title: str, initial: str | None, multiple: bool) -> PickResult:
    if os.environ.get("FLAMESENSE_DISABLE_DIALOGS") == "1":
        raise AppError(501, "当前环境已禁用系统对话框，请手动输入路径", "dialogs_disabled")
    ps = _powershell_path()
    if ps is None or not _DIALOG_SCRIPT.is_file():
        raise AppError(501, "未找到 Windows PowerShell，无法打开系统文件选择框", "dialogs_unavailable")

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    out_file = RUNTIME_DIR / f"dialog-{uuid.uuid4().hex}.json"
    args = [
        str(ps),
        "-NoProfile",
        "-STA",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(_DIALOG_SCRIPT),
        "-Mode",
        mode,
        "-Title",
        title or "选择",
        "-Filter",
        _video_filter(),
        "-OutFile",
        str(out_file),
    ]
    if initial:
        args.extend(["-Initial", initial])

    try:
        subprocess.run(
            args,
            timeout=300,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not out_file.is_file():
            raise AppError(500, "系统对话框未返回结果", "dialog_failed")
        payload = json.loads(out_file.read_text(encoding="utf-8-sig"))
    except subprocess.TimeoutExpired as exc:
        raise AppError(504, "系统对话框等待超时", "dialog_timeout") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise AppError(500, f"系统对话框调用失败：{exc}", "dialog_failed") from exc
    finally:
        out_file.unlink(missing_ok=True)

    paths = [str(p) for p in payload.get("paths", []) if p]
    return PickResult(paths=paths, cancelled=bool(payload.get("cancelled", not paths)))


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        app=APP_NAME,
        version=APP_VERSION,
        project_open=store.is_open,
        python=sys.version.split()[0],
        opencv=opencv_version(),
        platform=platform.platform(),
        uptime_s=round(time.time() - _STARTED_AT, 2),
        token_required=True,
    )


@router.get("/system/info", response_model=SystemInfo)
def system_info() -> SystemInfo:
    return SystemInfo(
        app_version=APP_VERSION,
        repo_root=str(REPO_ROOT),
        runtime_dir=str(RUNTIME_DIR),
        user_home=str(USER_HOME),
        platform=platform.platform(),
        python_version=sys.version.split()[0],
        opencv_version=opencv_version(),
        ffmpeg_available=shutil.which("ffmpeg") is not None,
        dialogs_available=dialog_available(),
        frontend_built=(FRONTEND_DIST / "app.js").is_file(),
        electron_available=electron_available(),
        electron_note=(
            "Electron 运行时已安装"
            if electron_available()
            else "未检测到 Electron 运行时；当前以 Edge 应用窗口模式运行同一套界面"
        ),
    )


@router.post("/system/pick-folder", response_model=PickResult)
def pick_folder(payload: PickFolderRequest) -> PickResult:
    return _run_dialog("folder", payload.title, payload.initial, False)


@router.post("/system/pick-files", response_model=PickResult)
def pick_files(payload: PickFilesRequest) -> PickResult:
    return _run_dialog("files" if payload.multiple else "single", payload.title, payload.initial, payload.multiple)


@router.get("/system/recent-media-dirs")
def recent_media_dirs() -> dict[str, list[str]]:
    """Folders that previously supplied media, for picker defaults."""
    ctx = store.maybe_current()
    if ctx is None:
        return {"dirs": []}
    rows = ctx.db.query_all(
        "SELECT file_path FROM media_assets ORDER BY imported_at DESC LIMIT 20"
    )
    seen: list[str] = []
    for row in rows:
        parent = str(Path(row["file_path"]).parent)
        if parent not in seen:
            seen.append(parent)
    return {"dirs": seen[:5]}


@router.post("/system/reveal")
def reveal(payload: dict[str, str]) -> dict[str, bool]:
    path = payload.get("path", "")
    if not path or not Path(path).exists():
        raise bad_request("路径不存在", "path_missing")
    if os.name != "nt":
        raise AppError(501, "仅支持 Windows", "not_supported")
    subprocess.Popen(
        ["explorer", "/select,", str(Path(path))],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"ok": True}


@router.get("/system/logs")
def logs(lines: int = 200) -> dict[str, object]:
    lines = max(10, min(lines, 2000))
    targets = [USER_HOME / "logs" / "app.log"]
    ctx = store.maybe_current()
    if ctx is not None:
        targets.insert(0, ctx.root / "logs" / "app.log")
    out: list[dict[str, str]] = []
    for target in targets:
        if not target.is_file():
            continue
        try:
            # MODIFY: Bound memory while retaining the existing tail output.
            with target.open(encoding="utf-8", errors="replace", newline="") as source:
                content = deque(
                    (line for chunk in source for line in chunk.splitlines()),
                    maxlen=lines,
                )
        except OSError:
            continue
        out.append({"file": str(target), "tail": "\n".join(content)})
    return {"files": out, "host": HOST, "pid": os.getpid()}


@router.post("/system/open-log-folder")
def open_log_folder() -> dict[str, bool]:
    folder = USER_HOME / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        ["explorer", str(folder)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return {"ok": True}
```

### frontend/src/App.tsx

```tsx
import { useCallback, useEffect, useRef, useState } from "react";
import { api, boot } from "./api";
import type {
  ExperimentGroup,
  Health,
  ImportResponse,
  MediaAsset,
  ProjectSummary,
  RecentProject,
  SystemInfo,
  ToastMessage,
  ValidationReport,
} from "./types";
import { Welcome } from "./components/Welcome";
import { Workspace } from "./components/Workspace";
import { Toasts } from "./components/Toasts";
import { AlertIcon, FlameIcon, RefreshIcon } from "./components/Icons";

let toastCounter = 0;

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [project, setProject] = useState<ProjectSummary | null>(null);
  const [media, setMedia] = useState<MediaAsset[]>([]);
  const [groups, setGroups] = useState<ExperimentGroup[]>([]);
  const [validation, setValidation] = useState<ValidationReport | null>(null);
  const [recent, setRecent] = useState<RecentProject[]>([]);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const bootedRef = useRef(false);

  const pushToast = useCallback(
    (kind: ToastMessage["kind"], text: string, detail?: string) => {
      const id = ++toastCounter;
      setToasts((prev) => [...prev, { id, kind, text, detail }]);
      window.setTimeout(() => setToasts((prev) => prev.filter((item) => item.id !== id)), 6000);
    },
    [],
  );

  const loadRecent = useCallback(async () => {
    try {
      setRecent(await api.recentProjects());
    } catch {
      setRecent([]);
    }
  }, []);

  const loadProjectData = useCallback(async () => {
    const [tree, mediaList, report] = await Promise.all([
      api.tree(),
      api.media(),
      api.validate(),
    ]);
    setGroups(tree.groups);
    setMedia(mediaList);
    setValidation(report);
  }, []);

  const refresh = useCallback(async () => {
    const current = await api.currentProject();
    setProject(current);
    if (current) await loadProjectData();
    else {
      setMedia([]);
      setGroups([]);
      setValidation(null);
    }
    await loadRecent();
  }, [loadProjectData, loadRecent]);

  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;
    (async () => {
      try {
        const [h, i, p] = await Promise.all([api.health(), api.systemInfo(), api.currentProject()]);
        setHealth(h);
        setInfo(i);
        setProject(p);
        if (p) {
          const [tree, mediaList, report, recents] = await Promise.all([
            api.tree(),
            api.media(),
            api.validate(),
            api.recentProjects(),
          ]);
          setGroups(tree.groups);
          setMedia(mediaList);
          setValidation(report);
          setRecent(recents);
          if (reportHasErrors(report)) {
            pushToast("warning", "项目存在需要处理的问题", `${report.media_missing} 条视频文件不可访问`);
          }
        } else {
          setRecent(await api.recentProjects());
        }
      } catch (error) {
        setBootError((error as Error).message);
      } finally {
        setBooting(false);
      }
    })();
  }, [pushToast]);

  useEffect(() => {
    const timer = window.setInterval(async () => {
      try {
        setHealth(await api.health());
      } catch {
        setHealth(null);
      }
    }, 15000);
    return () => window.clearInterval(timer);
  }, []);

  const createProject = async (name: string, path: string, description: string) => {
    setBusy(true);
    try {
      const created = await api.createProject(name, path, description);
      setProject(created);
      await loadProjectData();
      await loadRecent();
      pushToast("success", "项目已创建", created.root_path);
    } finally {
      setBusy(false);
    }
  };

  const openProject = async (path: string) => {
    setBusy(true);
    try {
      const opened = await api.openProject(path);
      setProject(opened);
      await loadProjectData();
      await loadRecent();
      pushToast("success", `已打开「${opened.name}」`);
    } finally {
      setBusy(false);
    }
  };

  const closeProject = async () => {
    if (!window.confirm("关闭当前项目？未保存的界面状态会丢失，项目数据已实时写入磁盘。")) return;
    try {
      await api.closeProject();
      setProject(null);
      setMedia([]);
      setGroups([]);
      setValidation(null);
      await loadRecent();
    } catch (error) {
      // MODIFY: Keep the project visible when the backend rejects closing it.
      pushToast("error", "关闭项目失败", (error as Error).message);
    }
  };

  const importMedia = async (paths: string[], options?: { groupId?: string; conditionId?: string }) => {
    const response: ImportResponse = await api.importMedia(paths, options);
    await loadProjectData();
    await loadRecent();
    return response;
  };

  const runValidation = async () => {
    try {
      setValidation(await api.validate());
    } catch (error) {
      pushToast("error", "校验失败", (error as Error).message);
    }
  };

  const withRefresh = async (action: () => Promise<unknown>, success?: string) => {
    try {
      await action();
      await loadProjectData();
      if (success) pushToast("success", success);
    } catch (error) {
      pushToast("error", "操作失败", (error as Error).message);
      throw error;
    }
  };

  if (booting) {
    return (
      <div className="boot-screen">
        <div className="boot-mark">
          <FlameIcon size={34} />
        </div>
        <h1>FlameSense</h1>
        <p>正在连接本地分析服务…</p>
        <span className="boot-version">v{boot.appVersion}</span>
      </div>
    );
  }

  if (bootError) {
    return (
      <div className="boot-screen error">
        <div className="boot-mark error">
          <AlertIcon size={30} />
        </div>
        <h1>本地后端未响应</h1>
        <p>{bootError}</p>
        <div className="boot-actions">
          <button
            className="btn primary"
            onClick={() => {
              setBootError(null);
              setBooting(true);
              window.location.reload();
            }}
          >
            <RefreshIcon size={15} /> 重新连接
          </button>
        </div>
        <pre className="boot-help">
          请在项目根目录运行 scripts\start.ps1，或双击 scripts\start.bat 重新启动桌面外壳。
        </pre>
      </div>
    );
  }

  return (
    <>
      {project ? (
        <Workspace
          project={project}
          media={media}
          groups={groups}
          validation={validation}
          health={health}
          info={info}
          onImport={importMedia}
          onRefresh={refresh}
          onCloseProject={closeProject}
          onValidate={runValidation}
          onToast={pushToast}
          onNewGroup={(name) => withRefresh(() => api.createGroup(name))}
          onNewCondition={(groupId, name) => withRefresh(() => api.createCondition(groupId, name))}
          onDeleteGroup={(group) => withRefresh(() => api.deleteGroup(group.id))}
          onDeleteCondition={(conditionId) => withRefresh(() => api.deleteCondition(conditionId))}
          onRename={(mediaId, name) => withRefresh(() => api.updateMedia(mediaId, { displayName: name }))}
          onAssign={(mediaId, patch) => withRefresh(() => api.updateMedia(mediaId, patch))}
          onDeleteMedia={(mediaId) => withRefresh(() => api.deleteMedia(mediaId))}
          onRelink={(mediaId, path) => withRefresh(() => api.relinkMedia(mediaId, path))}
          onReprobe={(mediaId) => withRefresh(() => api.reprobeMedia(mediaId))}
        />
      ) : (
        <Welcome
          health={health}
          info={info}
          recent={recent}
          busy={busy}
          onCreate={createProject}
          onOpen={openProject}
          onRefreshRecent={loadRecent}
          onRemoveRecent={async (path) => {
            try {
              await api.removeRecent(path);
              await loadRecent();
            } catch (error) {
              pushToast("error", "无法移除记录", (error as Error).message);
            }
          }}
        />
      )}
      <Toasts toasts={toasts} onDismiss={(id) => setToasts((prev) => prev.filter((t) => t.id !== id))} />
    </>
  );
}

function reportHasErrors(report: ValidationReport): boolean {
  return report.issues.some((issue) => issue.level === "error");
}
```

### backend/tests/test_project.py

```python
"""Project lifecycle: create, persist, reopen, validate, guard rails."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from app.main import create_app
from app.project_store import MANIFEST_NAME
from app.state import store


def _create(client, folder: Path, name: str = "阻燃电缆燃烧实验"):
    return client.post(
        "/api/project/create",
        json={"name": name, "path": str(folder), "description": "手交验收"},
    )


def test_create_writes_manifest_and_database(client, project_dir):
    res = _create(client, project_dir)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["name"] == "阻燃电缆燃烧实验"
    assert body["root_path"] == str(project_dir)
    assert body["media_count"] == 0

    manifest = json.loads((project_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["format"] == "flamesense-project"
    assert manifest["project_id"] == body["id"]

    for sub in ("media", "analysis", "cache", "reports", "logs"):
        assert (project_dir / sub).is_dir(), sub
    assert (project_dir / "project.db").is_file()


def test_project_survives_backend_restart(client, project_dir):
    created = _create(client, project_dir).json()
    client.post("/api/project/close")

    # Simulate a fresh backend process: new app instance, empty in-memory state.
    store.close()
    app2 = create_app()
    with TestClient(app2, base_url="http://127.0.0.1") as c2:
        c2.headers.update({"X-Flame-Token": "test-token"})
        assert c2.get("/api/project").json() is None
        opened = c2.post("/api/project/open", json={"path": str(project_dir)})
        assert opened.status_code == 200, opened.text
        assert opened.json()["id"] == created["id"]
        assert opened.json()["created_at"] == created["created_at"]
        recents = c2.get("/api/project/recent").json()
        assert any(r["path"] == str(project_dir) for r in recents)
    store.close()


def test_open_accepts_manifest_path(client, project_dir):
    _create(client, project_dir)
    res = client.post(
        "/api/project/open", json={"path": str(project_dir / MANIFEST_NAME)}
    )
    assert res.status_code == 200


def test_open_errors_are_explicit(client, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    res = client.post("/api/project/open", json={"path": str(empty)})
    assert res.status_code == 404
    assert res.json()["code"] == "manifest_missing"

    junk = tmp_path / "junk"
    junk.mkdir()
    (junk / MANIFEST_NAME).write_text("{not json", encoding="utf-8")
    res = client.post("/api/project/open", json={"path": str(junk)})
    assert res.status_code == 400
    assert res.json()["code"] == "manifest_invalid"


def test_refuses_non_empty_folder(client, tmp_path):
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "notes.txt").write_text("keep me", encoding="utf-8")
    res = _create(client, busy, "冲突项目")
    assert res.status_code == 409
    assert res.json()["code"] == "folder_not_empty"
    assert (busy / "notes.txt").read_text(encoding="utf-8") == "keep me"


def test_rename_project_updates_manifest(client, project_dir):
    _create(client, project_dir)
    res = client.patch("/api/project", json={"name": "改名后的项目", "description": "第二版"})
    assert res.status_code == 200
    assert res.json()["name"] == "改名后的项目"
    manifest = json.loads((project_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["name"] == "改名后的项目"
    assert manifest["description"] == "第二版"
    assert res.json()["updated_at"] >= res.json()["created_at"]


def test_validate_reports_missing_media(client, project_dir, synthetic_video, tmp_path):
    _create(client, project_dir)
    imported = client.post(
        "/api/media/import", json={"paths": [str(synthetic_video)]}
    ).json()
    assert imported["imported"] == 1

    moved = tmp_path / "moved-away.mp4"
    synthetic_video.replace(moved)
    try:
        report = client.get("/api/project/validate").json()
        assert report["ok"] is False
        assert report["media_missing"] == 1
        codes = [i["code"] for i in report["issues"]]
        assert "media_missing" in codes
        listed = client.get("/api/media").json()
        assert listed[0]["status"] == "missing"
        assert listed[0]["file_exists"] is False
    finally:
        moved.replace(synthetic_video)


def test_api_requires_token(project_dir):
    store.close()
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/api/project").status_code == 401
        assert c.get("/api/health").status_code == 200
        bad_host = c.get("/api/health", headers={"Host": "evil.example.com"})
        assert bad_host.status_code == 403
    store.close()


def test_suggest_path_sanitises_name(client):
    res = client.get("/api/project/suggest-path", params={"name": "a/b:c*实验"})
    assert res.status_code == 200
    suggested = Path(res.json()["path"])
    assert suggested.name == "abc实验"


def test_create_rejects_file_path(client, tmp_path):
    target = tmp_path / "existing.txt"
    target.write_text("preserve", encoding="utf-8")
    response = _create(client, target)
    assert response.status_code == 400
    assert response.json()["code"] == "not_a_directory"
    assert target.read_text(encoding="utf-8") == "preserve"


@pytest.mark.parametrize("payload", [None, [], "manifest", 42,
    {"format": "flamesense-project", "project_id": ["bad"]},
    {"format": "flamesense-project", "project_id": "id", "name": {}},
    {"format": "flamesense-project", "project_id": "id", "created_at": None},
])
def test_open_rejects_invalid_manifest_structure(client, tmp_path, payload):
    folder = tmp_path / "invalid-project"
    folder.mkdir()
    (folder / MANIFEST_NAME).write_text(json.dumps(payload), encoding="utf-8")
    response = client.post("/api/project/open", json={"path": str(folder)})
    assert response.status_code == 400
    assert response.json()["code"] == "manifest_invalid"
    assert not (folder / "project.db").exists()


def test_open_rejects_invalid_manifest_encoding(client, tmp_path):
    (tmp_path / MANIFEST_NAME).write_bytes(b"\xff\xfe\x00")
    response = client.post("/api/project/open", json={"path": str(tmp_path)})
    assert response.status_code == 400
    assert response.json()["code"] == "manifest_invalid"


def test_recent_skips_corrupt_entries(client, tmp_path, monkeypatch):
    history = tmp_path / "recent.json"
    monkeypatch.setattr(store, "_recent_path", history)
    valid = {"id": "valid", "name": "project", "path": str(tmp_path / "project"),
             "opened_at": "2026-10-22T00:00:00Z"}
    history.write_text(json.dumps([None, [], {}, {"path": []},
        {"path": "bad", "name": None}, {"path": "\x00"}, valid]), encoding="utf-8")
    response = client.get("/api/project/recent")
    assert response.status_code == 200
    assert [entry["id"] for entry in response.json()] == ["valid"]
    # Updating history must also work after reading partially corrupt data.
    response = _create(client, tmp_path / "new-project")
    assert response.status_code == 201
    assert len(client.get("/api/project/recent").json()) == 2


def test_host_guard_rejects_test_hostname(client):
    assert client.get("/api/health", headers={"Host": "testserver"}).status_code == 403


def test_static_fallback_rejects_sibling_directory(client, tmp_path, monkeypatch):
    import app.main as main_module

    dist = tmp_path / "dist"
    sibling = tmp_path / "dist-private"
    dist.mkdir()
    sibling.mkdir()
    (dist / "index.html").write_text("<html>safe</html>", encoding="utf-8")
    (sibling / "secret.txt").write_text("private-value", encoding="utf-8")
    monkeypatch.setattr(main_module, "FRONTEND_DIST", dist)
    response = client.get("/%2e%2e/dist-private/secret.txt")
    assert response.status_code == 200
    assert response.text == "<html>safe</html>"


def test_internal_errors_do_not_expose_exception_details(monkeypatch):
    app = create_app()

    def fail(*args, **kwargs):
        raise RuntimeError("private-diagnostic-value")

    monkeypatch.setattr(store, "recent", fail)
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        response = client.get("/api/project/recent", headers={"X-Flame-Token": "test-token"})
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert "private-diagnostic-value" not in response.text


def test_logs_preserve_tail_and_line_limits(client, tmp_path, monkeypatch):
    import app.api.system as system_module

    monkeypatch.setattr(system_module, "USER_HOME", tmp_path)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    text = "\r\n".join(f"line {index}" for index in range(30)) + "\r\n"
    (log_dir / "app.log").write_bytes(text.encode("utf-8"))
    response = client.get("/api/system/logs", params={"lines": 10})
    assert response.status_code == 200
    assert response.json()["files"][0]["tail"] == "\n".join(text.splitlines()[-10:])


def test_database_closes_connection_when_setup_fails(tmp_path, monkeypatch):
    import app.db as db_module

    class BrokenConnection:
        row_factory = None
        closed = False

        def execute(self, sql):
            raise RuntimeError("setup failed")

        def rollback(self):
            pass

        def close(self):
            self.closed = True

    connection = BrokenConnection()
    monkeypatch.setattr(db_module.sqlite3, "connect", lambda *args, **kwargs: connection)
    with pytest.raises(RuntimeError, match="setup failed"):
        with db_module.Database(tmp_path / "project.db").connect():
            pytest.fail("connection setup should fail before yielding")
    assert connection.closed
```

## ④ 回归验证

已执行：
- 修改前：项目测试 9 passed，TypeScript 与 Electron 两个脚本语法检查通过。
- 修改后：python -m pytest backend/tests -q：35 passed（包含原有视频/代理回归，未修改其业务实现）。
- node scripts/build.mjs：TypeScript 检查和前端构建通过。
- node --check electron/main.cjs 与 node --check electron/preload.cjs：通过。
- 1 条既有 Starlette/httpx 弃用警告，不影响本次通过结果；没有为消除警告升级依赖。

建议手工复核：
1. 使用 scripts/start.bat 启动，创建空目录项目，确认清单和数据库写入。
2. 关闭应用后重新启动、打开同一项目，核对名称、备注和 ID。
3. 输入普通文件、非空目录，或打开损坏清单，确认提示明确且原文件未变。
4. 打开项目后停止后端再点击关闭，确认错误提示出现且项目仍在界面中；后端恢复后正常关闭。
5. 后端不可连接时重新打开页面，确认显示重试入口。
6. 安装已有约定的 Electron 运行时后，再执行桌面窗口、退出清理和重启流程验收。
