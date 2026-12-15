"""Pinned local segmentation models; no heavy ML imports in the API server."""
# 本地模型清单固定模型文件、推理参数与版本摘要，避免服务端加载重量级推理依赖。
import hashlib
import json
import os
from pathlib import Path
from ..errors import AppError

MANIFEST = Path(__file__).with_name('local-models.json')
PIPELINES = json.loads(MANIFEST.read_text(encoding='utf-8'))['pipelines']

def lab_root():
    override = os.environ.get('FLAMESENSE_FLAMESEG_DIR')
    if override:
        return Path(override).resolve()
    sibling = Path(__file__).resolve().parents[4] / 'FlameSeg'
    for path in (Path('D:/FlameSeg'), sibling):
        if (path / '.venv-benchmark/Scripts/python.exe').is_file():
            return path.resolve()
    return sibling

def python_path(root=None):
    return (root or lab_root()) / '.venv-benchmark/Scripts/python.exe'

def version(algorithm):
    spec = PIPELINES[algorithm]
    value = json.dumps(spec,sort_keys=True,separators=(',',':')).encode()
    return f'{algorithm}-' + hashlib.sha256(value).hexdigest()[:16]

def algorithm_for_version(value):
    return next((key for key in PIPELINES if version(key) == value), None)

def file_path(root,relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('Model path escapes configured directory')
    return path

def availability(algorithm,root=None):
    if root is None:
        from ..resource_paths import managed_model
        managed = managed_model(algorithm)
        if managed:
            directory, python = managed
            return (True, None) if all(file_path(directory, name).is_file() for name in PIPELINES[algorithm]['files']) else (False, '模型文件缺失，请修复安装')
    root = root or lab_root()
    if not python_path(root).is_file():
        return False, '尚未安装模型及推理环境'
    if any(not file_path(root,name).is_file() for name in PIPELINES[algorithm]['files']):
        return False, '本地模型文件不完整，请检查 FlameSeg 模型目录'
    return True, None

def catalog():
    return [dict(id=key,label=spec['label'],available=availability(key)[0],reason=availability(key)[1])
            for key,spec in PIPELINES.items()]

def verify_assets(algorithm,root):
    for name,expected in PIPELINES[algorithm]['files'].items():
        path=file_path(root,name)
        h=hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
        if h.hexdigest()!=expected:
            raise ValueError(f'模型文件校验失败：{name}，请恢复实验中验证过的文件')

def require_available(algorithm,root=None):
    ready,reason=availability(algorithm,root)
    if not ready:
        raise AppError(503,f"{PIPELINES[algorithm]['label']}：{reason}",'local_model_unavailable')
