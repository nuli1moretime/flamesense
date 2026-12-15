"""Queries for persisted analysis measurements."""

from __future__ import annotations

import copy
import json

from ..db import Database
from ..vision.config import AnalysisConfig
from ..vision.geometry import derive_rates


def read_frames(
    db: Database,
    row: dict,
    start_s: float = 0,
    end_s: float | None = None,
    limit: int | None = None,
    *,
    overview: bool = False,
) -> list[dict]:
    """Read samples with original evidence, review corrections and adjacent rates."""
    run_id = row["id"]
    config = AnalysisConfig.model_validate(json.loads(row["config_json"])["geometry"])
    end = end_s if end_s is not None else 1e20
    if overview and limit is not None and limit > 1:
        return _overview_frames(db, run_id, config, start_s, end, limit)
    records = db.query_all(
        "SELECT * FROM analysis_frames WHERE run_id=? AND time_s>=? AND time_s<=? ORDER BY frame_index LIMIT ?",
        (run_id, start_s, end, limit if limit is not None else -1),
    )
    previous = db.query_one(
        "SELECT * FROM analysis_frames WHERE run_id=? AND time_s<? ORDER BY frame_index DESC LIMIT 1",
        (run_id, start_s),
    )
    if previous:
        records.insert(0, previous)
    effective = [_effective_frame(record) for record in records]
    derived = derive_rates(effective, config)
    return derived[1:] if previous else derived

def _effective_frame(record: dict) -> dict:
    raw = json.loads(record["ai_json"])
    final = json.loads(record["final_json"]) if record["final_json"] else copy.deepcopy(raw)
    final["original"] = raw
    final["reviewed"] = record["final_json"] is not None
    return final

def _overview_frames(db: Database, run_id: str, config: AnalysisConfig, start: float, end: float, limit: int) -> list[dict]:
    # 从可见区间均匀选取采样序号，保留首尾。速率始终使用紧邻原始采样，避免缩放改变数值。
    records = db.query_all("""
        WITH ranked AS (
            SELECT frame_index,
                   ROW_NUMBER() OVER (ORDER BY frame_index) AS position,
                   COUNT(*) OVER () AS total,
                   LAG(frame_index) OVER (ORDER BY frame_index) AS previous_index
            FROM analysis_frames WHERE run_id=:run AND time_s BETWEEN :start AND :end
        )
        SELECT current.ai_json, current.final_json, COALESCE(prior.final_json, prior.ai_json) AS previous_json
        FROM ranked JOIN analysis_frames current USING (frame_index)
        LEFT JOIN analysis_frames prior ON prior.run_id=:run AND prior.frame_index=COALESCE(
            ranked.previous_index,
            (SELECT frame_index FROM analysis_frames WHERE run_id=:run AND time_s<:start
             ORDER BY time_s DESC LIMIT 1))
        WHERE current.run_id=:run AND (total<=:limit OR position=1 OR
            (position-1)*(:limit-1)/(total-1) > (position-2)*(:limit-1)/(total-1))
        ORDER BY current.frame_index
    """, {"run": run_id, "start": start, "end": end, "limit": limit})
    frames = []
    for record in records:
        frame = _effective_frame(record)
        before = json.loads(record["previous_json"]) if record["previous_json"] else None
        derive_rates([before, frame] if before else [frame], config)
        frames.append(frame)
    return frames
