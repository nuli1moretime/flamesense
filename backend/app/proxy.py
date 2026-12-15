# 文件职责：管理播放兼容代理的分段转码、进度和缓存。原视频分析由 analysis 使用。
"""H.264 compatibility proxies.

The laboratory's cameras record H.265/HEVC. Chromium (and therefore Electron)
can only play HEVC when the Windows HEVC Video Extension is installed, so the
honest fallback is a local, lossy H.264 proxy generated from the original file.
Nothing is uploaded and the original stays untouched.

ffmpeg is used when available (Windows Media Foundation encoder, no extra
codec packs required). Discovery is explicit and reported to the UI; the app
never pretends a proxy exists when it cannot be produced.
"""

from __future__ import annotations

import glob
import json
import math
import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .db import now_iso
from .errors import bad_request
from .project_store import ProjectContext

log = logging.getLogger(__name__)

PROXY_MAX_WIDTH = 1280
PROXY_VIDEO_BITRATE = "4M"
PROXY_SEGMENT_SECONDS = 30

FFMPEG_ENV = "FLAMESENSE_FFMPEG"


def find_ffmpeg() -> Path | None:
    candidates: list[str] = []
    if os.environ.get(FFMPEG_ENV):
        candidates.append(os.environ[FFMPEG_ENV])
    which = shutil.which("ffmpeg")
    if which:
        candidates.append(which)
    # Common local installations. Discovery only; nothing is redistributed.
    candidates.extend(
        glob.glob(r"D:\剪映\JianyingPro\*\ffmpeg.exe")
        + glob.glob(r"C:\Program Files\JianyingPro\*\ffmpeg.exe")
        + glob.glob(r"C:\Program Files (x86)\JianyingPro\*\ffmpeg.exe")
    )
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


@dataclass
class ProxyJob:
    media_id: str
    status: str = "idle"  # idle | running | ready | failed
    progress: float = 0.0
    message: str = ""
    output: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    task_id: str | None = None
    process: subprocess.Popen | None = field(default=None, repr=False)
    thread: threading.Thread | None = field(default=None, repr=False)
    cancelled: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict[str, Any]:
        return {
            "media_id": self.media_id,
            "status": self.status,
            "progress": round(self.progress, 4),
            "message": self.message,
            "output": self.output,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
        }


# 管理当前项目的播放兼容副本。
# 代理服务于浏览器播放，分析和证据仍使用原视频。
class ProxyManager:
    def __init__(self, ctx: ProjectContext):
        self.ctx = ctx
        self.jobs: dict[str, ProxyJob] = {}
        self.lock = threading.RLock()
        self.operation_lock = threading.RLock()
        self.ffmpeg = find_ffmpeg()

    # ------------------------------------------------------------------ paths
    def proxy_dir(self) -> Path:
        path = self.ctx.root / "cache" / "proxy"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def proxy_path(self, media_id: str) -> Path:
        root = self.proxy_dir().resolve()
        target = (root / f"{media_id}.mp4").resolve()
        if target.parent != root:
            raise bad_request("素材 ID 包含非法路径", "invalid_media_id")
        return target

    # ----------------------------------------------------------------- state
    def status(self, media_id: str) -> dict[str, Any]:
        output = self.proxy_path(media_id)
        with self.lock:
            job = self.jobs.get(media_id)
            if job is not None and job.status in ("running", "failed"):
                payload = job.public()
            elif output.is_file() and output.stat().st_size > 0:
                payload = ProxyJob(
                    media_id=media_id,
                    status="ready",
                    progress=1.0,
                    output=str(output),
                    message="兼容代理已就绪",
                ).public()
            else:
                payload = ProxyJob(media_id=media_id).public()
        payload["ffmpeg_available"] = self.ffmpeg is not None
        payload["ffmpeg_path"] = str(self.ffmpeg) if self.ffmpeg else None
        first = self.proxy_path(media_id).with_suffix(".segments") / "000000.mp4"
        payload["preview_url"] = f"/api/media/{media_id}/proxy/preview" if first.is_file() else None
        payload["preview_duration_s"] = 30 if first.is_file() else 0
        payload["proxy_url"] = f"/api/media/{media_id}/proxy/stream"
        return payload

    # ---------------------------------------------------------------- launch
    def start(self, media_id: str, row: dict[str, Any], task_id: str | None = None) -> dict[str, Any]:
        with self.operation_lock:
            return self._start(media_id, row, task_id)

    def _start(self, media_id: str, row: dict[str, Any], task_id: str | None = None) -> dict[str, Any]:
        source = Path(row["file_path"])
        if not source.is_file():
            raise FileNotFoundError(str(source))
        if self.ffmpeg is None:
            raise RuntimeError(
                "未找到 ffmpeg，无法生成 H.264 兼容代理。请安装 ffmpeg 并加入 PATH，"
                "或设置环境变量 FLAMESENSE_FFMPEG。"
            )

        with self.lock:
            job = self.jobs.get(media_id)
            if job and job.status == "running":
                return self.status(media_id)
            output = self.proxy_path(media_id)
            if output.is_file() and output.stat().st_size > 0:
                return self.status(media_id)
            running = [j for j in self.jobs.values() if j.status == "running"]
            if running:
                raise RuntimeError("已有代理正在生成，请稍候再试")

            job = ProxyJob(
                media_id=media_id,
                status="running",
                message="正在准备转码…",
                started_at=now_iso(),
            )
            from .tasks import manager, record
            manager(self.ctx)
            from .video.source import source_identity
            job.task_id = task_id or record(self.ctx, "proxy", {"media_id": media_id, "source": source_identity(row)}, status="running")
            self.jobs[media_id] = job
            job.thread = threading.Thread(
                target=self._run, args=(job, source, row), daemon=True, name=f"proxy-{media_id[:8]}"
            )
            job.thread.start()
        return self.status(media_id)

    # 分段转码并复用已完成片段。
    # 任务退出时回收子进程，完整代理在合并完成后供播放器使用。
    def _run(self, job: ProxyJob, source: Path, row: dict[str, Any]) -> None:
        from .video.source import source_identity, source_matches
        from .project_store import _atomic_write
        output = self.proxy_path(job.media_id)
        partial = output.with_suffix(".part.mp4")
        progress_file = output.with_suffix(".progress")
        chunks = output.with_suffix(".segments")
        chunks.mkdir(exist_ok=True)
        identity = source_identity(row)
        metadata = chunks / "source.json"
        duration = float(row.get("duration_s") or 0)
        segment_s = PROXY_SEGMENT_SECONDS
        total = max(1, math.ceil(duration/segment_s))

        def invoke(command):
            with self.lock:
                if job.cancelled.is_set():
                    return False
                job.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            while job.process.poll() is None:
                if job.cancelled.wait(.2):
                    job.process.terminate()
                    job.process.wait(timeout=5)
                    return False
            if job.process.returncode != 0:
                raise RuntimeError(f"ffmpeg 转码失败（退出码 {job.process.returncode}）")
            return not job.cancelled.is_set()

        try:
            if metadata.is_file() and json.loads(metadata.read_text(encoding="utf-8")) != identity:
                raise RuntimeError("分片来源与当前原视频不一致，请移除旧代理缓存后重试")
            _atomic_write(metadata, json.dumps(identity))
            for index in range(total):
                if job.cancelled.is_set():
                    break
                target = chunks / f"{index:06}.mp4"
                if not target.is_file() or not target.stat().st_size:
                    work = chunks / f"{index:06}.part.mp4"
                    work.unlink(missing_ok=True)
                    command = [str(self.ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-ss", str(index*segment_s),
                        "-i", str(source), "-t", str(min(segment_s, duration-index*segment_s) if duration else segment_s),
                        "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"scale='min({PROXY_MAX_WIDTH},iw)':-2",
                        "-c:v", "h264_mf", "-b:v", PROXY_VIDEO_BITRATE, "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(work)]
                    if not invoke(command):
                        break
                    if not work.is_file() or work.stat().st_size == 0:
                        raise RuntimeError("代理分片为空")
                    if not source_matches(row, identity):
                        raise RuntimeError("转码期间原视频已变化")
                    os.replace(work, target)
                job.progress = (index+1)/total*.95
                job.message = f"分片 {index+1}/{total} 已保存，可在任务中心预览首段"
                self.ctx.db.execute("UPDATE tasks SET progress=?,current_stage=?,checkpoint=? WHERE id=?",
                    (job.progress, job.message, json.dumps({"completed_segments": index+1, "segment_s": segment_s}), job.task_id))
            if not job.cancelled.is_set():
                listing = chunks / "concat.txt"
                listing.write_text("".join(f"file '{index:06}.mp4'\n" for index in range(total)), encoding="utf-8")
                command = [str(self.ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "1",
                           "-i", str(listing), "-c", "copy", "-movflags", "+faststart", str(partial)]
                if invoke(command):
                    if not partial.is_file() or partial.stat().st_size == 0 or not source_matches(row, identity):
                        raise RuntimeError("代理合并失败或原视频已变化")
                    os.replace(partial, output)
                    job.status, job.progress, job.message, job.output = "ready", 1, "兼容代理已就绪", str(output)
                    # The merged file is durable; keep only the first chunk for
                    # preview instead of doubling long-video cache space.
                    for index in range(1, total):
                        try:
                            (chunks / f"{index:06}.mp4").unlink(missing_ok=True)
                        except OSError:
                            log.warning("could not remove merged proxy chunk %s", index)
            if job.cancelled.is_set():
                job.status, job.message = "failed", "已停止，完整分片保留，可继续生成"
        except Exception as exc:
            job.status, job.error, job.message = "failed", str(exc), "代理生成失败，已保留完整分片"
            log.error("proxy failed for %s: %s", job.media_id, exc)
        finally:
            job.finished_at = now_iso()
            status = "completed" if job.status == "ready" else "cancelled" if job.cancelled.is_set() else "failed"
            self.ctx.db.execute("UPDATE tasks SET status=?,progress=?,current_stage=?,error_message=?,finished_at=? WHERE id=?",
                (status, job.progress, job.message, job.error, job.finished_at, job.task_id))
            for path in [partial, progress_file, *chunks.glob("*.part.mp4")]:
                path.unlink(missing_ok=True)

    # 向当前转码任务发出停止请求，已完成片段可用于后续恢复。
    def cancel(self, media_id: str):
        with self.lock:
            job = self.jobs.get(media_id)
            if job:
                job.cancelled.set()
        return {"ok": True}

    @staticmethod
    def _update_progress(job: ProxyJob, progress_file: Path, duration: float) -> None:
        if not progress_file.is_file():
            return
        try:
            text = progress_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return
        micros = 0
        for line in text.splitlines():
            if line.startswith("out_time_us="):
                try:
                    micros = int(line.split("=", 1)[1])
                except ValueError:
                    continue
        if duration > 0 and micros > 0:
            job.progress = max(0.0, min(0.99, micros / 1_000_000 / duration))
            job.message = f"正在转码 {job.progress * 100:.0f}%"

    # ---------------------------------------------------------------- delete
    def delete(self, media_id: str) -> None:
        with self.operation_lock:
            self._delete(media_id)

    def _delete(self, media_id: str) -> None:
        output = self.proxy_path(media_id)
        with self.lock:
            job = self.jobs.get(media_id)
            if job:
                job.cancelled.set()
            if job and job.process and job.process.poll() is None:
                job.process.terminate()
        # MODIFY: Reap the writer before removing files or permitting a new job.
        if job and job.process:
            try:
                job.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                job.process.kill()
                job.process.wait(timeout=5)
        if job and job.thread:
            job.thread.join(timeout=10)
            if job.thread.is_alive():
                raise RuntimeError("代理任务尚未停止，请稍后重试")
        with self.lock:
            self.jobs.pop(media_id, None)
        chunks = output.with_suffix(".segments")
        # Only named cache files inside this validated media directory are removed.
        if chunks.is_dir():
            for child in chunks.iterdir():
                if child.is_file() and (child.name in ("source.json", "concat.txt") or child.suffix == ".mp4"):
                    child.unlink()
            if not any(chunks.iterdir()):
                chunks.rmdir()
        for suffix in (".mp4", ".part.mp4", ".progress"):
            output.with_suffix(suffix).unlink(missing_ok=True)


def media_has_proxy(manager: ProxyManager, media_id: str) -> bool:
    path = manager.proxy_path(media_id)
    return path.is_file() and path.stat().st_size > 0
