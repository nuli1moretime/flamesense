# 文件职责：登记源视频、更新归属、重新关联及移除项目素材，并提供元数据和媒体读取。
"""Video probing, import, thumbnails and byte-range streaming."""

from __future__ import annotations

import logging
import json
import math
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Iterator

from .config import THUMBNAIL_WIDTH, VIDEO_EXTENSIONS
from .db import now_iso
from .errors import AppError, bad_request, conflict, not_found
from .models import ImportItemResult, ImportResponse, MediaOut
from .project_store import ProjectContext
from .video_runtime import open_capture

log = logging.getLogger(__name__)

_CODEC_NAMES = {
    "avc1": "H.264",
    "avc3": "H.264",
    "h264": "H.264",
    "hev1": "HEVC",
    "hvc1": "HEVC",
    "h265": "HEVC",
    "mp4v": "MPEG-4",
    "vp09": "VP9",
    "vp80": "VP8",
    "av01": "AV1",
    "mjpg": "Motion JPEG",
    "mpg4": "MPEG-4",
}


class ProbeError(AppError):
    def __init__(self, message: str):
        super().__init__(400, message, "probe_failed")


def _opencv():
    try:
        import cv2  # noqa: F401
    except ImportError as exc:  # pragma: no cover - environment problem
        raise ProbeError(
            "后端缺少 OpenCV，无法读取视频元数据。请运行 scripts/bootstrap.ps1 安装运行时依赖。"
        ) from exc
    return cv2


def _fourcc_to_text(value: float) -> str | None:
    try:
        code = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if code <= 0:
        return None
    raw = "".join(chr((code >> (8 * i)) & 0xFF) for i in range(4)).strip("\x00 ")
    if not raw or not raw.isprintable():
        return None
    return _CODEC_NAMES.get(raw.lower(), raw)


# 读取源视频的编码、尺寸、帧率和时长。
# 像素尺寸对应原视频，帧率为每秒帧数。
def probe_video(path: Path) -> dict[str, Any]:
    """Read container metadata with OpenCV. Raises ProbeError on unreadable files."""
    if not path.is_file():
        raise ProbeError(f"文件不存在：{path}")
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        raise ProbeError(f"不支持的视频格式：{path.suffix}")

    cv2 = _opencv()
    try:
        cap = open_capture(str(path))
    except cv2.error as exc:
        raise ProbeError(f"视频打开失败：{exc}") from exc
    if not cap.isOpened():
        cap.release()
        raise ProbeError("OpenCV 无法解码该文件（可能编码不受支持或文件损坏）")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        def positive_int(prop: int) -> int:
            value = float(cap.get(prop) or 0.0)
            return int(value) if math.isfinite(value) and value > 0 else 0

        frame_count = positive_int(cv2.CAP_PROP_FRAME_COUNT)
        width = positive_int(cv2.CAP_PROP_FRAME_WIDTH)
        height = positive_int(cv2.CAP_PROP_FRAME_HEIGHT)
        codec = _fourcc_to_text(cap.get(cv2.CAP_PROP_FOURCC))

        # Guard against containers that report nonsense.
        if not (0 < fps <= 1000):
            fps = 0.0

        duration = frame_count / fps if fps > 0 and frame_count > 0 else 0.0
        if duration <= 0:
            duration = _duration_by_seek(cv2, cap)
        if duration <= 0 and frame_count > 0:
            duration = 0.0

        # MODIFY: Metadata alone does not establish that any frame decodes.
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        ok, frame = cap.read()
        if not ok or frame is None:
            raise ProbeError("无法读取视频帧（文件可能损坏或编码不受支持）")
        height, width = frame.shape[:2]

        if not width or not height:
            raise ProbeError("无法读取视频分辨率")

        return {
            "duration_s": round(duration, 3) if duration > 0 else None,
            "fps": round(fps, 4) if fps > 0 else None,
            "width": width,
            "height": height,
            "frame_count": frame_count if frame_count > 0 else None,
            "codec": codec,
            "container": path.suffix.lower().lstrip("."),
        }
    except (cv2.error, ValueError, OverflowError) as exc:
        raise ProbeError(f"视频探测失败：{exc}") from exc
    finally:
        cap.release()


def _duration_by_seek(cv2, cap) -> float:
    """Fallback for containers whose frame count is unavailable."""
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, 10**9)
        ms = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
        if math.isfinite(ms) and ms > 0:
            return ms / 1000.0
    except Exception:  # pragma: no cover - backend specific
        pass
    return 0.0


def _row_to_media(row: dict[str, Any]) -> MediaOut:
    path = Path(row["file_path"])
    exists = path.is_file()
    status = row["status"]
    if not exists:
        status = "missing"
    elif status == "missing":
        status = "online"
    return MediaOut(
        id=row["id"],
        display_name=row["display_name"],
        file_path=row["file_path"],
        file_name=row["file_name"],
        size_bytes=row["size_bytes"],
        duration_s=row["duration_s"],
        fps=row["fps"],
        width=row["width"],
        height=row["height"],
        frame_count=row["frame_count"],
        codec=row["codec"],
        container=row["container"],
        status=status,
        probe_error=row["probe_error"],
        group_id=row["group_id"],
        condition_id=row["condition_id"],
        imported_at=row["imported_at"],
        updated_at=row["updated_at"],
        file_exists=exists,
    )


class MediaService:
    def __init__(self, ctx: ProjectContext):
        self.ctx = ctx
        self.db = ctx.db

    # ------------------------------------------------------------------ read
    def list(self) -> list[MediaOut]:
        rows = self.db.query_all(
            "SELECT * FROM media_assets ORDER BY imported_at ASC, display_name ASC"
        )
        out = [_row_to_media(r) for r in rows]
        # MODIFY: Persist state changes in one transaction instead of one per file.
        changes = [(media.status, now_iso(), media.id) for row, media in zip(rows, out)
                   if row["status"] != media.status]
        if changes:
            with self.db.connect() as conn:
                conn.executemany("UPDATE media_assets SET status = ?, updated_at = ? WHERE id = ?", changes)
        return out

    def get_row(self, media_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM media_assets WHERE id = ?", (media_id,))
        if row is None:
            raise not_found(f"视频不存在：{media_id}", "media_not_found")
        return row

    def get(self, media_id: str) -> MediaOut:
        return _row_to_media(self.get_row(media_id))

    # 规范化分组与工况关系。
    # 传入连接时沿用调用方事务，以同一快照验证归属。
    def _assignment(self, group_id: str | None, condition_id: str | None, connection: sqlite3.Connection | None = None) -> tuple[str | None, str | None]:
        """Validate the tree relationship; a condition always has a parent group."""
        query_one = self.db.query_one if connection is None else lambda sql, params: connection.execute(sql, params).fetchone()
        if group_id is not None and not query_one(
            "SELECT id FROM experiment_groups WHERE id = ?", (group_id,)
        ):
            raise bad_request("实验组不存在", "group_not_found")
        if condition_id is not None:
            condition = query_one("SELECT group_id FROM conditions WHERE id = ?", (condition_id,))
            if condition is None:
                raise bad_request("工况不存在", "condition_not_found")
            if group_id is not None and condition["group_id"] != group_id:
                raise bad_request("工况不属于所选实验组", "condition_group_mismatch")
            group_id = condition["group_id"]
        return group_id, condition_id

    # ---------------------------------------------------------------- import
    # 批量探测本地视频并登记路径。
    # 返回逐项成功、重复和失败结果，原视频仍保留在原位置。
    def import_paths(
        self,
        paths: list[str],
        group_id: str | None = None,
        condition_id: str | None = None,
        copy_into_project: bool = False,
    ) -> ImportResponse:
        items: list[ImportItemResult] = []
        duplicates = 0
        imported = 0
        failed = 0

        group_id, condition_id = self._assignment(group_id, condition_id)

        # MODIFY: Normalize Unicode case in Python; SQLite lower() is ASCII-only.
        existing_paths = {row["file_path"].lower(): row["id"] for row in self.db.query_all(
            "SELECT id, file_path FROM media_assets"
        )}
        seen_in_batch: set[str] = set()
        for raw in paths:
            try:
                if not raw.strip() or "\x00" in raw:
                    raise ValueError("视频路径为空或包含非法字符")
                path = Path(raw).expanduser()
                resolved = path.resolve(strict=False)
            except (OSError, ValueError, RuntimeError) as exc:
                failed += 1
                items.append(ImportItemResult(path=raw, ok=False, error=f"视频路径无效：{exc}"))
                continue
            key = str(resolved).lower()
            if key in seen_in_batch:
                duplicates += 1
                items.append(
                    ImportItemResult(
                        path=str(resolved), ok=False, duplicate=True, error="本次选择中重复的文件"
                    )
                )
                continue
            seen_in_batch.add(key)

            existing_id = existing_paths.get(key)
            if existing_id:
                duplicates += 1
                items.append(
                    ImportItemResult(
                        path=str(resolved),
                        ok=False,
                        duplicate=True,
                        error="该视频已在项目中",
                        media=self.get(existing_id),
                    )
                )
                continue

            try:
                media = self._import_one(resolved, group_id, condition_id, copy_into_project)
                existing_paths[media.file_path.lower()] = media.id
                imported += 1
                items.append(ImportItemResult(path=str(resolved), ok=True, media=media))
            except ProbeError as exc:
                failed += 1
                log.warning("import failed for %s: %s", resolved, exc)
                items.append(ImportItemResult(path=str(resolved), ok=False, error=str(exc)))
            except OSError as exc:
                failed += 1
                items.append(
                    ImportItemResult(path=str(resolved), ok=False, error=f"读取文件失败：{exc}")
                )

        if imported:
            self.db.execute(
                "UPDATE project SET updated_at = ?", (now_iso(),)
            )
        log.info("import: %s imported, %s failed, %s duplicate", imported, failed, duplicates)
        return ImportResponse(imported=imported, failed=failed, duplicates=duplicates, items=items)

    def _import_one(
        self,
        path: Path,
        group_id: str | None,
        condition_id: str | None,
        copy_into_project: bool,
    ) -> MediaOut:
        if not path.is_file():
            raise ProbeError(f"文件不存在：{path}")
        if path.suffix.lower() not in VIDEO_EXTENSIONS:
            raise ProbeError(f"不支持的视频格式：{path.suffix or '无扩展名'}")

        stat = path.stat()
        meta = probe_video(path)

        stored_path = path
        media_id = _new_id()
        if copy_into_project:
            media_dir = self.ctx.root / "media"
            media_dir.mkdir(parents=True, exist_ok=True)
            target = media_dir / path.name
            if target.exists() and target.resolve() != path.resolve():
                # MODIFY: Never reuse a same-name, same-mtime copy of another video.
                target = media_dir / f"{path.stem}-{media_id}{path.suffix}"
            if not target.exists():
                shutil.copy2(path, target)
            stored_path = target.resolve()

        stamp = now_iso()
        self.db.execute(
            """INSERT INTO media_assets
               (id, display_name, file_path, file_name, size_bytes, mtime_ns, duration_s, fps,
                width, height, frame_count, codec, container, status, probe_error, group_id,
                condition_id, imported_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'online', NULL, ?, ?, ?, ?)""",
            (
                media_id,
                path.stem,
                str(stored_path),
                path.name,
                stat.st_size,
                stat.st_mtime_ns,
                meta["duration_s"],
                meta["fps"],
                meta["width"],
                meta["height"],
                meta["frame_count"],
                meta["codec"],
                meta["container"],
                group_id,
                condition_id,
                stamp,
                stamp,
            ),
        )
        return self.get(media_id)

    # ---------------------------------------------------------------- update
    # 在一个事务内验证全部素材和目标归属，再统一更新，避免部分移动。
    def assign_many(self, media_ids: list[str], group_id: str | None, condition_id: str | None) -> int:
        """Move one selection atomically; never alter source files or results."""
        ids = list(dict.fromkeys(media_ids))
        placeholders = ",".join("?" for _ in ids)
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            group_id, condition_id = self._assignment(group_id, condition_id, conn)
            count = conn.execute(f"SELECT COUNT(*) FROM media_assets WHERE id IN ({placeholders})", ids).fetchone()[0]
            if count != len(ids):
                raise bad_request("所选素材已移除，请刷新后重新选择", "invalid_media_selection")
            conn.execute(f"UPDATE media_assets SET group_id=?,condition_id=?,updated_at=? WHERE id IN ({placeholders})", [group_id, condition_id, now_iso(), *ids])
        return len(ids)

    def update(
        self,
        media_id: str,
        display_name: str | None,
        group_id: str | None,
        condition_id: str | None,
        clear_group: bool,
        clear_condition: bool,
    ) -> MediaOut:
        row = self.get_row(media_id)
        sets: list[str] = []
        params: list[Any] = []
        if display_name is not None:
            name = display_name.strip()
            if not name:
                raise bad_request("素材名称不能为空", "invalid_name")
            sets.append("display_name = ?")
            params.append(name)
        if clear_group or clear_condition or group_id is not None or condition_id is not None:
            next_group = row["group_id"] if group_id is None else group_id
            next_condition = row["condition_id"] if condition_id is None else condition_id
            if clear_group:
                next_group = None
            group_changed = group_id is not None and group_id != row["group_id"]
            if clear_condition or clear_group or condition_id is None and group_changed:
                next_condition = None
            next_group, next_condition = self._assignment(next_group, next_condition)
            sets.extend(["group_id = ?", "condition_id = ?"])
            params.extend([next_group, next_condition])
        if not sets:
            return _row_to_media(row)
        sets.append("updated_at = ?")
        params.append(now_iso())
        params.append(media_id)
        self.db.execute(f"UPDATE media_assets SET {', '.join(sets)} WHERE id = ?", params)
        return self.get(media_id)

    # 用新路径更新同一素材记录。
    # 素材 ID 不变，后续分析或证据访问仍需校验原文件身份。
    def relink(self, media_id: str, new_path: str) -> MediaOut:
        row = self.get_row(media_id)
        try:
            if not new_path.strip() or "\x00" in new_path:
                raise ValueError("路径为空或包含非法字符")
            path = Path(new_path).expanduser().resolve()
        except (ValueError, OSError, RuntimeError) as exc:
            raise bad_request(f"视频路径无效：{exc}", "invalid_path") from exc
        if not path.is_file():
            raise bad_request(f"文件不存在：{path}", "file_missing")
        meta = probe_video(path)
        stat = path.stat()
        self._invalidate_cache(media_id)
        self.db.execute(
            """UPDATE media_assets SET file_path = ?, file_name = ?, size_bytes = ?, mtime_ns = ?,
               duration_s = ?, fps = ?, width = ?, height = ?, frame_count = ?, codec = ?,
               container = ?, status = 'online', probe_error = NULL, updated_at = ?
               WHERE id = ?""",
            (
                str(path),
                path.name,
                stat.st_size,
                stat.st_mtime_ns,
                meta["duration_s"],
                meta["fps"],
                meta["width"],
                meta["height"],
                meta["frame_count"],
                meta["codec"],
                meta["container"],
                now_iso(),
                row["id"],
            ),
        )
        return self.get(media_id)

    # 重新读取当前源文件元数据。
    # 结果可能使旧分析的源身份校验失效。
    def reprobe(self, media_id: str) -> MediaOut:
        row = self.get_row(media_id)
        path = Path(row["file_path"])
        if not path.is_file():
            self.db.execute(
                "UPDATE media_assets SET status = 'missing', updated_at = ? WHERE id = ?",
                (now_iso(), media_id),
            )
            raise not_found(f"文件不可访问：{path}", "file_missing")
        meta = probe_video(path)
        stat = path.stat()
        if stat.st_size != row["size_bytes"] or stat.st_mtime_ns != row["mtime_ns"]:
            self._invalidate_cache(media_id)
        self.db.execute(
            """UPDATE media_assets SET duration_s = ?, fps = ?, width = ?, height = ?, frame_count = ?,
               codec = ?, container = ?, size_bytes = ?, mtime_ns = ?, status = 'online', probe_error = NULL, updated_at = ?
               WHERE id = ?""",
            (
                meta["duration_s"],
                meta["fps"],
                meta["width"],
                meta["height"],
                meta["frame_count"],
                meta["codec"],
                meta["container"],
                stat.st_size,
                stat.st_mtime_ns,
                now_iso(),
                media_id,
            ),
        )
        return self.get(media_id)

    def delete(self, media_id: str) -> None:
        self.get_row(media_id)
        self._invalidate_cache(media_id)
        self.db.execute("DELETE FROM media_assets WHERE id = ?", (media_id,))

    # 整批验证任务与代理状态后移除索引及关联数据。
    # 数据库提交后清理缓存。移除的是项目引用，磁盘原视频保留。
    def delete_many(self, media_ids: list[str]) -> dict[str, Any]:
        """Validate the entire selection, then remove its DB records atomically.

        Original files are never touched. Cache cleanup follows commit so a
        failed validation cannot remove another selected video's cache.
        """
        from .analysis import assert_media_idle
        from .state import proxy_manager

        ids = list(dict.fromkeys(media_ids))
        placeholders = ",".join("?" for _ in ids)
        selected = set(ids)
        rows = self.db.query_all(f"SELECT id,display_name FROM media_assets WHERE id IN ({placeholders})", ids)
        if len(rows) != len(ids):
            raise bad_request("所选素材已变化，请刷新后重新选择", "invalid_media_selection")
        names = {row["id"]: row["display_name"] for row in rows}
        proxies = proxy_manager(self.ctx)
        warnings = []
        # This is the same operation lock used to start/stop proxy writers.
        with proxies.operation_lock:
            for media_id in ids:
                try:
                    assert_media_idle(self.ctx, media_id)
                except AppError as failure:
                    raise AppError(failure.status_code, f"{names[media_id]}：{failure.message}", failure.code) from failure
            with proxies.lock:
                if any(job.media_id in selected and (job.status == "running" or job.thread and job.thread.is_alive()) for job in proxies.jobs.values()):
                    raise conflict("所选素材正在生成代理，请等待完成或在任务中心取消后重试", "media_busy")
            with self.db.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if conn.execute(f"SELECT COUNT(*) FROM media_assets WHERE id IN ({placeholders})", ids).fetchone()[0] != len(ids):
                    raise bad_request("所选素材已变化，请刷新后重新选择", "invalid_media_selection")
                # Recheck persisted work while writes are locked, including a
                # queued dependency or cloud evidence added since preflight.
                tasks = conn.execute("SELECT t.payload_json,d.payload_json AS draft_json FROM tasks t LEFT JOIN cloud_drafts d ON d.id=json_extract(t.payload_json,'$.draft_id') WHERE t.status IN ('blocked','queued','running','cancelling','waiting')").fetchall()
                for task in tasks:
                    payload = json.loads(task["payload_json"])
                    related = {payload.get("media_id")}
                    if task["draft_json"]:
                        related.update(image.get("media_id") for image in json.loads(task["draft_json"]).get("images", []))
                    if related & selected:
                        raise conflict("所选素材有未结束任务，请先在任务中心取消或等待完成", "media_busy")
                for table in ("analysis_runs", "event_passes"):
                    if conn.execute(f"SELECT 1 FROM {table} WHERE media_id IN ({placeholders}) AND status IN ('running','cancelling') LIMIT 1", ids).fetchone():
                        raise conflict("所选素材仍在分析或检测，请等待停止后重试", "media_busy")
                conn.execute(f"DELETE FROM media_assets WHERE id IN ({placeholders})", ids)
            for media_id in ids:
                try:
                    self._invalidate_cache(media_id)
                except (AppError, OSError, RuntimeError) as failure:
                    log.warning("Cache cleanup after bulk removal failed for %s: %s", media_id, failure)
                    warnings.append(f"{names[media_id]} 的缓存未完全清理；素材记录已移除，原视频保留。")
        return {"removed": len(ids), "warnings": warnings}

    def _invalidate_cache(self, media_id: str) -> None:
        # MODIFY: Stop the writer before deleting or invalidating its output.
        from .state import proxy_manager
        from .analysis import assert_media_idle

        assert_media_idle(self.ctx, media_id)
        thumb_dir = self._thumbnail_dir(media_id)
        proxy_manager(self.ctx).delete(media_id)
        if thumb_dir.is_dir():
            shutil.rmtree(thumb_dir, ignore_errors=True)

    def _thumbnail_dir(self, media_id: str) -> Path:
        root = (self.ctx.root / "cache" / "thumbnails").resolve()
        target = (root / media_id).resolve()
        if target.parent != root:
            raise bad_request("素材 ID 包含非法路径", "invalid_media_id")
        return target

    # ------------------------------------------------------------- thumbnail
    def thumbnail(self, media_id: str, time_s: float, width: int = THUMBNAIL_WIDTH) -> tuple[Path, bool]:
        """Return (jpeg_path, from_cache)."""
        row = self.get_row(media_id)
        src = Path(row["file_path"])
        if not src.is_file():
            raise not_found(f"视频文件不可访问：{src}", "file_missing")
        time_s = max(0.0, float(time_s or 0.0))
        if not math.isfinite(time_s):
            raise bad_request("缩略图时间必须是有限数值", "invalid_time")
        width = max(80, min(int(width or THUMBNAIL_WIDTH), 960))
        cache_dir = self._thumbnail_dir(media_id)
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / f"{int(time_s * 10):08d}_{width}.jpg"
        if cache_file.is_file() and cache_file.stat().st_size > 0:
            return cache_file, True

        cv2 = _opencv()
        cap = open_capture(str(src))
        if not cap.isOpened():
            cap.release()
            raise ProbeError("无法解码该视频")
        try:
            if time_s > 0:
                cap.set(cv2.CAP_PROP_POS_MSEC, time_s * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = cap.read()
            if not ok or frame is None:
                raise ProbeError("无法读取视频帧")
            h, w = frame.shape[:2]
            if w != width:
                frame = cv2.resize(
                    frame, (width, max(1, int(round(h * width / w)))), interpolation=cv2.INTER_AREA
                )
            quality = 82
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
            if not ok:
                raise ProbeError("缩略图编码失败")
            cache_file.write_bytes(buf.tobytes())
            return cache_file, False
        except cv2.error as exc:
            raise ProbeError(f"缩略图生成失败：{exc}") from exc
        finally:
            cap.release()

    # -------------------------------------------------------------- streaming
    # 从 start 字节位置流式读取至多 length 字节，避免把长视频整体读入内存。
    @staticmethod
    def iter_range(path: Path, start: int, length: int, chunk: int = 1024 * 1024) -> Iterator[bytes]:
        with open(path, "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                data = fh.read(min(chunk, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data


def _new_id() -> str:
    import uuid

    return str(uuid.uuid4())
