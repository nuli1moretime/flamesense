# 文件职责：覆盖几何、标定、运行采样及人工前锋修订，核对原始值与最终值关系。
"""Stage-three geometry, real analysis, migration and immutable corrections."""

import copy
import json
import math
from pathlib import Path
import sqlite3
import time
import threading

import cv2
import numpy as np
import pytest
from pydantic import ValidationError

from app.db import Database
from app.state import store
from app.vision.config import AnalysisConfig
from app.vision.geometry import axial_position, derive_rates, flame_metrics
from app.vision.segmenter import OpenCVSegmenter
from app.vision.baseline import BaselineAnalyzer


def config(**patch):
    value = {"width":320,"height":240,"axis_start":{"x":160,"y":210},"axis_end":{"x":160,"y":10},
             "zero_point":{"x":160,"y":200},"roi":{"x":0,"y":0,"width":320,"height":240},"sample_interval_s":.2}
    value.update(patch)
    return AnalysisConfig.model_validate(value)


def imported(client, project_dir, synthetic_video):
    assert client.post("/api/project/create",json={"name":"analysis","path":str(project_dir)}).status_code == 201
    result = client.post("/api/media/import",json={"paths":[str(synthetic_video)]}).json()
    return result["items"][0]["media"]


def wait_run(client, media_id, run_id):
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        row=next(row for row in client.get(f"/api/media/{media_id}/analysis/runs").json() if row["id"]==run_id)
        if row["status"] not in ("running","cancelling"):
            return row
        time.sleep(.03)
    pytest.fail("analysis worker did not finish")


def test_long_curve_overview_keeps_both_ends_and_adjacent_rates(client, project_dir, synthetic_video):
    media_id = imported(client, project_dir, synthetic_video)["id"]
    run_id = "long-curve-overview"
    db = store.current().db
    with db.connect() as conn:
        conn.execute("""INSERT INTO analysis_runs
                     (id,media_id,status,algo_version,config_json,created_at)
                     VALUES (?,?,'completed','fixture',?,'2026-12-08')""",
                     (run_id, media_id, json.dumps({"geometry": config().model_dump()})))
        # 二次曲线令相邻速率不同。若用概览点之间的差计算，跳过样本时断言会失败。
        def frame_row(index):
            time_s = index / 4
            frame = {"frame_index": index, "time_s": time_s, "metrics_px": {"flame_bottom": index ** 2}}
            return run_id, index, time_s, json.dumps(frame)

        conn.executemany("INSERT INTO analysis_frames(run_id,frame_index,time_s,ai_json) VALUES (?,?,?,?)",
                         (frame_row(i) for i in range(5101)))
    endpoint = f"/api/media/{media_id}/analysis/runs/{run_id}/frames"
    overview = client.get(endpoint, params={"overview": True, "limit": 5000}).raise_for_status().json()
    assert len(overview) == 5000
    assert (overview[0]["frame_index"], overview[-1]["frame_index"]) == (0, 5100)
    skipped_to = next(after for before, after in zip(overview, overview[1:])
                      if after["frame_index"] - before["frame_index"] > 1)
    assert skipped_to["metrics"]["flame_bottom_rate"] == 4 * (2 * skipped_to["frame_index"] - 1)
    detail = client.get(endpoint, params={"overview": True, "limit": 5000, "start_s": 1275,
                                          "end_s": 1275}).raise_for_status().json()
    assert detail == [overview[-1]]
    legacy = client.get(endpoint, params={"limit": 2}).raise_for_status().json()
    assert [frame["frame_index"] for frame in legacy] == [0, 1]


@pytest.mark.parametrize("angle",[0,30,90,135,210,300])
def test_arbitrary_axis_projection(angle):
    theta=math.radians(angle)
    origin=np.array([160,120])
    direction=np.array([math.cos(theta),math.sin(theta)])
    end=origin+direction*80
    c=config(axis_start={"x":160,"y":120},axis_end={"x":end[0],"y":end[1]},zero_point={"x":160,"y":120})
    assert axial_position((origin+direction*40).tolist(),c)==pytest.approx(40)
    reversed_config=c.model_copy(update={"propagation_direction":-1})
    assert axial_position((origin+direction*40).tolist(),reversed_config)==pytest.approx(-40)


def test_three_metrics_use_distinct_axes():
    c=config(axis_start={"x":100,"y":100},axis_end={"x":200,"y":200},zero_point={"x":100,"y":100},gravity={"x":1,"y":0},gravity_basis="manual")
    points=np.array([[100,100],[120,100],[120,140]],float)
    measured,_=flame_metrics(points,c)
    assert measured["flame_axial_distance"]==pytest.approx(60/math.sqrt(2))
    assert measured["flame_perpendicular_extent"]==pytest.approx(20/math.sqrt(2))
    assert measured["flame_top"]==0
    assert measured["flame_bottom"]==-20
    assert measured["flame_height"]==20
    assert measured["flame_width"]==40
    assert measured["flame_area"]==3


@pytest.mark.parametrize("calibration,factor",[(None,1),({"pixel_length":100,"real_length":2,"unit":"cm"},.2)])
def test_units_and_missing_sample_speed(calibration,factor):
    c=config(calibration=calibration)
    def frame(t,d):
        return {"time_s":t,"metrics_px":dict.fromkeys(["flame_axial_distance","flame_perpendicular_extent","flame_height","flame_spread_rate","pyrolysis_axial_distance","pyrolysis_spread_rate"],None)|{"flame_axial_distance":d,"flame_bottom":-d/2 if d is not None else None,"flame_width":20,"flame_area":100}}
    frames=derive_rates([frame(0,10),frame(1,20),frame(2,None),frame(3,50)],c)
    assert frames[0]["unit"]==("mm" if calibration else "px")
    assert frames[0]["metrics"]["flame_width"]==pytest.approx(20*factor)
    assert frames[0]["metrics"]["flame_area"]==pytest.approx(100*factor**2)
    assert frames[1]["metrics"]["flame_spread_rate"]==pytest.approx(10*factor)
    assert frames[1]["metrics"]["flame_bottom_rate"]==pytest.approx(-5*factor)
    assert frames[2]["metrics"]["flame_spread_rate"] is None
    assert frames[3]["metrics"]["flame_spread_rate"] is None
    assert frames[3]["metrics"]["flame_bottom_rate"] is None


def test_calibration_two_points_define_actual_ratio():
    c=config(calibration={"pixel_length":99,"real_length":5,"unit":"mm","points":[{"x":10,"y":10},{"x":13,"y":14}]})
    assert c.calibration.pixel_length==5
    assert c.calibration.mm_per_pixel==1


@pytest.mark.parametrize("patch",[
    {"axis_end":{"x":160,"y":210}}, {"gravity":{"x":0,"y":0}},
    {"roi":{"x":310,"y":0,"width":20,"height":20}},
    {"calibration":{"pixel_length":0,"real_length":10}},
    {"sample_interval_s":float("inf")}, {"zero_point":{"x":-1,"y":0}},
    {"calibration":{"pixel_length":1e-300,"real_length":1e300}},
])
def test_invalid_geometry_is_rejected(patch):
    with pytest.raises(ValidationError): config(**patch)


def test_real_mask_and_occlusion_are_not_fabricated():
    c=config(axis_start={"x":160,"y":210},axis_end={"x":160,"y":50},cable_band_px=4)
    black=np.zeros((240,320,3),np.uint8)
    analyzer=BaselineAnalyzer(c,black,OpenCVSegmenter())
    empty=analyzer.process(black,0,15)
    assert empty["flame"]["point"] is None
    assert empty["metrics"]["flame_area"] == 0
    assert all(value is None for name, value in empty["metrics"].items() if name != "flame_area")
    flame=black.copy()
    cv2.rectangle(flame,(140,50),(180,220),(30,120,230),-1)
    result=analyzer.process(flame,1,15)
    assert result["flame"]["area_px"]>1000 and result["flame"]["contours"]
    assert result["flame"]["class_label"]=="flame_candidate"
    assert result["flame"]["confidence"] is None
    assert result["pyrolysis"]["status"]=="occluded"
    assert result["metrics"]["pyrolysis_axial_distance"] is None


def test_surface_candidate_requires_temporal_evidence():
    c=config()
    reference=np.full((240,320,3),30,np.uint8)
    analyzer=BaselineAnalyzer(c,reference,OpenCVSegmenter())
    changed=reference.copy()
    cv2.rectangle(changed,(154,100),(166,200),(110,110,110),-1)
    first=analyzer.process(changed,1,15)
    second=analyzer.process(changed,2,15)
    assert first["pyrolysis"]["status"]=="unknown"
    assert second["pyrolysis"]["status"]=="candidate"
    assert second["metrics"]["pyrolysis_axial_distance"] is not None


def test_configuration_and_model_status(client,project_dir,synthetic_video):
    media=imported(client,project_dir,synthetic_video)
    root=f"/api/media/{media['id']}/analysis"
    assert client.get("/api/vision/status").json()["trained_weights_available"] is False
    assert client.get(root+"/config").json()["config"]["sam3_prompt"]=="flame"
    draft=config().model_dump()
    assert client.put(root+"/config",json={**draft,"sam3_prompt":"   "}).status_code==422
    assert client.put(root+"/config",json={**draft,"sam3_prompt":"  blue plasma glow  "}).status_code==200
    assert client.get(root+"/config").json()["saved"] is True
    assert client.post("/api/project/open",json={"path":str(project_dir)}).status_code==200
    assert client.get(root+"/config").json()["config"]["sample_interval_s"]==.2
    assert client.get(root+"/config").json()["config"]["sam3_prompt"]=="blue plasma glow"
    image=client.get(root+"/frame?time_s=1")
    assert image.status_code==200 and image.content[:2]==b"\xff\xd8"
    assert image.headers["x-frame-index"]=="15"
    preview=client.post(root+"/preview",json={"config":config().model_dump(),"time_s":1}).json()
    assert preview["frame_index"]==15 and preview["unit"]=="px"


def test_sam3_prompt_updates_only_the_selected_media_setting(client, project_dir, synthetic_video):
    media_id = imported(client, project_dir, synthetic_video)["id"]
    path = f"/api/media/{media_id}/analysis/config"
    assert client.get(path).json()["saved"] is False
    response = client.patch(path, json={"sam3_prompt": "arc light"})
    assert response.status_code == 200 and response.json()["config"]["sam3_prompt"] == "arc light"

    current = config(sam3_score_threshold=.23, sam3_mask_threshold=.66).model_dump()
    assert client.put(path, json=current).status_code == 200
    db = store.current().db
    db.execute("UPDATE media_analysis_configs SET source_json='{}' WHERE media_id=?", (media_id,))
    assert client.patch(path, json={"sam3_prompt": "   "}).status_code == 422
    saved = client.patch(path, json={"sam3_prompt": "  blue plasma glow  "}).json()
    assert saved["config"] == {**current, "sam3_prompt": "blue plasma glow"}
    assert saved["source_matches"] is False


def test_analysis_memory_stop_preserves_samples_and_resumes(client, project_dir, synthetic_video, monkeypatch):
    from app.analysis import analysis_manager
    from app.errors import AppError
    from app.runtime.video_runtime import MemoryGuard

    media = imported(client, project_dir, synthetic_video)
    root = f"/api/media/{media['id']}/analysis"
    checks = 0

    def pressure_after_start(_guard):
        nonlocal checks
        checks += 1
        if checks == 8:
            raise AppError(503, "内存不足，已停止视觉任务。", "memory_pressure")

    with monkeypatch.context() as patch:
        patch.setattr(MemoryGuard, "check", pressure_after_start)
        response = client.post(root + "/runs", json=config().model_dump())
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        stopped = wait_run(client, media["id"], run_id)
        assert stopped["status"] == "failed" and "内存不足" in stopped["error_message"]
        assert 0 < stopped["processed_frames"] < 15

    analysis_manager(store.current()).resume(media["id"], run_id)
    assert wait_run(client, media["id"], run_id)["status"] == "completed"
    frames = client.get(root + f"/runs/{run_id}/frames").json()
    assert [frame["frame_index"] for frame in frames] == list(range(0, 45, 3))


def test_analysis_lowers_decode_threads_without_skipping_samples(client, project_dir, synthetic_video, monkeypatch):
    from app.analysis import sampling as analysis_sampling

    media = imported(client, project_dir, synthetic_video)
    root = f"/api/media/{media['id']}/analysis"
    checks = 0
    reductions = []
    reopen = analysis_sampling.reduce_capture_threads

    def pressure_after_start(_guard):
        nonlocal checks
        checks += 1
        return checks == 8

    def track_reopen(capture, path, threads, cursor):
        reductions.append((threads, cursor))
        return reopen(capture, path, threads, cursor)

    monkeypatch.setattr(analysis_sampling.MemoryGuard, "check", pressure_after_start)
    monkeypatch.setattr(analysis_sampling, "choose_decode_threads", lambda _width, _height: 4)
    monkeypatch.setattr(analysis_sampling, "reduce_capture_threads", track_reopen)
    response = client.post(root + "/runs", json=config().model_dump())
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    assert wait_run(client, media["id"], run_id)["status"] == "completed"
    frames = client.get(root + f"/runs/{run_id}/frames").json()
    assert reductions == [(2, 6)]
    assert [frame["frame_index"] for frame in frames] == list(range(0, 45, 3))


def test_analysis_prepares_next_frames_during_sample_processing(client, project_dir, synthetic_video, monkeypatch):
    from threading import Event

    from app.vision.baseline import BaselineAnalyzer
    from app.vision.events import DropletObserver

    following_frame_ready = Event()
    fourth_sample_started = Event()
    resume_analysis = Event()
    observed = 0
    original_observe = DropletObserver.observe
    original_process = BaselineAnalyzer.process

    def observe_next(self, frame):
        nonlocal observed
        observed += 1
        if observed == 2:
            following_frame_ready.set()
        return original_observe(self, frame)

    def process_sample(self, frame, index, fps):
        if index == 0:
            assert following_frame_ready.wait(3), "next frame was not prepared during measurement"
        if index == 9:
            fourth_sample_started.set()
            assert resume_analysis.wait(5), "progress probe did not release analysis"
        return original_process(self, frame, index, fps)

    monkeypatch.setattr(DropletObserver, "observe", observe_next)
    monkeypatch.setattr(BaselineAnalyzer, "process", process_sample)
    media = imported(client, project_dir, synthetic_video)
    root = f"/api/media/{media['id']}/analysis/runs"
    run_id = client.post(root, json=config(observe_droplets=True).model_dump()).json()["id"]
    try:
        assert fourth_sample_started.wait(5)
        live = next(row for row in client.get(root).json() if row["id"] == run_id)
        assert live["processed_frames"] == 3 and live["persisted_frames"] == 0
        assert live["analysis_phase"] == "processing" and 0 <= live["remaining_seconds"]
        task = next(row for row in client.get("/api/tasks").json() if row["task_type"] == "analysis")
        assert task["processed_frames"] == 3 and task["remaining_seconds"] == live["remaining_seconds"]
    finally:
        resume_analysis.set()
    run = wait_run(client, media["id"], run_id)
    assert run["status"] == "completed", run
    assert run["processed_frames"] == 15 and observed == 45


def test_real_analysis_and_immutable_review(client,project_dir,synthetic_video):
    media=imported(client,project_dir,synthetic_video)
    root=f"/api/media/{media['id']}/analysis"
    response=client.post(root+"/runs",json=config().model_dump())
    assert response.status_code==202,response.text
    run_id=response.json()["id"]
    run=wait_run(client,media["id"],run_id)
    assert run["status"]=="completed",run
    frames=client.get(root+f"/runs/{run_id}/frames").json()
    assert len(frames)==15
    assert frames[5]["flame"]["point"] is not None
    raw=copy.deepcopy(frames[5]["original"])
    index=frames[5]["frame_index"]
    corrected=client.patch(root+f"/runs/{run_id}/frames/{index}",json={"target":"flame","point":{"x":160,"y":100},"status":"manual","note":"manual check"})
    assert corrected.status_code==200,corrected.text
    final=client.get(root+f"/runs/{run_id}/frames").json()
    assert final[5]["original"]==raw
    assert final[5]["metrics"]["flame_axial_distance"]==100
    assert final[5]["reviewed"] is True
    assert final[6]["metrics"]["flame_spread_rate"]!=frames[6]["metrics"]["flame_spread_rate"]
    reviews=client.get(root+f"/runs/{run_id}/reviews").json()
    assert len(reviews)==1 and reviews[0]["note"]=="manual check"
    assert client.post("/api/project/open",json={"path":str(project_dir)}).status_code==200
    reopened=client.get(root+f"/runs/{run_id}/frames").json()
    assert reopened[5]["original"]==raw and reopened[5]["reviewed"]
    folder=project_dir/"analysis"/media["id"]/run_id
    assert all((folder/name).is_file() for name in ("config.json","frames.jsonl","measurements.csv"))
    # 分项计时随本次运行保存；不能把预取线程耗时与主线程耗时相加。
    performance = json.loads((folder / "performance.json").read_text(encoding="utf-8"))
    assert performance["status"] == "completed"
    assert performance["sample_count"] == len(frames)
    assert performance["producer"]["original_frames"] == 45
    assert all(value >= 0 for key, value in performance.items() if key.endswith("_seconds"))
    assert performance["producer"]["decode_seconds"] >= 0
    assert "droplet_seconds" not in performance["producer"]
    assert run["has_frame_droplet_observations"] is False
    db = store.current().db
    assert db.scalar("SELECT unit FROM measurements WHERE analysis_run_id=? AND metric='flame_area' LIMIT 1",(run_id,))=="px²"
    assert db.scalar("SELECT COUNT(*) FROM measurements WHERE analysis_run_id=? AND source='ai'",(run_id,))==165
    assert db.scalar("SELECT COUNT(*) FROM measurements WHERE analysis_run_id=? AND source='final'",(run_id,))==165


def test_runs_keep_independent_calibration(client,project_dir,synthetic_video):
    media=imported(client,project_dir,synthetic_video)
    root=f"/api/media/{media['id']}/analysis"
    raw=config(end_s=.4)
    first=client.post(root+"/runs",json=raw.model_dump()).json()["id"]
    assert wait_run(client,media["id"],first)["status"]=="completed"
    physical=config(end_s=.4,calibration={"pixel_length":100,"real_length":10,"unit":"mm"})
    second=client.post(root+"/runs",json=physical.model_dump()).json()["id"]
    assert wait_run(client,media["id"],second)["status"]=="completed"
    original=client.get(root+f"/runs/{first}/frames").json()
    calibrated=client.get(root+f"/runs/{second}/frames").json()
    assert first!=second and original[0]["unit"]=="px" and calibrated[0]["unit"]=="mm"
    assert original[1]["metrics"]["flame_axial_distance"] is not None
    assert calibrated[1]["metrics"]["flame_axial_distance"]==pytest.approx(original[1]["metrics"]["flame_axial_distance"]*.1)


def test_migration_preserves_existing_project_and_backup(tmp_path):
    path=tmp_path/"project.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE project(id TEXT,name TEXT,schema_version INTEGER)")
        connection.execute("INSERT INTO project VALUES('stable-id','old project',1)")
        connection.execute("PRAGMA user_version=1")
    Database(path).initialize()
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT id,name,schema_version FROM project").fetchone()==("stable-id","old project",4)
        assert connection.execute("PRAGMA user_version").fetchone()[0]==4
    backup=path.with_name("project.db.pre-v2.bak")
    assert backup.is_file()
    with sqlite3.connect(backup) as connection:
        assert connection.execute("SELECT schema_version FROM project").fetchone()[0]==1


def test_cancellation_and_active_source_guard(client,project_dir,synthetic_video,monkeypatch):
    media=imported(client,project_dir,synthetic_video)
    entered,release=threading.Event(),threading.Event()
    original=BaselineAnalyzer.process
    def slow(self,*args):
        entered.set()
        assert release.wait(5)
        return original(self,*args)
    monkeypatch.setattr(BaselineAnalyzer,"process",slow)
    root=f"/api/media/{media['id']}/analysis"
    run=client.post(root+"/runs",json=config().model_dump()).json()
    try:
        assert entered.wait(5)
        assert client.delete(f"/api/media/{media['id']}").status_code==409
        assert client.post(root+"/runs",json=config().model_dump()).status_code==409
        response=client.post(root+f"/runs/{run['id']}/cancel")
        assert response.status_code==200
    finally:
        release.set()
    stopped=wait_run(client,media['id'],run['id'])
    assert stopped['status']=='cancelled'
    assert synthetic_video.is_file()


def test_source_changes_disable_old_review(client,project_dir,synthetic_video,tmp_path):
    media=imported(client,project_dir,synthetic_video)
    root=f"/api/media/{media['id']}/analysis"
    run=client.post(root+"/runs",json=config(end_s=.6).model_dump()).json()
    assert wait_run(client,media['id'],run['id'])['status']=='completed'
    replacement=tmp_path/'different.mp4'
    replacement.write_bytes(synthetic_video.read_bytes())
    assert client.post(f"/api/media/{media['id']}/relink",json={"path":str(replacement)}).status_code==200
    assert client.get(root+'/runs').json()[0]['source_matches'] is False
    response=client.patch(root+f"/runs/{run['id']}/frames/0",json={"target":"flame","status":"manual","point":{"x":100,"y":100}})
    assert response.status_code==409


def test_invalid_dimensions_do_not_start_analysis(client,project_dir,synthetic_video):
    media=imported(client,project_dir,synthetic_video)
    wrong=config(width=640)
    response=client.post(f"/api/media/{media['id']}/analysis/runs",json=wrong.model_dump())
    assert response.status_code==400
    assert store.current().db.scalar('SELECT COUNT(*) FROM analysis_runs')==0


def test_real_experiment_short_analysis(client,project_dir,experiment_video):
    media=imported(client,project_dir,experiment_video)
    root=f"/api/media/{media['id']}/analysis"
    c=client.get(root+'/config').json()['config']
    c.update(end_s=min(2,media['duration_s']),sample_interval_s=.5)
    result=client.post(root+'/runs',json=c)
    assert result.status_code==202,result.text
    row=wait_run(client,media['id'],result.json()['id'])
    assert row['status']=='completed',row
    frames=client.get(root+f"/runs/{row['id']}/frames").json()
    assert frames and all(f['unit']=='px' for f in frames)
    assert all(f['pyrolysis']['status'] in ('unknown','occluded','candidate') for f in frames)


def test_interrupted_run_has_explicit_reason(client,project_dir,synthetic_video):
    from app.analysis import source_identity
    from app.db import now_iso
    from app.media import MediaService

    media=imported(client,project_dir,synthetic_video)
    source=source_identity(MediaService(store.current()).get_row(media['id']))
    payload=json.dumps({'geometry':config().model_dump(),'source':source})
    store.current().db.execute("INSERT INTO analysis_runs(id,media_id,status,config_json,created_at) VALUES(?,?,'running',?,?)",('interrupted-test',media['id'],payload,now_iso()))
    run=client.get(f"/api/media/{media['id']}/analysis/runs").json()[0]
    assert run['status']=='interrupted'
    assert '中断' in run['error_message']


def test_occlusion_review_clears_derived_values_without_overwriting_raw(client,project_dir,synthetic_video):
    media=imported(client,project_dir,synthetic_video)
    root=f"/api/media/{media['id']}/analysis"
    run=client.post(root+'/runs',json=config(end_s=1).model_dump()).json()
    assert wait_run(client,media['id'],run['id'])['status']=='completed'
    before=client.get(root+f"/runs/{run['id']}/frames").json()
    frame=before[2]
    response=client.patch(root+f"/runs/{run['id']}/frames/{frame['frame_index']}",json={'target':'flame','status':'occluded'})
    assert response.status_code==200
    after=client.get(root+f"/runs/{run['id']}/frames").json()
    assert after[2]['original']==before[2]['original']
    assert after[2]['metrics']['flame_axial_distance'] is None
    assert after[3]['metrics']['flame_spread_rate'] is None
