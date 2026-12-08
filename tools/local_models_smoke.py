"""Actual CUDA model parity + preview/analysis/review/export acceptance.
Uses only an isolated project/home; no production preference is modified.
"""
import argparse,json,os,sys,time,zipfile,io
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--lab',type=Path,default=Path('D:/FlameSeg'));args=p.parse_args()
 out=args.out.resolve();lab=args.lab.resolve();app=Path(__file__).resolve().parents[1]
 if not out.is_relative_to(lab):raise ValueError('Keep experiment artifacts inside FlameSeg')
 out.mkdir(parents=True,exist_ok=False)
 os.environ.update(FLAMESENSE_HOME=str(out/'home'),FLAMESENSE_RUNTIME_DIR=str(out/'runtime'),FLAMESENSE_FLAMESEG_DIR=str(lab),FLAMESENSE_TOKEN='local-model-smoke',FLAMESENSE_DISABLE_DIALOGS='1')
 os.environ.pop('FLAMESENSE_SEGMENTER',None)
 sys.path[:0]=[str(app/'vendor/python'),str(app/'backend')]
 import cv2,numpy as np
 from fastapi.testclient import TestClient
 from app.main import create_app
 from app.vision import sam3,sam3_install,local_models
 from app.vision.config import AnalysisConfig
 manifest=json.loads((lab/'datasets/flame-v1/index-v1/manifest.json').read_text())
 record=next(r for r in manifest['records'] if r['id']=='image_1813')
 image=cv2.imdecode(np.fromfile(lab/record['image'],np.uint8),cv2.IMREAD_COLOR);h,w=image.shape[:2]
 geometry=AnalysisConfig(width=w,height=h,axis_start={'x':0,'y':h-1},axis_end={'x':0,'y':0},zero_point={'x':0,'y':h-1},roi={'x':0,'y':0,'width':w,'height':h})
 expected_paths={
 'yolov8s_tinysam':'runs/flame-yolov8s-unified-test-v1/tiny_sam/masks/image_1813.png',
 'firesegunet':'runs/flame-temporal-specialists-v1/firesegunet/masks/image_1813.png',
 'segformer_b0_flame':'runs/flame-temporal-specialists-v1/segformer_b0_flame/masks/image_1813.png'}
 video=out/'integration.mp4';writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*'mp4v'),4,(512,288))
 assert writer.isOpened()
 for _ in range(4):writer.write(cv2.resize(image,(512,288)))
 writer.release();results=[]
 with TestClient(create_app(),base_url='http://127.0.0.1') as client:
  client.headers['X-Flame-Token']='local-model-smoke'
  project=out/'project';project.mkdir()
  client.post('/api/project/create',json={'name':'模型接入验收','path':str(project)}).raise_for_status()
  media=client.post('/api/media/import',json={'paths':[str(video)]}).json()['items'][0]['media'];mid=media['id']
  for algorithm in expected_paths:
   client.put('/api/system/segmentation',json={'algorithm':algorithm}).raise_for_status()
   segmenter=sam3.configured_segmenter();segmenter.load()
   try:
    result=segmenter.segment(image,geometry)
    expected=cv2.imdecode(np.fromfile(lab/expected_paths[algorithm],np.uint8),cv2.IMREAD_UNCHANGED)>0
    mismatch=int(np.count_nonzero((result.mask>0)!=expected))
    if mismatch:raise AssertionError(f'{algorithm}: {mismatch} pixels differ from frozen benchmark')
    cv2.imencode('.png',result.mask*255)[1].tofile(out/f'{algorithm}-mask.png')
   finally:segmenter.close(reuse=True)
   payload=client.get(f'/api/media/{mid}/analysis/config');payload.raise_for_status();payload=payload.json()
   assert payload['model']['mode']==algorithm
   cfg=payload['config'];cfg.update(roi={'x':0,'y':0,'width':512,'height':288},start_s=0,end_s=.5,sample_interval_s=.25)
   client.put(f'/api/media/{mid}/analysis/config',json=cfg).raise_for_status()
   preview=client.post(f'/api/media/{mid}/analysis/preview',json={'config':cfg,'time_s':.25});preview.raise_for_status()
   assert isinstance(preview.json()['flame']['contours'],list)
   started=client.post(f'/api/media/{mid}/analysis/runs',json=cfg);started.raise_for_status();run_id=started.json()['id']
   deadline=time.monotonic()+90
   while True:
    runs=client.get(f'/api/media/{mid}/analysis/runs').json();run=next(r for r in runs if r['id']==run_id)
    if run['status'] not in ['running','cancelling']:break
    if time.monotonic()>deadline:raise TimeoutError(algorithm)
    time.sleep(.05)
   assert run['status']=='completed',run
   assert run['algo_version']==local_models.version(algorithm) and run['algorithm_name']==local_models.PIPELINES[algorithm]['label']
   frames=client.get(f'/api/media/{mid}/analysis/runs/{run_id}/frames').json();assert len(frames)==2
   review=client.patch(f"/api/media/{mid}/analysis/runs/{run_id}/frames/{frames[0]['frame_index']}",json={'target':'flame','point':{'x':256,'y':144},'status':'manual','note':'模型接入验收'})
   review.raise_for_status()
   exported=client.post('/api/exports',json={'format':'csv','media_ids':[mid],'run_scope':'all'});exported.raise_for_status()
   with zipfile.ZipFile(io.BytesIO(exported.content)) as z:
    config_csv=z.read('Analysis_Config.csv').decode('utf-8-sig')
    assert local_models.version(algorithm) in config_csv
   (out/f'{algorithm}-export.zip').write_bytes(exported.content)
   results.append(dict(algorithm=algorithm,version=run['algo_version'],benchmark='image_1813',pixel_mismatches=mismatch,preview='PASS',analysis_samples=len(frames),review='PASS',export='PASS',mask_shape=list(result.mask.shape)))
   print(json.dumps(results[-1]),flush=True)
  assert len(client.get(f'/api/media/{mid}/analysis/runs').json())==3
  client.put('/api/system/segmentation',json={'algorithm':'opencv'}).raise_for_status()
  client.put('/api/system/segmentation',json={'algorithm':'segformer_b0_flame'}).raise_for_status()
  # Existing runs still expose their original algorithm after subsequent switches.
  runs=client.get(f'/api/media/{mid}/analysis/runs').json()
  assert {r['algo_version'] for r in runs}=={local_models.version(k) for k in expected_paths}
 (out/'acceptance.json').write_text(json.dumps(dict(status='PASS',models=results,history_preserved_after_switch=True,production_preference_changed=False),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 print('Local CUDA model parity, preview, analysis, review and export: PASS',flush=True)
if __name__=='__main__':main()
