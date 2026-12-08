# 文件职责：提供候选检测、证据查看、批量和单条复核接口，事务由事件服务管理。
"""Stage-four local event evidence and review endpoints."""
from fastapi import APIRouter, Depends, Response

from .deps import current_project
from ..events import BatchReview, EventEdit, event_manager
from ..project_store import ProjectContext
from ..vision.events import EventRules

router = APIRouter(tags=["events"])


@router.get("/media/{media_id}/analysis/runs/{run_id}/event-passes")
def passes(media_id: str, run_id: str, ctx: ProjectContext = Depends(current_project)):
    return event_manager(ctx).passes(media_id, run_id)


@router.post("/media/{media_id}/analysis/runs/{run_id}/event-passes", status_code=202)
def start(media_id: str, run_id: str, rules: EventRules, ctx: ProjectContext = Depends(current_project)):
    return event_manager(ctx).start(media_id, run_id, rules)


@router.post("/media/{media_id}/analysis/runs/{run_id}/event-passes/{pass_id}/cancel")
def cancel(media_id: str, run_id: str, pass_id: str, ctx: ProjectContext = Depends(current_project)):
    return event_manager(ctx).stop(media_id, run_id, pass_id)


@router.get("/media/{media_id}/analysis/runs/{run_id}/event-passes/{pass_id}/events")
def events(media_id: str, run_id: str, pass_id: str, ctx: ProjectContext = Depends(current_project)):
    return event_manager(ctx).events(media_id, run_id, pass_id)


@router.patch("/media/{media_id}/events/{event_id}")
def edit(media_id: str, event_id: str, request: EventEdit, ctx: ProjectContext = Depends(current_project)):
    return event_manager(ctx).edit(media_id, event_id, request)


@router.post("/media/{media_id}/events/batch")
def batch(media_id: str, request: BatchReview, ctx: ProjectContext = Depends(current_project)):
    return event_manager(ctx).batch(media_id, request)


@router.get("/media/{media_id}/events/{event_id}/history")
def history(media_id: str, event_id: str, ctx: ProjectContext = Depends(current_project)):
    return event_manager(ctx).history(media_id, event_id)


@router.get("/media/{media_id}/events/{event_id}/evidence/{index}")
def evidence(media_id: str, event_id: str, index: int, ctx: ProjectContext = Depends(current_project)):
    return Response(event_manager(ctx).evidence(media_id, event_id, index), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post("/media/{media_id}/events/{event_id}/evidence/{index}/view")
def view(media_id: str, event_id: str, index: int, ctx: ProjectContext = Depends(current_project)):
    return Response(event_manager(ctx).evidence(media_id, event_id, index, viewed=True), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
