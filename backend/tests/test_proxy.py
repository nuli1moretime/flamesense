# 文件职责：验证播放代理路径、状态和转码相关行为。
"""H.264 compatibility proxy: status reporting and real transcoding."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from app.proxy import find_ffmpeg


def _project(client, folder: Path) -> None:
    res = client.post(
        "/api/project/create",
        json={"name": "代理测试", "path": str(folder), "description": ""},
    )
    assert res.status_code == 201, res.text


def _import(client, video: Path) -> dict:
    body = client.post("/api/media/import", json={"paths": [str(video)]}).json()
    assert body["imported"] == 1, body
    return body["items"][0]["media"]


def test_proxy_status_before_generation(client, project_dir, synthetic_video):
    _project(client, project_dir)
    media = _import(client, synthetic_video)
    status = client.get(f"/api/media/{media['id']}/proxy").json()
    assert status["status"] == "idle"
    assert status["progress"] == 0
    assert status["proxy_url"].endswith("/proxy/stream")
    assert isinstance(status["ffmpeg_available"], bool)
    # No proxy yet: streaming must fail explicitly rather than serve a fake file.
    res = client.get(f"/api/media/{media['id']}/proxy/stream")
    assert res.status_code == 404
    assert res.json()["code"] == "proxy_missing"


def test_proxy_generation_and_playback(client, project_dir, synthetic_video):
    if find_ffmpeg() is None:
        pytest.skip("ffmpeg is not available on this machine")

    _project(client, project_dir)
    media = _import(client, synthetic_video)

    started = client.post(f"/api/media/{media['id']}/proxy")
    assert started.status_code == 200, started.text
    assert started.json()["status"] in {"running", "ready"}

    deadline = time.time() + 120
    status = started.json()
    while time.time() < deadline:
        status = client.get(f"/api/media/{media['id']}/proxy").json()
        if status["status"] in {"ready", "failed"}:
            break
        time.sleep(0.5)

    assert status["status"] == "ready", status
    assert status["progress"] == 1.0

    proxy = Path(status["output"])
    assert proxy.is_file() and proxy.stat().st_size > 0
    assert proxy.parent.name == "proxy"

    stream = client.get(
        f"/api/media/{media['id']}/proxy/stream", headers={"Range": "bytes=0-255"}
    )
    assert stream.status_code == 206
    assert len(stream.content) == 256

    # The original file is untouched.
    assert synthetic_video.is_file()

    assert client.delete(f"/api/media/{media['id']}/proxy").status_code == 200
    assert client.get(f"/api/media/{media['id']}/proxy").json()["status"] == "idle"
