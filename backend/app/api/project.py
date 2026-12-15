# 文件职责：提供项目创建、打开、更新、关闭、校验及最近项目接口。
"""Project endpoints: create, open, close, recent, validate."""

from __future__ import annotations

import logging
import os
import sqlite3
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..errors import bad_request
from ..models import (
    CreateProjectRequest,
    OpenProjectRequest,
    ProjectSummary,
    RecentProject,
    UpdateProjectRequest,
    ValidationReport,
)
from ..project_store import ProjectContext, ProjectStore
from ..state import store
from ..tasks import manager as task_manager
from .deps import current_project

log = logging.getLogger(__name__)

router = APIRouter(prefix="/project", tags=["project"])

class ArchiveRequest(BaseModel):
    destination: str = Field(min_length=1,max_length=32767)
    include_videos: bool = False

class RestoreRequest(BaseModel):
    archive: str = Field(min_length=1,max_length=32767)
    target: str = Field(min_length=1,max_length=32767)


@router.post('/archive')
def archive_project(payload:ArchiveRequest,ctx:ProjectContext=Depends(current_project)):
    from ..project_archive import archive_project
    from ..runtime.worker_slot import worker_slot
    from ..errors import conflict
    _assert_tasks_stopped()
    if not worker_slot.acquire(blocking=False):raise conflict('请先等待当前预览或分析结束')
    try:return archive_project(ctx,payload.destination,payload.include_videos)
    finally:worker_slot.release()


@router.post('/restore')
def restore_project(payload:RestoreRequest):
    from ..project_archive import restore_project
    from ..runtime.worker_slot import worker_slot
    from ..errors import conflict
    _assert_tasks_stopped()
    _validate_target_dir(payload.target)
    if not worker_slot.acquire(blocking=False):raise conflict('请先等待当前预览或分析结束')
    try:
        try:root=restore_project(payload.archive,payload.target)
        except (ValueError,KeyError,OSError,zipfile.BadZipFile,sqlite3.Error) as exc:raise bad_request(str(exc),'invalid_project_archive') from exc
        task_manager(store.open(root)).activate()
        return store.summary()
    finally:worker_slot.release()


def _validate_target_dir(raw: str) -> Path:
    if not raw or not raw.strip():
        raise bad_request("项目路径不能为空", "invalid_path")
    path = Path(raw).expanduser()
    # Never allow creating a project directly on a drive root.
    if path.parent == path:
        raise bad_request("请选择具体的项目文件夹，而不是磁盘根目录", "invalid_path")
    from ..resource_paths import resource_root
    resolved=path.resolve()
    if resolved.is_relative_to(resource_root().resolve()):
        raise bad_request("项目不能放在模型资源目录内，请选择独立的项目文件夹", "invalid_path")
    installed=os.environ.get('FLAMESENSE_INSTALL_DIR')
    if installed and resolved.is_relative_to(Path(installed).resolve()):
        raise bad_request("项目不能放在程序安装目录内，请选择独立的项目文件夹", "invalid_path")
    return path


def _assert_tasks_stopped():
    ctx = store.maybe_current()
    if ctx:
        task_manager(ctx).synchronize()
        if ctx.db.scalar("SELECT COUNT(*) FROM tasks WHERE status IN ('queued','running','pausing','cancelling','blocked')"):
            from ..errors import conflict
            raise conflict("仍有后台任务，请先在任务中心取消并等待停止，再关闭或切换项目")


@router.get("", response_model=ProjectSummary | None)
def get_project() -> ProjectSummary | None:
    if not store.is_open:
        return None
    return store.summary()


@router.post("/create", response_model=ProjectSummary, status_code=201)
def create_project(payload: CreateProjectRequest) -> ProjectSummary:
    _assert_tasks_stopped()
    target = _validate_target_dir(payload.path)
    ctx = store.create(str(target), payload.name, payload.description)
    task_manager(ctx)
    return store.summary(ctx)


@router.post("/open", response_model=ProjectSummary)
def open_project(payload: OpenProjectRequest) -> ProjectSummary:
    _assert_tasks_stopped()
    ctx = store.open(payload.path)
    task_manager(ctx).activate()
    return store.summary(ctx)


@router.post("/close")
def close_project() -> dict[str, bool]:
    _assert_tasks_stopped()
    store.close()
    return {"ok": True}


@router.patch("", response_model=ProjectSummary)
def update_project(payload: UpdateProjectRequest) -> ProjectSummary:
    return store.update(payload.name, payload.description)


@router.get("/recent", response_model=list[RecentProject])
def recent_projects() -> list[RecentProject]:
    return store.recent()


@router.post("/recent/remove")
def remove_recent(payload: dict[str, str]) -> dict[str, bool]:
    path = payload.get("path", "")
    if not path:
        raise bad_request("缺少 path", "invalid_path")
    store.remove_recent(path)
    return {"ok": True}


@router.get("/validate", response_model=ValidationReport)
def validate_project() -> ValidationReport:
    return store.validate()


@router.get("/suggest-path")
def suggest_path(name: str = "新项目", base: str | None = None) -> dict[str, str]:
    return {"path": ProjectStore.suggest_project_dir(base, name)}


@router.get("/tree")
def project_tree(ctx: ProjectContext = Depends(current_project)) -> dict:
    """Groups, conditions and unassigned media counts for the sidebar."""
    groups = ctx.db.query_all(
        "SELECT * FROM experiment_groups ORDER BY sort_order, name COLLATE NOCASE"
    )
    conditions = ctx.db.query_all(
        "SELECT * FROM conditions ORDER BY sort_order, name COLLATE NOCASE"
    )
    media = ctx.db.query_all(
        "SELECT id, group_id, condition_id FROM media_assets"
    )
    by_group: dict[str, list[dict]] = {}
    for cond in conditions:
        by_group.setdefault(cond["group_id"], []).append(
            {
                "id": cond["id"],
                "group_id": cond["group_id"],
                "name": cond["name"],
                "description": cond["description"],
                "params_json": cond["params_json"],
                "sort_order": cond["sort_order"],
                "media_count": sum(1 for m in media if m["condition_id"] == cond["id"]),
            }
        )
    out = []
    for group in groups:
        out.append(
            {
                "id": group["id"],
                "name": group["name"],
                "description": group["description"],
                "sort_order": group["sort_order"],
                "conditions": by_group.get(group["id"], []),
                "media_count": sum(1 for m in media if m["group_id"] == group["id"]),
            }
        )
    return {
        "groups": out,
        "unassigned": sum(1 for m in media if not m["group_id"] and not m["condition_id"]),
        "media_total": len(media),
    }
