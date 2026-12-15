# 文件职责：提供应用健康、诊断、目录浏览和系统文件对话框接口。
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
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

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
from ..runtime.performance import preferences_status, save_preferences
from ..models import (
    HealthResponse,
    PickFilesRequest,
    PickFolderRequest,
    PickResult,
    SystemInfo,
)
from ..state import store
from ..vision import sam3_install
from ..vision.sam3 import release_idle_sam3

router = APIRouter(tags=["system"])


class SegmentationPreference(BaseModel):
    algorithm: Literal["opencv", "sam3", "yolov8s_tinysam", "firesegunet", "segformer_b0_flame"]


class PerformancePreference(BaseModel):
    cpu_limit_percent: int | None = Field(ge=1, le=100, strict=True)
    sam3_double_buffer: bool = Field(strict=True)


@router.get("/system/performance")
def performance_settings():
    return preferences_status()


@router.put("/system/performance")
def update_performance_settings(payload: PerformancePreference):
    save_preferences(payload.cpu_limit_percent, payload.sam3_double_buffer)
    return preferences_status()


@router.get("/system/segmentation")
def segmentation_settings():
    return sam3_install.status()


@router.put("/system/segmentation")
def update_segmentation_settings(payload: SegmentationPreference):
    settings = sam3_install.select(payload.algorithm)
    release_idle_sam3()
    return settings


@router.post("/system/segmentation/install", status_code=202)
def install_segmentation_model():
    return sam3_install.install()


@router.get("/system/browse-videos")
def browse_videos(path: str | None = Query(None, max_length=32767), query: str = Query("", max_length=200),
                  offset: int = Query(0, ge=0, le=10000), limit: int = Query(200, ge=1, le=500)):
    from ..file_browser import browse
    return browse(path, query, offset, limit)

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
    if os.environ.get("FLAMESENSE_SHELL") == "electron":
        return True
    exe = REPO_ROOT / "node_modules" / "electron" / "dist" / "electron.exe"
    return exe.is_file()


def _video_filter() -> str:
    patterns = ";".join(f"*{ext}" for ext in sorted(VIDEO_EXTENSIONS))
    return f"视频文件|{patterns}|所有文件|*.*"


# 由本机 PowerShell 在 STA 模式显示对话框。工作进程通过临时结果文件交换选择，退出时清理该文件。
def _run_dialog(mode: str, title: str, initial: str | None, multiple: bool, file_filter: str | None = None) -> PickResult:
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
        file_filter or _video_filter(),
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
        if not isinstance(payload, dict) or not isinstance(payload.get("paths", []), list):
            raise AppError(500, "系统对话框返回格式无效", "dialog_failed")
        if payload.get("error"):
            raise AppError(500, f"系统对话框调用失败：{payload['error']}", "dialog_failed")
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
    from ..proxy import find_ffmpeg

    return SystemInfo(
        app_version=APP_VERSION,
        repo_root=str(REPO_ROOT),
        runtime_dir=str(RUNTIME_DIR),
        user_home=str(USER_HOME),
        platform=platform.platform(),
        python_version=sys.version.split()[0],
        opencv_version=opencv_version(),
        ffmpeg_available=find_ffmpeg() is not None,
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
    if payload.kind == "archive":
        return _run_dialog("files" if payload.multiple else "single",payload.title,payload.initial,payload.multiple,
                           file_filter="ZIP 文件|*.zip|所有文件|*.*")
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
