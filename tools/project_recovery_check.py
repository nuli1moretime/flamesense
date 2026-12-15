# 文件职责：在隔离项目中验证中断恢复、复核与导出，并读取旧项目的副本。
"""Verify analysis recovery across a real process exit and open older project copies."""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import csv
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
import zipfile

import cv2
import httpx
import numpy as np

from phase2_ui_check import ROOT, free_port, wait_for


@contextmanager
def backend(output: Path, name: str):
    token = uuid.uuid4().hex
    port = free_port()
    env = {
        **os.environ,
        "FLAMESENSE_TOKEN": token,
        "FLAMESENSE_SEGMENTER": "opencv",
        "FLAMESENSE_HOME": str(output / "home"),
        "FLAMESENSE_RUNTIME_DIR": str(output / "runtime"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    # Slow down individual measurements so pause, cancel and process termination can reliably
    # hit an in-progress run. The ordinary backend still owns every state change.
    entry = """
import time
from app.vision.baseline import BaselineAnalyzer
from app.main import main
process = BaselineAnalyzer.process
def slow_process(self, *args):
    time.sleep(.004)
    return process(self, *args)
BaselineAnalyzer.process = slow_process
raise SystemExit(main())
"""
    with (output / f"{name}.log").open("wb") as log:
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", entry, "--port", str(port), "--no-write-runtime"],
            cwd=ROOT / "backend", env=env, stdout=log, stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                              headers={"X-Flame-Token": token}, timeout=10) as api:
                wait_for(lambda: api.get("/api/health").status_code == 200)
                yield api, proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


def write_fixture(path: Path):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 25, (320, 240))
    assert writer.isOpened()
    try:
        for index in range(450):
            frame = np.zeros((240, 320, 3), dtype=np.uint8)
            cv2.rectangle(frame, (145, 80 + index % 75), (175, 200), (10, 120, 245), -1)
            writer.write(frame)
    finally:
        writer.release()


def clean_frames(frames):
    for frame in frames:
        frame.pop("elapsed_ms", None)
        frame["original"].pop("elapsed_ms", None)
    return frames


def check_recovery(output):
    project = output / "project"
    video = output / "checkpoint.mp4"
    write_fixture(video)

    def run_row(api, runs, run_id):
        return next(row for row in api.get(runs).raise_for_status().json() if row["id"] == run_id)

    def wait_run(api, runs, run_id, status, minimum=0):
        def reached():
            row = run_row(api, runs, run_id)
            if row["status"] == "failed":
                raise AssertionError(row["error_message"])
            return row if row["status"] == status and row["persisted_frames"] >= minimum else None
        return wait_for(reached)

    with backend(output, "before-exit") as (api, proc):
        api.post("/api/project/create", json={"name": "Checkpoint recovery", "path": str(project)}).raise_for_status()
        media_id = api.post("/api/media/import", json={"paths": [str(video)]}).raise_for_status().json()["items"][0]["media"]["id"]
        root = f"/api/media/{media_id}/analysis"
        runs = f"{root}/runs"
        config = api.get(f"{root}/config").raise_for_status().json()["config"]
        config.update(sample_interval_s=.04)
        reference = api.post(runs, json=config).raise_for_status().json()["id"]
        wait_run(api, runs, reference, "completed", 450)
        reference_frames = clean_frames(api.get(f"{runs}/{reference}/frames").raise_for_status().json())
        run_id = api.post(runs, json=config).raise_for_status().json()["id"]
        endpoint = f"{runs}/{run_id}"
        wait_run(api, runs, run_id, "running", 10)
        api.post(f"{endpoint}/pause").raise_for_status()
        paused = wait_run(api, runs, run_id, "paused", 10)
        api.post(f"{endpoint}/resume").raise_for_status()
        wait_run(api, runs, run_id, "running", paused["persisted_frames"] + 10)
        api.post(f"{endpoint}/cancel").raise_for_status()
        stopped = wait_run(api, runs, run_id, "cancelled", paused["persisted_frames"] + 10)
        api.post(f"{endpoint}/resume").raise_for_status()
        running = wait_run(api, runs, run_id, "running", stopped["persisted_frames"] + 10)
        # Only terminate the isolated backend this test launched.
        proc.kill()
        proc.wait(timeout=10)

    with backend(output, "after-exit") as (api, _):
        api.post("/api/project/open", json={"path": str(project)}).raise_for_status()
        interrupted = wait_run(api, runs, run_id, "interrupted", running["persisted_frames"])
        assert interrupted["can_resume"]
        api.post(f"{endpoint}/resume").raise_for_status()
        finished = wait_run(api, runs, run_id, "completed", 450)
        frames = clean_frames(api.get(f"{endpoint}/frames").raise_for_status().json())
        assert frames == reference_frames and len({frame["frame_index"] for frame in frames}) == 450
        task = next(task for task in api.get("/api/tasks").raise_for_status().json() if task["run_id"] == run_id)
        assert task["status"] == "completed" and json.loads(task["checkpoint"])["next_frame"] == 450
        folder = project / finished["result_dir"]
        assert len((folder / "frames.jsonl").read_text(encoding="utf-8").splitlines()) == len(frames)
        assert (folder / "measurements.csv").is_file()

        index = frames[0]["frame_index"]
        api.patch(f"{endpoint}/frames/{index}", json={
            "target": "flame", "point": {"x": 160, "y": 80}, "note": "Recovery check",
        }).raise_for_status()
        api.post("/api/project/close").raise_for_status()
        api.post("/api/project/open", json={"path": str(project)}).raise_for_status()
        reviewed = clean_frames(api.get(f"{endpoint}/frames").raise_for_status().json())[0]
        assert reviewed["reviewed"] and reviewed["original"] == frames[0]["original"]
        assert api.get(f"{endpoint}/reviews").raise_for_status().json()[0]["note"] == "Recovery check"
        exports = export_files(api, output, [media_id])
        assert exports["review_rows"] == 1
        api.post("/api/project/close").raise_for_status()
    return {
        "paused_frames": paused["persisted_frames"], "cancelled_frames": stopped["persisted_frames"],
        "recovered_checkpoint_frames": interrupted["persisted_frames"], "completed_frames": len(frames),
        "matches_uninterrupted_run": True, **exports,
    }


def export_files(api, output, media_ids):
    counts = {}
    for format, filename in (("csv", "export-csv.zip"), ("xlsx", "export.xlsx")):
        response = api.post("/api/exports", json={"format": format, "media_ids": media_ids}).raise_for_status()
        (output / filename).write_bytes(response.content)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert archive.testzip() is None
            if format == "csv":
                for table, key in (("Measurements", "measurement_rows"), ("Measurement_Reviews", "review_rows"),
                                   ("Event_Reviews", "event_review_rows")):
                    counts[key] = sum(1 for _ in csv.DictReader(io.StringIO(archive.read(f"{table}.csv").decode("utf-8-sig"))))
            else:
                assert "xl/workbook.xml" in archive.namelist() and "xl/worksheets/sheet1.xml" in archive.namelist()
    return counts


def snapshot_version_and_counts(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    tracked = ("media_assets", "analysis_runs", "analysis_frames", "measurements", "events", "review_records", "measurement_reviews")
    return version, {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tracked if table in tables}


def check_legacy(api, output, source: Path):
    clone = output / "project"
    clone.mkdir(parents=True)
    shutil.copy2(source.parent / "project.fireproj", clone / "project.fireproj")
    cloned_db = clone / "project.db"
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(cloned_db)) as destination:
            original.backup(destination)
            version, counts = snapshot_version_and_counts(destination)
    api.post("/api/project/open", json={"path": str(clone)}).raise_for_status()
    media = api.get("/api/media").raise_for_status().json()
    assert len(media) == counts["media_assets"]
    with closing(sqlite3.connect(cloned_db)) as migrated:
        upgraded, after = snapshot_version_and_counts(migrated)
        assert upgraded == 4 and all(after[table] == count for table, count in counts.items())
        assert migrated.execute("PRAGMA quick_check").fetchone() == ("ok",)
        run = migrated.execute(
            "SELECT r.media_id,r.id FROM analysis_runs r WHERE r.status='completed' "
            "AND EXISTS(SELECT 1 FROM analysis_frames f WHERE f.run_id=r.id) LIMIT 1"
        ).fetchone()
    if run:
        media_id, run_id = run
        frames = api.get(f"/api/media/{media_id}/analysis/runs/{run_id}/frames", params={"limit": 10}).raise_for_status().json()
        assert frames and all("original" in frame for frame in frames)
    exports = export_files(api, output, [item["id"] for item in media])
    assert exports["measurement_rows"] == counts.get("measurements", 0)
    assert exports["review_rows"] == counts.get("measurement_reviews", 0)
    assert exports["event_review_rows"] == counts.get("review_records", 0)
    api.post("/api/project/close").raise_for_status()
    return {"schema_before": version, "schema_after": upgraded, "verified_old_frames": bool(run), **counts, **exports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-db", action="append", type=Path, default=[])
    args = parser.parse_args()
    output = ROOT / ".runtime" / "project-recovery-check" / uuid.uuid4().hex[:8]
    output.mkdir(parents=True)
    result = {"output": str(output), "recovery": check_recovery(output), "legacy": []}
    if args.legacy_db:
        with backend(output, "legacy") as (api, _):
            for index, source in enumerate(args.legacy_db, start=1):
                result["legacy"].append(check_legacy(api, output / f"legacy-{index}", source.resolve(strict=True)))
    (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
