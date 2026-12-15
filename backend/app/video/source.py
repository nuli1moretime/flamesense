"""Source snapshots for analysis, recorded evidence and proxies."""

from pathlib import Path

from ..errors import AppError, not_found


# 提取分析所用原视频的身份快照。
# 后续恢复和人工修正用该快照判断原文件是否变化。
def source_identity(row: dict) -> dict:
    path = Path(row["file_path"])
    if not path.is_file():
        raise not_found("原视频文件不可访问，请先重新关联", "file_missing")
    stat = path.stat()
    return {"path": str(path.resolve()), "size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "width": row["width"], "height": row["height"], "fps": row["fps"]}


def source_matches(row: dict, source: dict) -> bool:
    try:
        return source_identity(row) == source
    except (OSError, AppError):
        return False
