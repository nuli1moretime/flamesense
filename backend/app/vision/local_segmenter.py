"""适配固定权重的本地模型进程，沿用原图 ROI、测量和进程复用协议。"""
# 将不同本地分割模型封装成统一分割器接口，并复用隔离的推理子进程。
import os
from pathlib import Path
import queue
import subprocess
import threading
from ..config import USER_HOME
from ..errors import AppError
from .local_models import PIPELINES,lab_root,python_path,version,require_available,file_path
from .sam3 import Sam3Segmenter,_take_idle_worker,_close_process
from .inference_runtime import requested_device,accept_ready

class LocalModelSegmenter(Sam3Segmenter):
    packed_masks = False
    supports_blue_flame = False
    def __init__(self,algorithm,root=None):
        self.algorithm=algorithm
        from ..resource_paths import managed_model
        managed=managed_model(algorithm) if root is None else None
        self.root=(managed[0] if managed else root or lab_root()).resolve()
        self.spec=PIPELINES[algorithm]
        self.display_name=self.spec['label']
        super().__init__(managed[1] if managed else python_path(self.root),self.root)

    def status(self):
        return dict(mode=self.algorithm,label=self.display_name,message=self.display_name,
                    available=True,version=version(self.algorithm),trained_weights_available=True,
                    weight_status='local',device=self.runtime_status()['device'],precision='float32',
                    settings=self.spec['settings'],source=self.spec['source'],
                    asset_sha256=self.spec['files'])

    def load(self):
        if not self.python.is_file():
            raise AppError(503,'模型推理环境缺失，请在设置中修复安装','local_model_unavailable')
        paths=[file_path(self.root,name) for name in self.spec['files']]
        paths += [Path(__file__),Path(__file__).with_name('local_worker.py'),Path(__file__).with_name('local-models.json'),Path(__file__).with_name('inference_runtime.py')]
        self.key=(self.python,self.algorithm,requested_device(),os.environ.get('FLAMESENSE_INFERENCE_THREADS'),tuple((str(p),p.stat().st_size,p.stat().st_mtime_ns) for p in paths))
        self.process=_take_idle_worker(self.key)
        if self.process is not None:return
        env=dict(os.environ)
        env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
        env['PYTHONIOENCODING']='utf-8';env['FLAMESENSE_HOME']=str(USER_HOME)
        from ..resource_paths import resource_root
        env['FLAMESENSE_MODEL_CACHE']=str(resource_root()/'cache')
        log=USER_HOME/'logs/local-segmentation.log';log.parent.mkdir(parents=True,exist_ok=True)
        try:
            with log.open('ab') as errors:
                self.process=subprocess.Popen([str(self.python),'-u',str(Path(__file__).with_name('local_worker.py')),self.algorithm,str(self.root)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=errors,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            response=queue.Queue(maxsize=1)
            process=self.process
            def handshake():
                try:response.put(process.stdout.readline())
                except OSError:response.put(b'')
            threading.Thread(target=handshake,daemon=True).start()
            accept_ready(self.process,response.get(timeout=300))
        except (OSError,RuntimeError,queue.Empty) as exc:
            if self.process is not None:
                _close_process(self.process);self.process=None
            raise AppError(503,f'{self.display_name} 加载失败，请检查本地模型、推理环境及可用内存，详情见分割日志','local_model_unavailable') from exc

    def segment(self,frame,config):
        try:return super().segment(frame,config)
        except AppError as exc:
            raise AppError(exc.status_code,exc.message.replace('SAM 3',self.display_name),'local_model_inference_failed') from exc
