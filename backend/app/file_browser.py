# 文件职责：只读浏览本地目录。返回分页目录和视频路径，媒体探测由导入流程执行。
"""Read-only local video picker. Never probes videos or copies their contents."""
from __future__ import annotations

import heapq
import os
from pathlib import Path

from .config import VIDEO_EXTENSIONS
from .errors import AppError, bad_request, not_found


def locations() -> list[dict[str, str]]:
    home = Path.home()
    entries = [("桌面", home / "Desktop"), ("下载", home / "Downloads"),
               ("视频", home / "Videos"), ("文档", home / "Documents"), ("用户文件夹", home)]
    # OneDrive may redirect familiar folders; retain both existing locations.
    one_drive = os.environ.get("OneDrive")
    if one_drive:
        entries.extend([("OneDrive 桌面", Path(one_drive) / "Desktop"),
                        ("OneDrive 文档", Path(one_drive) / "Documents")])
    if os.name == "nt":
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        entries.extend((f"本地磁盘 {chr(65+i)}:", Path(f"{chr(65+i)}:/")) for i in range(26) if mask & (1 << i))
    else:
        entries.append(("文件系统", Path("/")))
    result, seen = [], set()
    for label, path in entries:
        value = str(path)
        # Do not touch every drive: disconnected/network volumes can be slow.
        if value.casefold() in seen:
            continue
        try:
            if path.parent != path and not path.is_dir():
                continue
        except OSError:
            continue
        seen.add(value.casefold())
        result.append({"label": label, "path": value})
    return result


# 读取单层目录并按页返回文件夹与支持的视频。
# 限制扫描结果占用的内存，不读取媒体内容。
def browse(path: str | None, query: str = "", offset: int = 0, limit: int = 200) -> dict:
    shortcuts = locations()
    folder = Path(path) if path else Path.home()
    if "\x00" in str(folder):
        raise bad_request("文件夹地址无效", "invalid_folder")
    try:
        folder = folder.resolve(strict=True)
        if not folder.is_dir():
            raise bad_request("请选择文件夹", "not_directory")
        needle = query.strip().casefold()
        def entries():
            with os.scandir(folder) as iterator:
                for entry in iterator:
                    if needle and needle not in entry.name.casefold():
                        continue
                    try:
                        directory = entry.is_dir()
                        if not directory and (Path(entry.name).suffix.lower() not in VIDEO_EXTENSIONS or not entry.is_file()):
                            continue
                    except OSError:
                        continue
                    yield (not directory, entry.name.casefold(), entry.name, directory)
        # Bound memory even in very large folders; no recursive traversal or media probing.
        matches = heapq.nsmallest(offset+limit+1, entries())
        page = matches[offset:offset+limit]
        return {"path": str(folder), "parent": str(folder.parent) if folder.parent != folder else None,
                "locations": shortcuts, "offset": offset, "has_more": len(matches) > offset+limit,
                "entries": [{"name": item[2], "path": str(folder/item[2]), "directory": item[3]} for item in page]}
    except FileNotFoundError as exc:
        raise not_found("文件夹不存在或磁盘未连接，请选择其他位置", "folder_missing") from exc
    except PermissionError as exc:
        raise AppError(403, "没有权限读取此文件夹，请选择其他位置", "folder_forbidden") from exc
    except OSError as exc:
        raise bad_request("无法读取此位置，请检查磁盘或文件夹是否可用", "folder_unavailable") from exc
