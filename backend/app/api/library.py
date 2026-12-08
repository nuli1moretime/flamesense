# 文件职责：提供素材与实验分组接口，处理浏览器媒体播放的 HTTP 字节范围请求。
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
    MediaBatchAssignment,
    MediaBatchRemoval,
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


@router.post("/media/batch-assign")
def assign_media_batch(payload: MediaBatchAssignment, service: MediaService = Depends(media_service)) -> dict[str, int]:
    return {"updated": service.assign_many(payload.media_ids, payload.group_id, payload.condition_id)}


@router.get("/media/{media_id}", response_model=MediaOut)
def get_media(media_id: str, service: MediaService = Depends(media_service)) -> MediaOut:
    return service.get(media_id)


@router.post("/media/batch-remove")
def remove_media_batch(payload: MediaBatchRemoval, service: MediaService = Depends(media_service)) -> dict:
    return service.delete_many(payload.media_ids)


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


@router.get("/media/{media_id}/proxy/preview")
def media_proxy_preview(media_id: str, request: Request, service: MediaService = Depends(media_service), ctx: ProjectContext = Depends(current_project)):
    service.get_row(media_id)
    path = proxy_manager(ctx).proxy_path(media_id).with_suffix(".segments") / "000000.mp4"
    if not path.is_file():
        raise not_found("首段代理尚未完成")
    return _serve_file(request, path, "preview.mp4")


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


# 使用字节索引处理单个 Range 请求。206 返回区间内容，416 告知浏览器有效长度。按块读取避免整段视频进内存。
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
    # HTTP 范围的结束字节是包含端点，长度必须加一。播放器依赖正确的长度和范围头执行定位。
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
