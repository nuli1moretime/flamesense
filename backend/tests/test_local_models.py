"""Model selection, pinning, ROI coordinates and worker lifecycle regressions."""
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import json
import numpy as np
import pytest
from app.errors import AppError
from app.vision import sam3,sam3_install,local_models,local_segmenter
from app.vision.config import AnalysisConfig
from app.vision.segmenter import OpenCVSegmenter

@pytest.fixture
def preference(tmp_path,monkeypatch):
    monkeypatch.delenv('FLAMESENSE_SEGMENTER',raising=False)
    monkeypatch.setattr(sam3_install,'PREFERENCE',tmp_path/'segmentation.txt')
    monkeypatch.setattr(local_models,'availability',lambda algorithm,root=None:(True,None))
    yield
    sam3.release_idle_sam3()

@pytest.mark.parametrize('algorithm',list(local_models.PIPELINES))
def test_selection_persists_and_factory_resolves_version(client,preference,algorithm):
    response=client.put('/api/system/segmentation',json={'algorithm':algorithm})
    assert response.status_code==200,response.text
    assert sam3_install.selected()==algorithm
    catalog=response.json()['models'];assert {r['id'] for r in catalog}==set(sam3_install.ALGORITHMS)
    first=sam3.configured_segmenter()
    assert first.status()['mode']==algorithm
    frozen=first.status()['version']
    client.put('/api/system/segmentation',json={'algorithm':'opencv'}).raise_for_status()
    assert isinstance(sam3.configured_segmenter(),OpenCVSegmenter)
    assert sam3.configured_segmenter(frozen).status()['mode']==algorithm
    assert first.status()['settings']==local_models.PIPELINES[algorithm]['settings']

def test_unavailable_model_does_not_change_preference_or_fall_back(client,preference,monkeypatch):
    client.put('/api/system/segmentation',json={'algorithm':'opencv'}).raise_for_status()
    monkeypatch.setattr(local_models,'availability',lambda algorithm,root=None:(False,'missing weights'))
    response=client.put('/api/system/segmentation',json={'algorithm':'firesegunet'})
    assert response.status_code==409 and sam3_install.selected()=='opencv'
    sam3_install.PREFERENCE.write_text('firesegunet')
    with pytest.raises(AppError,match='missing weights'):sam3.configured_segmenter()
    assert client.put('/api/system/segmentation',json={'algorithm':'unknown'}).status_code==422

def test_startup_override_prevents_switch(client,preference,monkeypatch):
    monkeypatch.setenv('FLAMESENSE_SEGMENTER','opencv')
    assert client.put('/api/system/segmentation',json={'algorithm':'firesegunet'}).status_code==409
    assert sam3_install.selected()=='opencv'

def test_local_roi_mask_and_contours_use_original_coordinates():
    segmenter=local_segmenter.LocalModelSegmenter('firesegunet')
    local=np.array([[0,1,0],[0,1,1]],dtype=np.uint8)
    segmenter.process=SimpleNamespace(stdin=BytesIO(),stdout=BytesIO(local.tobytes()))
    cfg=AnalysisConfig(width=8,height=7,axis_start={'x':1,'y':1},axis_end={'x':6,'y':5},zero_point={'x':1,'y':1},roi={'x':2,'y':3,'width':3,'height':2})
    result=segmenter.segment(np.zeros((7,8,3),np.uint8),cfg)
    expected=np.zeros((7,8),np.uint8);expected[3:5,2:5]=local
    assert np.array_equal(result.mask,expected) and result.area_px==3
    assert all(2<=x<5 and 3<=y<5 for polygon in result.contours for x,y in polygon)

def test_asset_hash_failure_is_explicit(tmp_path,monkeypatch):
    monkeypatch.setitem(local_models.PIPELINES,'fixture',{'files':{'weight.pt':'0'*64}})
    (tmp_path/'weight.pt').write_bytes(b'changed')
    with pytest.raises(ValueError,match='校验失败'):local_models.verify_assets('fixture',tmp_path)
    with pytest.raises(ValueError,match='escapes'):local_models.file_path(tmp_path,'../outside')

def test_loaded_local_worker_reused_and_released_on_switch(tmp_path,monkeypatch):
    from test_sam3_lifecycle import Worker
    root=tmp_path/'lab';root.mkdir()
    for name in local_models.PIPELINES['firesegunet']['files']:
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'fixture')
    python=root/'.venv-benchmark/Scripts/python.exe';python.parent.mkdir(parents=True);python.touch()
    starts=[]
    def spawn(*args,**kwargs):
        worker=Worker();starts.append(worker);return worker
    monkeypatch.setattr(local_segmenter.subprocess,'Popen',spawn)
    monkeypatch.setattr(sam3,'selected',lambda:'firesegunet')
    monkeypatch.setattr(sam3.MemoryGuard,'check',lambda self:False)
    first=local_segmenter.LocalModelSegmenter('firesegunet',root);first.load();first.close(reuse=True)
    second=local_segmenter.LocalModelSegmenter('firesegunet',root);second.load()
    assert second.process is starts[0] and len(starts)==1
    monkeypatch.setattr(sam3,'selected',lambda:'opencv')
    second.close(reuse=True);assert starts[0].closed.is_set()
    sam3.release_idle_sam3()

def test_batch_keeps_model_version_when_default_changes(client,project_dir,synthetic_video,preference,monkeypatch):
    from app.tasks import manager
    from app.state import store
    client.post('/api/project/create',json={'name':'models','path':str(project_dir)}).raise_for_status()
    media=client.post('/api/media/import',json={'paths':[str(synthetic_video)]}).json()['items'][0]['media']
    client.put('/api/system/segmentation',json={'algorithm':'firesegunet'}).raise_for_status()
    cfg=client.get(f"/api/media/{media['id']}/analysis/config").json()['config']
    client.put(f"/api/media/{media['id']}/analysis/config",json=cfg).raise_for_status()
    mgr=manager(store.current());monkeypatch.setattr(mgr,'wake',lambda lane:None)
    response=client.post('/api/tasks/batch',json={'media_ids':[media['id']],'detect_events':False,'options':{}})
    assert response.status_code==202,response.text
    client.put('/api/system/segmentation',json={'algorithm':'yolov8s_tinysam'}).raise_for_status()
    row=store.current().db.query_one("SELECT payload_json FROM tasks WHERE task_type='analysis'")
    frozen=json.loads(row['payload_json'])
    assert frozen['algorithm_version']==local_models.version('firesegunet')
