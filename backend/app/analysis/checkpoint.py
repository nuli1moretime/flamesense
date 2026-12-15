"""Atomically persist observations, measurements and resume state."""

import uuid

from ..db import Database, now_iso
from ..json_utils import dumps
from ..vision.events import BrightBlob
from ..vision.geometry import METRICS, metric_unit


def measurement_rows(run_id: str, frames: list[dict], source: str):
    for frame in frames:
        for metric in METRICS:
            # 历史记录可能缺少后来加入的指标。
            if metric not in frame["metrics"]:
                continue
            yield (str(uuid.uuid4()), run_id, metric, frame["time_s"], frame["frame_index"],
                   frame["metrics"][metric], metric_unit(metric, frame["unit"]), source, now_iso())


INSERT_MEASUREMENT = "INSERT INTO measurements(id,analysis_run_id,metric,time_s,frame_index,value,unit,source,created_at) VALUES(?,?,?,?,?,?,?,?,?)"


def commit_checkpoint(db: Database, run_id: str, batch: list[dict], droplet_batch: list[tuple[int, list[BrightBlob]]],
           progress: float, state: dict):
    with db.connect() as conn:
        conn.executemany("INSERT INTO analysis_frames(run_id,frame_index,time_s,ai_json) VALUES(?,?,?,?)",
                         [(run_id, f["frame_index"], f["time_s"], dumps(f)) for f in batch])
        conn.executemany(INSERT_MEASUREMENT, measurement_rows(run_id, batch, "ai"))
        conn.executemany("INSERT INTO droplet_observations(run_id,frame_index,blobs_json) VALUES(?,?,?)",
                         ((run_id, index, dumps(blobs)) for index, blobs in droplet_batch))
        conn.execute("UPDATE analysis_runs SET progress=?,processed_frames=processed_frames+? WHERE id=?", (progress, len(batch), run_id))
        conn.execute("INSERT INTO analysis_checkpoints(run_id,state_json,updated_at) VALUES(?,?,?) ON CONFLICT(run_id) DO UPDATE SET state_json=excluded.state_json,updated_at=excluded.updated_at", (run_id, dumps(state), now_iso()))
        conn.execute(
            "UPDATE tasks SET progress=?,checkpoint=? WHERE task_type='analysis' AND run_id=?",
            (progress, dumps({"next_frame": state["next_index"], "progress": state["progress"]}), run_id),
        )
    batch.clear()
    droplet_batch.clear()
