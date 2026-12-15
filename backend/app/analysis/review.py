"""Apply measurement corrections while preserving original samples and audit history."""

# 人工修正写入最终采样和审计记录，原始 AI 采样保持不变。
import copy
import json
import uuid

from ..db import now_iso
from ..errors import bad_request, not_found
from ..json_utils import dumps
from ..project_store import ProjectContext
from ..vision.config import AnalysisConfig, ReviewRequest
from ..vision.geometry import METRICS, apply_units, axial_position, derive_rates
from .checkpoint import INSERT_MEASUREMENT, measurement_rows
from .reporting import write_measurements_csv
from .results import read_frames


def apply_review(ctx: ProjectContext, row: dict, frame_index: int, request: ReviewRequest) -> dict:
    run_id = row["id"]
    config = AnalysisConfig.model_validate(json.loads(row["config_json"])["geometry"])
    if request.point and not (0 <= request.point.x < config.width and 0 <= request.point.y < config.height):
        raise bad_request("修正位置超出原视频范围", "invalid_point")
    frames = read_frames(ctx.db, row)
    before = next((frame for frame in frames if frame["frame_index"] == frame_index), None)
    if before is None:
        raise not_found("该采样帧不存在，请先选择曲线上的采样点", "analysis_frame_missing")
    after = copy.deepcopy(before)
    after.pop("original", None)
    after["reviewed"] = True
    target = after[request.target]
    target["status"] = request.status
    target["point"] = [request.point.x, request.point.y] if request.status == "manual" and request.point else None
    if target["point"] is not None:
        after["metrics_px"][f"{request.target}_axial_distance"] = axial_position(target["point"], config)
    else:
        for key in METRICS:
            if key.startswith(request.target) and key in after["metrics_px"]:
                after["metrics_px"][key] = None
    apply_units(after, config)
    with ctx.db.connect() as conn:
        conn.execute("UPDATE analysis_frames SET final_json=? WHERE run_id=? AND frame_index=?", (dumps(after), run_id, frame_index))
        conn.execute("INSERT INTO measurement_reviews(id,run_id,frame_index,before_json,after_json,note,created_at) VALUES(?,?,?,?,?,?,?)",
                     (str(uuid.uuid4()), run_id, frame_index, dumps(before), dumps(after), request.note, now_iso()))
        for index, frame in enumerate(frames):
            if frame["frame_index"] == frame_index:
                frames[index] = after
        derive_rates(frames, config)
        conn.execute("DELETE FROM measurements WHERE analysis_run_id=? AND source='final'", (run_id,))
        conn.executemany(INSERT_MEASUREMENT, measurement_rows(run_id, frames, "final"))
    write_measurements_csv(ctx.db, ctx.root, row)
    return {"frame": next(frame for frame in frames if frame["frame_index"] == frame_index),
            "review_count": ctx.db.scalar("SELECT COUNT(*) FROM measurement_reviews WHERE run_id=?", (run_id,))}
