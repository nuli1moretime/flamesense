# 第二阶段代码审查与优化报告

日期：2026-10-22。范围为 handoff 阶段二的视频批量导入、素材树、元数据、播放器、逐帧、跳转、多标签、离线提示和持久化，并审查已有时间轴缩略图、重新关联及 H.264 兼容代理。没有新增 HTTP 接口、数据库表或阶段三至六业务逻辑。

工作顺序：先静态检查与需求核验，执行既有基线；补充复现测试，再优化与修复；最后回归和汇总。源码改动前保存在 .runtime/phase2-before 供本地对照。本报告不会将修复前的界面入口当作新功能交付。

## ① 问题清单

| 编号 | 位置 | 问题描述 | 风险等级 | 影响说明 |
| --- | --- | --- | --- | --- |
| P01 | `backend/app/media.py` update / import_paths | 实验组与工况未校验父子关系，换组或取消组后仍可能残留旧工况 | 中 | 素材可能出现在错误分组或在树中消失 |
| P02 | `backend/app/media.py` _import_one | 同名且修改时间相同的第三条视频可能复用第二条视频的复制目标 | 高 | 记录的源元数据与实际播放文件不一致 |
| P03 | `backend/app/media.py` relink / reprobe | 重新关联未失效旧缓存，重新探测未更新文件体积和修改时间 | 高 | 新视频可能显示旧缩略图或旧代理，属性仍是旧数据 |
| P04 | `backend/app/proxy.py` start / _run / delete | 删除时仅 terminate、不等待；工作线程可能稍后启动或发布输出 | 中 | 出现孤立进程、缓存重生、删除失败或旧任务覆盖新任务 |
| P05 | `backend/app/state.py` proxy_manager | 重开同项目创建新代理管理器且丢失原任务引用 | 中 | 可能重复转码同一目标，且无法可靠取消旧任务 |
| P06 | `backend/app/media.py` probe_video | 只验证容器元数据，帧数及尺寸中的 NaN/Infinity 未保护 | 中 | 不可解码素材被导入，或异常元数据中断导入 |
| P07 | `backend/app/media.py` ProbeError / relink | 探测异常在重新关联、缩略图等路径中未统一映射 | 中 | 错误被包装为内部 500，用户难以判断原因 |
| P08 | `backend/app/api/library.py` _serve_file | bytes=-、bytes=、bytes=0 被当作有效范围 | 中 | 无效 Range 返回错误的 206 和内容 |
| P09 | `backend/app/api/library.py` media_thumbnail | 允许 Infinity 时间进入抽帧和缓存文件名计算 | 中 | 触发内部异常而非输入错误 |
| P10 | `backend/app/media.py` import_paths | SQLite lower 仅处理 ASCII，同时每个文件都单独查重 | 中 | Unicode 大小写路径重复导入；批量操作增加数据库查询 |
| P11 | `backend/app/media.py` list | 离线状态逐条开启事务；文件恢复在线后未持久化恢复状态 | 低 | 多余 IO；数据库和接口状态不一致 |
| P12 | `backend/app/api/library.py` list_groups / update_group / update_condition | 嵌套循环重复统计；组修改返回空工况及零计数 | 低 | 返回元数据不实，素材越多重复遍历越多 |
| P13 | `backend/app/api/library.py` 组与工况创建/修改 | 仅包含空白的名称可进入数据库 | 低 | 产生不可辨认的节点 |
| P14 | `backend/app/api/system.py` _run_dialog | PowerShell 返回 error 时被当作用户取消 | 中 | 系统故障没有可操作提示，手动路径兜底不触发 |
| P15 | `backend/app/resources/dialog.ps1` finally | 选择框对象未显式 Dispose | 低 | 资源释放依赖进程结束 |
| P16 | `frontend/src/components/Player.tsx` 代理状态、播放状态及事件处理 | 视频切换/代理轮询存在旧回调；ready 代理未清除旧失败状态；NaN 时长可能进入界面 | 中 | 显示前一视频状态或已可播放仍保留错误层 |
| P17 | `frontend/src/components/Workspace.tsx` runImport / handleRelink | 导入 API 失败误报选择框故障；重新关联错误被吞掉 | 中 | 错误定位不准，重新关联弹窗无法显示失败原因 |
| P18 | `frontend/src/components/Inspector.tsx` commitName / onAssign | 重命名或归属更新失败产生未处理 Promise；切换素材时旧回调可能回写名称 | 中 | 控制台异常和名称状态不一致 |
| P19 | `frontend/src/components/Modal.tsx` PromptModal submit | 实验组/工况创建失败的 Promise 未捕获 | 中 | 产生浏览器未捕获异常且弹窗缺少错误内容 |
| P20 | `frontend/src/App.tsx` loadProjectData | 素材和实验组变化后未刷新项目摘要 | 低 | 属性面板项目计数停留在打开时的值 |
| P21 | `frontend/src/hooks/useMouseDrag.ts` 播放器与时间轴拖动 | mousemove/mouseup 仅鼠标抬起时清理，重复实现且不处理卸载或失焦 | 低 | 关闭标签、切换素材或折叠面板后可能残留监听器 |
| P22 | `frontend/src/components/Workspace.tsx` closeTab / 键盘事件 | 状态更新器内修改其他状态；关闭末标签后侧栏选中项不一致；快捷键影响弹窗和按钮 | 低 | React 重复调用更新器时有副作用，键盘可能重复播放 |
| P23 | `frontend/src/components/BottomDock.tsx` 时间刻度 / seekFromEvent | 零秒显示为破折号，半秒刻度被取整为重复秒数；零宽度计算未防护 | 低 | 时间轴标注不准确，异常布局可能产生非法跳转 |
| P24 | `backend/app/media.py` _thumbnail_dir / proxy_path | 缓存路径由 ID 拼接，缺少解析后目录归属校验 | 中 | 损坏或恶意项目记录可能令清理路径越出预期目录 |
| P25 | `backend/requirements.txt` 测试依赖 | 已有 CDP 探针依赖 websockets，但未列出 | 低 | 其他环境无法按说明运行界面验证 |

## ② 优化方案说明

- **P01**：统一校验归属；换组清空旧工况；仅指定工况时补齐其父组。
- **P02**：同名目标冲突时使用素材 UUID 生成唯一目标，不复用其他素材文件。
- **P03**：重新关联前停止旧代理并清缓存；文件体积或修改时间变化时重新探测同步更新身份和缓存。
- **P04**：取消标记与进程创建共用锁；串行化启动和删除；等待进程和线程退出再删除文件；临时文件在 finally 清理。
- **P05**：按项目根目录复用管理器并加锁，保留活动任务引用。
- **P06**：实际读取首帧；有限数检查；OpenCV 异常转为可读的探测错误；确保释放解码器。
- **P07**：复用已有 AppError 契约，返回 probe_failed；非法路径提前拒绝。
- **P08**：限定单段字节范围语法，保留合法开区间、后缀范围和 416 语义；复用已有流式读取器。
- **P09**：接口拒绝非有限数值；服务层同样校验。
- **P10**：一次读取路径索引并在 Python 统一大小写，同批次继续更新索引；坏路径按条失败。
- **P11**：仅对实际变化的状态使用一次 executemany 事务，同时记录恢复在线。
- **P12**：预聚合分组计数；修改响应查询真实子项与计数，字段结构不变。
- **P13**：共用名称校验，trim 后非空并保留既有长度上限。
- **P14**：验证返回结构并将 error 映射为已有 dialog_failed。
- **P15**：在 finally 显式释放选择框与 owner。
- **P16**：素材切换隔离播放器但保留倍速、音量与静音设置；轮询支持取消且不重叠；代理就绪清除失败；时长有限数保护；区分解码错误与普通文件错误。
- **P17**：分离选择框与导入错误；关联异常交由已有弹窗捕获并保留输入。
- **P18**：失败恢复持久化名称、消费归属失败；按素材隔离属性面板。
- **P19**：保留弹窗和输入并显示已有 form-error 样式；finally 解除忙状态。
- **P20**：与素材刷新一起读取已有项目摘要接口。
- **P21**：抽取共用内部 hook，鼠标抬起、失焦、卸载及时间轴对象变化时清理。
- **P22**：使用纯状态计算；同步区域；输入、弹窗与按钮空格交互优先。
- **P23**：零秒显示 0:00，亚秒刻度显示一位小数；检查时长和可用宽度。
- **P24**：操作前解析绝对路径，要求目标直接位于指定缓存根目录；补越界删除保护测试。
- **P25**：列出可选无界面 UI 测试依赖，不升级现有运行时。

### 逻辑与范围核验

- 阶段二要求的导入、播放、跳转、标签、离线状态和素材持久化均已有实现，本轮修复异常与边界分支。
- 原有素材及实验组路由方法/路径共 21 项，修改前后 AST 对照完全一致。没有扩展分析、曲线、事件、任务中心、云端或报告接口。
- 成功响应字段结构不变；修复后坏输入会明确拒绝，变更实验组会清除不再适用的工况，重新关联会清除失效预览。此类错误行为的变化是修复的一部分。
- 正常原视频不移动、不删除，移除素材仍仅移除索引及生成缓存。回归检查了源文件保留和缓存删除边界。
- SQL 参数继续使用参数化绑定；列名来自固定代码分支；ffmpeg 和 PowerShell 均使用参数数组启动，未引入 shell 拼接。未新增密钥、网络上传或外部调用。
- 改名/重新关联后仍保留素材 ID；本轮没有为后续分析增加业务规则。

### 性能与维护性

路径查重改为批次一次加载索引；分组计数由反复扫描改为聚合；在线/离线状态变更合并为一次事务；字节流复用已有读取函数；播放器与时间轴拖动共用清理逻辑。均未做独立性能基准，不报告未经测量的加速倍数。

### 已知限制

Electron 运行时仍缺失，本次真实界面验证使用 Edge，不代表 Electron 二进制分发验收。Windows 原生选择框做了错误返回与语法验证，没有人工点击系统对话框。H.264 转码仍依赖当前机器可用 ffmpeg / h264_mf；没有新增编码器或重写转码架构。全片长视频转码、中断恢复和统一任务中心保留原有阶段边界。本次视频播放验证不构成可变帧率素材的逐帧精度认证；首帧解码成功也不代表全片每帧无损坏。源文件在未改变大小与修改时间的情况下被外部替换，仍可能绕过缓存身份检查；本轮不增加全片哈希 IO。

## ③ 修改后的完整代码

以下为全部修改或新增的源文件、依赖清单及测试工具的完整快照，实际代码已写回原位置。关键改动使用 MODIFY 注释标注。构建产物已更新，文档更新见 docs/DEV_STATUS.md。

### backend/app/media.py

SHA-256：`0da7a8437abb7add29385e8c6fe3c59aa90c4ea5fb8795718ccc5d81ad785fbf`

```python
"""Video probing, import, thumbnails and byte-range streaming."""

from __future__ import annotations

import logging
import math
import shutil
from pathlib import Path
from typing import Any, Iterator

from .config import THUMBNAIL_WIDTH, VIDEO_EXTENSIONS
from .db import now_iso
from .errors import AppError, bad_request, not_found
from .models import ImportItemResult, ImportResponse, MediaOut
from .project_store import ProjectContext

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


def probe_video(path: Path) -> dict[str, Any]:
    """Read container metadata with OpenCV. Raises ProbeError on unreadable files."""
    if not path.is_file():
        raise ProbeError(f"文件不存在：{path}")
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        raise ProbeError(f"不支持的视频格式：{path.suffix}")

    cv2 = _opencv()
    try:
        cap = cv2.VideoCapture(str(path))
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

    def _assignment(self, group_id: str | None, condition_id: str | None) -> tuple[str | None, str | None]:
        """Validate the tree relationship; a condition always has a parent group."""
        if group_id is not None and not self.db.query_one(
            "SELECT id FROM experiment_groups WHERE id = ?", (group_id,)
        ):
            raise bad_request("实验组不存在", "group_not_found")
        if condition_id is not None:
            condition = self.db.query_one("SELECT group_id FROM conditions WHERE id = ?", (condition_id,))
            if condition is None:
                raise bad_request("工况不存在", "condition_not_found")
            if group_id is not None and condition["group_id"] != group_id:
                raise bad_request("工况不属于所选实验组", "condition_group_mismatch")
            group_id = condition["group_id"]
        return group_id, condition_id

    # ---------------------------------------------------------------- import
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

    def _invalidate_cache(self, media_id: str) -> None:
        # MODIFY: Stop the writer before deleting or invalidating its output.
        from .state import proxy_manager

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
        cap = cv2.VideoCapture(str(src))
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
```

### backend/app/proxy.py

SHA-256：`bbb141ba977665ca5e1ea2046cef58aee983a459d4a1300eb801fdf4436a9891`

```python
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
        payload["proxy_url"] = f"/api/media/{media_id}/proxy/stream"
        return payload

    # ---------------------------------------------------------------- launch
    def start(self, media_id: str, row: dict[str, Any]) -> dict[str, Any]:
        with self.operation_lock:
            return self._start(media_id, row)

    def _start(self, media_id: str, row: dict[str, Any]) -> dict[str, Any]:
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
            self.jobs[media_id] = job
            job.thread = threading.Thread(
                target=self._run, args=(job, source, row), daemon=True, name=f"proxy-{media_id[:8]}"
            )
            job.thread.start()
        return self.status(media_id)

    def _run(self, job: ProxyJob, source: Path, row: dict[str, Any]) -> None:
        output = self.proxy_path(job.media_id)
        partial = output.with_suffix(".part.mp4")
        progress_file = output.with_suffix(".progress")

        duration = float(row.get("duration_s") or 0.0)
        command = [
            str(self.ffmpeg),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            f"scale='min({PROXY_MAX_WIDTH},iw)':-2",
            "-c:v",
            "h264_mf",
            "-b:v",
            PROXY_VIDEO_BITRATE,
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            "-progress",
            str(progress_file),
            "-nostats",
            str(partial),
        ]
        log.info("proxy transcode start: %s", source.name)
        try:
            partial.unlink(missing_ok=True)
            progress_file.unlink(missing_ok=True)
            # MODIFY: Cancellation and process creation share the same lock.
            with self.lock:
                if job.cancelled.is_set():
                    return
                job.process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            while True:
                code = job.process.poll()
                self._update_progress(job, progress_file, duration)
                if code is not None:
                    break
                time.sleep(0.4)

            if code != 0 or not partial.is_file() or partial.stat().st_size == 0:
                raise RuntimeError(f"ffmpeg 转码失败（退出码 {code}）")
            with self.lock:
                if job.cancelled.is_set():
                    return
                os.replace(partial, output)
                job.status = "ready"
                job.progress = 1.0
                job.message = "兼容代理已就绪"
                job.output = str(output)
                job.finished_at = now_iso()
            log.info("proxy ready: %s (%.1f MB)", output.name, output.stat().st_size / 1024 / 1024)
        except Exception as exc:  # noqa: BLE001 - reported to the UI
            job.status = "failed"
            job.error = str(exc)
            job.message = "代理生成失败"
            job.finished_at = now_iso()
            log.error("proxy failed for %s: %s", job.media_id, exc)
        finally:
            for path in (partial, progress_file):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    log.warning("could not clean proxy temporary file: %s", path)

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
        for suffix in (".mp4", ".part.mp4", ".progress"):
            output.with_suffix(suffix).unlink(missing_ok=True)


def media_has_proxy(manager: ProxyManager, media_id: str) -> bool:
    path = manager.proxy_path(media_id)
    return path.is_file() and path.stat().st_size > 0
```

### backend/app/state.py

SHA-256：`286d78657ea834567516efd29f81c8aad05c4f644346c1d53eb06c7e821dd7f0`

```python
"""Process-wide singletons."""

from __future__ import annotations

from threading import RLock

from .project_store import ProjectContext, ProjectStore
from .proxy import ProxyManager

store = ProjectStore()

# One proxy manager per project root; transcodes survive UI navigation but not
# a backend restart (a finished proxy is rediscovered from disk).
_proxy_managers: dict[str, ProxyManager] = {}
_proxy_lock = RLock()


def proxy_manager(ctx: ProjectContext) -> ProxyManager:
    key = str(ctx.root)
    # MODIFY: Reopening the same project must not lose its active writer.
    with _proxy_lock:
        manager = _proxy_managers.get(key)
        if manager is None:
            manager = ProxyManager(ctx)
            _proxy_managers[key] = manager
        return manager
```

### backend/app/api/library.py

SHA-256：`672d76127d38ae41a5f8d5f99fa62eea48ea2bcd908effffc759d4dc5e99eaf5`

```python
"""Library endpoints: experiment groups, conditions and media assets."""

from __future__ import annotations

import mimetypes
import re
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse

from ..db import now_iso
from ..errors import bad_request, not_found
from ..media import MediaService
from ..models import (
    ConditionCreate,
    ConditionOut,
    ConditionUpdate,
    GroupCreate,
    GroupOut,
    GroupUpdate,
    ImportRequest,
    ImportResponse,
    MediaOut,
    MediaUpdate,
    RelinkRequest,
)
from ..project_store import ProjectContext
from ..state import proxy_manager
from .deps import current_project, media_service

router = APIRouter(tags=["library"])


def _library_name(value: str) -> str:
    name = value.strip()
    if not name or len(name) > 120:
        raise bad_request("名称不能为空且不能超过 120 个字符", "invalid_name")
    return name


# ----------------------------------------------------------------- groups
@router.get("/groups", response_model=list[GroupOut])
def list_groups(ctx: ProjectContext = Depends(current_project)) -> list[GroupOut]:
    groups = ctx.db.query_all(
        "SELECT * FROM experiment_groups ORDER BY sort_order, name COLLATE NOCASE"
    )
    conditions = ctx.db.query_all(
        "SELECT * FROM conditions ORDER BY sort_order, name COLLATE NOCASE"
    )
    media = ctx.db.query_all("SELECT group_id, condition_id FROM media_assets")
    group_counts = Counter(m["group_id"] for m in media)
    condition_counts = Counter(m["condition_id"] for m in media)
    conditions_by_group = defaultdict(list)
    for condition in conditions:
        conditions_by_group[condition["group_id"]].append(condition)
    out: list[GroupOut] = []
    for g in groups:
        conds = [
            ConditionOut(
                id=c["id"],
                group_id=c["group_id"],
                name=c["name"],
                description=c["description"],
                params_json=c["params_json"],
                sort_order=c["sort_order"],
                media_count=condition_counts[c["id"]],
            )
            for c in conditions_by_group[g["id"]]
        ]
        out.append(
            GroupOut(
                id=g["id"],
                name=g["name"],
                description=g["description"],
                sort_order=g["sort_order"],
                conditions=conds,
                media_count=group_counts[g["id"]],
            )
        )
    return out


@router.post("/groups", response_model=GroupOut, status_code=201)
def create_group(
    payload: GroupCreate, ctx: ProjectContext = Depends(current_project)
) -> GroupOut:
    name = _library_name(payload.name)
    gid = str(uuid.uuid4())
    stamp = now_iso()
    order = int(ctx.db.scalar("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM experiment_groups") or 0)
    ctx.db.execute(
        "INSERT INTO experiment_groups (id, name, description, sort_order, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (gid, name, payload.description.strip(), order, stamp, stamp),
    )
    return GroupOut(
        id=gid,
        name=name,
        description=payload.description.strip(),
        sort_order=order,
        conditions=[],
        media_count=0,
    )


@router.patch("/groups/{group_id}", response_model=GroupOut)
def update_group(
    group_id: str, payload: GroupUpdate, ctx: ProjectContext = Depends(current_project)
) -> GroupOut:
    row = ctx.db.query_one("SELECT * FROM experiment_groups WHERE id = ?", (group_id,))
    if row is None:
        raise not_found("实验组不存在", "group_not_found")
    sets, params = [], []
    if payload.name is not None:
        sets.append("name = ?")
        params.append(_library_name(payload.name))
    if payload.description is not None:
        sets.append("description = ?")
        params.append(payload.description)
    if payload.sort_order is not None:
        sets.append("sort_order = ?")
        params.append(payload.sort_order)
    if sets:
        sets.append("updated_at = ?")
        params.append(now_iso())
        params.append(group_id)
        ctx.db.execute(f"UPDATE experiment_groups SET {', '.join(sets)} WHERE id = ?", params)
    return next(group for group in list_groups(ctx) if group.id == group_id)


@router.delete("/groups/{group_id}")
def delete_group(group_id: str, ctx: ProjectContext = Depends(current_project)) -> dict[str, bool]:
    row = ctx.db.query_one("SELECT id FROM experiment_groups WHERE id = ?", (group_id,))
    if row is None:
        raise not_found("实验组不存在", "group_not_found")
    ctx.db.execute("DELETE FROM experiment_groups WHERE id = ?", (group_id,))
    return {"ok": True}


# ------------------------------------------------------------- conditions
def _condition_out(row: dict, media_count: int = 0) -> ConditionOut:
    return ConditionOut(
        id=row["id"],
        group_id=row["group_id"],
        name=row["name"],
        description=row["description"],
        params_json=row["params_json"],
        sort_order=row["sort_order"],
        media_count=media_count,
    )


@router.post("/conditions", response_model=ConditionOut, status_code=201)
def create_condition(
    payload: ConditionCreate, ctx: ProjectContext = Depends(current_project)
) -> ConditionOut:
    name = _library_name(payload.name)
    if not ctx.db.query_one("SELECT id FROM experiment_groups WHERE id = ?", (payload.group_id,)):
        raise bad_request("实验组不存在", "group_not_found")
    cid = str(uuid.uuid4())
    stamp = now_iso()
    order = int(
        ctx.db.scalar(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM conditions WHERE group_id = ?",
            (payload.group_id,),
        )
        or 0
    )
    ctx.db.execute(
        "INSERT INTO conditions (id, group_id, name, description, params_json, sort_order, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            cid,
            payload.group_id,
            name,
            payload.description.strip(),
            payload.params_json or "{}",
            order,
            stamp,
            stamp,
        ),
    )
    row = ctx.db.query_one("SELECT * FROM conditions WHERE id = ?", (cid,))
    return _condition_out(row)


@router.patch("/conditions/{condition_id}", response_model=ConditionOut)
def update_condition(
    condition_id: str,
    payload: ConditionUpdate,
    ctx: ProjectContext = Depends(current_project),
) -> ConditionOut:
    row = ctx.db.query_one("SELECT * FROM conditions WHERE id = ?", (condition_id,))
    if row is None:
        raise not_found("工况不存在", "condition_not_found")
    sets, params = [], []
    for field in ("name", "description", "params_json", "sort_order"):
        value = getattr(payload, field)
        if value is not None:
            if field == "name":
                value = _library_name(value)
            sets.append(f"{field} = ?")
            params.append(value)
    if sets:
        sets.append("updated_at = ?")
        params.append(now_iso())
        params.append(condition_id)
        ctx.db.execute(f"UPDATE conditions SET {', '.join(sets)} WHERE id = ?", params)
    updated = ctx.db.query_one("SELECT * FROM conditions WHERE id = ?", (condition_id,))
    count = ctx.db.scalar("SELECT COUNT(*) FROM media_assets WHERE condition_id = ?", (condition_id,))
    return _condition_out(updated, int(count or 0))


@router.delete("/conditions/{condition_id}")
def delete_condition(
    condition_id: str, ctx: ProjectContext = Depends(current_project)
) -> dict[str, bool]:
    if not ctx.db.query_one("SELECT id FROM conditions WHERE id = ?", (condition_id,)):
        raise not_found("工况不存在", "condition_not_found")
    ctx.db.execute("DELETE FROM conditions WHERE id = ?", (condition_id,))
    return {"ok": True}


# ------------------------------------------------------------------ media
@router.get("/media", response_model=list[MediaOut])
def list_media(service: MediaService = Depends(media_service)) -> list[MediaOut]:
    return service.list()


@router.post("/media/import", response_model=ImportResponse)
def import_media(
    payload: ImportRequest, service: MediaService = Depends(media_service)
) -> ImportResponse:
    return service.import_paths(
        payload.paths,
        payload.group_id,
        payload.condition_id,
        payload.copy_into_project,
    )


@router.get("/media/{media_id}", response_model=MediaOut)
def get_media(media_id: str, service: MediaService = Depends(media_service)) -> MediaOut:
    return service.get(media_id)


@router.patch("/media/{media_id}", response_model=MediaOut)
def update_media(
    media_id: str, payload: MediaUpdate, service: MediaService = Depends(media_service)
) -> MediaOut:
    return service.update(
        media_id,
        payload.display_name,
        payload.group_id,
        payload.condition_id,
        payload.clear_group,
        payload.clear_condition,
    )


@router.post("/media/{media_id}/relink", response_model=MediaOut)
def relink_media(
    media_id: str, payload: RelinkRequest, service: MediaService = Depends(media_service)
) -> MediaOut:
    return service.relink(media_id, payload.path)


@router.post("/media/{media_id}/reprobe", response_model=MediaOut)
def reprobe_media(media_id: str, service: MediaService = Depends(media_service)) -> MediaOut:
    return service.reprobe(media_id)


@router.delete("/media/{media_id}")
def delete_media(media_id: str, service: MediaService = Depends(media_service)) -> dict[str, bool]:
    service.delete(media_id)
    return {"ok": True}


@router.get("/media/{media_id}/thumbnail")
def media_thumbnail(
    media_id: str,
    time: float = Query(0.0, ge=0.0, allow_inf_nan=False),
    width: int = Query(320, ge=80, le=960),
    service: MediaService = Depends(media_service),
) -> FileResponse:
    path, from_cache = service.thumbnail(media_id, time, width)
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/media/{media_id}/download")
def media_download(media_id: str, service: MediaService = Depends(media_service)) -> FileResponse:
    row = service.get_row(media_id)
    path = Path(row["file_path"])
    if not path.is_file():
        raise not_found("视频文件不可访问", "file_missing")
    return FileResponse(path, filename=row["file_name"])


@router.get("/media/{media_id}/stream")
def media_stream(
    media_id: str,
    request: Request,
    service: MediaService = Depends(media_service),
) -> Response:
    row = service.get_row(media_id)
    path = Path(row["file_path"])
    if not path.is_file():
        raise not_found("视频文件不可访问", "file_missing")
    return _serve_file(request, path, row["file_name"])


@router.get("/media/{media_id}/proxy")
def media_proxy_status(
    media_id: str,
    service: MediaService = Depends(media_service),
    ctx: ProjectContext = Depends(current_project),
) -> dict:
    service.get_row(media_id)
    return proxy_manager(ctx).status(media_id)


@router.post("/media/{media_id}/proxy")
def media_proxy_start(
    media_id: str,
    service: MediaService = Depends(media_service),
    ctx: ProjectContext = Depends(current_project),
) -> dict:
    row = service.get_row(media_id)
    manager = proxy_manager(ctx)
    try:
        return manager.start(media_id, row)
    except FileNotFoundError as exc:
        raise not_found(f"视频文件不可访问：{exc}", "file_missing") from exc
    except RuntimeError as exc:
        raise bad_request(str(exc), "proxy_unavailable") from exc


@router.delete("/media/{media_id}/proxy")
def media_proxy_delete(
    media_id: str,
    service: MediaService = Depends(media_service),
    ctx: ProjectContext = Depends(current_project),
) -> dict[str, bool]:
    service.get_row(media_id)
    proxy_manager(ctx).delete(media_id)
    return {"ok": True}


@router.get("/media/{media_id}/proxy/stream")
def media_proxy_stream(
    media_id: str,
    request: Request,
    service: MediaService = Depends(media_service),
    ctx: ProjectContext = Depends(current_project),
) -> Response:
    row = service.get_row(media_id)
    manager = proxy_manager(ctx)
    path = manager.proxy_path(media_id)
    if not path.is_file():
        raise not_found("兼容代理尚未生成", "proxy_missing")
    return _serve_file(request, path, f"{Path(row['file_name']).stem}-proxy.mp4")


def _serve_file(request: Request, path: Path, download_name: str) -> Response:
    """Serve a local file with byte-range support for <video> playback."""
    file_size = path.stat().st_size
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    range_header = request.headers.get("range")
    disposition = f"inline; filename*=UTF-8''{quote(download_name)}"

    if not range_header:
        return StreamingResponse(
            MediaService.iter_range(path, 0, file_size),
            media_type=mime,
            headers={
                "Content-Length": str(file_size),
                "Accept-Ranges": "bytes",
                "Content-Disposition": disposition,
                "Cache-Control": "no-store",
            },
        )

    try:
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip(), flags=re.IGNORECASE)
        if match is None or not any(match.groups()):
            raise ValueError
        start_raw, end_raw = match.groups()
        if not start_raw and end_raw:
            # Suffix form: "bytes=-N" means the final N bytes.
            suffix = int(end_raw)
            if suffix <= 0:
                raise ValueError
            start = max(0, file_size - suffix)
            end = file_size - 1
        else:
            start = int(start_raw) if start_raw else 0
            end = int(end_raw) if end_raw else file_size - 1
    except ValueError:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    if start < 0 or start >= file_size or end < start:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
    end = min(end, file_size - 1)
    length = end - start + 1
    return StreamingResponse(
        MediaService.iter_range(path, start, length),
        status_code=206,
        media_type=mime,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(length),
            "Accept-Ranges": "bytes",
            "Content-Disposition": disposition,
            "Cache-Control": "no-store",
        },
    )
```

### backend/app/api/system.py

SHA-256：`a08a1afdb8b6049c551cf73b04e2e404db6f94eeb2f78f63224f2f6ac220355c`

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

### backend/app/resources/dialog.ps1

SHA-256：`2aca727c8e22f186117be436a2e36ceb9fe0ddb9733757d6697386c27b1d9ca3`

```powershell
# Native Windows pickers used when the UI runs outside an Electron shell.
# Results are written to a file so the caller never needs a stdio pipe.
param(
    [Parameter(Mandatory = $true)][ValidateSet('folder', 'files', 'single', 'save')][string]$Mode,
    [string]$Title = '选择',
    [string]$Initial = '',
    [string]$Filter = '视频文件|*.mp4;*.mov;*.m4v;*.avi;*.mkv;*.wmv;*.flv;*.webm|所有文件|*.*',
    [Parameter(Mandatory = $true)][string]$OutFile
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms | Out-Null

$selected = @()
$cancelled = $true

try {
    $owner = New-Object System.Windows.Forms.Form
    $owner.TopMost = $true
    $owner.ShowInTaskbar = $false
    $owner.WindowState = 'Minimized'
    $owner.Show()
    $owner.Hide()

    if ($Mode -eq 'folder') {
        $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
        $dlg.Description = $Title
        $dlg.ShowNewFolderButton = $true
        if ($Initial -and (Test-Path -LiteralPath $Initial)) {
            $dlg.SelectedPath = $Initial
        }
        if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
            $selected = @($dlg.SelectedPath)
            $cancelled = $false
        }
    }
    else {
        $dlg = New-Object System.Windows.Forms.OpenFileDialog
        $dlg.Title = $Title
        $dlg.Filter = $Filter
        $dlg.Multiselect = ($Mode -eq 'files')
        $dlg.CheckFileExists = $true
        if ($Initial -and (Test-Path -LiteralPath $Initial)) {
            if (Test-Path -LiteralPath $Initial -PathType Container) {
                $dlg.InitialDirectory = $Initial
            }
            else {
                $dlg.InitialDirectory = Split-Path -LiteralPath $Initial -Parent
            }
        }
        if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
            $selected = @($dlg.FileNames)
            $cancelled = $false
        }
    }
}
catch {
    $payload = @{ paths = @(); cancelled = $true; error = $_.Exception.Message } | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText($OutFile, $payload, (New-Object System.Text.UTF8Encoding($false)))
    exit 1
}
finally {
    if ($dlg) { $dlg.Dispose() }
    if ($owner) { $owner.Dispose() }
}

$payload = @{ paths = @($selected); cancelled = $cancelled } | ConvertTo-Json -Compress
[System.IO.File]::WriteAllText($OutFile, $payload, (New-Object System.Text.UTF8Encoding($false)))
```

### backend/requirements.txt

SHA-256：`2de160902d8c04592f9adb3bd999e14632a82c9e4caae7b0e4c34f4039d1bd83`

```text
# Runtime dependencies of the local backend.
# fastapi/uvicorn are imported from the interpreter selected by
# scripts/python-env.ps1; OpenCV is vendored under vendor/python.
fastapi>=0.110
uvicorn>=0.27
pydantic>=2.6
numpy>=1.26
opencv-python>=4.9

# Test-only
pytest>=8
httpx>=0.27
# Optional headless Edge UI regression tools (tools/ui_probe.py).
websockets>=12
```

### frontend/src/App.tsx

SHA-256：`6733d0985f8cefcd68f644785fae1a0b161df49737dca716f225aac3a4bba383`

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
    const [tree, mediaList, report, summary] = await Promise.all([
      api.tree(),
      api.media(),
      api.validate(),
      api.currentProject(),
    ]);
    setGroups(tree.groups);
    setMedia(mediaList);
    setValidation(report);
    setProject(summary);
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

### frontend/src/components/Workspace.tsx

SHA-256：`b0e4d312940106d658cb21aa1e8ab7cbb06ec472bee2a0e4a1fd1b07b937ba1c`

```tsx
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  ExperimentGroup,
  Health,
  ImportResponse,
  MediaAsset,
  OpenTab,
  ProjectSummary,
  SystemInfo,
  ValidationReport,
} from "../types";
import { api } from "../api";
import { formatDuration } from "../utils";
import { ActivityRail, StatusBar, TabStrip, TitleBar, type WorkspaceArea } from "./Chrome";
import { MediaSidebar } from "./MediaSidebar";
import { OverviewPane } from "./OverviewPane";
import { Player, type PlayerHandle, type PlayerPreferences } from "./Player";
import { Inspector } from "./Inspector";
import { BottomDock } from "./BottomDock";
import { Modal, PromptModal } from "./Modal";
import { AlertIcon, CheckIcon, FilmIcon, InfoIcon, SparkIcon } from "./Icons";

interface WorkspaceProps {
  project: ProjectSummary;
  media: MediaAsset[];
  groups: ExperimentGroup[];
  validation: ValidationReport | null;
  health: Health | null;
  info: SystemInfo | null;
  onImport: (paths: string[], options?: { groupId?: string; conditionId?: string }) => Promise<ImportResponse>;
  onRefresh: () => Promise<void>;
  onCloseProject: () => void;
  onValidate: () => Promise<void>;
  onToast: (kind: "info" | "success" | "error" | "warning", text: string, detail?: string) => void;
  onNewGroup: (name: string) => Promise<void>;
  onNewCondition: (groupId: string, name: string) => Promise<void>;
  onDeleteGroup: (group: ExperimentGroup) => Promise<void>;
  onDeleteCondition: (conditionId: string) => Promise<void>;
  onRename: (mediaId: string, name: string) => Promise<void>;
  onAssign: (mediaId: string, patch: { groupId?: string | null; conditionId?: string | null }) => Promise<void>;
  onDeleteMedia: (mediaId: string) => Promise<void>;
  onRelink: (mediaId: string, path: string) => Promise<void>;
  onReprobe: (mediaId: string) => Promise<void>;
}

const OVERVIEW_TAB: OpenTab = {
  id: "overview",
  kind: "overview",
  title: "项目概览",
  closable: false,
};

export function Workspace(props: WorkspaceProps) {
  const { project, media, groups, validation, health, info, onToast } = props;

  const [tabs, setTabs] = useState<OpenTab[]>([OVERVIEW_TAB]);
  const [activeTab, setActiveTab] = useState("overview");
  const [area, setArea] = useState<WorkspaceArea>("overview");
  const [playhead, setPlayhead] = useState({ time: 0, duration: 0, playing: false });
  const [importing, setImporting] = useState(false);
  const [importReport, setImportReport] = useState<ImportResponse | null>(null);
  const [manualImport, setManualImport] = useState(false);
  const [relinkTarget, setRelinkTarget] = useState<MediaAsset | null>(null);
  const [prompt, setPrompt] = useState<{ kind: "group" | "condition"; groupId?: string } | null>(null);
  const [roadmap, setRoadmap] = useState<WorkspaceArea | null>(null);
  const [dockKey, setDockKey] = useState(0);
  const [playerPreferences, setPlayerPreferences] = useState<PlayerPreferences>({ rate: 1, volume: 1, muted: true });
  const updatePlayerPreferences = useCallback((patch: Partial<PlayerPreferences>) => {
    setPlayerPreferences((previous) => ({ ...previous, ...patch }));
  }, []);

  const playerRef = useRef<PlayerHandle>(null);
  const mediaById = useMemo(() => new Map(media.map((item) => [item.id, item])), [media]);

  const activeMedia =
    activeTab === "overview" ? null : mediaById.get(activeTab.replace(/^media:/, "")) ?? null;

  const openMedia = useCallback(
    (mediaId: string) => {
      const asset = mediaById.get(mediaId);
      if (!asset) return;
      const tabId = `media:${mediaId}`;
      setTabs((prev) =>
        prev.some((tab) => tab.id === tabId)
          ? prev
          : [...prev, { id: tabId, kind: "media", mediaId, title: asset.display_name, closable: true }],
      );
      setActiveTab(tabId);
      setArea("media");
    },
    [mediaById],
  );

  const closeTab = useCallback(
    (tabId: string) => {
      // MODIFY: Keep state updater functions pure (React may invoke them twice).
      const index = tabs.findIndex((tab) => tab.id === tabId);
      const next = tabs.filter((tab) => tab.id !== tabId);
      setTabs(next);
      if (activeTab === tabId) {
        const fallback = next[Math.max(0, index - 1)] ?? OVERVIEW_TAB;
        setActiveTab(fallback.id);
        setArea(fallback.kind === "overview" ? "overview" : "media");
      }
    },
    [activeTab, tabs],
  );

  // Keep tab titles in sync with renames and drop tabs for deleted media.
  useEffect(() => {
    setTabs((prev) => {
      const kept = prev.filter((tab) => tab.kind === "overview" || mediaById.has(tab.mediaId!));
      return kept.map((tab) =>
        tab.kind === "media"
          ? { ...tab, title: mediaById.get(tab.mediaId!)?.display_name ?? tab.title }
          : tab,
      );
    });
    if (activeTab !== "overview" && !mediaById.has(activeTab.replace(/^media:/, ""))) {
      setActiveTab("overview");
      setArea("overview");
    }
  }, [mediaById, activeTab]);

  useEffect(() => {
    if (!media.length && tabs.length > 1) setTabs([OVERVIEW_TAB]);
  }, [media.length, tabs.length]);

  useEffect(() => {
    setPlayhead({ time: 0, duration: activeMedia?.duration_s ?? 0, playing: false });
  }, [activeMedia?.id, activeMedia?.duration_s, dockKey]);

  const seek = useCallback((time: number) => {
    playerRef.current?.seek(time);
    setPlayhead((prev) => ({ ...prev, time }));
  }, []);

  const selectArea = (next: WorkspaceArea) => {
    setArea(next);
    if (next === "overview") {
      setActiveTab("overview");
      return;
    }
    if (next === "media") {
      if (activeTab === "overview" && media[0]) openMedia(media[0].id);
      return;
    }
    setRoadmap(next);
  };

  // Keyboard transport controls, ignored while typing in a field.
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable) return;
      if (target?.closest('[role="dialog"]') || tag === "button" && event.code === "Space") return;
      if (!activeMedia) return;
      if (event.code === "Space") {
        event.preventDefault();
        playerRef.current?.toggle();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        if (event.shiftKey) playerRef.current?.nudge(-1);
        else playerRef.current?.step(-1);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        if (event.shiftKey) playerRef.current?.nudge(1);
        else playerRef.current?.step(1);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [activeMedia]);

  const runImport = async () => {
    setImporting(true);
    try {
      let picked;
      try {
        picked = await api.pickFiles("选择实验视频（可多选）", undefined, true);
      } catch {
        onToast("warning", "系统文件选择框不可用", "可改为手动粘贴视频路径");
        setManualImport(true);
        return;
      }
      if (picked.cancelled || picked.paths.length === 0) return;
      const report = await props.onImport(picked.paths);
      setImportReport(report);
      if (report.imported > 0) {
        onToast("success", `已导入 ${report.imported} 条视频`, report.failed ? `${report.failed} 条失败` : undefined);
      } else if (report.failed > 0) {
        onToast("error", "没有视频被导入", `${report.failed} 条文件读取失败`);
      }
    } catch (error) {
      onToast("error", "视频导入失败", (error as Error).message);
    } finally {
      setImporting(false);
    }
  };

  const handleDeleteGroup = async (group: ExperimentGroup) => {
    if (!window.confirm(`删除实验组“${group.name}”？组内视频会移到“未分配素材”，不会被删除。`)) return;
    try {
      await props.onDeleteGroup(group);
      onToast("success", "实验组已删除");
    } catch (error) {
      onToast("error", "删除失败", (error as Error).message);
    }
  };

  const handleDeleteCondition = async (conditionId: string) => {
    if (!window.confirm("删除该工况？组内视频会保留，但会失去工况归属。")) return;
    try {
      await props.onDeleteCondition(conditionId);
      onToast("success", "工况已删除");
    } catch (error) {
      onToast("error", "删除失败", (error as Error).message);
    }
  };

  const handleRelink = async (mediaId: string, path: string) => {
    // RelinkModal owns the error display and retains its input on failure.
    await props.onRelink(mediaId, path);
    setRelinkTarget(null);
    onToast("success", "文件已重新关联");
    setDockKey((v) => v + 1);
  };

  const activeTimecode = formatDuration(playhead.time);

  return (
    <div className="app-shell">
      <TitleBar
        project={project}
        info={info}
        onImport={runImport}
        onValidate={async () => {
          await props.onValidate();
          onToast("info", "项目校验完成");
        }}
        onClose={props.onCloseProject}
        importing={importing}
        onOpenFolder={() => api.reveal(project.root_path).catch(() => undefined)}
      />

      <div className="app-main">
        <ActivityRail active={area} onSelect={selectArea} mediaCount={media.length} />
        <MediaSidebar
          groups={groups}
          media={media}
          selectedId={activeMedia?.id ?? null}
          onSelect={openMedia}
          onNewGroup={() => setPrompt({ kind: "group" })}
          onNewCondition={(groupId) => setPrompt({ kind: "condition", groupId })}
          onDeleteGroup={handleDeleteGroup}
          onDeleteCondition={handleDeleteCondition}
        />

        <div className="center">
          <TabStrip
            tabs={tabs}
            activeId={activeTab}
            onActivate={(id) => {
              setActiveTab(id);
              setArea(id === "overview" ? "overview" : "media");
            }}
            onClose={closeTab}
          />
          <div className="stage">
            {activeTab === "overview" || !activeMedia ? (
              <OverviewPane
                project={project}
                media={media}
                groups={groups}
                validation={validation}
                onSelectMedia={openMedia}
                onImport={runImport}
                onValidate={props.onValidate}
                onNewGroup={() => setPrompt({ kind: "group" })}
                onOpenFolder={() => api.reveal(project.root_path).catch(() => undefined)}
              />
            ) : (
              <Player
                key={`${activeMedia.id}:${dockKey}`}
                ref={playerRef}
                media={activeMedia}
                onProgress={setPlayhead}
                preferences={playerPreferences}
                onPreferencesChange={updatePlayerPreferences}
                onRequestRelink={() => setRelinkTarget(activeMedia)}
                onReveal={() => api.reveal(activeMedia.file_path).catch(() => undefined)}
              />
            )}
          </div>
        </div>

        <Inspector
          key={activeMedia?.id ?? "project"}
          media={activeMedia}
          project={project}
          groups={groups}
          onRename={props.onRename}
          onAssign={props.onAssign}
          onRelink={(asset) => setRelinkTarget(asset)}
          onDelete={async (asset) => {
            try {
              await props.onDeleteMedia(asset.id);
              closeTab(`media:${asset.id}`);
              onToast("success", `已从项目移除“${asset.display_name}”`);
            } catch (error) {
              onToast("error", "移除失败", (error as Error).message);
            }
          }}
          onReprobe={async (asset) => {
            try {
              await props.onReprobe(asset.id);
              setDockKey((value) => value + 1);
              onToast("success", "元数据已刷新");
            } catch (error) {
              onToast("error", "重新探测失败", (error as Error).message);
            }
          }}
          onReveal={(path) => api.reveal(path).catch(() => undefined)}
          onOpenFolder={() => api.reveal(project.root_path).catch(() => undefined)}
        />

        <BottomDock
          key={dockKey}
          media={activeMedia}
          time={playhead.time}
          duration={playhead.duration || activeMedia?.duration_s || 0}
          onSeek={seek}
          onImport={runImport}
        />
      </div>

      <StatusBar
        info={info}
        project={project}
        mediaCount={media.length}
        opencv={health?.opencv ?? info?.opencv_version ?? null}
        timecode={activeTimecode}
        message={health ? null : "本地后端未响应"}
      />

      {prompt && (
        <PromptModal
          title={prompt.kind === "group" ? "新建实验组" : "新建工况"}
          label={prompt.kind === "group" ? "实验组名称" : "工况名称"}
          placeholder={prompt.kind === "group" ? "例如：1.5 mm² 阻燃电缆" : "例如：30° 倾角 / 20 kW 火源"}
          onClose={() => setPrompt(null)}
          onSubmit={async (value) => {
            try {
              if (prompt.kind === "group") await props.onNewGroup(value);
              else if (prompt.groupId) await props.onNewCondition(prompt.groupId, value);
              onToast("success", prompt.kind === "group" ? "实验组已创建" : "工况已创建");
            } catch (error) {
              onToast("error", "创建失败", (error as Error).message);
              throw error;
            }
          }}
        />
      )}

      {importReport && (
        <ImportReportModal report={importReport} onClose={() => setImportReport(null)} onOpen={openMedia} />
      )}

      {manualImport && (
        <ManualImportModal
          onClose={() => setManualImport(false)}
          onSubmit={async (paths) => {
            const report = await props.onImport(paths);
            setManualImport(false);
            setImportReport(report);
          }}
        />
      )}

      {relinkTarget && (
        <RelinkModal
          media={relinkTarget}
          onClose={() => setRelinkTarget(null)}
          onSubmit={(path) => handleRelink(relinkTarget.id, path)}
        />
      )}

      {roadmap && <RoadmapModal area={roadmap} onClose={() => setRoadmap(null)} />}
    </div>
  );
}

function ImportReportModal({
  report,
  onClose,
  onOpen,
}: {
  report: ImportResponse;
  onClose: () => void;
  onOpen: (mediaId: string) => void;
}) {
  return (
    <Modal
      title="导入结果"
      subtitle={`成功 ${report.imported} · 失败 ${report.failed} · 重复 ${report.duplicates}`}
      onClose={onClose}
      width={620}
      footer={
        <button className="btn primary" onClick={onClose}>
          完成
        </button>
      }
    >
      <div className="import-report">
        {report.items.map((item, index) => (
          <div key={`${item.path}:${index}`} className={`import-row ${item.ok ? "ok" : item.duplicate ? "dup" : "fail"}`}>
            <span className="import-icon">
              {item.ok ? <CheckIcon size={14} /> : <AlertIcon size={14} />}
            </span>
            <div className="import-text">
              <strong>{item.media?.display_name ?? item.path.split(/[\\/]/).pop()}</strong>
              <span className="mono">{item.path}</span>
              {item.error && <em>{item.error}</em>}
            </div>
            {item.media && (
              <button
                className="btn ghost compact"
                onClick={() => {
                  onOpen(item.media!.id);
                  onClose();
                }}
              >
                <FilmIcon size={13} /> 打开
              </button>
            )}
          </div>
        ))}
      </div>
    </Modal>
  );
}

function ManualImportModal({
  onClose,
  onSubmit,
}: {
  onClose: () => void;
  onSubmit: (paths: string[]) => Promise<void>;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const paths = text
    .split(/\r?\n/)
    .map((line) => line.trim().replace(/^"|"$/g, ""))
    .filter(Boolean);

  const submit = async () => {
    if (!paths.length) return;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(paths);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="手动导入视频"
      subtitle="每行一个本地路径；也适用于系统文件选择框不可用的环境"
      onClose={onClose}
      width={600}
      footer={
        <>
          <button className="btn ghost" onClick={onClose}>
            取消
          </button>
          <button className="btn primary" onClick={submit} disabled={busy || !paths.length}>
            {busy ? "导入中…" : `导入 ${paths.length} 个文件`}
          </button>
        </>
      }
    >
      <label className="field">
        <span>视频文件路径</span>
        <textarea
          rows={7}
          className="mono"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={"D:\\实验视频\\稳定燃烧.mp4\nD:\\实验视频\\熄灭.mp4"}
        />
      </label>
      {error && <div className="form-error">{error}</div>}
      <div className="hint">
        <InfoIcon size={14} /> 导入只登记路径并读取元数据，不会移动或复制原文件。
      </div>
    </Modal>
  );
}

function RelinkModal({
  media,
  onClose,
  onSubmit,
}: {
  media: MediaAsset;
  onClose: () => void;
  onSubmit: (path: string) => Promise<void>;
}) {
  const [path, setPath] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const browse = async () => {
    try {
      const picked = await api.pickFiles("选择视频文件", media.file_path, false);
      if (!picked.cancelled && picked.paths[0]) setPath(picked.paths[0]);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const submit = async () => {
    if (!path.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(path.trim());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="重新关联视频文件"
      subtitle={media.display_name}
      onClose={onClose}
      width={600}
      footer={
        <>
          <button className="btn ghost" onClick={onClose}>
            取消
          </button>
          <button className="btn primary" onClick={submit} disabled={busy || !path.trim()}>
            {busy ? "关联中…" : "关联文件"}
          </button>
        </>
      }
    >
      <div className="relink-old">
        <span>原路径</span>
        <code>{media.file_path}</code>
      </div>
      <label className="field">
        <span>新文件路径</span>
        <div className="input-row">
          <input value={path} onChange={(e) => setPath(e.target.value)} className="mono" placeholder="选择移动后的视频文件" />
          <button className="btn ghost compact" onClick={browse}>
            浏览…
          </button>
        </div>
      </label>
      {error && <div className="form-error">{error}</div>}
      <div className="hint">
        <InfoIcon size={14} /> 关联后会重新读取元数据，已有分析记录（后续阶段）仍绑定原素材 ID。
      </div>
    </Modal>
  );
}

const ROADMAP_TEXT: Record<string, { title: string; body: string; items: string[] }> = {
  analysis: {
    title: "分析模块 · 阶段三",
    body: "视觉识别与测量需要在阶段三实现，当前版本不会生成任何虚构的前锋或温度数据。",
    items: [
      "电缆轴线自动定位（OpenCV 边缘 / 直线拟合）与人工校正",
      "ROI 框选、标尺标定与像素-物理换算",
      "YOLO 分割适配接口与 OpenCV 颜色基线",
      "沿轴线蔓延距离、垂直伸展、重力方向火焰高度三类曲线",
    ],
  },
  events: {
    title: "事件模块 · 阶段四",
    body: "事件检测与人工复核将在阶段四接入，当前时间轴只显示播放头与关键帧缩略图。",
    items: [
      "熄灭 / 复燃 / 熔滴 / 形态突变候选事件",
      "事件区间拖动、类型修改与批量确认",
      "AI 原始判断与人工最终结论分表留痕",
    ],
  },
  export: {
    title: "导出模块 · 阶段六",
    body: "Excel / Word 导出依赖前序阶段的测量结果，按 handoff 安排在阶段六实现。",
    items: [
      "Flame_Timeseries / Pyrolysis_Timeseries / Event_Log 等工作表",
      "简要 / 标准 / 详细三档 Word 报告",
      "字段映射接口，兼容现有实验 Excel 模板",
    ],
  },
  tasks: {
    title: "任务中心 · 阶段五",
    body: "统一任务系统将随长视频分段处理一起落地，当前阶段的后台工作只有元数据探测。",
    items: [
      "分段解码、检查点续跑与跨分段事件关联",
      "批量预检与单条失败隔离",
      "云端语义分析的预算与调用记录",
    ],
  },
};

function RoadmapModal({ area, onClose }: { area: WorkspaceArea; onClose: () => void }) {
  const text = ROADMAP_TEXT[area];
  if (!text) return null;
  return (
    <Modal
      title={text.title}
      subtitle="按 handoff 分阶段验收，不在本阶段伪造结果"
      onClose={onClose}
      width={560}
      footer={
        <button className="btn primary" onClick={onClose}>
          知道了
        </button>
      }
    >
      <div className="roadmap">
        <div className="roadmap-banner">
          <SparkIcon size={16} />
          <span>{text.body}</span>
        </div>
        <ul>
          {text.items.map((item) => (
            <li key={item}>
              <span className="roadmap-dot" />
              {item}
            </li>
          ))}
        </ul>
      </div>
    </Modal>
  );
}
```

### frontend/src/components/Player.tsx

SHA-256：`51b5317af5f4b5c195b37f0914dbde5bf7eaa2ccd7e82702cd4fe49587098ea7`

```tsx
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import type { MediaAsset, ProxyStatus } from "../types";
import { api } from "../api";
import { useMouseDrag } from "../hooks/useMouseDrag";
import { clamp, formatTimecode } from "../utils";
import {
  AlertIcon,
  FullscreenIcon,
  PauseIcon,
  PlayIcon,
  RefreshIcon,
  StepBackIcon,
  StepForwardIcon,
  VolumeIcon,
  LinkIcon,
  SparkIcon,
} from "./Icons";

export interface PlayerHandle {
  seek: (time: number) => void;
  step: (frames: number) => void;
  toggle: () => void;
  play: () => void;
  pause: () => void;
  nudge: (seconds: number) => void;
}

export interface PlayerProgress {
  time: number;
  duration: number;
  playing: boolean;
}

export interface PlayerPreferences {
  rate: number;
  volume: number;
  muted: boolean;
}

interface PlayerProps {
  media: MediaAsset;
  onProgress: (progress: PlayerProgress) => void;
  onRequestRelink: () => void;
  onReveal: () => void;
  preferences: PlayerPreferences;
  onPreferencesChange: (patch: Partial<PlayerPreferences>) => void;
}

const SPEEDS = [0.25, 0.5, 1, 1.5, 2, 4];

export const Player = forwardRef<PlayerHandle, PlayerProps>(function Player(
  { media, onProgress, onRequestRelink, onReveal, preferences, onPreferencesChange },
  ref,
) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const shellRef = useRef<HTMLDivElement>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const restoreTime = useRef(0);

  const fps = media.fps && media.fps > 0 ? media.fps : 25;
  const [source, setSource] = useState<"original" | "proxy">("original");
  const [proxy, setProxy] = useState<ProxyStatus | null>(null);
  const [proxyError, setProxyError] = useState<string | null>(null);
  const [decodeFailed, setDecodeFailed] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(media.duration_s ?? 0);
  // MODIFY: Keep existing transport preferences across isolated media mounts.
  const { rate, volume, muted } = preferences;
  const [failed, setFailed] = useState(false);
  const [buffered, setBuffered] = useState(0);
  const [videoSize, setVideoSize] = useState<{ w: number; h: number } | null>(null);

  const emit = useCallback(
    (patch: Partial<PlayerProgress> = {}) => {
      const video = videoRef.current;
      const reportedDuration = patch.duration ?? video?.duration ?? media.duration_s ?? 0;
      onProgress({
        time: patch.time ?? video?.currentTime ?? 0,
        duration: Number.isFinite(reportedDuration) ? reportedDuration : media.duration_s ?? 0,
        playing: patch.playing ?? !(video?.paused ?? true),
      });
    },
    [media.duration_s, onProgress],
  );

  // Reset transport and probe for an existing compatibility proxy.
  useEffect(() => {
    setFailed(false);
    setPlaying(false);
    setProxy(null);
    setDecodeFailed(false);
    setProxyError(null);
    setTime(0);
    setDuration(media.duration_s ?? 0);
    setVideoSize(null);
    setBuffered(0);
    setSource("original");
    restoreTime.current = 0;
    let cancelled = false;
    api
      .proxyStatus(media.id)
      .then((status) => {
        if (cancelled) return;
        setProxy(status);
        if (status.status === "ready") {
          setSource("proxy");
          setDecodeFailed(false);
          setFailed(false);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [media.id, media.duration_s]);

  // Poll while a proxy is being transcoded.
  useEffect(() => {
    if (proxy?.status !== "running") return;
    let cancelled = false;
    let pending = false;
    const timer = window.setInterval(async () => {
      if (pending) return;
      pending = true;
      try {
        const status = await api.proxyStatus(media.id);
        if (cancelled) return;
        setProxy(status);
        if (status.status === "ready") {
          restoreTime.current = videoRef.current?.currentTime ?? 0;
          setSource("proxy");
          setDecodeFailed(false);
          setFailed(false);
        }
      } catch {
        /* keep polling */
      } finally {
        pending = false;
      }
    }, 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [proxy?.status, media.id]);

  useEffect(() => {
    const video = videoRef.current;
    if (video) {
      video.playbackRate = rate;
      video.volume = volume;
      video.muted = muted;
    }
  }, [rate, volume, muted, source]);

  const seek = useCallback(
    (target: number) => {
      const video = videoRef.current;
      if (!video || !Number.isFinite(target)) return;
      const max = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : duration;
      const next = clamp(target, 0, Math.max(0, max - 0.001));
      try {
        video.currentTime = next;
      } catch {
        return; // Metadata may not yet be ready for seeking.
      }
      setTime(next);
      emit({ time: next });
    },
    [duration, emit],
  );

  const step = useCallback(
    (frames: number) => {
      const video = videoRef.current;
      if (!video) return;
      video.pause();
      const aligned = Math.round(video.currentTime * fps) / fps + frames / fps;
      seek(aligned);
    },
    [fps, seek],
  );

  const play = useCallback(() => {
    void videoRef.current?.play().catch((error: DOMException) => {
      if (error.name !== "AbortError") setFailed(true);
    });
  }, []);

  const toggle = useCallback(() => {
    const video = videoRef.current;
    if (!video || decodeFailed) return;
    if (video.paused) play();
    else video.pause();
  }, [decodeFailed, play]);

  useImperativeHandle(
    ref,
    () => ({
      seek,
      step,
      toggle,
      play,
      pause: () => videoRef.current?.pause(),
      nudge: (seconds: number) => seek((videoRef.current?.currentTime ?? 0) + seconds),
    }),
    [seek, step, toggle, play],
  );

  const startProxy = async () => {
    setProxyError(null);
    try {
      const status = await api.startProxy(media.id);
      setProxy(status);
    } catch (error) {
      setProxyError((error as Error).message);
    }
  };

  const handleScrub = (clientX: number) => {
    const bar = barRef.current;
    if (!bar) return;
    const rect = bar.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = clamp((clientX - rect.left) / rect.width, 0, 1);
    seek(ratio * (duration || 0));
  };
  const beginScrub = useMouseDrag(handleScrub);

  const usingProxy = source === "proxy";
  const frameIndex = Math.round(time * fps);
  const timecode = formatTimecode(time, fps);
  const durationCode = formatTimecode(duration, fps);
  const shownWidth = videoSize?.w || media.width;
  const shownHeight = videoSize?.h || media.height;
  const sizeMismatch = Boolean(videoSize?.w && media.width && videoSize.w !== media.width);
  const proxyRunning = proxy?.status === "running";

  return (
    <div className="player" ref={shellRef}>
      <div className="video-stage">
        <video
          key={source}
          ref={videoRef}
          src={usingProxy ? api.proxyStreamUrl(media.id) : api.streamUrl(media.id)}
          preload="metadata"
          playsInline
          muted={muted}
          onLoadedMetadata={(event) => {
            const video = event.currentTarget;
            const nextDuration = Number.isFinite(video.duration) ? video.duration : media.duration_s ?? 0;
            setDuration(nextDuration);
            video.playbackRate = rate;
            video.volume = volume;
            video.muted = muted;
            setVideoSize({ w: video.videoWidth, h: video.videoHeight });
            if (restoreTime.current > 0.05 && restoreTime.current < nextDuration) {
              video.currentTime = restoreTime.current;
            }
            restoreTime.current = 0;
            emit({ time: video.currentTime, duration: nextDuration, playing: false });
          }}
          onLoadedData={(event) => {
            const video = event.currentTarget;
            setVideoSize({ w: video.videoWidth, h: video.videoHeight });
            if (video.videoWidth === 0) {
              if (!usingProxy) setDecodeFailed(true);
            } else {
              // The active source decodes: clear any stale "unsupported" state
              // left over from the original HEVC attempt.
              setDecodeFailed(false);
            }
          }}
          onTimeUpdate={(event) => {
            const video = event.currentTarget;
            setTime(video.currentTime);
            emit({ time: video.currentTime, duration: Number.isFinite(video.duration) ? video.duration : duration, playing: !video.paused });
          }}
          onProgress={(event) => {
            const video = event.currentTarget;
            if (video.buffered.length && video.duration) {
              setBuffered(video.buffered.end(video.buffered.length - 1) / video.duration);
            }
          }}
          onPlay={() => {
            setPlaying(true);
            emit({ playing: true });
          }}
          onPause={() => {
            setPlaying(false);
            emit({ playing: false });
          }}
          onError={(event) => {
            const code = event.currentTarget.error?.code;
            if (!usingProxy && media.status === "online" && (code === 3 || code === 4)) {
              setDecodeFailed(true);
              setFailed(false);
            } else {
              setFailed(true);
            }
          }}
          onClick={toggle}
        />

        {!failed && !decodeFailed && !playing && (
          <button className="stage-play" onClick={toggle} title="播放 (Space)">
            <PlayIcon size={30} />
          </button>
        )}

        {decodeFailed && !failed && (
          <div className="stage-error proxy">
            <AlertIcon size={26} />
            <h3>当前系统无法解码该视频（{media.codec ?? "未知编码"}）</h3>
            <p>
              实验室录像通常是 HEVC / H.265，Windows 默认不带该解码器，浏览器内核因此无法显示画面
              （元数据与缩略图已由 OpenCV 正常读取）。
              可生成一份本地 H.264 兼容代理用于预览，原文件不会被修改或上传。
            </p>

            {proxyRunning ? (
              <div className="proxy-progress">
                <div className="proxy-bar">
                  <span style={{ width: `${Math.round((proxy?.progress ?? 0) * 100)}%` }} />
                </div>
                <span>正在转码 {Math.round((proxy?.progress ?? 0) * 100)}% · 可继续在时间轴上操作</span>
              </div>
            ) : proxy?.status === "ready" ? (
              <div className="proxy-progress">
                <span>代理已生成，若仍无画面请重新打开该素材。</span>
              </div>
            ) : (
              <button
                className="btn primary"
                onClick={startProxy}
                disabled={!proxy?.ffmpeg_available}
                title={proxy?.ffmpeg_available ? "调用本机 ffmpeg 生成 H.264 代理" : "未找到 ffmpeg"}
              >
                <SparkIcon size={14} /> 生成 H.264 兼容代理
              </button>
            )}

            {proxy && !proxy.ffmpeg_available && (
              <div className="proxy-note">
                未找到 ffmpeg。请安装 ffmpeg 并加入 PATH，或设置环境变量 FLAMESENSE_FFMPEG，
                也可以在本机安装 HEVC 视频扩展后直接播放原文件。
              </div>
            )}
            {proxyError && <div className="proxy-note error">{proxyError}</div>}
            {proxy?.status === "failed" && proxy.error && (
              <div className="proxy-note error">转码失败：{proxy.error}</div>
            )}
            <div className="stage-error-actions">
              <button className="btn ghost" onClick={onRequestRelink}>
                <LinkIcon size={14} /> 重新关联文件
              </button>
              <button className="btn ghost" onClick={onReveal}>
                打开所在文件夹
              </button>
            </div>
          </div>
        )}

        {failed && (
          <div className="stage-error">
            <AlertIcon size={26} />
            <h3>无法播放该视频</h3>
            <p>文件可能已被移动、删除，或当前运行时无法读取。项目中的记录仍然保留。</p>
            <code>{media.file_path}</code>
            <div className="stage-error-actions">
              <button className="btn primary" onClick={onRequestRelink}>
                <LinkIcon size={14} /> 重新关联文件
              </button>
              <button className="btn ghost" onClick={onReveal}>
                打开所在文件夹
              </button>
            </div>
          </div>
        )}

        <div className="video-badges">
          <span className="badge">
            {shownWidth ?? "?"}×{shownHeight ?? "?"}
          </span>
          <span className="badge">{fps} fps</span>
          <span className="badge">{usingProxy ? "H.264 代理" : media.codec ?? "未知编码"}</span>
          {sizeMismatch && !usingProxy && (
            <span className="badge warn" title="解码尺寸与导入时探测值不一致">
              尺寸不一致
            </span>
          )}
          {media.status === "missing" && <span className="badge danger">文件离线</span>}
        </div>
      </div>

      <div className="transport">
        <div
          className="scrub"
          ref={barRef}
          onMouseDown={beginScrub}
        >
          <div className="scrub-track">
            <div className="scrub-buffered" style={{ width: `${buffered * 100}%` }} />
            <div
              className="scrub-played"
              style={{ width: `${duration ? clamp((time / duration) * 100, 0, 100) : 0}%` }}
            />
            <div
              className="scrub-thumb"
              style={{ left: `${duration ? clamp((time / duration) * 100, 0, 100) : 0}%` }}
            />
          </div>
        </div>

        <div className="transport-row">
          <div className="transport-left">
            <button className="transport-button primary" onClick={toggle} title={playing ? "暂停" : "播放"}>
              {playing ? <PauseIcon size={18} /> : <PlayIcon size={18} />}
            </button>
            <button className="transport-button" onClick={() => step(-1)} title="上一帧 (←)">
              <StepBackIcon size={16} />
            </button>
            <button className="transport-button" onClick={() => step(1)} title="下一帧 (→)">
              <StepForwardIcon size={16} />
            </button>
            <div className="timecode">
              <span className="now">{timecode}</span>
              <span className="sep">/</span>
              <span className="total">{durationCode}</span>
            </div>
            <span className="frame-chip">帧 {frameIndex.toLocaleString()}</span>
          </div>

          <div className="transport-right">
            <label className="speed">
              <select value={rate} onChange={(e) => onPreferencesChange({ rate: Number(e.target.value) })}>
                {SPEEDS.map((value) => (
                  <option key={value} value={value}>
                    {value}×
                  </option>
                ))}
              </select>
            </label>
            <button
              className="transport-button"
              onClick={() => onPreferencesChange({ muted: !muted })}
              title={muted ? "取消静音" : "静音"}
            >
              <VolumeIcon size={16} />
            </button>
            <input
              className="volume"
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={muted ? 0 : volume}
              onChange={(e) => {
                const nextVolume = Number(e.target.value);
                onPreferencesChange({ volume: nextVolume, muted: nextVolume === 0 });
              }}
              title="音量"
            />
            <button
              className="transport-button"
              onClick={() => {
                const node = shellRef.current;
                if (!node) return;
                if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
                else void node.requestFullscreen().catch(() => undefined);
              }}
              title="全屏"
            >
              <FullscreenIcon size={16} />
            </button>
            <button
              className="transport-button"
              onClick={() => {
                setFailed(false);
                setDecodeFailed(false);
                videoRef.current?.load();
              }}
              title="重新加载"
            >
              <RefreshIcon size={15} />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
});
```

### frontend/src/components/Inspector.tsx

SHA-256：`b7184d3e2d44b1cfa137b50e961f3b0642fef4e30b3fca84c704d14b10b11f82`

```tsx
import { useEffect, useState } from "react";
import type { ExperimentGroup, MediaAsset, ProjectSummary } from "../types";
import { api } from "../api";
import { formatBytes, formatDateTime, formatDuration, fpsLabel } from "../utils";
import {
  AlertIcon,
  FolderIcon,
  InfoIcon,
  LinkIcon,
  RefreshIcon,
  TrashIcon,
} from "./Icons";

interface InspectorProps {
  media: MediaAsset | null;
  project: ProjectSummary;
  groups: ExperimentGroup[];
  onRename: (id: string, name: string) => Promise<void>;
  onAssign: (id: string, patch: { groupId?: string | null; conditionId?: string | null }) => Promise<void>;
  onRelink: (media: MediaAsset) => void;
  onDelete: (media: MediaAsset) => void;
  onReprobe: (media: MediaAsset) => void;
  onReveal: (path: string) => void;
  onOpenFolder: () => void;
}

export function Inspector({
  media,
  project,
  groups,
  onRename,
  onAssign,
  onRelink,
  onDelete,
  onReprobe,
  onReveal,
  onOpenFolder,
}: InspectorProps) {
  const [name, setName] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [saving, setSaving] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setName(media?.display_name ?? "");
    setConfirmDelete(false);
    setCopied(false);
  }, [media?.id, media?.display_name]);

  if (!media) {
    return (
      <aside className="inspector">
        <div className="inspector-head">
          <span>项目属性</span>
        </div>
        <div className="inspector-body">
          <div className="project-panel">
            <div className="project-emblem">{project.name.slice(0, 1)}</div>
            <h3>{project.name}</h3>
            <p>{project.description || "未填写项目备注"}</p>
          </div>
          <dl className="meta-list">
            <Meta label="视频素材" value={`${project.media_count} 条`} />
            <Meta label="实验组" value={`${project.group_count} 个`} />
            <Meta label="Schema" value={`v${project.schema_version}`} />
            <Meta label="创建时间" value={formatDateTime(project.created_at)} />
            <Meta label="更新时间" value={formatDateTime(project.updated_at)} />
          </dl>
          <div className="inspector-section">
            <div className="section-label">项目路径</div>
            <div className="path-box mono">{project.root_path}</div>
            <div className="inspector-buttons">
              <button className="btn ghost compact full" onClick={onOpenFolder}>
                <FolderIcon size={14} /> 在资源管理器中打开
              </button>
            </div>
          </div>
          <div className="inspector-hint">
            <InfoIcon size={14} />
            <span>在左侧选择一条视频，可查看元数据、重新关联文件或调整所属实验组。</span>
          </div>
        </div>
      </aside>
    );
  }

  const group = groups.find((g) => g.id === media.group_id) ?? null;
  const conditions = groups.find((g) => g.id === (media.group_id ?? group?.id))?.conditions ?? [];
  const missing = media.status !== "online";

  const commitName = async () => {
    const trimmed = name.trim();
    if (!trimmed || trimmed === media.display_name) {
      setName(media.display_name);
      return;
    }
    setSaving(true);
    try {
      await onRename(media.id, trimmed);
    } catch {
      // MODIFY: The parent displays the error; restore the persisted name.
      setName(media.display_name);
    } finally {
      setSaving(false);
    }
  };

  const copyPath = async () => {
    try {
      await navigator.clipboard.writeText(media.file_path);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  return (
    <aside className="inspector">
      <div className="inspector-head">
        <span>素材属性</span>
        <span className={`status-pill ${missing ? "danger" : "ok"}`}>
          {missing ? "文件离线" : "文件在线"}
        </span>
      </div>
      <div className="inspector-body">
        <div className="inspector-thumb">
          {missing ? (
            <div className="inspector-thumb-missing">
              <AlertIcon size={20} />
              <span>无法读取缩略图</span>
            </div>
          ) : (
            <img
              src={api.thumbnailUrl(media.id, Math.min(2, (media.duration_s ?? 2) * 0.2), 480)}
              alt={media.display_name}
            />
          )}
          <span className="thumb-time">{formatDuration(media.duration_s)}</span>
        </div>

        <label className="field name-field">
          <span>素材名称</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={commitName}
            onKeyDown={(e) => {
              if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              if (e.key === "Escape") setName(media.display_name);
            }}
            disabled={saving}
          />
        </label>

        <div className="inspector-section">
          <div className="section-label">媒体信息</div>
          <dl className="meta-list tight">
            <Meta label="时长" value={formatDuration(media.duration_s)} mono />
            <Meta label="分辨率" value={`${media.width ?? "?"} × ${media.height ?? "?"}`} mono />
            <Meta label="帧率" value={fpsLabel(media.fps)} mono />
            <Meta label="总帧数" value={(media.frame_count ?? 0).toLocaleString() || "—"} mono />
            <Meta label="编码" value={media.codec ?? "未知"} />
            <Meta label="容器" value={media.container?.toUpperCase() ?? "—"} />
            <Meta label="文件体积" value={formatBytes(media.size_bytes)} />
            <Meta label="导入时间" value={formatDateTime(media.imported_at)} />
          </dl>
        </div>

        <div className="inspector-section">
          <div className="section-label">归属</div>
          <label className="field compact">
            <span>实验组</span>
            <select
              value={media.group_id ?? ""}
              onChange={(e) => void onAssign(media.id, { groupId: e.target.value || null }).catch(() => undefined)}
            >
              <option value="">未分配</option>
              {groups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field compact">
            <span>工况</span>
            <select
              value={media.condition_id ?? ""}
              onChange={(e) => void onAssign(media.id, { conditionId: e.target.value || null }).catch(() => undefined)}
              disabled={conditions.length === 0}
            >
              <option value="">未分配</option>
              {conditions.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          {conditions.length === 0 && (
            <div className="field-note">该实验组还没有工况，可在左侧实验组行点击“+”添加。</div>
          )}
        </div>

        <div className="inspector-section">
          <div className="section-label">文件</div>
          <div className="path-box mono" title={media.file_path}>
            {media.file_path}
          </div>
          <div className="inspector-buttons">
            <button className="btn ghost compact" onClick={copyPath}>
              {copied ? "已复制" : "复制路径"}
            </button>
            <button className="btn ghost compact" onClick={() => onReveal(media.file_path)}>
              定位文件
            </button>
            <button className="btn ghost compact" onClick={() => onReprobe(media)}>
              <RefreshIcon size={13} /> 重新探测
            </button>
          </div>
          {missing && (
            <div className="inline-alert">
              <AlertIcon size={14} />
              <span>文件不可访问，可重新关联到移动后的位置。</span>
              <button className="btn primary compact" onClick={() => onRelink(media)}>
                <LinkIcon size={13} /> 重新关联
              </button>
            </div>
          )}
        </div>

        <div className="inspector-section danger-zone">
          <div className="section-label">移除素材</div>
          <p className="danger-note">仅从项目中移除索引，不会删除磁盘上的视频文件。</p>
          {confirmDelete ? (
            <div className="confirm-row">
              <button className="btn danger compact" onClick={() => onDelete(media)}>
                确认移除
              </button>
              <button className="btn ghost compact" onClick={() => setConfirmDelete(false)}>
                取消
              </button>
            </div>
          ) : (
            <button className="btn ghost compact danger-text" onClick={() => setConfirmDelete(true)}>
              <TrashIcon size={13} /> 从项目移除
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}

function Meta({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="meta-row">
      <dt>{label}</dt>
      <dd className={mono ? "mono" : undefined} title={value}>
        {value}
      </dd>
    </div>
  );
}
```

### frontend/src/components/Modal.tsx

SHA-256：`ab4b4db8616d5003c22a18a9812dab208cca7c738f454d0034c8f4bd9bf0b2f9`

```tsx
import { useEffect, useRef, useState, type ReactNode } from "react";
import { CloseIcon } from "./Icons";

interface ModalProps {
  title: string;
  subtitle?: string;
  children: ReactNode;
  footer?: ReactNode;
  onClose: () => void;
  width?: number;
}

export function Modal({ title, subtitle, children, footer, onClose, width = 520 }: ModalProps) {
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" style={{ width }} role="dialog" aria-modal="true" aria-label={title}>
        <header className="modal-head">
          <div>
            <h2>{title}</h2>
            {subtitle && <p>{subtitle}</p>}
          </div>
          <button className="icon-button" onClick={onClose} title="关闭">
            <CloseIcon />
          </button>
        </header>
        <div className="modal-body">{children}</div>
        {footer && <footer className="modal-foot">{footer}</footer>}
      </div>
    </div>
  );
}

interface PromptModalProps {
  title: string;
  label: string;
  placeholder?: string;
  initial?: string;
  submitLabel?: string;
  onClose: () => void;
  onSubmit: (value: string) => Promise<void> | void;
}

export function PromptModal({
  title,
  label,
  placeholder,
  initial = "",
  submitLabel = "创建",
  onClose,
  onSubmit,
}: PromptModalProps) {
  const [value, setValue] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);

  const submit = async () => {
    if (!value.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(value.trim());
      onClose();
    } catch (failure) {
      // MODIFY: Rejected group/condition creation must remain an editable dialog.
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={title}
      onClose={onClose}
      width={440}
      footer={
        <>
          <button className="btn ghost" onClick={onClose}>
            取消
          </button>
          <button className="btn primary" onClick={submit} disabled={!value.trim() || busy}>
            {busy ? "处理中…" : submitLabel}
          </button>
        </>
      }
    >
      <label className="field">
        <span>{label}</span>
        <input
          ref={inputRef}
          value={value}
          placeholder={placeholder}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && submit()}
        />
      </label>
      {error && <div className="form-error">{error}</div>}
    </Modal>
  );
}
```

### frontend/src/components/BottomDock.tsx

SHA-256：`6cc2fe4d9a64dd1548465c819e835d94b5772c45ab5c9faa84d720591c325ec9`

```tsx
import { useMemo, useRef, useState, type ReactNode } from "react";
import type { MediaAsset } from "../types";
import { api } from "../api";
import { useMouseDrag } from "../hooks/useMouseDrag";
import { clamp, formatDuration, formatTimecode } from "../utils";
import { ChartIcon, EventIcon, FilmIcon, InfoIcon, TasksIcon } from "./Icons";

export type DockTab = "timeline" | "curves" | "events" | "tasks";

interface BottomDockProps {
  media: MediaAsset | null;
  time: number;
  duration: number;
  onSeek: (time: number) => void;
  onImport: () => void;
}

const TABS: { id: DockTab; label: string; icon: ReactNode; badge?: string }[] = [
  { id: "timeline", label: "时间轴", icon: <FilmIcon size={13} /> },
  { id: "curves", label: "测量曲线", icon: <ChartIcon size={13} />, badge: "阶段三" },
  { id: "events", label: "事件轨道", icon: <EventIcon size={13} />, badge: "阶段四" },
  { id: "tasks", label: "任务", icon: <TasksIcon size={13} />, badge: "阶段五" },
];

export function BottomDock({ media, time, duration, onSeek, onImport }: BottomDockProps) {
  const [active, setActive] = useState<DockTab>("timeline");
  const [collapsed, setCollapsed] = useState(false);
  const trackRef = useRef<HTMLDivElement>(null);

  const fps = media?.fps ?? 25;
  const rawTotal = duration || media?.duration_s || 0;
  const total = Number.isFinite(rawTotal) && rawTotal > 0 ? rawTotal : 0;

  const ticks = useMemo(() => {
    if (!total) return [] as { ratio: number; label: string }[];
    const candidates = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];
    const interval = candidates.find((step) => total / step <= 12) ?? 3600;
    const out: { ratio: number; label: string }[] = [];
    for (let t = 0; t <= total + 0.001; t += interval) {
      out.push({ ratio: clamp(t / total, 0, 1), label: interval < 1 ? `${t.toFixed(1)}s` : formatDuration(t) });
    }
    return out;
  }, [total]);

  const filmstrip = useMemo(() => {
    if (!media || !total) return [] as { ratio: number; time: number }[];
    const count = 10;
    return Array.from({ length: count }, (_, index) => {
      const t = (total * index) / count + total * 0.02;
      return { ratio: index / count, time: Math.min(t, Math.max(0, total - 0.1)) };
    });
  }, [media, total]);

  const seekFromEvent = (clientX: number) => {
    const node = trackRef.current;
    if (!node || !total) return;
    const rect = node.getBoundingClientRect();
    if (rect.width <= 0) return;
    onSeek(clamp((clientX - rect.left) / rect.width, 0, 1) * total);
  };
  const beginDrag = useMouseDrag(seekFromEvent, `${media?.id}:${collapsed}:${active}`);

  return (
    <section className={`dock ${collapsed ? "collapsed" : ""}`}>
      <header className="dock-head">
        <div className="dock-tabs">
          {TABS.map((tab) => (
            <button
              key={tab.id}
              className={`dock-tab ${active === tab.id ? "active" : ""}`}
              onClick={() => {
                setActive(tab.id);
                setCollapsed(false);
              }}
            >
              {tab.icon}
              <span>{tab.label}</span>
              {tab.badge && <em>{tab.badge}</em>}
            </button>
          ))}
        </div>
        <div className="dock-right">
          {media && total > 0 && (
            <span className="dock-time mono">
              {formatTimecode(time, fps)} <i>/</i> {formatTimecode(total, fps)}
            </span>
          )}
          <button
            className="icon-button tiny"
            onClick={() => setCollapsed((v) => !v)}
            title={collapsed ? "展开面板" : "收起面板"}
          >
            {collapsed ? "▴" : "▾"}
          </button>
        </div>
      </header>

      {!collapsed && (
        <div className="dock-body">
          {active === "timeline" && (
            <div className="timeline">
              {!media || total <= 0 ? (
                <div className="dock-empty">
                  <InfoIcon size={18} />
                  <span>
                    {media ? "该视频没有可用时长信息，无法绘制时间轴" : "打开一条视频后，这里会显示时间轴、关键帧与事件轨道"}
                  </span>
                  {!media && (
                    <button className="btn ghost compact" onClick={onImport}>
                      导入视频
                    </button>
                  )}
                </div>
              ) : (
                <>
                  <div
                    className="timeline-track"
                    ref={trackRef}
                    onMouseDown={beginDrag}
                  >
                    <div className="filmstrip">
                      {filmstrip.map((frame) => (
                        <div className="film-frame" key={frame.ratio} style={{ left: `${frame.ratio * 100}%` }}>
                          <img
                            src={api.thumbnailUrl(media.id, frame.time, 160)}
                            alt=""
                            draggable={false}
                            loading="lazy"
                          />
                        </div>
                      ))}
                    </div>
                    <div className="ruler">
                      {ticks.map((tick) => (
                        <div className="tick" key={tick.label + tick.ratio} style={{ left: `${tick.ratio * 100}%` }}>
                          <span>{tick.label}</span>
                        </div>
                      ))}
                    </div>
                    <div className="event-lane">
                      <span className="lane-label">事件</span>
                      <span className="lane-placeholder">事件检测将在阶段四启用</span>
                    </div>
                    <div className="playhead" style={{ left: `${clamp(total ? time / total : 0, 0, 1) * 100}%` }}>
                      <span className="playhead-grip" />
                    </div>
                  </div>
                </>
              )}
            </div>
          )}

          {active === "curves" && (
            <div className="dock-placeholder">
              <ChartIcon size={22} />
              <div>
                <strong>测量曲线</strong>
                <p>阶段三接入轴线、标定与火焰 / 热解前锋识别后，此处显示沿轴线蔓延距离、垂直伸展与实际火焰高度曲线。</p>
                <span className="tag">尚未实现 · 不会显示虚构数据</span>
              </div>
            </div>
          )}

          {active === "events" && (
            <div className="dock-placeholder">
              <EventIcon size={22} />
              <div>
                <strong>事件轨道</strong>
                <p>熄火、复燃、熔滴与前锋突变等候选事件的区间、置信度与复核状态将在这里逐条核对。</p>
                <span className="tag">阶段四实现</span>
              </div>
            </div>
          )}

          {active === "tasks" && (
            <div className="dock-placeholder">
              <TasksIcon size={22} />
              <div>
                <strong>任务中心</strong>
                <p>本地分析、批量分析与导出任务的排队、进度、检查点与失败重试统一在此展示。</p>
                <span className="tag">阶段五实现</span>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
```

### frontend/src/hooks/useMouseDrag.ts

SHA-256：`a2bd73ed2b2fafd979c3062df95c376b1184727d5a9df92ad23d1f216098959e`

```typescript
import { useEffect, useRef } from "react";
import type { MouseEvent as ReactMouseEvent } from "react";

/** Share mouse scrubbing cleanup between the player and the filmstrip. */
export function useMouseDrag(onMove: (clientX: number) => void, identity?: unknown) {
  const callback = useRef(onMove);
  callback.current = onMove;
  const cleanup = useRef<() => void>(() => undefined);

  useEffect(() => () => cleanup.current(), [identity]);

  return (event: ReactMouseEvent<HTMLElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    cleanup.current();
    callback.current(event.clientX);
    const move = (next: MouseEvent) => callback.current(next.clientX);
    const stop = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", stop);
      window.removeEventListener("blur", stop);
      cleanup.current = () => undefined;
    };
    cleanup.current = stop;
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", stop);
    window.addEventListener("blur", stop);
  };
}
```

### frontend/src/utils.ts

SHA-256：`cc6b6fb40035889674889b7e901706b52a819552016ff5526f1713e7c0cf617b`

```typescript
export function formatTimecode(seconds: number, fps = 25): string {
  const safe = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
  const total = Math.floor(safe);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const frames = Math.floor((safe - total) * (fps || 25));
  const pad = (n: number, size = 2) => String(n).padStart(size, "0");
  return `${pad(h)}:${pad(m)}:${pad(s)}.${pad(frames)}`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return "—";
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

export function formatRelative(iso: string | null | undefined): string {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const diff = Date.now() - then;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)} 天前`;
  return formatDateTime(iso);
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

export function fileDirectory(path: string): string {
  const index = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/"));
  return index > 0 ? path.slice(0, index) : path;
}

export function fileBaseName(path: string): string {
  const index = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/"));
  const name = index >= 0 ? path.slice(index + 1) : path;
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(0, dot) : name;
}

export function fpsLabel(fps: number | null | undefined): string {
  if (!fps) return "帧率未知";
  const rounded = Math.round(fps * 100) / 100;
  return `${rounded} fps`;
}
```

### backend/tests/test_phase2_regressions.py

SHA-256：`65ef499607419c86206de8ec7df9a3f38b7c3506334f0fb85833a8110d29c671`

```python
"""Stage-two regressions for real media, library consistency and proxy cleanup."""

from pathlib import Path
import os
import shutil
import threading

import pytest

from app.state import store, proxy_manager


def setup_media(client, folder, video):
    assert client.post("/api/project/create", json={"name": "阶段二回归", "path": str(folder)}).status_code == 201
    result = client.post("/api/media/import", json={"paths": [str(video)]})
    assert result.status_code == 200
    return result.json()["items"][0]["media"]


def make_group(client, name):
    return client.post("/api/groups", json={"name": name}).json()["id"]


def make_condition(client, group):
    return client.post("/api/conditions", json={"name": "工况", "group_id": group}).json()["id"]


def test_group_change_clears_old_condition(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    group_a, group_b = make_group(client, "A"), make_group(client, "B")
    condition = make_condition(client, group_a)
    url = f"/api/media/{media['id']}"
    assert client.patch(url, json={"group_id": group_a, "condition_id": condition}).status_code == 200
    changed = client.patch(url, json={"group_id": group_b}).json()
    assert changed["group_id"] == group_b
    assert changed["condition_id"] is None
    assert client.patch(url, json={"group_id": group_a, "condition_id": condition}).status_code == 200
    cleared = client.patch(url, json={"clear_group": True}).json()
    assert cleared["group_id"] is None and cleared["condition_id"] is None


def test_cross_group_condition_is_rejected(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    group_a, group_b = make_group(client, "A"), make_group(client, "B")
    condition = make_condition(client, group_a)
    response = client.patch(f"/api/media/{media['id']}", json={"group_id": group_b, "condition_id": condition})
    assert response.status_code == 400
    response = client.post("/api/media/import", json={"paths": [str(synthetic_video)], "group_id": group_b, "condition_id": condition})
    assert response.status_code == 400


def test_condition_only_assignment_sets_parent_group(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    group = make_group(client, "A")
    condition = make_condition(client, group)
    assigned = client.patch(f"/api/media/{media['id']}", json={"condition_id": condition}).json()
    assert assigned["group_id"] == group and assigned["condition_id"] == condition


def test_copy_name_collision_keeps_each_source(client, project_dir, synthetic_video, tmp_path):
    client.post("/api/project/create", json={"name": "copy", "path": str(project_dir)})
    sources = []
    for index in range(3):
        folder = tmp_path / f"source-{index}"
        folder.mkdir()
        path = folder / "same.mp4"
        shutil.copy2(synthetic_video, path)
        # Trailing bytes keep the MP4 decodable while distinguishing source content.
        with path.open("ab") as stream:
            stream.write(bytes([index]) * (index + 1))
        os.utime(path, (1000000000, 1000000000))
        sources.append(path)
    response = client.post("/api/media/import", json={"paths": list(map(str, sources)), "copy_into_project": True})
    assert response.status_code == 200
    result = response.json()
    assert result["imported"] == 3
    outputs = [Path(item["media"]["file_path"]) for item in result["items"]]
    assert len(set(outputs)) == 3
    for source, output in zip(sources, outputs):
        assert source.read_bytes() == output.read_bytes()


def test_bad_path_does_not_abort_batch(client, project_dir, synthetic_video):
    client.post("/api/project/create", json={"name": "batch", "path": str(project_dir)})
    response = client.post("/api/media/import", json={"paths": ["bad\x00.mp4", str(synthetic_video)]})
    assert response.status_code == 200
    assert response.json()["failed"] == 1 and response.json()["imported"] == 1


def test_relink_invalidates_old_cache(client, project_dir, synthetic_video, tmp_path):
    media = setup_media(client, project_dir, synthetic_video)
    mid = media["id"]
    assert client.get(f"/api/media/{mid}/thumbnail").status_code == 200
    proxy = proxy_manager(store.current()).proxy_path(mid)
    proxy.write_bytes(b"stale-proxy")
    replacement = tmp_path / "replacement.mp4"
    shutil.copy2(synthetic_video, replacement)
    response = client.post(f"/api/media/{mid}/relink", json={"path": str(replacement)})
    assert response.status_code == 200
    assert not proxy.exists()
    assert not (project_dir / "cache" / "thumbnails" / mid).exists()
    assert synthetic_video.is_file() and replacement.is_file()


def test_reprobe_refreshes_file_identity_and_cache(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    mid = media["id"]
    assert client.get(f"/api/media/{mid}/thumbnail").status_code == 200
    with synthetic_video.open("ab") as stream:
        stream.write(b"changed")
    response = client.post(f"/api/media/{mid}/reprobe")
    assert response.status_code == 200
    assert response.json()["size_bytes"] == synthetic_video.stat().st_size
    assert not (project_dir / "cache" / "thumbnails" / mid).exists()


@pytest.mark.parametrize("header", ["bytes=-", "bytes=", "bytes=0", "bytes=0-1,3-4", "bytes=1--2"])
def test_malformed_ranges_are_rejected(client, project_dir, synthetic_video, header):
    media = setup_media(client, project_dir, synthetic_video)
    response = client.get(f"/api/media/{media['id']}/stream", headers={"Range": header})
    assert response.status_code == 416


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_thumbnail_rejects_nonfinite_time(client, project_dir, synthetic_video, value):
    media = setup_media(client, project_dir, synthetic_video)
    response = client.get(f"/api/media/{media['id']}/thumbnail", params={"time": value})
    assert response.status_code == 422


def test_proxy_manager_survives_reopen(client, project_dir, synthetic_video):
    setup_media(client, project_dir, synthetic_video)
    manager = proxy_manager(store.current())
    assert client.post("/api/project/open", json={"path": str(project_dir)}).status_code == 200
    assert proxy_manager(store.current()) is manager


def test_group_patch_returns_actual_counts(client, project_dir, synthetic_video):
    media = setup_media(client, project_dir, synthetic_video)
    group = make_group(client, "A")
    condition = make_condition(client, group)
    client.patch(f"/api/media/{media['id']}", json={"group_id": group, "condition_id": condition})
    response = client.patch(f"/api/groups/{group}", json={"name": "renamed"})
    assert response.status_code == 200
    assert response.json()["media_count"] == 1
    assert response.json()["conditions"][0]["id"] == condition


@pytest.mark.parametrize("endpoint,payload", [("/api/groups", {"name": "   "})])
def test_blank_library_name_is_rejected(client, project_dir, endpoint, payload):
    client.post("/api/project/create", json={"name": "names", "path": str(project_dir)})
    assert client.post(endpoint, json=payload).status_code == 400


def test_delete_cancels_proxy_before_process_creation(client, project_dir, synthetic_video, monkeypatch):
    import app.proxy as proxy_module

    media = setup_media(client, project_dir, synthetic_video)
    manager = proxy_manager(store.current())
    manager.ffmpeg = synthetic_video  # Process creation is prohibited by the assertion below.
    entered, release = threading.Event(), threading.Event()
    original_run = manager._run

    def delayed_run(*args):
        entered.set()
        assert release.wait(5)
        original_run(*args)

    def forbidden_process(*args, **kwargs):
        pytest.fail("a cancelled job must not create a process")

    monkeypatch.setattr(manager, "_run", delayed_run)
    monkeypatch.setattr(proxy_module.subprocess, "Popen", forbidden_process)
    manager.start(media["id"], media)
    assert entered.wait(5)
    job = manager.jobs[media["id"]]
    errors = []

    def remove():
        try:
            manager.delete(media["id"])
        except Exception as exc:
            errors.append(exc)

    deleting = threading.Thread(target=remove)
    deleting.start()
    try:
        assert job.cancelled.wait(5)
    finally:
        release.set()
        deleting.join(10)
    assert not deleting.is_alive() and not errors
    assert manager.status(media["id"])["status"] == "idle"
    assert not list((project_dir / "cache" / "proxy").iterdir())


def test_media_delete_stops_proxy_writer(client, project_dir, synthetic_video, monkeypatch):
    import app.proxy as proxy_module

    media = setup_media(client, project_dir, synthetic_video)
    manager = proxy_manager(store.current())
    manager.ffmpeg = synthetic_video
    started = threading.Event()

    class Process:
        returncode = None

        def __init__(self, command, **kwargs):
            Path(command[-1]).write_bytes(b"partial")
            started.set()

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def wait(self, timeout=None):
            assert self.returncode is not None
            return self.returncode

    monkeypatch.setattr(proxy_module.subprocess, "Popen", Process)
    manager.start(media["id"], media)
    assert started.wait(5)
    response = client.delete(f"/api/media/{media['id']}")
    assert response.status_code == 200
    assert client.get("/api/media").json() == []
    assert not list((project_dir / "cache" / "proxy").iterdir())
    assert synthetic_video.is_file()


def test_relink_broken_video_returns_readable_error(client, project_dir, synthetic_video, tmp_path):
    media = setup_media(client, project_dir, synthetic_video)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"broken")
    response = client.post(f"/api/media/{media['id']}/relink", json={"path": str(broken)})
    assert response.status_code == 400
    assert response.json()["code"] == "probe_failed"
    assert client.get(f"/api/media/{media['id']}").json()["file_path"] == str(synthetic_video)


def test_metadata_without_decodable_frame_is_rejected(tmp_path, monkeypatch):
    import cv2
    import app.media as media_module

    path = tmp_path / "metadata-only.mp4"
    path.write_bytes(b"metadata")

    class Capture:
        released = False

        def isOpened(self):
            return True

        def get(self, prop):
            return {cv2.CAP_PROP_FPS: 30, cv2.CAP_PROP_FRAME_COUNT: 90,
                    cv2.CAP_PROP_FRAME_WIDTH: 320, cv2.CAP_PROP_FRAME_HEIGHT: 240}.get(prop, 0)

        def set(self, prop, value):
            return True

        def read(self):
            return False, None

        def release(self):
            self.released = True

    capture = Capture()
    monkeypatch.setattr(cv2, "VideoCapture", lambda *args: capture)
    with pytest.raises(media_module.ProbeError):
        media_module.probe_video(path)
    assert capture.released


def test_dialog_error_is_not_reported_as_user_cancellation(client, tmp_path, monkeypatch):
    import app.api.system as system_module

    monkeypatch.delenv("FLAMESENSE_DISABLE_DIALOGS")
    monkeypatch.setattr(system_module, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(system_module, "_powershell_path", lambda: Path("powershell.exe"))

    def dialog_failure(args, **kwargs):
        Path(args[args.index("-OutFile") + 1]).write_text(
            '{"paths": [], "cancelled": true, "error": "dialog failure"}', encoding="utf-8")

    monkeypatch.setattr(system_module.subprocess, "run", dialog_failure)
    response = client.post("/api/system/pick-files", json={})
    assert response.status_code == 500
    assert response.json()["code"] == "dialog_failed"
    assert not list(tmp_path.glob("dialog-*.json"))


def test_unicode_case_duplicate_is_detected(client, project_dir, synthetic_video, tmp_path):
    folder = tmp_path / "Ä-Footage"
    folder.mkdir()
    source = folder / "CLIP.mp4"
    shutil.copy2(synthetic_video, source)
    setup_media(client, project_dir, source)
    response = client.post("/api/media/import", json={"paths": [str(source).lower()]})
    assert response.status_code == 200
    assert response.json()["duplicates"] == 1
    assert len(client.get("/api/media").json()) == 1


def test_restored_file_status_is_persisted(client, project_dir, synthetic_video, tmp_path):
    media = setup_media(client, project_dir, synthetic_video)
    moved = tmp_path / "moved.mp4"
    synthetic_video.replace(moved)
    try:
        assert client.get("/api/media").json()[0]["status"] == "missing"
    finally:
        moved.replace(synthetic_video)
    assert client.get("/api/media").json()[0]["status"] == "online"
    assert store.current().db.query_one("SELECT status FROM media_assets WHERE id = ?", (media["id"],))["status"] == "online"


def test_cache_cleanup_cannot_escape_cache_root(client, project_dir, synthetic_video):
    from app.errors import AppError
    from app.media import MediaService

    setup_media(client, project_dir, synthetic_video)
    outside = project_dir / "cache" / "keep.mp4"
    outside.write_bytes(b"keep")
    manager = proxy_manager(store.current())
    with pytest.raises(AppError):
        manager.delete("..\\keep")
    with pytest.raises(AppError):
        MediaService(store.current())._invalidate_cache("..\\keep")
    assert outside.read_bytes() == b"keep"
```

### tools/phase2_ui_check.py

SHA-256：`acff653073efd11fe1e09ac704b9e3324ade7adc91ccb7426d0154d550f45123`

```python
"""Isolated stage-two UI regression against headless Edge and a private backend.

Creates only disposable files under .runtime/phase2-ui. Does not open or alter
the user's sample project, running backend, or regular browser profile.
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid

import cv2
import httpx
import numpy as np

from ui_probe import Session

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    # Avoid Windows ephemeral client ports racing the backend's startup probe.
    for _ in range(100):
        candidate = random.randint(18000, 24000)
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
    raise RuntimeError("no free test port")


def wait_for(action, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            value = action()
            if value:
                return value
        except (OSError, httpx.HTTPError, StopIteration):
            pass
        time.sleep(0.1)
    raise AssertionError("timed out waiting for test state")


def main():
    output = ROOT / ".runtime" / "phase2-ui" / uuid.uuid4().hex[:8]
    output.mkdir(parents=True)
    port, cdp_port = free_port(), free_port()
    token = uuid.uuid4().hex
    base = f"http://127.0.0.1:{port}"
    env = {**os.environ, "FLAMESENSE_TOKEN": token,
           "FLAMESENSE_HOME": str(output / "home"),
           "FLAMESENSE_RUNTIME_DIR": str(output),
           "FLAMESENSE_DISABLE_DIALOGS": "1",
           "PYTHONPATH": os.pathsep.join([str(ROOT / "vendor/python"), str(ROOT / "backend")]),
           "PYTHONIOENCODING": "utf-8"}
    processes, checks = [], []
    session = None
    with (output / "backend.log").open("w", encoding="utf-8") as log, (output / "edge.log").open("w", encoding="utf-8") as edge_log:
        try:
            backend = subprocess.Popen([sys.executable, "-m", "app.main", "--port", str(port), "--no-write-runtime"],
                cwd=ROOT / "backend", env=env, stdout=log, stderr=log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            processes.append(backend)
            with httpx.Client(base_url=base, headers={"X-Flame-Token": token}, trust_env=False, timeout=15) as api:
                wait_for(lambda: api.get("/api/health").status_code == 200)
                project = output / "project"
                assert api.post("/api/project/create", json={"name": "Stage two UI regression", "path": str(project)}).status_code == 201
                media_items = []
                for seconds in (3, 6):
                    video = output / f"clip-{seconds}.mp4"
                    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 15, (320, 240))
                    assert writer.isOpened()
                    try:
                        for index in range(seconds * 15):
                            frame = np.zeros((240, 320, 3), dtype=np.uint8)
                            frame[:] = (30, 28, 26)
                            cv2.rectangle(frame, (140, 180 - index % 80), (180, 200), (30, 120, 230), -1)
                            writer.write(frame)
                    finally:
                        writer.release()
                    media = api.post("/api/media/import", json={"paths": [str(video)]}).json()["items"][0]["media"]
                    response = api.post(f"/api/media/{media['id']}/proxy")
                    assert response.status_code == 200, response.text
                    status = wait_for(lambda: (state if (state := api.get(f"/api/media/{media['id']}/proxy").json())["status"] in ("ready", "failed") else None), timeout=40)
                    assert status["status"] == "ready", status
                    media_items.append((media, status))
                checks.append("two real video imports and H.264 proxies")

                edge = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe"
                browser = subprocess.Popen([str(edge), "--headless=new", "--disable-gpu", "--no-first-run",
                    "--no-default-browser-check", f"--remote-debugging-port={cdp_port}",
                    f"--user-data-dir={output / 'edge-profile'}", "--window-size=1680,1000", base],
                    stdout=edge_log, stderr=edge_log,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                processes.append(browser)

                def page_target():
                    with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=2) as response:
                        return next(item for item in json.load(response) if item.get("type") == "page" and base in item.get("url", ""))

                page = wait_for(page_target)
                session = Session(page["webSocketDebuggerUrl"])
                session.call("Runtime.enable")
                session.call("Page.enable")
                session.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.__uiErrors=[];addEventListener('error',e=>__uiErrors.push(e.message));addEventListener('unhandledrejection',e=>__uiErrors.push(String(e.reason)));"})
                session.call("Page.reload")
                evaluate = session.evaluate
                wait_for(lambda: evaluate("document.querySelectorAll('.media-row').length===2"))
                evaluate("document.querySelectorAll('.media-row')[0].click()")
                wait_for(lambda: evaluate("document.querySelector('video')?.readyState>=2"))
                assert evaluate("document.querySelector('video').videoWidth") == 320
                checks.append("real decoded player frame")
                evaluate("document.querySelector('.transport-button.primary').click()")
                wait_for(lambda: evaluate("document.querySelector('video').currentTime>0.25"))
                evaluate("document.querySelector('.transport-button.primary').click()")
                before = evaluate("document.querySelector('video').currentTime")
                evaluate("document.querySelector('[title=\"下一帧 (→)\"]').click()")
                after = evaluate("document.querySelector('video').currentTime")
                assert abs(after - (round(before * 15) + 1) / 15) < 0.003
                checks.append("play, pause and one-frame step")
                evaluate("document.querySelector('.speed select').value='2';document.querySelector('.speed select').dispatchEvent(new Event('change',{bubbles:true}))")
                assert evaluate("document.querySelector('video').playbackRate") == 2
                checks.append("playback speed")
                evaluate("(() => {const n=document.querySelector('.timeline-track'),r=n.getBoundingClientRect();n.dispatchEvent(new MouseEvent('mousedown',{button:0,clientX:r.left+r.width*.62,bubbles:true}));window.dispatchEvent(new MouseEvent('mouseup'));})()")
                wait_for(lambda: evaluate("Math.abs(document.querySelector('video').currentTime/document.querySelector('video').duration-.62)<.01"))
                checks.append("filmstrip seeks player")
                evaluate("document.querySelector('.transport-button.primary').click();document.querySelectorAll('.media-row')[1].click()")
                wait_for(lambda: evaluate("document.querySelector('video')?.readyState>=2 && document.querySelector('video').duration>5"))
                assert evaluate("document.querySelector('video').paused && document.querySelector('video').currentTime<.2")
                assert evaluate("document.querySelector('video').playbackRate") == 2
                checks.append("transport preferences survive video switches")
                assert "00:00:06" in evaluate("document.querySelector('.dock-time').textContent")
                checks.append("switching clips resets time, duration and play state")
                evaluate("document.querySelector('.tab.active .tab-close').click()")
                wait_for(lambda: evaluate("document.querySelector('video')?.duration<4"))
                checks.append("closing active tab selects previous clip")
                # Remove a dragging timeline without sending mouseup; cleanup must still run.
                evaluate("(() => {const n=document.querySelector('.timeline-track'),r=n.getBoundingClientRect();n.dispatchEvent(new MouseEvent('mousedown',{button:0,clientX:r.left+r.width*.4,bubbles:true}));document.querySelector('.tab.active .tab-close').click();})()")
                evaluate("window.dispatchEvent(new MouseEvent('mousemove',{clientX:100}));window.dispatchEvent(new MouseEvent('mouseup'))")
                assert evaluate("!document.querySelector('video')")
                assert evaluate("document.querySelector('.rail-item.active')?.textContent.includes('概览')")
                checks.append("drag cleanup and overview fallback after closing last clip")
                assert evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth")
                assert evaluate("window.__uiErrors") == []
                checks.append("no horizontal overflow or unhandled browser exceptions")
                session.screenshot(output / "overview.png")
                evaluate("document.querySelectorAll('.media-row')[0].click()")
                wait_for(lambda: evaluate("document.querySelector('video')?.readyState>=2"))
                assert "0.0s" in evaluate("document.querySelector('.ruler').textContent")
                checks.append("zero and fractional timeline labels")
                session.screenshot(output / "player.png")

                # Force a rejected rename through the existing UI and check its error handling.
                evaluate("""window.__nativeFetch=window.fetch;window.fetch=(url,options)=>
                  options?.method==='PATCH' && String(url).includes('/api/media/')
                    ? Promise.resolve(new Response(JSON.stringify({detail:'test rejection',code:'test'}),{status:400,headers:{'Content-Type':'application/json'}}))
                    : window.__nativeFetch(url,options);""")
                session.call("Runtime.evaluate", {"expression": "document.querySelector('.name-field input').focus();document.querySelector('.name-field input').select()"})
                session.call("Input.insertText", {"text": "rejected rename"})
                evaluate("document.querySelector('.name-field input').blur()")
                wait_for(lambda: evaluate("document.querySelector('.name-field input').value==='clip-3'"))
                evaluate("window.fetch=window.__nativeFetch")
                assert evaluate("window.__uiErrors") == []
                checks.append("rejected rename restores persisted name without unhandled rejection")

                # Exercise failed and successful relinks on the disposable first source.
                old_path = Path(media_items[0][0]["file_path"])
                old_path.rename(old_path.with_suffix(".offline.mp4"))
                session.call("Page.reload")
                wait_for(lambda: evaluate("document.querySelectorAll('.media-row').length===2"))
                evaluate("document.querySelectorAll('.media-row')[0].click()")
                wait_for(lambda: evaluate("!!document.querySelector('.inspector .inline-alert .btn.primary')"))
                evaluate("document.querySelector('.inspector .inline-alert .btn.primary').click()")
                session.call("Runtime.evaluate", {"expression": "document.querySelector('.modal input').focus()"})
                session.call("Input.insertText", {"text": str(output / "missing.mp4")})
                evaluate("document.querySelector('.modal-foot .primary').click()")
                wait_for(lambda: evaluate("!!document.querySelector('.modal .form-error')"))
                assert evaluate("!!document.querySelector('.modal') && !document.querySelector('.modal-foot .primary').disabled")
                checks.append("failed relink retains modal, input and readable error")
                replacement = output / "replacement-h264.mp4"
                shutil.copy2(media_items[1][1]["output"], replacement)
                session.call("Runtime.evaluate", {"expression": "document.querySelector('.modal input').focus();document.querySelector('.modal input').select()"})
                session.call("Input.insertText", {"text": str(replacement)})
                evaluate("document.querySelector('.modal-foot .primary').click()")
                wait_for(lambda: evaluate("!document.querySelector('.modal') && document.querySelector('video')?.readyState>=2 && document.querySelector('video').duration>5"))
                assert "/proxy/stream" not in evaluate("document.querySelector('video').src")
                assert evaluate("window.__uiErrors") == []
                checks.append("successful relink reloads new source and duration without stale proxy")

                evaluate("window.__nativeFetch=window.fetch;window.fetch=(url,options)=>options?.method==='POST' && String(url)==='/api/groups' ? Promise.resolve(new Response(JSON.stringify({detail:'group rejected',code:'test'}),{status:400,headers:{'Content-Type':'application/json'}})) : window.__nativeFetch(url,options)")
                evaluate("document.querySelector('.sidebar-foot .btn').click()")
                session.call("Input.insertText", {"text": "Rejected group"})
                evaluate("document.querySelector('.modal-foot .primary').click()")
                wait_for(lambda: evaluate("!!document.querySelector('.modal .form-error')"))
                assert evaluate("!document.querySelector('.modal-foot .primary').disabled")
                assert evaluate("window.__uiErrors") == []
                evaluate("window.fetch=window.__nativeFetch;document.querySelector('.modal-head .icon-button').click()")
                checks.append("failed group creation stays editable without unhandled rejection")
                result = {"passed": len(checks), "checks": checks, "output": str(output)}
                (output / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
                print(json.dumps(result, ensure_ascii=False))
        finally:
            if session:
                session.ws.close()
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


if __name__ == "__main__":
    main()
```

## ④ 回归验证建议与实际结果

### 已执行

| 检查 | 实际结果 |
| --- | --- |
| 修改前既有后端测试 | 35 passed |
| 首轮新增复现测试（修改前） | 13 failed / 5 passed；用于证实边界问题 |
| 最终全量后端测试 | **61 passed**；含 26 项阶段二新增用例 |
| Python 源码 AST 语法检查 | 通过 |
| TypeScript 类型检查与 esbuild 构建 | 通过 |
| Electron main/preload 脚本语法 | 通过；未启动 Electron |
| Windows 选择框脚本语法 | 通过 |
| 独立 Edge 真实渲染与交互 | **15 项通过** |
| 原有素材路由方法/路径对照 | 21 项保持一致 |

后端测试仍有一条已有 Starlette/httpx 弃用警告。本轮没有为消除警告变更依赖版本。受限环境最初阻止 Edge 子进程，后经自动审批允许在受限环境外运行独立测试；未降低浏览器沙箱配置。测试使用 .runtime/phase2-ui 下独立项目、独立后端端口和独立浏览器目录，没有打开或修改 samples 示例项目及日常浏览器配置。

最新界面结果：`.runtime/phase2-ui/a38afe12/result.json`。实际检查了两条现场编码的测试视频及真实 H.264 转码、解码出画、播放暂停、逐帧、倍速、时间轴跳转、不同长度视频切换及倍速设置保留、标签关闭回退、拖动清理、零点及半秒刻度、改名失败恢复、重新关联失败保留与成功刷新、建组失败保留弹窗，以及无未捕获浏览器异常和横向溢出。已检查播放器截图布局。

### 可重复的自动验证

在项目根目录运行既有 scripts/test.ps1，即可执行后端全量回归及前端类型检查/构建。单独验证新增边界可运行：

```powershell
$env:PYTHONPATH = "$PWD/vendor/python;$PWD/backend"
& 'python' -m pytest backend/tests/test_phase2_regressions.py -q
& 'python' tools/phase2_ui_check.py
```

界面脚本需要本机 Edge、可用 ffmpeg 和 websockets，并使用现有 Python 解释器约定。若依赖缺失应先配置既有依赖，不将测试失败误报为产品通过。

### 建议人工补验

1. 批量导入真实实验录像，混入一个坏文件和一个重复文件，确认逐条提示及正常文件继续导入。
2. 两个实验组之间调整素材，确认旧工况清空、树节点与计数一致；取消实验组后素材回到未分配。
3. 从不同目录复制三个同名同修改时间的视频，确认三条记录各自播放正确文件且源文件不变。
4. 生成代理期间移除素材，确认后台进程停止、没有重新出现的缓存且源视频仍在。
5. 将源文件移开后刷新，重新关联失败时确认弹窗保留输入；成功关联另一长度的视频后确认画面、时长和缩略图随之更新。
6. 连续切换视频、拖动期间关闭标签、修改倍速并使用键盘操作，确认播放状态和侧栏选中状态正确。
7. 退出并重新启动应用、重开同一项目，核对素材名称、路径、实验组与工况均保留。
8. 有 Electron 运行时的环境补验桌面外壳、原生选择框和窗口退出流程。
