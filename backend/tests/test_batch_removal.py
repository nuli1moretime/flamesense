# 文件职责：验证移除确认、任务拦截、整批原子性和磁盘原视频保留。
import json
import shutil

import pytest

from app.media import MediaService
from app.proxy import ProxyJob
from app.state import store, proxy_manager


def library(client,project_dir,synthetic_video):
    client.post('/api/project/create',json={'name':'批量移除','path':str(project_dir)}).raise_for_status()
    paths=[]
    for index in range(3):
        path=project_dir.parent/f'remove-{index}.mp4'
        shutil.copy2(synthetic_video,path);paths.append(path)
    response=client.post('/api/media/import',json={'paths':[str(path) for path in paths]})
    response.raise_for_status()
    return [item['media'] for item in response.json()['items']],paths


def remove(client,ids,confirmed=True):
    return client.post('/api/media/batch-remove',json={'media_ids':ids,'confirmed':confirmed})


def test_batch_removal_cascades_only_selection_and_preserves_sources(client,project_dir,synthetic_video):
    media,paths=library(client,project_dir,synthetic_video)
    ctx=store.current();ids=[item['id'] for item in media]
    for i,media_id in enumerate(ids):
        ctx.db.execute("INSERT INTO analysis_runs(id,media_id,status,created_at) VALUES(?,?,'completed','2026-11-05')",(f'r{i}',media_id))
        ctx.db.execute("INSERT INTO measurements(id,analysis_run_id,metric,time_s,value,unit,source,created_at) VALUES(?,?,'flame_height',0,12.5,'px','ai','2026-11-05')",(f'm{i}',f'r{i}'))
    ctx.db.execute("INSERT INTO events(id,analysis_run_id,media_id,created_at,updated_at) VALUES('event','r0',?,'2026-11-05','2026-11-05')",(ids[0],))
    ctx.db.execute("INSERT INTO review_records(id,event_id,action,created_at) VALUES('review','event','confirm','2026-11-05')")
    service=MediaService(ctx)
    for media_id in ids:
        cache=service._thumbnail_dir(media_id);cache.mkdir(parents=True);(cache/'frame.jpg').write_bytes(b'cached frame')
    response=remove(client,ids[:2]+[ids[0]])
    assert response.status_code==200,response.text
    assert response.json()=={'removed':2,'warnings':[]}
    assert [m['id'] for m in client.get('/api/media').json()]==[ids[2]]
    assert ctx.db.query_all('SELECT id FROM analysis_runs')==[{'id':'r2'}]
    assert ctx.db.query_all('SELECT id FROM measurements')==[{'id':'m2'}]
    assert ctx.db.scalar('SELECT COUNT(*) FROM events')==ctx.db.scalar('SELECT COUNT(*) FROM review_records')==0
    assert all(path.is_file() for path in paths)
    assert not service._thumbnail_dir(ids[0]).exists() and not service._thumbnail_dir(ids[1]).exists()
    assert (service._thumbnail_dir(ids[2])/'frame.jpg').exists()


def test_missing_selection_and_unconfirmed_requests_do_not_remove_anything(client,project_dir,synthetic_video):
    media,_=library(client,project_dir,synthetic_video);ids=[item['id'] for item in media]
    assert remove(client,[ids[0],'missing']).status_code==400
    assert remove(client,ids,False).status_code==422
    assert client.post('/api/media/batch-remove',json={'media_ids':ids}).status_code==422
    assert remove(client,[]).status_code==422
    assert remove(client,['x']*501).status_code==422
    assert {m['id'] for m in client.get('/api/media').json()}==set(ids)


@pytest.mark.parametrize('status',['blocked','queued','running','cancelling','waiting'])
def test_busy_selection_blocks_entire_batch_before_cache_cleanup(client,project_dir,synthetic_video,status):
    media,_=library(client,project_dir,synthetic_video);ids=[item['id'] for item in media]
    ctx=store.current();cache=MediaService(ctx)._thumbnail_dir(ids[0]);cache.mkdir(parents=True);(cache/'frame.jpg').write_bytes(b'keep')
    ctx.db.execute("INSERT INTO tasks(id,task_type,status,payload_json,created_at) VALUES('busy','analysis',?,?,'2026-11-05')",(status,json.dumps({'media_id':ids[1]})))
    response=remove(client,ids[:2])
    assert response.status_code==409,response.text
    assert len(client.get('/api/media').json())==3 and (cache/'frame.jpg').read_bytes()==b'keep'


def test_running_proxy_is_not_cancelled_by_batch_removal(client,project_dir,synthetic_video):
    media,_=library(client,project_dir,synthetic_video)
    manager=proxy_manager(store.current());job=ProxyJob(media_id=media[1]['id'],status='running');manager.jobs[job.media_id]=job
    try:
        assert remove(client,[m['id'] for m in media[:2]]).status_code==409
        assert not job.cancelled.is_set() and len(client.get('/api/media').json())==3
    finally:manager.jobs.pop(job.media_id,None)


def test_cache_cleanup_failure_reports_committed_removal(client,project_dir,synthetic_video,monkeypatch):
    media,paths=library(client,project_dir,synthetic_video)
    def fail(*args):raise PermissionError('cache locked')
    monkeypatch.setattr(MediaService,'_invalidate_cache',fail)
    response=remove(client,[m['id'] for m in media[:2]])
    assert response.status_code==200 and response.json()['removed']==2
    assert len(response.json()['warnings'])==2
    assert len(client.get('/api/media').json())==1 and all(path.is_file() for path in paths)
