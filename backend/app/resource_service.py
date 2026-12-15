"""资源概览、迁移、清理与脱敏诊断；所有删除限定为本程序标记的目录。

迁移先重建环境并验证模型，最后更新目录指针。原目录保留，失败不会
切走仍可用的安装。项目数据库、原视频和 API 凭据不进入资源操作范围。
"""
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from time import monotonic
import zipfile
import threading

from .config import USER_HOME, RUNTIME_DIR, APP_VERSION
from .errors import AppError
from . import resource_paths as paths
from . import model_deployment as deployment

_hardware = None
_hardware_lock = threading.RLock()
_sizes = None
_sizes_lock = threading.RLock()


def hardware():
    global _hardware
    with _hardware_lock:
        if _hardware and monotonic() - _hardware[0] < 60:
            return _hardware[1]
        from .runtime.video_runtime import _memory_snapshot
        snapshot = _memory_snapshot()
        executable = shutil.which("nvidia-smi")
        value = dict(cpu_threads=os.cpu_count() or 1, memory_bytes=snapshot[0] if snapshot else None,
                     available_memory_bytes=snapshot[1] if snapshot else None, gpu=None,detecting_gpu=bool(executable))
        _hardware = monotonic(), value
        if executable:
            def probe():
                gpu=None
                try:
                    result=subprocess.run([executable,"--query-gpu=name","--format=csv,noheader"],
                        capture_output=True,text=True,timeout=10,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                    if result.returncode==0 and result.stdout.strip():gpu=result.stdout.strip().splitlines()[0]
                except (OSError,subprocess.TimeoutExpired):pass
                with _hardware_lock:
                    value.update(gpu=gpu,detecting_gpu=False)
            threading.Thread(target=probe,daemon=True,name='resource-hardware').start()
        return value


def directory_bytes(folder):
    if not folder.is_dir() or folder.is_symlink():
        return 0
    total = 0
    for base, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(base)/d).is_symlink()]
        for name in files:
            file = Path(base)/name
            if not file.is_symlink():
                try:
                    total += file.stat().st_size
                except OSError:
                    pass
    return total


def sizes(root):
    global _sizes
    # 推理环境包含数万文件，递归统计必须移到后台，不能阻塞设置和诊断请求。
    with _sizes_lock:
        if _sizes and _sizes['root']==root and (_sizes['pending'] or monotonic()-_sizes['measured']<60):
            return _sizes['values']
        keys=("models","envs","downloads","cache","python")
        previous=_sizes['values'] if _sizes and _sizes['root']==root else {key:None for key in keys}
        snapshot=dict(root=root,measured=monotonic(),values=previous,pending=True)
        _sizes=snapshot
        def scan():
            values={key:directory_bytes(root/key) for key in keys}
            with _sizes_lock:
                if _sizes is snapshot:snapshot.update(values=values,pending=False,measured=monotonic())
        threading.Thread(target=scan,daemon=True,name='resource-usage').start()
        return snapshot['values']


def usage():
    root=paths.resource_root()
    values=sizes(root)
    with _sizes_lock:
        return dict(sizes=values,pending=bool(_sizes and _sizes['root']==root and _sizes['pending']))


def overview():
    from .vision import sam3_install, local_models
    root = paths.resource_root()
    ancestor = root
    while not ancestor.exists():
        ancestor = ancestor.parent
    disk = shutil.disk_usage(ancestor)
    models = []
    for algorithm, spec in deployment.CATALOG.items():
        managed = paths.managed_model(algorithm)
        available = sam3_install.available() if algorithm == "sam3" else local_models.availability(algorithm)[0]
        models.append(dict(id=algorithm, label=spec["label"], available=available,
            origin="managed" if managed else "external" if available else "missing",
            download_bytes=sum(a["bytes"] for a in spec["assets"]),
            path=str(managed[0]) if managed else None,
            version=local_models.version(algorithm) if algorithm in local_models.PIPELINES else 'sam3-flame-1'))
    config = paths.read_settings()
    counts=usage()
    return dict(root=str(root), settings_path=str(paths.SETTINGS), logs_path=str(USER_HOME/"logs"),
        disk_free_bytes=disk.free, sizes=counts['sizes'],usage_pending=counts['pending'], hardware=hardware(), models=models,
        device=config.get("device","auto"), setup_completed=config.get("setup_completed",False),
        setup_seen=config.get("setup_seen",False), operation=deployment.status(),
        root_override=bool(os.environ.get("FLAMESENSE_RESOURCE_DIR")))


def configure(root=None, device=None, setup_seen=None, setup_completed=None):
    if device not in (None,"auto","cpu","cuda"):
        raise AppError(422,"未知推理设备","invalid_device")
    old = paths.resource_root().resolve()
    target = Path(root).expanduser().resolve() if root else old
    if target != old and os.environ.get("FLAMESENSE_RESOURCE_DIR"):
        raise AppError(409,"启动参数固定了资源目录，请先调整启动参数","resource_override")
    def save():
        config = paths.read_settings()
        config["root"] = str(target)
        for key,value in (("device",device),("setup_seen",setup_seen),("setup_completed",setup_completed)):
            if value is not None:
                config[key] = value
        paths.atomic_json(paths.SETTINGS,config)
    if target == old:
        if not deployment.operation.acquire(blocking=False):
            raise AppError(409,"请等待当前资源操作完成","resource_busy")
        try:
            paths.initialize_root(target)
            save()
        finally:
            deployment.operation.release()
        return overview()
    if target.is_relative_to(old) or old.is_relative_to(target):
        raise AppError(422,"新旧资源目录不能互相包含","unsafe_resource_root")
    def migrate():
        new = paths.initialize_root(target)
        deployment.update(stage="migrating")
        for algorithm in deployment.CATALOG:
            managed = paths.managed_model(algorithm,old)
            if managed:
                pointer = json.loads((old/"models"/algorithm/"current.json").read_text(encoding="utf-8"))
                deployment.update(algorithm=algorithm)
                deployment.install_model(algorithm,pointer["runtime"]["device"],root=new,source=managed[0])
        deployment.check_cancelled()
        save()
    return deployment.start_job(migrate,action="migrate")


def clean_cache():
    def action():
        root = paths.resource_root()
        if not paths.owned_root(root):
            return
        for name in ("cache","downloads"):
            directory = paths.safe_child(root,name)
            if directory.exists():
                shutil.rmtree(directory)
            directory.mkdir()
        # 只清理未被 current.json 引用的候选模型；当前分析已由操作锁排除。
        for algorithm in deployment.CATALOG:
            current = paths.managed_model(algorithm,root)
            base = paths.safe_child(root,"models/"+algorithm)
            if base.is_dir():
                for folder in base.iterdir():
                    if re.fullmatch(r'[a-f0-9]{32}',folder.name) and folder.is_dir() and not folder.is_symlink() and (not current or folder.resolve()!=current[0]):
                        shutil.rmtree(paths.safe_child(root,folder.relative_to(root).as_posix()))
        referenced = {item[1].parent.parent.resolve() for algorithm in deployment.CATALOG
                      if (item := paths.managed_model(algorithm,root))}
        for folder in (root/"envs").iterdir():
            if folder.is_dir() and folder.resolve() not in referenced and ((folder/'ready.json').is_file() or (folder/'.flamesense-environment').is_file()):
                shutil.rmtree(paths.safe_child(root,folder.relative_to(root).as_posix()))
        global _sizes
        _sizes = None
    return deployment.start_job(action,action="clean-cache")


def remove_model(algorithm):
    if algorithm not in deployment.CATALOG:
        raise AppError(422,"未知模型","unknown_segmenter")
    from .vision.sam3_install import selected
    if selected() == algorithm:
        raise AppError(409,"请先切换默认算法，再移除这个模型","model_selected")
    root = paths.resource_root()
    if not paths.owned_root(root) or not (root/"models"/algorithm).is_dir():
        raise AppError(409,"仅支持移除 FlameSense 管理的模型，外部实验文件不会删除","external_model")
    def action():
        shutil.rmtree(paths.safe_child(root,"models/"+algorithm))
        global _sizes
        _sizes = None
    return deployment.start_job(action,algorithm=algorithm,action="remove")


def redact(text):
    """诊断仅含白名单信息，并对日志中常见凭据和用户路径做二次脱敏。"""
    text = re.sub(r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?)[^\s\"',;]+", r"\1[已隐藏]",text)
    text = re.sub(r"(?i)((?:api[_-]?key|token|secret|password)[\"']?\s*[=:]\s*[\"']?)[^\s\"',;&]+",r"\1[已隐藏]",text)
    text = re.sub(r"\b(?:sk-|hf_)[A-Za-z0-9_-]{8,}","[已隐藏]",text)
    text = re.sub(r"(https?://)[^/\s:@]+:[^@\s]+@",r"\1[已隐藏]@",text)
    text = re.sub(r"(https?://[^\s?\"']+)\?[^\s\"']+",r"\1?[查询参数已隐藏]",text)
    return text.replace(str(Path.home()),"%USERPROFILE%")


def diagnostics():
    result = io.BytesIO()
    info = dict(app_version=APP_VERSION,hardware=hardware(),operation=deployment.status(),
                models=[{k:m[k] for k in ("id","version","available","origin")} for m in overview()["models"]])
    with zipfile.ZipFile(result,"w",zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("diagnostics.json",redact(json.dumps(info,ensure_ascii=False,indent=2)))
        logs = list((USER_HOME/"logs").glob("*.log")) + [RUNTIME_DIR/"backend.log"]
        for index,file in enumerate(logs):
            if file.is_file() and not file.is_symlink():
                with file.open("rb") as stream:
                    stream.seek(max(0,file.stat().st_size-128*1024))
                    tail = stream.read(128*1024).decode("utf-8",errors="replace")
                bundle.writestr(f"logs/{index}-{file.name}",redact(tail))
    return result.getvalue()
