"""Report analysis performance with the same outcome as the run record."""

# 汇总分析性能并从数据库流式导出测量值，避免一次性把整段结果载入内存。
import copy
import csv
import json
import logging
import os
from pathlib import Path
import tempfile

from ..db import Database
from ..errors import bad_request
from ..json_utils import dumps
from ..vision.config import AnalysisConfig
from ..vision.geometry import METRICS, derive_rates, metric_unit


log = logging.getLogger(__name__)


def write_performance(directory: Path, run_id: str, profile: dict, status: str) -> None:
    report = {**profile, "status": status}
    try:
        (directory / "performance.json").write_text(dumps(report), encoding="utf-8")
        log.info("Analysis performance %s: %s", run_id, dumps(report))
    except OSError:
        log.warning("Could not write analysis performance report for %s", run_id)


def write_measurements_csv(db: Database, project_root: Path, row: dict) -> None:
    """Stream persisted measurements to a temporary file and replace the CSV atomically."""
    run_id = row["id"]
    root = (project_root / "analysis").resolve()
    directory = (project_root / row["result_dir"]).resolve()
    if not directory.is_relative_to(root):
        raise bad_request("分析结果路径无效", "invalid_result_path")
    fd, name = tempfile.mkstemp(dir=directory, prefix=".measurements-", suffix=".csv")
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["frame_index", "time_s", "relative_time_s", "source", "metric", "value", "unit", "status"])
            config = AnalysisConfig.model_validate(json.loads(row["config_json"])["geometry"])
            previous = None
            with db.connect() as conn:
                records = conn.execute(
                    "SELECT ai_json,final_json FROM analysis_frames WHERE run_id=? ORDER BY frame_index",
                    (run_id,),
                )
                for record in records:
                    raw = json.loads(record["ai_json"])
                    final = json.loads(record["final_json"]) if record["final_json"] else copy.deepcopy(raw)
                    derive_rates([previous, final] if previous else [final], config)
                    for source, sample in (("ai", raw), ("final", final)):
                        for metric in METRICS:
                            if metric not in sample["metrics"]:
                                continue
                            target = "pyrolysis" if metric.startswith("pyrolysis") else "flame"
                            writer.writerow([
                                sample["frame_index"], sample["time_s"], sample["relative_time_s"], source,
                                metric, sample["metrics"][metric], metric_unit(metric, sample["unit"]),
                                sample[target]["status"],
                            ])
                    previous = final
        os.replace(name, directory / "measurements.csv")
    finally:
        Path(name).unlink(missing_ok=True)
