# 文件职责：接收分析配置和视频时间参数，转发到测量服务并返回运行、采样或修订结果。
"""Stage-three configuration, preview, analysis runs and front corrections."""

from fastapi import APIRouter, Depends, Query, Response
import cv2

from ..analysis import analysis_manager
from ..analysis.config import config_payload, save_config, save_sam3_prompt
from ..analysis.preview import preview, suggest
from ..tasks import manager as task_manager
from ..video.frame_reader import frame_at_time
from ..media import MediaService, ProbeError
from ..project_store import ProjectContext
from ..vision.config import AnalysisConfig, PreviewRequest, ReviewRequest, Sam3PromptSettings
from ..vision.sam3 import configured_segmenter
from .deps import current_project

router = APIRouter(tags=["analysis"])


@router.get("/vision/status")
def model_status():
    return configured_segmenter().status()


@router.get("/media/{media_id}/analysis/config")
def get_config(media_id: str, ctx: ProjectContext = Depends(current_project)):
    return config_payload(ctx, media_id)


@router.put("/media/{media_id}/analysis/config")
def put_config(media_id: str, config: AnalysisConfig, ctx: ProjectContext = Depends(current_project)):
    return save_config(ctx, media_id, config)


@router.patch("/media/{media_id}/analysis/config")
def patch_sam3_prompt(media_id: str, config: Sam3PromptSettings, ctx: ProjectContext = Depends(current_project)):
    return save_sam3_prompt(ctx, media_id, config.sam3_prompt)


@router.post("/media/{media_id}/analysis/suggest")
def suggestion(media_id: str, time_s: float = Query(0, ge=0, allow_inf_nan=False), ctx: ProjectContext = Depends(current_project)):
    return suggest(ctx, media_id, time_s)


@router.post("/media/{media_id}/analysis/preview")
def preview_frame(media_id: str, request: PreviewRequest, ctx: ProjectContext = Depends(current_project)):
    return preview(ctx, media_id, request.config, request.time_s)


@router.get("/media/{media_id}/analysis/frame")
# 按视频秒数读取原视频的帧并编码为图像。标注和证据应使用原始尺寸，播放代理只用于观看。
def exact_frame(media_id: str, time_s: float = Query(0, ge=0, allow_inf_nan=False), ctx: ProjectContext = Depends(current_project)):
    row = MediaService(ctx).get_row(media_id)
    index, frame = frame_at_time(row, time_s)
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        raise ProbeError("分析帧编码失败")
    return Response(encoded.tobytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Frame-Index": str(index), "X-Frame-Time": str(index / row["fps"])})


@router.get("/media/{media_id}/analysis/runs")
def runs(media_id: str, ctx: ProjectContext = Depends(current_project)):
    return analysis_manager(ctx).runs(media_id)


@router.post("/media/{media_id}/analysis/runs", status_code=202)
def start(media_id: str, config: AnalysisConfig, ctx: ProjectContext = Depends(current_project)):
    save_config(ctx, media_id, config)
    return analysis_manager(ctx).start(media_id, config)


@router.delete("/media/{media_id}/analysis/runs/{run_id}")
def delete_run(media_id: str, run_id: str, ctx: ProjectContext = Depends(current_project)):
    return task_manager(ctx).delete_analysis(media_id, run_id)


@router.post("/media/{media_id}/analysis/runs/{run_id}/cancel")
def cancel(media_id: str, run_id: str, ctx: ProjectContext = Depends(current_project)):
    return analysis_manager(ctx).cancel(media_id, run_id)


@router.post("/media/{media_id}/analysis/runs/{run_id}/pause")
def pause(media_id: str, run_id: str, ctx: ProjectContext = Depends(current_project)):
    return analysis_manager(ctx).pause(media_id, run_id)


@router.post("/media/{media_id}/analysis/runs/{run_id}/resume", status_code=202)
def resume(media_id: str, run_id: str, ctx: ProjectContext = Depends(current_project)):
    # Resume through the durable task queue so task/run state stays in sync.
    return task_manager(ctx).resume_analysis(media_id, run_id)


@router.get("/media/{media_id}/analysis/runs/{run_id}/frames")
def frames(media_id: str, run_id: str, start_s: float = Query(0, ge=0, allow_inf_nan=False), end_s: float | None = Query(None, ge=0, allow_inf_nan=False), limit: int | None = Query(None, ge=1, le=5000), overview: bool = False, ctx: ProjectContext = Depends(current_project)):
    return analysis_manager(ctx).frames(media_id, run_id, start_s, end_s, limit, overview=overview)


@router.patch("/media/{media_id}/analysis/runs/{run_id}/frames/{frame_index}")
def review(media_id: str, run_id: str, frame_index: int, request: ReviewRequest, ctx: ProjectContext = Depends(current_project)):
    return analysis_manager(ctx).review(media_id, run_id, frame_index, request)


@router.get("/media/{media_id}/analysis/runs/{run_id}/reviews")
def reviews(media_id: str, run_id: str, ctx: ProjectContext = Depends(current_project)):
    manager = analysis_manager(ctx)
    manager._row(media_id, run_id)
    return ctx.db.query_all("SELECT * FROM measurement_reviews WHERE run_id=? ORDER BY created_at", (run_id,))
