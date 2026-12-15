# 文件职责：验证任务依赖、检查点、重试和云端队列状态。
"""Stage five uses real decoded samples and durable SQLite checkpoints.

Cloud transport is mocked: this suite sends no research footage to a provider.
"""
import copy
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
import pytest
from app.analysis import analysis_manager, source_identity
from app.db import Database, now_iso
from app.state import store
from app.task_models import ProcessingOptions
from app.tasks import manager, shutdown_tasks
from app.vision.baseline import BaselineAnalyzer
from app.vision.config import AnalysisConfig
from app import cloud


def wait(predicate):
    end = time.monotonic()+12
    while time.monotonic()<end:
        value = predicate()
        if value:
            return value
        time.sleep(.03)
    pytest.fail("task state timed out")


def setup(client, project_dir, synthetic_video):
    client.post('/api/project/create', json={'name':'tasks','path':str(project_dir)}).raise_for_status()
    media = client.post('/api/media/import',json={'paths':[str(synthetic_video)]}).json()['items'][0]['media']
    config = client.get(f"/api/media/{media['id']}/analysis/config").json()['config']
    config['sample_interval_s'] = .2
    client.put(f"/api/media/{media['id']}/analysis/config",json=config).raise_for_status()
    return media, AnalysisConfig.model_validate(config)


def completed(ctx, media_id, run_id):
    row = ctx.db.query_one('SELECT * FROM analysis_runs WHERE id=?',(run_id,))
    return row if row['status'] not in ('running','cancelling') else None


def normalized(frames):
    output=copy.deepcopy(frames)
    for frame in output:
        frame.pop('elapsed_ms',None)
        frame.get('original',{}).pop('elapsed_ms',None)
    return output


@pytest.mark.parametrize('adaptive',[False, True])
def test_resume_preserves_samples_and_temporal_state(client,project_dir,synthetic_video,monkeypatch,adaptive):
    media,config=setup(client,project_dir,synthetic_video)
    ctx=store.current();worker=analysis_manager(ctx)
    options=ProcessingOptions(segment_s=.1,adaptive=adaptive,change_threshold=1)
    full=worker.start(media['id'],config,options)
    assert wait(lambda:completed(ctx,media['id'],full['id']))['status']=='completed'
    expected=worker.frames(media['id'],full['id'])
    original=BaselineAnalyzer.process
    def fail_once(self,image,index,fps):
        if index>=15:
            raise RuntimeError('simulated process interruption')
        return original(self,image,index,fps)
    monkeypatch.setattr(BaselineAnalyzer,'process',fail_once)
    partial=worker.start(media['id'],config,options)
    assert wait(lambda:completed(ctx,media['id'],partial['id']))['status']=='failed'
    saved=json.loads(ctx.db.query_one('SELECT state_json FROM analysis_checkpoints WHERE run_id=?',(partial['id'],))['state_json'])
    assert 0<saved['next_index']<=15
    old=ctx.db.query_all('SELECT frame_index,ai_json FROM analysis_frames WHERE run_id=? ORDER BY frame_index',(partial['id'],))
    monkeypatch.setattr(BaselineAnalyzer,'process',original)
    worker.resume(media['id'],partial['id'])
    assert wait(lambda:completed(ctx,media['id'],partial['id']))['status']=='completed'
    actual=worker.frames(media['id'],partial['id'])
    assert normalized(actual)==normalized(expected)
    assert len({frame['frame_index'] for frame in actual})==len(actual)
    for record in old:
        assert ctx.db.query_one('SELECT ai_json FROM analysis_frames WHERE run_id=? AND frame_index=?',(partial['id'],record['frame_index']))['ai_json']==record['ai_json']
    lines=(ctx.root/worker._row(media['id'],partial['id'])['result_dir']/'frames.jsonl').read_text(encoding='utf-8').splitlines()
    assert len(lines)==len(actual)


def test_batch_preflight_isolation_frozen_configuration(client,project_dir,synthetic_video,tmp_path,monkeypatch):
    media,config=setup(client,project_dir,synthetic_video)
    other=tmp_path/'other.mp4';other.write_bytes(synthetic_video.read_bytes())
    second=client.post('/api/media/import',json={'paths':[str(other)]}).json()['items'][0]['media']
    request={'media_ids':['missing',second['id'],media['id']], 'detect_events':False,'options':{'segment_s':.2}}
    checks=client.post('/api/tasks/preflight',json=request).json()
    assert [item['ready'] for item in checks]==[False,False,True]
    assert 'px' in checks[-1]['warnings'][0]
    response=client.post('/api/tasks/batch',json=request)
    assert response.status_code==202,response.text
    parent=response.json()['parent_task_id']
    def done():
        rows=client.get('/api/tasks').json()
        return rows if next(row for row in rows if row['id']==parent)['status']=='completed' else None
    rows=wait(done);children=[row for row in rows if row['parent_task_id']==parent]
    assert sorted(row['status'] for row in children)==['completed','skipped','skipped']
    success=next(row for row in children if row['status']=='completed')
    assert success['payload']['config']==config.model_dump()
    assert success['checkpoint'] and success['run_id']


def test_queued_cancel_and_retry_survive_restart(client,project_dir,synthetic_video,monkeypatch):
    media,_=setup(client,project_dir,synthetic_video)
    queue=manager(store.current())
    monkeypatch.setattr(queue,'wake',lambda lane:None)
    request={'media_ids':[media['id']],'detect_events':False}
    parent=client.post('/api/tasks/batch',json=request).json()['parent_task_id']
    task=next(item for item in queue.list() if item['parent_task_id']==parent)
    assert client.post('/api/project/close').status_code==409
    assert client.post(f"/api/tasks/{task['id']}/cancel",json={}).status_code==200
    assert queue.get(task['id'])['status']=='cancelled'
    assert client.post(f"/api/tasks/{task['id']}/retry",json={}).status_code==200
    assert queue.get(task['id'])['status']=='queued'
    assert queue.get(task['id'])['retry_count']==1


def test_project_open_dispatches_local_queue_without_task_reads(client, project_dir, synthetic_video, monkeypatch):
    media, _ = setup(client, project_dir, synthetic_video)
    ctx = store.current()
    queue = manager(ctx)
    with monkeypatch.context() as patch:
        patch.setattr(queue, "wake", lambda lane: None)
        parent = client.post("/api/tasks/batch", json={"media_ids": [media["id"]]}).raise_for_status().json()["parent_task_id"]

    rows = client.get("/api/tasks").raise_for_status().json()
    analysis = next(row for row in rows if row["parent_task_id"] == parent and row["task_type"] == "analysis")
    assert analysis["status"] == "queued" and not queue.threads

    # Simulate opening a project whose local jobs were queued when the previous process stopped.
    shutdown_tasks()
    store.close()
    client.post("/api/project/open", json={"path": str(project_dir)}).raise_for_status()
    wait(lambda: ctx.db.scalar("SELECT status FROM tasks WHERE id=?", (parent,)) == "completed")
    children = ctx.db.query_all("SELECT task_type,status,run_id FROM tasks WHERE parent_task_id=?", (parent,))
    assert len(children) == 2
    assert all(child["status"] == "completed" and child["run_id"] for child in children)


def test_paused_report_agrees_with_run_and_task(client, project_dir, synthetic_video, monkeypatch):
    media, geometry = setup(client, project_dir, synthetic_video)
    ctx = store.current()
    endpoint = f"/api/media/{media['id']}/analysis/runs"
    in_frame, resume_frame = threading.Event(), threading.Event()
    process = BaselineAnalyzer.process

    def wait_at_first_frame(self, frame, index, fps):
        if index == 0:
            in_frame.set()
            assert resume_frame.wait(5)
        return process(self, frame, index, fps)

    monkeypatch.setattr(BaselineAnalyzer, "process", wait_at_first_frame)
    run = client.post(endpoint, json=geometry.model_dump()).raise_for_status().json()
    try:
        assert in_frame.wait(5)
        client.post(f"{endpoint}/{run['id']}/pause").raise_for_status()
    finally:
        resume_frame.set()
    wait(lambda: ctx.db.scalar("SELECT status FROM analysis_runs WHERE id=?", (run["id"],)) == "paused")
    task = ctx.db.query_one("SELECT status,checkpoint FROM tasks WHERE task_type='analysis' AND run_id=?", (run["id"],))
    directory = ctx.root / run["result_dir"]
    report = json.loads((directory / "performance.json").read_text(encoding="utf-8"))
    assert report["status"] == task["status"] == "paused"
    assert json.loads(task["checkpoint"])["next_frame"] > 0


def seed_event(ctx,media,config):
    worker=analysis_manager(ctx);run=worker.start(media['id'],config)
    wait(lambda:completed(ctx,media['id'],run['id']))
    stamp=now_iso();pass_id=str(uuid.uuid4());event_id=str(uuid.uuid4())
    evidence=[{'frame_index':index,'time_s':index/media['fps'],'source':source_identity(media),'media_id':media['id']} for index in [0,12,24]]
    with ctx.db.connect() as conn:
        conn.execute("INSERT INTO event_passes(id,analysis_run_id,media_id,config_json,status,created_at) VALUES(?,?,?,'{}','completed',?)",(pass_id,run['id'],media['id'],stamp))
        conn.execute("INSERT INTO events(id,analysis_run_id,media_id,ai_type,ai_start_s,ai_end_s,ai_description,evidence_json,created_at,updated_at) VALUES(?,?,?,'extinguishment',0,1,'候选',?,?,?)",(event_id,run['id'],media['id'],json.dumps(evidence),stamp,stamp))
        conn.execute('INSERT INTO event_metadata(event_id,pass_id,important) VALUES(?,?,1)',(event_id,pass_id))
    return event_id,run['id']


def cloud_setup(client,project_dir,synthetic_video,monkeypatch,**patch):
    media,geometry=setup(client,project_dir,synthetic_video)
    event_id,run_id=seed_event(store.current(),media,geometry)
    secrets={}
    monkeypatch.setattr(cloud.credentials,'save_key',lambda name,key:secrets.update({name:key}))
    monkeypatch.setattr(cloud.credentials,'read_key',lambda name:secrets.get(name))
    config={'endpoint':'https://lab.example/v1/chat/completions','model':'lab-vision','budget':2,'reserve_per_call':1,'max_calls':2,'max_images':2,**patch}
    saved=client.put('/api/cloud/config',json={'config':config,'api_key':'private-test-secret'})
    assert saved.status_code==200,saved.text
    return media,event_id,run_id


def test_cloud_preview_approval_and_immutable_results(client,project_dir,synthetic_video,monkeypatch):
    media,event_id,run_id=cloud_setup(client,project_dir,synthetic_video,monkeypatch)
    ctx=store.current();before=ctx.db.query_one('SELECT * FROM events WHERE id=?',(event_id,))
    calls=[]
    monkeypatch.setattr(cloud,'send_request',lambda payload,key:(calls.append((payload,key)) or ('实验观察描述，需复核',{'total_tokens':25})))
    draft=client.post('/api/cloud/preview',json={'event_ids':[event_id]}).json()
    assert len(draft['images'])==2 and all(image['data_url'].startswith('data:image/jpeg;base64,') for image in draft['images'])
    assert str(synthetic_video) not in json.dumps(draft)
    assert calls==[]
    assert client.post('/api/cloud/submit',json={'draft_id':draft['draft_id'],'approved':False}).status_code==422
    response=client.post('/api/cloud/submit',json={'draft_id':draft['draft_id'],'approved':True})
    task_id=response.json()['task_id']
    wait(lambda:manager(ctx).get(task_id)['status']=='completed')
    assert len(calls)==1 and calls[0][1]=='private-test-secret'
    assert ctx.db.query_one('SELECT * FROM events WHERE id=?',(event_id,))==before
    assert ctx.db.scalar('SELECT COUNT(*) FROM cloud_results')==1
    assert 'private-test-secret' not in ctx.db.path.read_bytes().decode('latin1')
    assert 'private-test-secret' not in json.dumps(client.get('/api/cloud/config').json())
    assert client.post('/api/cloud/submit',json={'draft_id':draft['draft_id'],'approved':True}).status_code==409


@pytest.mark.parametrize('patch',[{'max_calls':0},{'budget':0},{'reserve_per_call':0}])
def test_cloud_budget_waits_without_upload(client,project_dir,synthetic_video,monkeypatch,patch):
    _,event_id,_=cloud_setup(client,project_dir,synthetic_video,monkeypatch,**patch)
    calls=[];monkeypatch.setattr(cloud,'send_request',lambda *args:calls.append(args))
    draft=client.post('/api/cloud/preview',json={'event_ids':[event_id]}).json()
    task_id=client.post('/api/cloud/submit',json={'draft_id':draft['draft_id'],'approved':True}).json()['task_id']
    wait(lambda:manager(store.current()).get(task_id)['status']=='waiting')
    assert calls==[]


def test_cloud_failure_retry_consumes_new_reservation(client,project_dir,synthetic_video,monkeypatch):
    _,event_id,_=cloud_setup(client,project_dir,synthetic_video,monkeypatch)
    def failure(*args):
        raise RuntimeError('provider body with private-test-secret')
    monkeypatch.setattr(cloud,'send_request',failure)
    draft=client.post('/api/cloud/preview',json={'event_ids':[event_id]}).json()
    task_id=client.post('/api/cloud/submit',json={'draft_id':draft['draft_id'],'approved':True}).json()['task_id']
    queue=manager(store.current());wait(lambda:queue.get(task_id)['status']=='failed')
    assert client.post(f'/api/tasks/{task_id}/retry',json={}).status_code==409
    assert client.post(f'/api/tasks/{task_id}/retry',json={'approved':True}).status_code==200
    wait(lambda:json.loads(queue.get(task_id)['payload_json'])['attempts']==2 and queue.get(task_id)['status']=='failed')
    info=client.get('/api/cloud/config').json()
    assert info['calls_used']==2 and info['reserved']==2
    assert 'private-test-secret' not in json.dumps(client.get('/api/tasks').json())


@pytest.mark.parametrize('endpoint',['http://example.com/v1','https://key:secret@example.com/v1','https://example.com/v1?key=secret','file:///a'])
def test_cloud_rejects_unsafe_endpoint(client,project_dir,synthetic_video,endpoint):
    setup(client,project_dir,synthetic_video)
    assert client.put('/api/cloud/config',json={'config':{'endpoint':endpoint,'model':'x'}}).status_code==400


def test_schema_three_backup_before_upgrade(tmp_path):
    path=tmp_path/'project.db';db=Database(path);db.initialize()
    with db.connect() as conn:
        conn.execute("INSERT INTO project(id,name,root_path,created_at,updated_at,schema_version) VALUES('stable','旧项目',?,'a','b',3)",(str(tmp_path),))
        conn.execute('PRAGMA user_version=3')
    db.initialize()
    assert db.scalar('PRAGMA user_version')==4
    with sqlite3.connect(path.with_name('project.db.pre-v4.bak')) as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0]==3
        assert conn.execute('SELECT name FROM project').fetchone()[0]=='旧项目'


def test_batch_events_wait_for_complete_analysis(client,project_dir,synthetic_video):
    media,_=setup(client,project_dir,synthetic_video)
    parent=client.post('/api/tasks/batch',json={'media_ids':[media['id']],'detect_events':True,'options':{'segment_s':.1}}).json()['parent_task_id']
    def done():
        items=client.get('/api/tasks').json()
        return items if next(item for item in items if item['id']==parent)['status']=='completed' else None
    rows=wait(done)
    children=[row for row in rows if row['parent_task_id']==parent]
    assert {row['task_type'] for row in children}=={'analysis','events'}
    assert all(row['status']=='completed' for row in children)


def test_proxy_segments_survive_cancel_and_resume(client,project_dir,synthetic_video,monkeypatch):
    from app import proxy
    from app.state import proxy_manager
    if not proxy.find_ffmpeg():
        pytest.skip('ffmpeg unavailable')
    media,_=setup(client,project_dir,synthetic_video)
    monkeypatch.setattr(proxy,'PROXY_SEGMENT_SECONDS',1)
    original=proxy.subprocess.Popen
    def realtime(command,**kwargs):
        if '-ss' in command:
            command=list(command)
            command.insert(command.index('-i'),'-re')
        return original(command,**kwargs)
    monkeypatch.setattr(proxy.subprocess,'Popen',realtime)
    worker=proxy_manager(store.current())
    worker.start(media['id'],media)
    chunk=worker.proxy_path(media['id']).with_suffix('.segments')/'000000.mp4'
    wait(lambda:chunk.is_file())
    worker.cancel(media['id']);worker.jobs[media['id']].thread.join(7)
    assert chunk.is_file()
    stamp=chunk.stat().st_mtime_ns
    assert not worker.proxy_path(media['id']).is_file()
    worker.start(media['id'],media);worker.jobs[media['id']].thread.join(12)
    assert worker.status(media['id'])['status']=='ready',worker.status(media['id'])
    assert chunk.stat().st_mtime_ns==stamp
    assert client.get(f"/api/media/{media['id']}/proxy/preview").content[:4]!=b''


def test_cloud_blocked_response_does_not_block_local_analysis(client,project_dir,synthetic_video,monkeypatch):
    media,event_id,run_id=cloud_setup(client,project_dir,synthetic_video,monkeypatch)
    entered,release=threading.Event(),threading.Event()
    def delayed(*args):
        entered.set();release.wait(8)
        return '模拟云端描述',{}
    monkeypatch.setattr(cloud,'send_request',delayed)
    draft=client.post('/api/cloud/preview',json={'event_ids':[event_id]}).json()
    task_id=client.post('/api/cloud/submit',json={'draft_id':draft['draft_id'],'approved':True}).json()['task_id']
    try:
        assert entered.wait(3)
        response=client.post('/api/tasks/batch',json={'media_ids':[media['id']],'detect_events':False})
        parent=response.json()['parent_task_id']
        wait(lambda:next(item for item in client.get('/api/tasks').json() if item['id']==parent)['status']=='completed')
        assert manager(store.current()).get(task_id)['status']=='running'
    finally:
        release.set()
    wait(lambda:manager(store.current()).get(task_id)['status']=='completed')


def test_bounded_frame_window_preserves_previous_sample_rate(client,project_dir,synthetic_video):
    media,config=setup(client,project_dir,synthetic_video)
    ctx=store.current();worker=analysis_manager(ctx)
    run=worker.start(media['id'],config)
    wait(lambda:completed(ctx,media['id'],run['id']))
    all_frames=worker.frames(media['id'],run['id'])
    response=client.get(f"/api/media/{media['id']}/analysis/runs/{run['id']}/frames",params={'start_s':1,'end_s':2,'limit':3})
    assert response.status_code==200
    assert response.json()==[frame for frame in all_frames if 1<=frame['time_s']<=2][:3]
    assert client.get(f"/api/media/{media['id']}/analysis/runs/{run['id']}/frames?limit=5001").status_code==422
