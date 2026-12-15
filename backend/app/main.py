# 文件职责：启动 FastAPI 应用、设置令牌校验、静态页面、日志与进程生命周期。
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
import re
import secrets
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
from .api import analysis, events, library, project, system, tasks, exports, chat, resources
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
from .runtime.performance import apply_analysis_cpu_limit, configured_percent, read_preferences
from .state import store

log = logging.getLogger("flamesense")

# 浏览器媒体元素不能写自定义请求头，只对这些只读媒体请求兼容 URL 令牌。
MEDIA_TOKEN_PATH = re.compile(r"/api/media/[^/]+/(?:thumbnail|stream|proxy/(?:stream|preview)|analysis/frame)")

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
    if sys.platform == "win32":
        try:
            cpu_limit = configured_percent("FLAMESENSE_CPU_LIMIT_PERCENT")
            if cpu_limit is None:
                cpu_limit = read_preferences()["cpu_limit_percent"]
            if cpu_limit is not None:
                apply_analysis_cpu_limit(cpu_limit)
                log.info("分析进程 CPU 配额：%d%%", cpu_limit)
            else:
                apply_analysis_cpu_limit(100, automatic=True)
        except (OSError, ValueError) as exc:
            log.warning("未能应用分析进程 CPU 配额：%s", exc)
    log.info("%s backend %s starting on %s", APP_NAME, APP_VERSION, HOST)
    yield
    from .model_deployment import stop_current
    stop_current()
    from .analysis import shutdown_analysis
    from .events import shutdown_events
    from .tasks import shutdown_tasks
    from .state import shutdown_proxies
    shutdown_tasks()
    shutdown_proxies()
    shutdown_events()
    shutdown_analysis()
    store.close()
    log.info("backend stopped")


# 组装本地 FastAPI 服务、访问校验、统一错误响应及前端静态资源入口。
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
        authority = re.fullmatch(r"(\[[0-9a-f:]+\]|[a-z0-9.]+)(?::[0-9]{1,5})?", raw_host.lower())
        hostname = authority[1] if authority else ""
        if not hostname or hostname not in ALLOWED_HOSTS:
            return JSONResponse(status_code=403, content={"detail": "非本机访问已被拒绝", "code": "host_forbidden"})
        path = request.url.path
        if path.startswith("/api/") and path not in ("/api/health",):
            supplied = request.headers.get("x-flame-token", "")
            if not supplied and request.method in ("GET", "HEAD") and MEDIA_TOKEN_PATH.fullmatch(path):
                supplied = request.query_params.get("flame_token", "")
            if not secrets.compare_digest(supplied.encode("utf-8"), API_TOKEN.encode("utf-8")):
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
    app.include_router(resources.router, prefix="/api")
    app.include_router(project.router, prefix="/api")
    app.include_router(library.router, prefix="/api")
    app.include_router(tasks.router, prefix="/api")
    app.include_router(exports.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    app.include_router(analysis.router, prefix="/api")
    app.include_router(events.router, prefix="/api")

    # -------------------------------------------------------------- statics
    def boot_payload(request: Request) -> str:
        payload = {
            "token": API_TOKEN,
            "appName": APP_NAME,
            "appVersion": APP_VERSION,
            "mode": os.environ.get("FLAMESENSE_SHELL", "browser"),
            "apiBase": "/api",
        }
        return json.dumps(payload, ensure_ascii=False)

    # 本机同源页面通过启动配置连接 API。能读取本机页面的进程也能取得令牌，
    # 因此这个令牌用于限制跨站调用，并不是不同本地进程之间的身份边界。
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
    @app.get("/favicon.svg", include_in_schema=False)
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
    parser.add_argument("--stop-with-stdin", action="store_true")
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

    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="info", access_log=False))
    if args.stop_with_stdin:
        import threading

        # 桌面进程持有控制管道。关闭窗口或进程终止使管道到达 EOF，触发正常清理。
        def watch_desktop() -> None:
            sys.stdin.read()
            server.should_exit = True

        threading.Thread(target=watch_desktop, name="desktop-lifetime", daemon=True).start()
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
