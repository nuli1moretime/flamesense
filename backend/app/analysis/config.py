"""Project-level configuration for video analysis."""

import json
import math

from ..db import now_iso
from ..errors import bad_request
from ..json_utils import dumps
from ..media import MediaService
from ..project_store import ProjectContext
from ..video.source import source_identity, source_matches
from ..vision.config import AnalysisConfig
from ..vision.sam3 import configured_segmenter


# 检查几何参数是否与原视频尺寸及时间范围一致。
# 所有点使用原始像素坐标，时间单位为秒。
def validate_config(row: dict, config: AnalysisConfig) -> None:
    if (config.width, config.height) != (row["width"], row["height"]):
        raise bad_request("几何配置尺寸与原视频不一致，请重新检查轴线、ROI 和标定", "geometry_mismatch")
    fps = row["fps"]
    if fps is None or not math.isfinite(fps) or fps <= 0 or not row["frame_count"]:
        raise bad_request("分析需要有效帧率和帧数，请先重新探测素材", "metadata_required")
    duration = row["frame_count"] / fps
    if config.start_s >= duration or config.end_s is not None and config.end_s > duration + 1/fps:
        raise bad_request("分析时间区间超出视频范围", "invalid_analysis_range")
    if config.ignition_time_s > duration:
        raise bad_request("点火时间超出视频范围", "invalid_ignition_time")


def default_config(row: dict) -> AnalysisConfig:
    # Explicit initial geometry, not an automatic detection claim.
    w, h = row["width"], row["height"]
    if not w or not h:
        raise bad_request("请先重新探测视频尺寸", "metadata_required")
    return AnalysisConfig(width=w, height=h,
        axis_start={"x": w*.5, "y": h*.85}, axis_end={"x": w*.5, "y": h*.15},
        zero_point={"x": w*.5, "y": h*.85}, roi={"x": 0, "y": 0, "width": w, "height": h})


def config_payload(ctx: ProjectContext, media_id: str) -> dict:
    row = MediaService(ctx).get_row(media_id)
    saved = ctx.db.query_one("SELECT * FROM media_analysis_configs WHERE media_id = ?", (media_id,))
    return {"config": json.loads(saved["config_json"]) if saved else default_config(row).model_dump(),
            "saved": saved is not None,
            "source_matches": source_matches(row, json.loads(saved["source_json"])) if saved else True,
            "model": configured_segmenter().status()}


def save_config(ctx: ProjectContext, media_id: str, config: AnalysisConfig) -> dict:
    row = MediaService(ctx).get_row(media_id)
    validate_config(row, config)
    source = source_identity(row)
    ctx.db.execute("INSERT INTO media_analysis_configs(media_id,config_json,source_json,updated_at) VALUES(?,?,?,?) "
                   "ON CONFLICT(media_id) DO UPDATE SET config_json=excluded.config_json,source_json=excluded.source_json,updated_at=excluded.updated_at",
                   (media_id, dumps(config.model_dump()), dumps(source), now_iso()))
    return config_payload(ctx, media_id)


def save_sam3_prompt(ctx: ProjectContext, media_id: str, prompt: str) -> dict:
    row = MediaService(ctx).get_row(media_id)
    stamp = now_iso()
    # 单独写提示词，避免保存工作区还在编辑的几何参数或重置其原视频快照。
    with ctx.db.connect() as conn:
        updated = conn.execute(
            "UPDATE media_analysis_configs SET config_json=json_set(config_json,'$.sam3_prompt',?),updated_at=? WHERE media_id=?",
            (prompt, stamp, media_id),
        )
        if not updated.rowcount:
            config = default_config(row).model_copy(update={"sam3_prompt": prompt})
            conn.execute(
                "INSERT INTO media_analysis_configs(media_id,config_json,source_json,updated_at) VALUES(?,?,?,?)",
                (media_id, dumps(config.model_dump()), dumps(source_identity(row)), stamp),
            )
    return config_payload(ctx, media_id)
