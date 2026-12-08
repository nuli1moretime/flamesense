# 文件职责：用合成长视频验证分段处理和检查点，结论只适用于所用样本。
"""Four-hour, 1fps synthetic video smoke test (not a camera-rate benchmark)."""
import json
import os
from pathlib import Path
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
output=ROOT/'.runtime'/'phase5-long'/uuid.uuid4().hex[:8]
output.mkdir(parents=True)
os.environ['FLAMESENSE_HOME']=str(output/'home')
os.environ['FLAMESENSE_RUNTIME_DIR']=str(output)
sys.path[:0]=[str(ROOT/'vendor/python'),str(ROOT/'backend')]
import cv2
import numpy as np
from app.project_store import ProjectStore
from app.media import MediaService
from app.analysis import analysis_manager
from app.task_models import ProcessingOptions
from app.vision.config import AnalysisConfig


def main():
    video=output/'four-hours-1fps.mp4'
    writer=cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*'mp4v'),1,(96,64))
    assert writer.isOpened()
    image=np.zeros((64,96,3),np.uint8)
    for index in range(14400):
        image[:]=(24,24,24)
        cv2.rectangle(image,(40,20+(index//600)%10),(50,55),(20,110,230),-1)
        writer.write(image)
    writer.release()
    store=ProjectStore();ctx=store.create(str(output/'project'),'四小时低帧率流式验收')
    response=MediaService(ctx).import_paths([str(video)])
    # The import service returns a Pydantic result in the application API.
    payload=response.model_dump() if hasattr(response,'model_dump') else response
    media=payload['items'][0]['media']
    config=AnalysisConfig(width=96,height=64,axis_start={'x':45,'y':60},axis_end={'x':45,'y':5},
        zero_point={'x':45,'y':60},roi={'x':0,'y':0,'width':96,'height':64},sample_interval_s=60)
    worker=analysis_manager(ctx);start=time.monotonic()
    run=worker.start(media['id'],config,ProcessingOptions(segment_s=30))
    worker.thread.join(timeout=90)
    assert not worker.thread.is_alive()
    row=worker._row(media['id'],run['id'])
    assert row['status']=='completed',row
    assert row['processed_frames']==240
    state=json.loads(ctx.db.query_one('SELECT state_json FROM analysis_checkpoints WHERE run_id=?',(run['id'],))['state_json'])
    assert state['next_index']==14400
    result={'duration_s':media['duration_s'],'fps':media['fps'],'resolution':[96,64],
            'decoded_frame_count':14400,'measurement_samples':240,'wall_seconds':round(time.monotonic()-start,2),
            'next_frame':state['next_index'],'status':row['status'],
            'limitation':'Synthetic 1fps smoke only; does not certify four-hour 1080p/30fps throughput, VFR accuracy or detection recall.'}
    (output/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({**result,'output':str(output)},ensure_ascii=False))
    store.close()


if __name__=='__main__':main()
