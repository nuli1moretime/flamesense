# 文件职责：验证候选检测、视频复核、原始证据读取及审计历史。
"""Temporal event rules, real video passes, evidence access and atomic reviews."""
import copy
import json
import sqlite3
import threading
import time

import cv2
import numpy as np
import pytest
from pydantic import ValidationError

from app.db import Database
from app.vision.events import (BrightBlob, ContourDropletObserver, DropletObserver, DropletTrack, DropletTracker,
                               EventRules, detect_events, droplet_events, exclude_inside_main_flame)
from test_analysis import config, wait_run


def observations(areas, interval=.5):
    return [{"frame_index":i*5,"time_s":i*interval,"flame":{"area_px":area,"contours":[]},
             "metrics_px":{"flame_axial_distance":None,"pyrolysis_axial_distance":None}} for i,area in enumerate(areas)]


def test_temporal_states_require_prior_stable_state_and_real_duration():
    rules=EventRules(persistence_s=1,min_frames=3,cooldown_s=0)
    assert not detect_events(observations([0]*10),rules,.5)
    assert not detect_events(observations([100]*4+[0]+[100]*4),rules,.5)
    result=detect_events(observations([100]*4+[0]*4+[100]*4),rules,.5)
    assert [row["ai_type"] for row in result]==["extinguishment","reignition"]
    assert [(row["ai_start_s"], row["ai_end_s"]) for row in result] == [(1.5, 2), (3.5, 4)]
    assert result[0]["evidence"][-1]["time_s"] == 3
    assert all(row["ai_confidence"] is None for row in result)
    # More frames alone cannot satisfy one second.
    assert not detect_events(observations([100]*3+[0]*3,.1),rules,.1)


def test_main_flame_area_hysteresis_and_quarter_second_persistence():
    values = [100]*5 + [10]*4 + [60] + [10]*5 + [25]*5 + [50]*5
    frames = observations(values, .25)
    for frame, area in zip(frames, values):
        # 模拟独立亮斑一直存在，事件应使用主焰面积而非掩膜总面积。
        frame["flame"].update(main_area_px=area, area_px=area+20)
    events = detect_events(frames, EventRules(), .25)
    assert [(event["ai_type"], event["ai_end_s"]) for event in events] == [
        ("extinguishment", 2.5), ("reignition", 5.0)]
    frames[12]["flame"]["status"] = "occluded"
    assert not detect_events(frames, EventRules(), .25)


def test_sample_gaps_reset_state_and_missing_front_never_becomes_zero():
    frames=observations([100]*4+[0]*4)
    for item in frames[4:]:item["time_s"]+=10
    assert not detect_events(frames,EventRules(),.5)
    frames=observations([100,100,100])
    frames[0]["metrics_px"]["pyrolysis_axial_distance"]=60
    frames[2]["metrics_px"]["pyrolysis_axial_distance"]=100
    assert not detect_events(frames,EventRules(),.5)


def test_changes_cooldown_and_original_input_unchanged():
    frames=observations([100,300,900,2700])
    frames[0]["metrics_px"]["flame_axial_distance"]=0
    frames[1]["metrics_px"]["flame_axial_distance"]=40
    before=copy.deepcopy(frames)
    result=detect_events(frames,EventRules(cooldown_s=2,include_shape_changes=True),.5)
    assert [event["ai_type"] for event in result].count("strengthening")==1
    assert not any(event["ai_type"]=="flame_front" for event in result)
    assert frames==before


@pytest.mark.parametrize("lift,hold,expected", [(24,3,True),(24,1,False),(8,3,False),(18,3,True)])
def test_jump_uses_persistent_main_flame_bottom(lift,hold,expected):
    frames = observations([150]*10,.25)
    for i, frame in enumerate(frames):
        raised = lift if 4 <= i < 4+hold else 0
        frame["metrics_px"].update(flame_bottom=0,flame_height=30,flame_axial_distance=i*40)
        frame["flame"]["main_bottom_px"] = raised
    rules = EventRules(jump_speed_px_s=60)
    jumps = [event for event in detect_events(frames,rules,.25) if event["ai_type"]=="flame_jump"]
    assert bool(jumps) is expected
    if expected:
        assert [item["time_s"] for item in jumps[0]["evidence"]] == [.75,1,1.5]
        assert jumps[0]["ai_end_s"] == 1


def test_jump_ends_when_new_bottom_position_settles():
    frames = observations([150] * 12, .25)
    bottoms = [0, 0, 0, 0, 20, 32, 34, 33, 33, 33, 33, 33]
    for frame, bottom in zip(frames, bottoms):
        frame["metrics_px"].update(flame_bottom=bottom, flame_height=30)
    jump = next(event for event in detect_events(frames, EventRules(), .25) if event["ai_type"] == "flame_jump")
    assert (jump["ai_start_s"], jump["ai_end_s"]) == (.75, 1.25)
    assert jump["evidence"][-1]["time_s"] == 1.5


@pytest.mark.parametrize("connected, positions, detected", [
    (True, [85, 89, 95], True),
    (False, [85, 89, 95], False),
    (True, [85, 85, 85], False),
    (True, [85, 89, 82], False),
])
def test_droplet_requires_detachment_then_consistent_fall(connected, positions, detected):
    geometry, rules = config(), EventRules()
    observer = DropletObserver(geometry)
    tracker = DropletTracker(geometry, rules, 50)
    tracks = []
    for index, y in enumerate([82] + positions):
        frame = np.zeros((240, 320, 3), np.uint8)
        cv2.rectangle(frame, (150, 30), (170, 80), (0, 140, 255), -1)
        if index or connected:
            cv2.circle(frame, (160, y), 3, (0, 140, 255), -1)
        tracks.extend(tracker.update(index, observer.observe(frame)))
    tracks.extend(tracker.flush())
    events = list(droplet_events(tracks, [], 50, 0))
    assert bool(events) == detected
    if detected:
        assert [frame["frame_index"] for frame in events[0]["evidence"]] == [0, 1, 3]


def test_slow_droplet_stays_one_event_across_brief_gaps():
    tracker = DropletTracker(config(), EventRules(), 30)
    for index in range(1, 145):
        if index in range(44, 47) or index in range(96, 102):
            continue
        # 微小抖动、断点和重复黏连标志均不应另起一条轨迹。
        y = 80 + index * .4 + index % 2
        assert not tracker.update(index, [BrightBlob(160, y, 45, index in (1, 47, 102))])
    events = list(droplet_events(tracker.flush(), [], 30, 2))
    assert len(events) == 1
    assert (events[0]["ai_start_s"], events[0]["ai_end_s"]) == (0, 4.8)


def test_fast_segmented_droplet_uses_saved_contours_in_original_gravity_direction():
    geometry = config(gravity={"x": -1, "y": 0}, gravity_basis="manual")
    observer = ContourDropletObserver(DropletTracker(geometry, EventRules(), 30, contour_interval=.04))
    main = [[160, 90], [310, 90], [310, 136], [160, 136]]
    first = [[82, 86], [158, 86], [158, 106], [82, 106]]
    last = [[5, 85], [77, 85], [77, 105], [5, 105]]
    for index, contours in ((100, [main]), (101, [main, first]), (102, [main, last])):
        assert not observer.update(index, contours, visible=True)
    events = list(droplet_events([], observer.tracker.flush(), 30, 2))
    assert len(events) == 1
    assert [frame["frame_index"] for frame in events[0]["evidence"]] == [100, 101, 102]


def test_bright_flame_flanks_do_not_become_multiple_droplets():
    geometry = config()
    frames = [{"frame_index": index, "flame": {"main_bottom_px": 20}} for index in range(0, 170, 5)]
    flanks = [DropletTrack(i, BrightBlob(152, 120, 45, True), i + 3, BrightBlob(152, 147, 35, False), 4)
              for i in (25, 80, 140)]
    drop = DropletTrack(20, BrightBlob(160, 175, 45, True), 24, BrightBlob(162, 196, 35, False), 5)
    assert list(exclude_inside_main_flame([*flanks, drop], frames, geometry, EventRules(), 30)) == [drop]


def test_detached_blob_extraction_uses_original_coordinates():
    frame=np.zeros((240,320,3),np.uint8)
    cv2.rectangle(frame,(150,30),(170,80),(0,140,255),-1)
    cv2.circle(frame,(160,120),3,(0,140,255),-1)
    observer = DropletObserver(config())
    blobs=observer.observe(frame)
    assert blobs and blobs[0][:2]==pytest.approx([160,120])
    cv2.rectangle(frame,(159,80),(161,120),(0,140,255),-1)
    assert not observer.observe(frame)


@pytest.mark.parametrize("patch",[{"min_frames":1},{"persistence_s":float("nan")},{"area_ratio":1},{"cooldown_s":-1},{"unknown":True}])
def test_rules_reject_invalid_values(patch):
    with pytest.raises(ValidationError):EventRules(**patch)


def wait_pass(client,root,pass_id):
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        row=next(row for row in client.get(root).json() if row["id"]==pass_id)
        if row["status"] not in ("running","cancelling"):return row
        time.sleep(.02)
    pytest.fail("event pass did not finish")


def test_event_pass_replays_droplets_between_samples_without_decoding(client, project_dir, tmp_path, monkeypatch):
    path = tmp_path / "droplet.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 50, (320, 240))
    assert writer.isOpened()
    try:
        for index in range(26):
            image = np.zeros((240, 320, 3), np.uint8)
            cv2.rectangle(image, (150, 30), (170, 80), (0, 140, 255), -1)
            start = next((start for start in (3, 11) if start <= index <= start+3), None)
            if start is not None:
                cv2.circle(image, (160, [82, 85, 89, 95][index-start]), 3, (0, 140, 255), -1)
            writer.write(image)
    finally:
        writer.release()
    assert client.post("/api/project/create", json={"name": "droplet", "path": str(project_dir)}).status_code == 201
    media = client.post("/api/media/import", json={"paths": [str(path)]}).json()["items"][0]["media"]
    root = f"/api/media/{media['id']}/analysis/runs"
    from app.vision.baseline import BaselineAnalyzer
    original_process = BaselineAnalyzer.process

    def interrupt_at_detachment(self, image, index, fps):
        if index == 12:
            raise RuntimeError("interrupted at the first detached frame")
        return original_process(self, image, index, fps)

    monkeypatch.setattr(BaselineAnalyzer, "process", interrupt_at_detachment)
    run_id = client.post(root, json=config(sample_interval_s=.25, observe_droplets=True).model_dump()).json()["id"]
    assert wait_run(client, media["id"], run_id)["status"] == "failed"
    monkeypatch.setattr(BaselineAnalyzer, "process", original_process)
    task = next(task for task in client.get("/api/tasks").json() if task["run_id"] == run_id)
    assert client.post(f"/api/tasks/{task['id']}/resume", json={}).status_code == 200
    # 任务入口先排队。分析记录可能短暂保留上一次失败状态。
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        run = next(item for item in client.get(root).json() if item["id"] == run_id)
        if run["status"] == "completed":
            break
        time.sleep(.03)
    assert run["status"] == "completed" and run["droplet_data_available"], run
    samples = client.get(f"{root}/{run_id}/frames").json()
    assert [frame["frame_index"] for frame in samples] == [0, 12, 25]
    passes = f"{root}/{run_id}/event-passes"
    def unexpected_decode(*args, **kwargs):
        raise AssertionError("event rules must use saved observations")

    monkeypatch.setattr(cv2, "VideoCapture", unexpected_decode)
    pass_id = client.post(passes, json={"cooldown_s": 0}).json()["id"]
    assert wait_pass(client, passes, pass_id)["status"] == "completed"
    events = client.get(f"{passes}/{pass_id}/events").json()
    assert [[frame["frame_index"] for frame in event["evidence"]] for event in events if event["type"] == "droplet"] == [
        [3, 4, 6], [11, 12, 14]]
    stricter = client.post(passes, json={"droplet_min_area_px": 200}).json()["id"]
    assert wait_pass(client, passes, stricter)["status"] == "completed"
    assert not any(event["type"] == "droplet" for event in client.get(f"{passes}/{stricter}/events").json())

    # 旧分析仍可重算测量类事件，批次明确记录缺少熔滴数据。
    db = Database(project_dir / "project.db")
    db.execute("UPDATE analysis_runs SET config_json=json_remove(config_json,'$.droplet_observation_version') WHERE id=?", (run_id,))
    legacy = client.post(passes, json={}).json()["id"]
    assert wait_pass(client, passes, legacy)["config"]["droplet_data_available"] is False
    assert not any(event["type"] == "droplet" for event in client.get(f"{passes}/{legacy}/events").json())


@pytest.fixture()
def event_run(client,project_dir,tmp_path):
    path=tmp_path/"events.mp4"
    writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*"mp4v"),10,(320,240))
    assert writer.isOpened()
    for i in range(80):
        image=np.zeros((240,320,3),np.uint8)
        if i<25 or i>=50:
            height=40 if i<60 else 100
            cv2.rectangle(image,(145,170-height),(175,170),(0,140,255),-1)
        writer.write(image)
    writer.release()
    assert client.post("/api/project/create",json={"name":"events","path":str(project_dir)}).status_code==201
    media=client.post("/api/media/import",json={"paths":[str(path)]}).json()["items"][0]["media"]
    root=f"/api/media/{media['id']}/analysis/runs"
    run=client.post(root,json=config(sample_interval_s=.2).model_dump()).json()
    assert wait_run(client,media["id"],run["id"])["status"]=="completed"
    passes=root+f"/{run['id']}/event-passes"
    response=client.post(passes,json={"persistence_s":.4,"min_frames":3,"include_shape_changes":True})
    assert response.status_code==202,response.text
    pass_id=response.json()["id"]
    assert wait_pass(client,passes,pass_id)["status"]=="completed"
    events=client.get(passes+f"/{pass_id}/events").json()
    return media,run,passes,pass_id,events


def test_remove_analysis_cascades_only_its_results(client, event_run, project_dir):
    from pathlib import Path
    from app.analysis import _worker_slot
    from app.state import store

    media, run, event_root, pass_id, events = event_run
    root = f"/api/media/{media['id']}/analysis/runs"
    second = client.post(root, json=config(end_s=.6).model_dump()).json()
    assert wait_run(client, media["id"], second["id"])["status"] == "completed"
    path = project_dir / "analysis" / media["id"] / run["id"]
    kept_path = path.with_name(second["id"])
    assert path.is_dir() and kept_path.is_dir()
    db = store.current().db
    assert db.scalar("SELECT COUNT(*) FROM tasks WHERE run_id IN (?,?)", (run["id"], pass_id)) == 2
    with _worker_slot:
        assert client.delete(root + f"/{run['id']}").json()["code"] == "analysis_busy"
    assert path.is_dir()
    assert client.delete(root + f"/{run['id']}").json() == {"ok": True}
    assert not path.exists() and kept_path.is_dir()
    assert Path(media["file_path"]).is_file()
    assert [row["id"] for row in client.get(root).json()] == [second["id"]]
    assert client.get(event_root).status_code == 404
    assert not db.scalar("SELECT COUNT(*) FROM events WHERE analysis_run_id=?", (run["id"],))
    assert not db.scalar("SELECT COUNT(*) FROM measurements WHERE analysis_run_id=?", (run["id"],))
    assert not db.scalar("SELECT COUNT(*) FROM tasks WHERE run_id IN (?,?)", (run["id"], pass_id))


def test_important_events_can_be_reviewed_without_opening_evidence(client,event_run):
    media,run,passes,pass_id,events=event_run
    assert {event["ai_type"] for event in events}>={"extinguishment","reignition","strengthening"}
    event=next(event for event in events if event["ai_type"]=="extinguishment")
    root=f"/api/media/{media['id']}/events/{event['id']}"
    immutable={key:event[key] for key in event if key.startswith("ai_") or key=="evidence"}
    edited=client.patch(root,json={"action":"confirm","version":0,"final_start_s":1.5,"note":"video review"}).json()
    assert edited["review_status"]=="confirmed" and edited["final_start_s"]==1.5 and edited["version"]==1
    assert edited["viewed_evidence"]==[]
    other=next(row for row in events if row["ai_type"]=="reignition")
    rejected=client.patch(f"/api/media/{media['id']}/events/{other['id']}",json={"action":"reject","version":0}).json()
    assert rejected["review_status"]=="rejected" and rejected["viewed_evidence"]==[]
    assert client.get(root+"/evidence/0").status_code==200
    for index in range(len(event["evidence"])):
        response=client.post(root+f"/evidence/{index}/view")
        assert response.status_code==200 and response.headers["content-type"]=="image/jpeg"
    assert client.post(root+"/evidence/99/view").status_code==404
    assert {key:edited[key] for key in immutable}==immutable
    assert client.patch(root,json={"action":"reject","version":0}).json()["code"]=="event_version_conflict"
    edited=client.patch(root,json={"action":"edit","version":1,"final_end_s":4}).json()
    assert edited["review_status"]=="pending"
    undone=client.patch(root,json={"action":"undo","version":2}).json()
    assert undone["review_status"]=="confirmed" and undone["final_end_s"]==event["ai_end_s"]
    history=client.get(root+"/history").json()
    assert [record["action"] for record in history]==["confirm","edit","undo"]
    assert history[0]["before"]["final_start_s"] is None
    assert client.patch(root,json={"action":"undo","version":3}).status_code==409
    second=client.post(passes,json={}).json()["id"]
    assert wait_pass(client,passes,second)["status"]=="completed"
    preserved=client.get(passes+f"/{pass_id}/events").json()
    assert next(row for row in preserved if row["id"]==event["id"])["version"]==3
    assert client.get(f"/api/media/wrong/events/{event['id']}/history").status_code==404


def test_batch_is_atomic_and_excludes_important_events(client,event_run):
    media,_,_,_,events=event_run
    normal=next(event for event in events if event["ai_type"]=="strengthening")
    important=next(event for event in events if event["important"])
    root=f"/api/media/{media['id']}/events"
    response=client.post(root+"/batch",json={"action":"confirm","items":[{"id":normal["id"],"version":0},{"id":important["id"],"version":0}]})
    assert response.status_code==409 and response.json()["code"]=="important_event"
    assert not client.get(root+f"/{normal['id']}/history").json()
    result=client.post(root+"/batch",json={"action":"confirm","items":[{"id":normal["id"],"version":0}]}).json()
    assert result[0]["review_status"]=="confirmed"
    response=client.patch(root+f"/{normal['id']}",json={"action":"edit","version":1,"final_type":"droplet"})
    assert response.json()["important"] and response.json()["review_status"]=="pending"
    assert client.post(root+"/batch",json={"action":"reject","items":[{"id":normal["id"],"version":2}]}).status_code==409


@pytest.mark.parametrize("patch",[{"final_start_s":7,"final_end_s":2},{"final_end_s":100},{"final_start_s":-1},{"final_type":"temperature"},{"final_start_s":None},{"ai_type":"droplet"}])
def test_invalid_review_never_changes_history(client,event_run,patch):
    media,_,_,_,events=event_run
    root=f"/api/media/{media['id']}/events/{events[0]['id']}"
    assert client.patch(root,json={"action":"edit","version":0,**patch}).status_code in (400,422)
    assert client.get(root+"/history").json()==[]


def test_changed_source_blocks_evidence_review_and_new_pass(client,event_run):
    media,_,passes,_,events=event_run
    from pathlib import Path
    path=Path(media["file_path"])
    with path.open("ab") as stream:stream.write(b"changed")
    root=f"/api/media/{media['id']}/events/{events[0]['id']}"
    assert client.get(root+"/evidence/0").json()["code"]=="source_changed"
    assert client.patch(root,json={"action":"edit","version":0,"note":"bad"}).json()["code"]=="source_changed"
    assert client.post(passes,json={}).json()["code"]=="source_changed"


def test_v2_migration_backup_and_preservation(tmp_path):
    path=tmp_path/"project.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE project(id TEXT,name TEXT,schema_version INTEGER)")
        conn.execute("INSERT INTO project VALUES('old','v2',2)")
        conn.execute("PRAGMA user_version=2")
    Database(path).initialize()
    with sqlite3.connect(path.with_name("project.db.pre-v3.bak")) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0]==2
    assert Database(path).scalar("SELECT name FROM project")=="v2"
    assert Database(path).scalar("PRAGMA user_version")==4


def test_cancel_blocks_relink_and_releases_shared_worker(client,event_run,monkeypatch):
    from app import events as service
    media,run,root,_,_=event_run
    entered,release=threading.Event(),threading.Event()
    original=service.detect_events
    def slow(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(service,"detect_events",slow)
    response=client.post(root,json={})
    pass_id=response.json()["id"]
    assert entered.wait(5)
    try:
        assert client.delete(f"/api/media/{media['id']}").json()["code"]=="events_busy"
        assert client.post(root,json={}).status_code==409
        assert client.post(f"/api/media/{media['id']}/analysis/runs",json=config().model_dump()).status_code==409
        assert client.post(root+f"/{pass_id}/cancel").status_code==200
    finally:release.set()
    assert wait_pass(client,root,pass_id)["status"]=="cancelled"
    assert client.get(root+f"/{pass_id}/events").json()==[]
    monkeypatch.setattr(service,"detect_events",original)
    next_id=client.post(root,json={}).json()["id"]
    assert wait_pass(client,root,next_id)["status"]=="completed"


def test_failed_pass_publishes_no_partial_events_and_can_retry(client,event_run,monkeypatch):
    from app import events as service
    media,_,root,old_id,old_events=event_run
    original=service.detect_events
    def fail(*args):raise RuntimeError("private filesystem detail")
    monkeypatch.setattr(service,"detect_events",fail)
    pass_id=client.post(root,json={}).json()["id"]
    row=wait_pass(client,root,pass_id)
    assert row["status"]=="failed" and "private filesystem" not in row["error_message"]
    assert client.get(root+f"/{pass_id}/events").json()==[]
    assert len(client.get(root+f"/{old_id}/events").json())==len(old_events)
    monkeypatch.setattr(service,"detect_events",original)
    retry=client.post(root,json={}).json()["id"]
    assert wait_pass(client,root,retry)["status"]=="completed"


def test_two_review_writers_cannot_overwrite_each_other(client,event_run):
    from app.events import event_manager, EventEdit
    from app.errors import AppError
    from app.state import store
    from concurrent.futures import ThreadPoolExecutor
    media,_,_,_,events=event_run
    event=events[0]
    manager=event_manager(store.current())
    def write(note):
        try:return manager.edit(media["id"],event["id"],EventEdit(action="edit",version=0,note=note))["version"]
        except AppError as exc:return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(write,["first","second"]))
    assert sorted(map(str,results))==["1","event_version_conflict"]
    assert len(manager.history(media["id"],event["id"]))==1
