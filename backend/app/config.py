# 文件职责：集中定义运行路径、版本、媒体格式与环境变量约定，供启动和应用模块共用。
"""Runtime configuration for the FlameSense local backend."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

APP_NAME = "FlameSense"
APP_VERSION = "0.5.0"
SCHEMA_VERSION = 4

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
RUNTIME_DIR = Path(os.environ.get("FLAMESENSE_RUNTIME_DIR", REPO_ROOT / ".runtime"))

# Per-user state (recent projects, logs) never lives inside a project folder.
def _pick_user_home() -> Path:
    """Use %APPDATA%\\FlameSense when writable, otherwise fall back locally.

    Locked-down machines (or sandboxed launchers) may deny writes to APPDATA;
    the app must still start, so the runtime folder is an explicit fallback.
    """
    preferred = Path(
        os.environ.get("FLAMESENSE_HOME", Path(os.environ.get("APPDATA", Path.home())) / APP_NAME)
    )
    candidates = [preferred, RUNTIME_DIR / "user-home", REPO_ROOT / ".runtime" / "user-home"]
    for candidate in candidates:
        try:
            (candidate / "logs").mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return candidate
        except OSError:
            continue
    return preferred


USER_HOME = _pick_user_home()

HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("FLAMESENSE_PORT", "8731"))
PORT_SCAN_LIMIT = 10

# A fresh token is minted per backend start unless the launcher supplies one.
API_TOKEN = os.environ.get("FLAMESENSE_TOKEN") or secrets.token_urlsafe(32)

VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".avi",
    ".mkv",
    ".wmv",
    ".flv",
    ".webm",
    ".mpg",
    ".mpeg",
    ".ts",
}

STREAM_CHUNK_SIZE = 1024 * 1024
THUMBNAIL_WIDTH = 320

# Front-end assets are served from the same loopback origin as the API, so no
# CORS configuration is required and none is enabled.
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def ensure_directories() -> None:
    for path in (RUNTIME_DIR, USER_HOME, USER_HOME / "logs"):
        path.mkdir(parents=True, exist_ok=True)
