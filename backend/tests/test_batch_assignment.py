# 文件职责：验证批量归属校验、事务原子性和回退至未分配。
import shutil

from app.state import store


def setup_library(client,project_dir,synthetic_video):
    client.post('/api/project/create',json={'name':'批量分组','path':str(project_dir)}).raise_for_status()
    groups=[client.post('/api/groups',json={'name':name}).json() for name in ('A','B')]
    conditions=[client.post('/api/conditions',json={'group_id':group['id'],'name':group['name']}).json() for group in groups]
    copy=project_dir.parent/'second.mp4'
    shutil.copy2(synthetic_video,copy)
    response=client.post('/api/media/import',json={'paths':[str(synthetic_video),str(copy)],'group_id':groups[0]['id'],'condition_id':conditions[0]['id']})
    response.raise_for_status()
    return groups,conditions,[item['media'] for item in response.json()['items']]


def test_batch_assignment_is_atomic_and_preserves_results(client,project_dir,synthetic_video):
    groups,conditions,media=setup_library(client,project_dir,synthetic_video)
    ids=[item['id'] for item in media]
    ctx=store.current()
    ctx.db.execute("INSERT INTO analysis_runs(id,media_id,status,created_at) VALUES('keep-run',?,'completed','2026-11-05')",(ids[0],))
    ctx.db.execute("INSERT INTO measurements(id,analysis_run_id,metric,time_s,value,unit,source,created_at) VALUES('keep-value','keep-run','flame_height',0,12.5,'px','ai','2026-11-05')")
    before=client.get('/api/media').json()
    for payload in (
        {'media_ids':[ids[0],'missing'],'group_id':groups[1]['id'],'condition_id':conditions[1]['id']},
        {'media_ids':ids,'group_id':groups[0]['id'],'condition_id':conditions[1]['id']},
        {'media_ids':ids,'group_id':'missing'},
    ):
        assert client.post('/api/media/batch-assign',json=payload).status_code==400
        assert client.get('/api/media').json()==before
    response=client.post('/api/media/batch-assign',json={'media_ids':ids+[ids[0]],'group_id':groups[1]['id'],'condition_id':conditions[1]['id']})
    assert response.json()=={'updated':2}
    updated=client.get('/api/media').json()
    assert all(item['group_id']==groups[1]['id'] and item['condition_id']==conditions[1]['id'] for item in updated)
    assert {item['file_path'] for item in updated}=={item['file_path'] for item in media}
    assert ctx.db.scalar("SELECT value FROM measurements WHERE id='keep-value'")==12.5
    # Specifying a group without a condition must clear all previous conditions.
    client.post('/api/media/batch-assign',json={'media_ids':ids,'group_id':groups[0]['id']}).raise_for_status()
    assert all(item['condition_id'] is None for item in client.get('/api/media').json())
    client.post('/api/media/batch-assign',json={'media_ids':ids,'group_id':None}).raise_for_status()
    assert all(item['group_id'] is None and item['condition_id'] is None for item in client.get('/api/media').json())


def test_batch_assignment_requires_selection_and_explicit_destination(client,project_dir,synthetic_video):
    _,_,media=setup_library(client,project_dir,synthetic_video)
    for payload in ({'media_ids':[],'group_id':None},{'media_ids':[media[0]['id']]},{'media_ids':['x']*501,'group_id':None}):
        assert client.post('/api/media/batch-assign',json=payload).status_code==422
