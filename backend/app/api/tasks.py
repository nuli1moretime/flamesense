# 文件职责：提供任务列表、批量预检、入队、重试和云端设置与草稿接口。
"""任务中心 API：持久化任务、批处理预检、取消/重试和云端草稿。"""
from typing import Literal
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from ..project_store import ProjectContext
from ..tasks import manager
from ..tasks.models import BatchRequest, CloudConfigRequest, CloudPreviewRequest, CloudSubmitRequest
from .. import cloud
from .deps import current_project
from ..errors import conflict

router = APIRouter(tags=["tasks"])


@router.get("/tasks")
def tasks(ctx: ProjectContext = Depends(current_project)):
    return manager(ctx).list()


@router.post("/tasks/preflight")
def preflight(request: BatchRequest, ctx: ProjectContext = Depends(current_project)):
    return manager(ctx).preflight(request)


@router.post("/tasks/batch", status_code=202)
def batch(request: BatchRequest, ctx: ProjectContext = Depends(current_project)):
    return manager(ctx).batch(request)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool = False


@router.post("/tasks/{task_id}/{action}")
def action(task_id: str, action: Literal["cancel", "retry", "resume"], request: Action, ctx: ProjectContext = Depends(current_project)):
    queue = manager(ctx)
    if queue.get(task_id)["task_type"] == "cloud" and action != "cancel" and not request.approved:
        raise conflict("云端重试需要重新确认发送")
    return queue.action(task_id, action)


@router.get("/cloud/config")
def cloud_config(ctx: ProjectContext = Depends(current_project)):
    return cloud.public_settings(ctx)


@router.put("/cloud/config")
def save_cloud_config(request: CloudConfigRequest, ctx: ProjectContext = Depends(current_project)):
    return cloud.configure(ctx, request)


@router.post("/cloud/preview")
def cloud_preview(request: CloudPreviewRequest, ctx: ProjectContext = Depends(current_project)):
    return cloud.make_preview(ctx, request.event_ids)


@router.get("/cloud/preview/{draft_id}")
def existing_preview(draft_id: str, ctx: ProjectContext = Depends(current_project)):
    _, payload = cloud.validate_draft(ctx, draft_id)
    return cloud.preview_public(draft_id, payload)


@router.post("/cloud/submit", status_code=202)
def cloud_submit(request: CloudSubmitRequest, ctx: ProjectContext = Depends(current_project)):
    return cloud.submit(ctx, request.draft_id)


@router.get("/cloud/candidates")
def cloud_candidates(limit: int = Query(100, ge=1, le=500), ctx: ProjectContext = Depends(current_project)):
    return ctx.db.query_all("SELECT e.id,e.ai_type,e.ai_start_s,e.ai_end_s,e.review_status,m.important,a.display_name FROM events e JOIN event_metadata m ON m.event_id=e.id JOIN media_assets a ON a.id=e.media_id ORDER BY m.important DESC,e.created_at DESC LIMIT ?", (limit,))
