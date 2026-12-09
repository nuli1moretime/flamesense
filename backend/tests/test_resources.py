"""资源部署的故障恢复、文件边界和脱敏回归；不下载模型、不访问用户目录。"""
import hashlib
from io import BytesIO
import json
from pathlib import Path
from threading import Event
import time
import zipfile

import pytest
from app import resource_paths as paths, resource_download as fetch
from app import model_deployment as deploy, resource_service as service
from app.errors import AppError


@pytest.fixture
def isolated(tmp_path,monkeypatch):
    root=tmp_path/'resources'
    monkeypatch.setenv('FLAMESENSE_RESOURCE_DIR',str(root))
    monkeypatch.setattr(paths,'SETTINGS',tmp_path/'settings.json')
    monkeypatch.setattr(deploy,'STATE_FILE',tmp_path/'install.json')
    monkeypatch.setattr(deploy,'_state',{'stage':'idle','algorithm':None,'error':None})
    monkeypatch.setattr(deploy,'_cancel',Event())
    monkeypatch.setattr(service,'_sizes',None)
    monkeypatch.setattr(service,'hardware',lambda:dict(cpu_threads=4,memory_bytes=16*1024**3,available_memory_bytes=8*1024**3,gpu=None))
    paths.initialize_root(root)
    return root


class Reply(BytesIO):
    def __init__(self,data,status=200,headers=None):
        super().__init__(data);self.status=status;self.headers=headers or {}


def test_download_resumes_and_publishes_only_complete_hash(tmp_path,monkeypatch):
    dest=tmp_path/'model';part=tmp_path/'model.part';part.write_bytes(b'abc')
    calls=[]
    def open(request,**kwargs):
        calls.append(request.get_header('Range'))
        assert not dest.exists()
        return Reply(b'def',206,{'Content-Range':'bytes 3-5/6'})
    monkeypatch.setattr(fetch,'urlopen',open)
    fetch.download('https://example/model',dest,hashlib.sha256(b'abcdef').hexdigest(),size=6)
    assert dest.read_bytes()==b'abcdef' and calls==['bytes=3-'] and not part.exists()


def test_download_range_ignored_restarts_without_appending(tmp_path,monkeypatch):
    dest=tmp_path/'model';dest.with_name('model.part').write_bytes(b'old')
    monkeypatch.setattr(fetch,'urlopen',lambda *a,**k:Reply(b'correct'))
    fetch.download('https://example/model',dest,hashlib.sha256(b'correct').hexdigest(),size=7)
    assert dest.read_bytes()==b'correct'


def test_interruption_keeps_partial_for_retry(tmp_path,monkeypatch):
    class Interrupted(Reply):
        def read(self,*a):
            if self.tell():raise OSError('connection lost')
            return super().read(3)
    calls=[]
    def open(request,**kwargs):
        calls.append(request.get_header('Range'))
        return Interrupted(b'abcdef') if len(calls)==1 else Reply(b'def',206,{'Content-Range':'bytes 3-5/6'})
    monkeypatch.setattr(fetch,'urlopen',open);monkeypatch.setattr(fetch.time,'sleep',lambda _:None)
    dest=tmp_path/'model'
    fetch.download('https://example/model',dest,hashlib.sha256(b'abcdef').hexdigest(),size=6)
    assert calls==[None,'bytes=3-'] and dest.read_bytes()==b'abcdef'


def test_bad_hash_preserves_published_model(tmp_path,monkeypatch):
    monkeypatch.setattr(fetch,'urlopen',lambda *a,**k:Reply(b'bad'))
    monkeypatch.setattr(fetch.time,'sleep',lambda _:None)
    dest=tmp_path/'model';dest.write_bytes(b'old version')
    with pytest.raises(ValueError,match='校验失败'):
        fetch.download('https://example/model',dest,'0'*64)
    assert dest.read_bytes()==b'old version'


@pytest.mark.parametrize('relative',['../escape','/absolute','C:/outside','folder/../escape','folder\\escape','name.'])
def test_resource_paths_reject_escape(isolated,relative):
    with pytest.raises(ValueError):paths.safe_child(isolated,relative)


def test_resource_root_refuses_project_and_nonempty_folder(tmp_path):
    (tmp_path/'project.fireproj').touch()
    with pytest.raises(AppError):paths.initialize_root(tmp_path)
    other=tmp_path/'other';other.mkdir();(other/'user-file').touch()
    with pytest.raises(AppError):paths.initialize_root(other)


def test_failed_install_keeps_previous_pointer(isolated,monkeypatch,tmp_path):
    contents=b'fixed checkpoint';asset={'path':'weights.pt','bytes':len(contents),'sha256':hashlib.sha256(contents).hexdigest(),'url':'https://example/model'}
    monkeypatch.setattr(deploy,'CATALOG',{'firesegunet':{'label':'fixture','assets':[asset]}})
    python=isolated/'envs/test/Scripts/python.exe';python.parent.mkdir(parents=True);python.touch()
    monkeypatch.setattr(deploy,'ensure_runtime',lambda *a,**k:python)
    source=tmp_path/'source';source.mkdir();(source/'weights.pt').write_bytes(contents)
    old=isolated/'models/firesegunet/old';old.mkdir(parents=True)
    pointer=old.parent/'current.json';original={'directory':'models/firesegunet/old','python':'envs/test/Scripts/python.exe'}
    paths.atomic_json(pointer,original)
    monkeypatch.setattr(deploy,'verify_worker',lambda *a,**k:(_ for _ in ()).throw(RuntimeError('inference failed')))
    with pytest.raises(RuntimeError):deploy.install_model('firesegunet','cpu',root=isolated,source=source)
    assert json.loads(pointer.read_text())==original and old.exists()
    monkeypatch.setattr(deploy,'verify_worker',lambda *a,**k:dict(device='cpu',precision='float32'))
    deploy.install_model('firesegunet','cpu',root=isolated,source=source)
    managed=paths.managed_model('firesegunet')
    assert managed[0]!=old and (managed[0]/'weights.pt').read_bytes()==contents and old.exists()


def test_operation_lock_blocks_conflicting_changes(isolated):
    wait=Event();started=Event()
    def work():started.set();wait.wait(2)
    deploy.start_job(work,action='test')
    assert started.wait(1)
    try:
        with pytest.raises(AppError):deploy.start_job(lambda:None)
        with pytest.raises(AppError):service.configure(device='cpu')
    finally:
        wait.set()
        limit=time.monotonic()+3
        while deploy.operation.locked() and time.monotonic()<limit:time.sleep(.01)
    assert not deploy.operation.locked()


def make_pack(path,entries):
    manifest={'format':'flamesense-model-pack-v1','algorithm':'firesegunet','device':'cpu',
              'files':{name:hashlib.sha256(value).hexdigest() for name,value in entries}}
    with zipfile.ZipFile(path,'w') as bundle:
        bundle.writestr('manifest.json',json.dumps(manifest))
        for name,value in entries:bundle.writestr(name,value)


def test_offline_pack_checks_integrity_and_path_boundaries(isolated,tmp_path):
    archive=tmp_path/'pack.zip';target=tmp_path/'unpack';target.mkdir()
    make_pack(archive,[('assets/weights.pt',b'weights')])
    assert deploy.unpack_offline(archive,target)['algorithm']=='firesegunet'
    assert (target/'assets/weights.pt').read_bytes()==b'weights'
    make_pack(archive,[('../escape',b'bad')])
    with pytest.raises(ValueError):deploy.unpack_offline(archive,target)
    assert not (tmp_path/'escape').exists()
    make_pack(archive,[('assets/a',b'1'),('assets/A',b'2')])
    with pytest.raises(ValueError,match='重复'):deploy.unpack_offline(archive,target)


def test_configuration_and_diagnostic_api_work_without_project(client,isolated,monkeypatch):
    response=client.get('/api/system/resources');assert response.status_code==200
    assert response.json()['root']==str(isolated)
    saved=client.put('/api/system/resources',json={'device':'cpu','setup_seen':True})
    assert saved.status_code==200 and saved.json()['device']=='cpu'
    assert paths.read_settings()['setup_seen']
    log=deploy.USER_HOME/'logs/test-redact.log';log.parent.mkdir(parents=True,exist_ok=True)
    log.write_text('Authorization: Bearer sk-secret123456\napi_key=private123\nhttps://user:password@example.com',encoding='utf-8')
    try:
        response=client.post('/api/system/resources/diagnostics');assert response.status_code==200
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            joined='\n'.join(archive.read(name).decode('utf-8') for name in archive.namelist())
            assert 'secret123456' not in joined and 'private123' not in joined and 'user:password@' not in joined
    finally:log.unlink()


def test_resource_migration_failure_retains_old_pointer(isolated,tmp_path,monkeypatch):
    monkeypatch.delenv('FLAMESENSE_RESOURCE_DIR')
    paths.atomic_json(paths.SETTINGS,{'root':str(isolated)})
    py=isolated/'envs/test/Scripts/python.exe';py.parent.mkdir(parents=True);py.touch()
    model=isolated/'models/firesegunet/old';model.mkdir(parents=True)
    paths.atomic_json(model.parent/'current.json',dict(directory='models/firesegunet/old',python='envs/test/Scripts/python.exe',runtime={'device':'cpu'}))
    monkeypatch.setattr(deploy,'start_job',lambda function,**kwargs:function())
    monkeypatch.setattr(deploy,'install_model',lambda *a,**k:(_ for _ in ()).throw(RuntimeError('failed')))
    with pytest.raises(RuntimeError):service.configure(root=str(tmp_path/'new'))
    assert paths.resource_root()==isolated and model.exists()


@pytest.mark.parametrize('include_videos',[False,True])
def test_project_backup_restores_data_and_optional_originals(client,project_dir,synthetic_video,tmp_path,include_videos):
    from app.analysis import source_identity
    from app.state import store
    client.post('/api/project/create',json={'name':'backup','path':str(project_dir)}).raise_for_status()
    media=client.post('/api/media/import',json={'paths':[str(synthetic_video)]}).json()['items'][0]['media']
    database = store.current().db
    source_row = database.query_one("SELECT * FROM media_assets WHERE id=?", (media['id'],))
    database.execute("INSERT INTO media_analysis_configs(media_id,config_json,source_json,updated_at) VALUES(?,?,?,?)",
                     (media['id'], "{}", json.dumps(source_identity(source_row)), "2026-12-01"))
    (project_dir/'cache/should-not-back-up.txt').write_text('cache')
    backup=tmp_path/'backups';backup.mkdir()
    response=client.post('/api/project/archive',json={'destination':str(backup),'include_videos':include_videos})
    assert response.status_code==200,response.text
    archive=Path(response.json()['path'])
    with zipfile.ZipFile(archive) as z:
        assert 'project.db' in z.namelist() and 'project.fireproj' in z.namelist()
        assert not any(name.startswith(('cache/','logs/')) for name in z.namelist())
        assert any(name.startswith('media/originals/') for name in z.namelist())==include_videos
    restored=tmp_path/'restored'
    result=client.post('/api/project/restore',json={'archive':str(archive),'target':str(restored)})
    assert result.status_code==200,result.text
    row=store.current().db.query_one('SELECT file_path FROM media_assets WHERE id=?',(media['id'],))
    path=Path(row['file_path'])
    saved = store.current().db.query_one('SELECT source_json FROM media_analysis_configs WHERE media_id=?', (media['id'],))
    assert Path(json.loads(saved['source_json'])['path']) == path
    if include_videos:
        assert path.is_relative_to(restored) and path.read_bytes()==synthetic_video.read_bytes()
        assert path.stat().st_mtime_ns==synthetic_video.stat().st_mtime_ns
    else:assert path==synthetic_video


def test_restore_rejects_invalid_archive_without_touching_existing_files(client,tmp_path):
    target=tmp_path/'existing';target.mkdir();(target/'keep.txt').write_text('keep')
    archive=tmp_path/'bad.zip';archive.write_text('not zip')
    response=client.post('/api/project/restore',json={'archive':str(archive),'target':str(target)})
    assert response.status_code==422 and (target/'keep.txt').read_text()=='keep'
    response=client.post('/api/project/restore',json={'archive':str(archive),'target':str(tmp_path/'empty')})
    assert response.status_code==400


def test_stopped_resource_job_releases_analysis_slot(isolated):
    from app.analysis import _worker_slot
    started=Event()
    def action():
        started.set()
        while not deploy._cancel.wait(.01):pass
        deploy.check_cancelled()
    deploy.start_job(action,action='cancel-check');assert started.wait(1)
    deploy.stop_current()
    deadline=time.monotonic()+2
    while deploy.operation.locked() and time.monotonic()<deadline:time.sleep(.01)
    assert deploy.status()['stage']=='interrupted'
    assert _worker_slot.acquire(blocking=False)
    _worker_slot.release()


def test_usage_scan_does_not_block_settings(isolated,monkeypatch):
    started=Event();release=Event()
    def scan(folder):started.set();release.wait(2);return 123
    monkeypatch.setattr(service,'directory_bytes',scan)
    before=time.monotonic();value=service.usage()
    assert time.monotonic()-before<.5 and started.wait(1) and value['pending']
    release.set()
    deadline=time.monotonic()+2
    while service.usage()['pending'] and time.monotonic()<deadline:time.sleep(.01)
    assert service.usage()['sizes']['models']==123


def test_diagnostic_redacts_json_credentials_and_signed_urls():
    text=service.redact('{"api_key": "secret-value", "Authorization": "Bearer abcdefg"} https://host/file?X-Amz-Signature=private')
    assert 'secret-value' not in text and 'abcdefg' not in text and 'private' not in text
