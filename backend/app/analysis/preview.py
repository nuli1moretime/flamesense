"""Single-frame trial analysis and geometry suggestions."""

from ..errors import conflict
from ..media import MediaService
from ..project_store import ProjectContext
from ..runtime.video_runtime import MemoryGuard
from ..runtime.worker_slot import worker_slot
from ..video.frame_reader import frame_at_time
from ..vision.baseline import BaselineAnalyzer, suggest_geometry
from ..vision.config import AnalysisConfig
from ..vision.sam3 import Sam3Segmenter, configured_segmenter
from .config import validate_config


def suggest(ctx: ProjectContext, media_id: str, time_s: float) -> dict:
    row = MediaService(ctx).get_row(media_id)
    index, frame = frame_at_time(row, time_s)
    config, detected = suggest_geometry(frame)
    return {"config": config.model_dump(), "frame_index": index,
            "axis_detected": detected,
            "message": "边缘直线建议，必须检查是否为电缆并校正零点" if detected else "未检出可靠直线，已提供画面中央初始轴线，请手动调整"}


# 对单帧应用当前表单中的配置，用于调试标线和分割；结果不进入正式分析历史。
def preview(ctx: ProjectContext, media_id: str, config: AnalysisConfig, time_s: float) -> dict:
    row = MediaService(ctx).get_row(media_id)
    validate_config(row, config)
    index, frame = frame_at_time(row, time_s)
    _, reference = frame_at_time(row, config.start_s)
    segmenter = configured_segmenter()
    if not worker_slot.acquire(blocking=False):
        raise conflict("本地视觉任务正在运行，请稍后预览", "analysis_busy")
    succeeded = False
    try:
        MemoryGuard().check()
        segmenter.load()
        result = BaselineAnalyzer(config, reference, segmenter).process(frame, index, row["fps"])
        succeeded = True
        return result
    finally:
        try:
            if isinstance(segmenter, Sam3Segmenter):
                segmenter.close(reuse=succeeded)
        finally:
            worker_slot.release()
