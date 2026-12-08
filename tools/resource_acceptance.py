"""用独立 HOME 与项目验收托管模型；可验证断网离线包，不修改开发者偏好。"""
import argparse
import json
import os
from pathlib import Path
import sys
import time
import uuid


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--offline',type=Path)
    args=p.parse_args()
    root=args.root.resolve();root.mkdir(parents=True,exist_ok=True)
    os.environ.update(FLAMESENSE_HOME=str(root/'home'),FLAMESENSE_RESOURCE_DIR=str(root/'resources'),
        FLAMESENSE_RUNTIME_DIR=str(root/'runtime'),FLAMESENSE_INFERENCE_DEVICE='cpu',
        FLAMESENSE_FLAMESEG_DIR=str(root/'no-external-models'),FLAMESENSE_TOKEN='resource-check',FLAMESENSE_DISABLE_DIALOGS='1')
    os.environ.pop('FLAMESENSE_SEGMENTER',None)
    if args.offline:
        os.environ.update(UV_OFFLINE='1',PIP_NO_INDEX='1',HTTP_PROXY='http://127.0.0.1:9',HTTPS_PROXY='http://127.0.0.1:9',NO_PROXY='localhost,127.0.0.1')
    app=Path(__file__).resolve().parents[1];sys.path[:0]=[str(app/'vendor/python'),str(app/'backend')]
    import cv2,numpy as np
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.resource_paths import managed_model
    from app.vision.sam3 import release_idle_sam3
    from app.state import store
    report={}
    work=root/'checks'/uuid.uuid4().hex[:8];work.mkdir(parents=True)
    with TestClient(create_app(),base_url='http://127.0.0.1') as client:
        client.headers['X-Flame-Token']='resource-check'
        if args.offline:
            response=client.post('/api/system/resources/offline',json={'path':str(args.offline.resolve())});response.raise_for_status()
            deadline=time.monotonic()+600
            while True:
                state=client.get('/api/system/resources/operation').json()
                if state['stage'] in ['done','failed']:break
                if time.monotonic()>deadline:raise TimeoutError(state)
                time.sleep(1)
            assert state['stage']=='done',state
            report['offline_install']='PASS (network disabled)'
        directory,python=managed_model('firesegunet')
        assert directory.is_relative_to(root/'resources') and python.is_relative_to(root/'resources')
        overview=client.get('/api/system/resources').json()
        assert next(m for m in overview['models'] if m['id']=='firesegunet')['origin']=='managed'
        assert all(not m['available'] for m in overview['models'] if m['id']!='firesegunet')
        video=work/'sample.mp4';writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*'mp4v'),4,(320,240));assert writer.isOpened()
        for _ in range(4):
            frame=np.zeros((240,320,3),np.uint8);cv2.rectangle(frame,(140,70),(180,200),(20,120,255),-1);writer.write(frame)
        writer.release()
        project=work/'project';project.mkdir(exist_ok=True)
        client.post('/api/project/create',json={'name':'独立部署验收','path':str(project)}).raise_for_status()
        media=client.post('/api/media/import',json={'paths':[str(video)]}).json()['items'][0]['media'];mid=media['id']
        client.put('/api/system/segmentation',json={'algorithm':'firesegunet'}).raise_for_status()
        cfg=client.get(f'/api/media/{mid}/analysis/config').json()['config'];cfg.update(end_s=.5,sample_interval_s=.25,roi={'x':0,'y':0,'width':320,'height':240})
        client.post(f'/api/media/{mid}/analysis/preview',json={'config':cfg,'time_s':.25}).raise_for_status()
        run=client.post(f'/api/media/{mid}/analysis/runs',json=cfg);run.raise_for_status();rid=run.json()['id']
        deadline=time.monotonic()+60
        while True:
            result=next(r for r in client.get(f'/api/media/{mid}/analysis/runs').json() if r['id']==rid)
            if result['status'] not in ('running','cancelling'):break
            if time.monotonic()>deadline:raise TimeoutError(result)
            time.sleep(.2)
        assert result['status']=='completed',result
        metadata=json.loads(store.current().db.query_one('SELECT config_json FROM analysis_runs WHERE id=?',(rid,))['config_json'])
        assert metadata['execution']['device']=='cpu'
        export=client.post('/api/exports',json={'format':'csv','media_ids':[mid],'run_scope':'all'});export.raise_for_status()
        backups=work/'backups';backups.mkdir(exist_ok=True)
        backup=client.post('/api/project/archive',json={'destination':str(backups),'include_videos':True});backup.raise_for_status()
        restore=client.post('/api/project/restore',json={'archive':backup.json()['path'],'target':str(work/'restored')});restore.raise_for_status()
        restored=store.current().db.query_one('SELECT file_path FROM media_assets WHERE id=?',(mid,))['file_path']
        assert Path(restored).read_bytes()==video.read_bytes()
        assert client.post('/api/system/resources/diagnostics').content[:2]==b'PK'
        report.update(managed_model=str(directory),runtime=str(python),preview='PASS',analysis='PASS',
                      execution=metadata['execution'],csv='PASS',project_restore='PASS',diagnostics='PASS')
        release_idle_sam3()
    (root/'acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':main()
