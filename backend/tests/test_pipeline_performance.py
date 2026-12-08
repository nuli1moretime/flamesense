"""公共流程优化的等价性：与原尺寸标记参考比较，不改变像素、排序或时间采样。"""
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import cv2
import numpy as np
import pytest
from app.vision.events import _bright_regions,MIN_DROPLET_AREA_PX
from app.vision.config import AnalysisConfig
from app.analysis import AnalysisManager
from app.task_models import ProcessingOptions


def reference(frame,c,down):
    x,y=int(c.roi.x),int(c.roi.y)
    crop=frame[y:math.ceil(c.roi.y+c.roi.height),x:math.ceil(c.roi.x+c.roi.width)]
    hsv=cv2.cvtColor(crop,cv2.COLOR_BGR2HSV)
    mask=cv2.inRange(hsv,(0,c.flame_saturation_min,c.flame_value_min),(c.flame_hue_max,255,255))
    mask|=cv2.inRange(hsv,(170,c.flame_saturation_min,c.flame_value_min),(179,255,255))
    if cv2.countNonZero(mask)<c.min_flame_area_px:return [],None
    count,labels,stats,centers=cv2.connectedComponentsWithStats(mask,8)
    if count<2:return [],None
    main=1+int(np.argmax(stats[1:,cv2.CC_STAT_AREA]));area=stats[main,cv2.CC_STAT_AREA]
    if area<c.min_flame_area_px:return [],None
    out=[]
    for i in range(1,count):
        value=stats[i,cv2.CC_STAT_AREA]
        if i!=main and MIN_DROPLET_AREA_PX<=value<=area*.3 and float((centers[i]-centers[main])@down)>0:
            out.append((float(centers[i,0]+x),float(centers[i,1]+y),int(value)))
    return sorted(out,key=lambda item:-item[2])[:50],labels==main


@pytest.mark.parametrize('gravity',[(0,1),(1,0),(.3,.7),(-1,-1)])
def test_bounded_components_match_full_size_reference(gravity):
    rng=np.random.default_rng(3812)
    c=AnalysisConfig(width=160,height=192,axis_start={'x':80,'y':180},axis_end={'x':80,'y':10},zero_point={'x':80,'y':180},roi={'x':3.3,'y':1.2,'width':150.5,'height':188.7})
    down=np.array(gravity,dtype=float);down/=np.linalg.norm(down)
    for n in range(75):
        frame=np.zeros((192,160,3),np.uint8)
        if n%3:cv2.rectangle(frame,(60,20),(80,100),(20,120,240),-1)
        for _ in range(n):
            x,y=rng.integers(0,160),rng.integers(0,192);radius=int(rng.integers(1,6))
            cv2.circle(frame,(int(x),int(y)),radius,(20,120,240),-1)
        expected,oldmask=reference(frame,c,down);actual,newmask=_bright_regions(frame,c,down)
        assert actual==expected
        assert (oldmask is None and newmask is None) or np.array_equal(oldmask,newmask)


def test_prefetch_does_not_overwrite_sample_pixels(synthetic_video, monkeypatch):
    # 此处验证缓冲所有权；系统余量和解码降档由 test_video_runtime 单独覆盖。
    monkeypatch.setattr('app.analysis.choose_decode_threads', lambda *_: 2)
    c=AnalysisConfig(width=320,height=240,axis_start={'x':160,'y':220},axis_end={'x':160,'y':20},zero_point={'x':160,'y':220},roi={'x':0,'y':0,'width':320,'height':240})
    row={'file_path':str(synthetic_video),'fps':15,'frame_count':45}
    iterator=AnalysisManager._prepare_frames(SimpleNamespace(cancel_event=threading.Event()),row,c,ProcessingOptions(),range(45),{'next_index':0,'previous':None,'dense_until':-1},SimpleNamespace(check=lambda:False),threading.Event(),nearest_frame=True,observe_droplets=True)
    saved=[];copies=[]
    # 与实际分析一致，由同一个后台线程创建、读取和释放解码器；主线程持有采样图像。
    with ThreadPoolExecutor(max_workers=1) as reader:
        pending = reader.submit(next, iterator, None)
        try:
            while (batch := pending.result()) is not None:
                if batch.sample is not None:
                    saved.append(batch.sample)
                    copies.append(batch.sample.copy())
                pending = reader.submit(next, iterator, None)
        finally:
            reader.submit(iterator.close).result()
    assert len(saved)>2 and all(np.array_equal(a,b) for a,b in zip(saved,copies))
    assert all(not np.shares_memory(a,b) for a,b in zip(saved,saved[1:]))
