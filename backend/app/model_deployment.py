"""模型的安装、修复、测试及离线导入，全部在独立资源目录执行。

安装与资源迁移共享单个操作锁；旧模型保持可用，候选版本经过哈希校验
和一张真实尺寸测试图推理后，通过原子指针发布。不会修改用户项目。
"""
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import threading
from time import monotonic
import uuid
import zipfile

import numpy as np

from .config import USER_HOME
from .errors import AppError
from .resource_paths import atomic_json, initialize_root, resource_root, safe_child, managed_model
from .resource_download import download, digest

CATALOG = json.loads(Path(__file__).with_name("vision").joinpath("deployment-models.json").read_text(encoding="utf-8"))["models"]
# 固定已验收的传递依赖，避免几个月后安装同一模型却解析出不同环境。
_requirements=json.loads(Path(__file__).with_name('vision').joinpath('runtime-requirements.json').read_text(encoding='utf-8'))['packages']
PACKAGES = [f'{name}=={version}' for name,version in _requirements.items()]
TORCH = ["torch==2.10.0", "torchvision==0.25.0"]
operation = threading.Lock()
_cancel = threading.Event()
_process_lock = threading.RLock()
_processes = set()
_state_lock = threading.RLock()
STATE_FILE = USER_HOME / "model-install.json"
ACTIVE = {"preparing", "runtime", "model", "verify", "migrating", "importing", "stopping"}
_state = {"stage": "idle", "algorithm": None, "error": None}
if STATE_FILE.is_file():
    try:
        _state.update(json.loads(STATE_FILE.read_text(encoding="utf-8")))
        if _state["stage"] in ACTIVE:
            _state.update(stage="interrupted", error="上次操作被中断，可重试继续安装")
    except (OSError, ValueError, TypeError):
        pass
_last_write = 0.0


def status():
    with _state_lock:
        return dict(_state)


def update(**values):
    global _last_write
    with _state_lock:
        changed = "stage" in values
        _state.update(values)
        if changed or monotonic() - _last_write > .5:
            atomic_json(STATE_FILE, _state)
            _last_write = monotonic()


def start_job(function, **initial):
    """先锁定操作再返回 202；后台异常写入状态和日志，供重启后继续查看。"""
    if not operation.acquire(blocking=False):
        raise AppError(409, "已有模型或资源操作正在执行", "resource_busy")
    # 锁与模型分析共用，避免测试或迁移与正在运行的重型推理争抢内存。
    from .runtime.worker_slot import worker_slot
    if not worker_slot.acquire(blocking=False):
        operation.release()
        raise AppError(409, "请先等待当前分析或预览完成", "analysis_busy")
    try:
        _cancel.clear()
        update(stage="preparing", error=None, file=None, downloaded_bytes=0, total_bytes=0,
               speed_bytes_s=0, **initial)
    except Exception:
        worker_slot.release()
        operation.release()
        raise
    def run():
        try:
            from .vision.sam3 import release_idle_sam3
            release_idle_sam3()
            function()
            check_cancelled()
            update(stage="done", error=None)
        except Exception as exc:
            import logging
            if _cancel.is_set():logging.getLogger(__name__).info("资源操作已停止")
            else:logging.getLogger(__name__).exception("模型资源操作失败")
            update(stage="interrupted" if _cancel.is_set() else "failed",
                   error="操作已停止，可以重试继续安装" if _cancel.is_set() else str(exc))
        finally:
            worker_slot.release()
            operation.release()
    threading.Thread(target=run, daemon=True, name="model-deployment").start()
    return status()


def check_cancelled():
    if _cancel.is_set():
        raise RuntimeError("资源操作已停止")


def stop_current():
    """只终止本次资源操作启动的子进程，不影响其他程序或用户的 Python。"""
    if not operation.locked():
        return status()
    _cancel.set()
    update(stage="stopping")
    with _process_lock:
        for process in list(_processes):
            if process.poll() is None:
                try:process.terminate()
                except OSError:pass
    return status()


def failure_details(log):
    """提取最后一条有用错误，避免用户只能看到退出码或整屏 Python 堆栈。"""
    try:
        with log.open('rb') as stream:
            stream.seek(max(0,log.stat().st_size-8192))
            lines=stream.read().decode('utf-8',errors='replace').splitlines()
        useful=[line.strip() for line in lines if line.strip().startswith(('RuntimeError:','ValueError:','MemoryError:','ERROR:','error:','Caused by:'))]
        if useful:
            from .resource_service import redact
            return redact(useful[-1])[:600]
    except OSError:pass
    return '详情见 model-install.log'


def _run(command, root, *, capture=False, env=None):
    """安装日志统一存放，命令失败保留具体步骤；不使用 shell 执行拼接字符串。"""
    log = USER_HOME / "logs/model-install.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    clean = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME", "PIP_TARGET", "PIP_PREFIX", "PIP_ROOT", "PIP_USER",
                 "VIRTUAL_ENV", "CONDA_PREFIX", "UV_PROJECT_ENVIRONMENT", "UV_PYTHON"):
        clean.pop(name, None)
    clean.update(PYTHONIOENCODING="utf-8", UV_CACHE_DIR=str(root / "cache/uv"),
                 UV_PYTHON_INSTALL_DIR=str(root / "python"), PIP_CACHE_DIR=str(root / "cache/pip"),
                 UV_LINK_MODE="copy", TMP=str(root/"cache/tmp"), TEMP=str(root/"cache/tmp"))
    (root/"cache/tmp").mkdir(parents=True,exist_ok=True)
    clean.update(env or {})
    check_cancelled()
    with log.open("ab") as errors:
        with subprocess.Popen([str(x) for x in command], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else errors, stderr=errors, env=clean,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            with _process_lock:
                _processes.add(process)
                if _cancel.is_set():process.terminate()
            try:
                try:output,_=process.communicate(timeout=3600)
                except subprocess.TimeoutExpired:
                    process.kill();process.communicate();raise RuntimeError('安装步骤超时，请检查安装日志')
            finally:
                with _process_lock:_processes.discard(process)
    check_cancelled()
    if process.returncode:
        raise RuntimeError(f"执行失败：{Path(str(command[0])).name}（退出码 {process.returncode}）。{failure_details(log)}")
    return output if capture else None


def ensure_runtime(root, device, offline=None):
    """兼容模型共用固定版本环境；绝不复制带原机绝对路径的虚拟环境。"""
    flavor = "cpu" if device == "cpu" else "cu128"
    folder = root / "envs" / f"vision-210-5222-v1-{flavor}"
    python = folder / "Scripts/python.exe"
    expected = dict(p.split("==") for p in TORCH + PACKAGES)
    check = ("import importlib.metadata as m; expected=" + repr(expected)
             + "; assert all(m.version(k).split('+')[0]==v for k,v in expected.items()), '依赖版本不匹配'; import torch; print(torch.__version__)")
    candidates = sorted((root/"envs").glob(folder.name+"*"),key=lambda p:p.stat().st_mtime,reverse=True)
    for candidate in candidates:
        python = candidate / "Scripts/python.exe"
        if not (candidate / "ready.json").is_file() or not python.is_file():
            continue
        try:
            _run([python, "-c", check], root)
            return python
        except RuntimeError:
            pass
    # 保留损坏/未完成的环境，新环境使用新目录；旧模型的引用不会被覆盖。
    if folder.exists():
        folder = folder.with_name(folder.name + "-" + uuid.uuid4().hex[:8])
    python = folder / "Scripts/python.exe"
    update(stage="runtime", device=device)
    if offline:
        standalone = offline / "python/python.exe"
        wheels = offline / "wheelhouse"
        if not standalone.is_file() or not wheels.is_dir():
            raise RuntimeError("离线包缺少 Python 或依赖轮子，请重新生成完整资源包")
        # Python 标准环境也放在资源目录；引用它的新虚拟环境在最终路径重建。
        base = root / "python" / ("offline-" + digest(standalone)[:16])
        if not (base / "python.exe").is_file():
            shutil.copytree(offline / "python", base, dirs_exist_ok=True)
        _run([base / "python.exe", "-m", "venv", folder], root)
        (folder/'.flamesense-environment').touch()
        _run([python, "-m", "pip", "install", "--no-compile", "--disable-pip-version-check", "--no-index", "--find-links", wheels, *TORCH, *PACKAGES], root)
    else:
        from .vision.sam3_install import UV_URL, UV_HASH
        uv = root / "tools/uv.exe"
        if not uv.is_file():
            archive = root / "downloads/uv.zip"
            download(UV_URL, archive, UV_HASH)
            with zipfile.ZipFile(archive) as bundle:
                name = next(n for n in bundle.namelist() if Path(n).name == "uv.exe")
                uv.write_bytes(bundle.read(name))
        _run([uv, "venv", "--managed-python", "--python", "3.11", folder], root)
        (folder/'.flamesense-environment').touch()
        pip = [uv, "pip", "install", "--python", python]
        _run([*pip, *TORCH, "--index-url", "https://download.pytorch.org/whl/" + flavor], root)
        _run([*pip, *PACKAGES], root)
    _run([python, "-c", check], root)
    atomic_json(folder / "ready.json", {"device": device, "packages": TORCH + PACKAGES})
    return python


def verify_worker(algorithm, root, directory, python, device):
    """通过真实二进制协议跑一次模型，验证依赖、设备和完整原尺寸掩膜。"""
    worker = Path(__file__).with_name("vision") / ("sam3_worker.py" if algorithm == "sam3" else "local_worker.py")
    args = [python, "-u", worker] + ([directory] if algorithm == "sam3" else [algorithm, directory])
    image = np.zeros((256, 256, 3), dtype=np.uint8)
    image[64:192, 112:144] = [30, 140, 255]
    frame = struct.pack("<IIddH", 256, 256, .5, .5, 5) + b"flame" + image.tobytes()
    # communicate 同时写入一帧和关闭输入，避免空载测试只验证导入、未验证推理。
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.update(FLAMESENSE_INFERENCE_DEVICE=device, PYTHONIOENCODING="utf-8",
               HF_HOME=str(root / "cache/huggingface"), TORCH_HOME=str(root / "cache/torch"),
               FLAMESENSE_MODEL_CACHE=str(root/"cache"))
    log = USER_HOME / "logs/model-install.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as errors:
        with subprocess.Popen([str(a) for a in args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=errors, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            with _process_lock:
                _processes.add(process)
                if _cancel.is_set():process.terminate()
            try:
                response, _ = process.communicate(frame, timeout=300)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise RuntimeError("模型推理测试超时，请检查内存和安装日志")
            finally:
                with _process_lock:_processes.discard(process)
            check_cancelled()
            ready, separator, mask = response.partition(b"\n")
            from .vision.inference_runtime import accept_ready
            if process.returncode or not separator or len(mask) != 256 * 256:
                raise RuntimeError("模型推理测试失败："+failure_details(log))
            accept_ready(process, ready + b"\n")
            actual = process.flamesense_runtime
            if device != "auto" and actual["device"] != device:
                raise RuntimeError("推理设备与所选环境不一致，请检查 GPU 驱动或选择 CPU 安装")
            return actual


def install_model(algorithm, device="auto", *, offline=None, root=None, source=None):
    """先准备候选目录再发布；失败时 current.json 及旧版均保持原样。"""
    if algorithm not in CATALOG:
        raise AppError(422, "未知模型", "unknown_segmenter")
    root = initialize_root(root or resource_root())
    update(algorithm=algorithm,error=None)
    inference_device = device
    if device == "auto":
        from .vision.sam3_install import _torch_index
        device = "cuda" if _torch_index().endswith("cu128") else "cpu"
    if device not in ("cpu", "cuda"):
        raise ValueError("请选择 CPU 或 CUDA")
    spec = CATALOG[algorithm]
    required = 2 * sum(a["bytes"] for a in spec["assets"]) + (4 if device == "cpu" else 9) * 1024**3
    if shutil.disk_usage(root).free < required:
        raise RuntimeError(f"磁盘空间不足，本次安装预计需要 {required / 1024**3:.1f} GiB 空闲空间")
    python = ensure_runtime(root, device, offline)
    previous = managed_model(algorithm,root)
    if algorithm == "sam3":
        from .vision.sam3_install import local_paths
        legacy_source=local_paths()[1]
    else:
        from .vision.local_models import lab_root
        legacy_source=lab_root()
    target = safe_child(root,"models/"+algorithm+"/"+uuid.uuid4().hex)
    target.mkdir(parents=True)
    total = sum(a["bytes"] for a in spec["assets"])
    completed = 0
    started = monotonic()
    update(stage="model", total_bytes=total, device=device)
    for asset in spec["assets"]:
        check_cancelled()
        relative = asset["path"]
        destination = safe_child(target, relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        update(file=relative)
        if source:
            original = safe_child(source, relative)
        elif offline:
            original = safe_child(offline / "assets", relative)
        else:
            reusable = safe_child(previous[0] if previous else legacy_source,relative)
            original = safe_child(root,"downloads/"+algorithm+"/"+relative)
            def progress(done, _total):
                check_cancelled()
                update(downloaded_bytes=completed+done,
                       speed_bytes_s=(completed+done) / max(.1, monotonic()-started))
            if reusable and reusable.is_file() and digest(reusable)==asset["sha256"]:
                original=reusable
            else:
                download(asset["url"], original, asset["sha256"], size=asset["bytes"], progress=progress)
        if not original.is_file() or digest(original) != asset["sha256"]:
            raise RuntimeError(f"模型文件校验失败：{relative}")
        shutil.copyfile(original, destination)
        completed += asset["bytes"]
        update(downloaded_bytes=completed)
    update(stage="verify")
    runtime = verify_worker(algorithm, root, target, python, inference_device)
    check_cancelled()
    pointer = target.parent / "current.json"
    atomic_json(pointer, dict(algorithm=algorithm, directory=target.relative_to(root).as_posix(),
        python=python.relative_to(root).as_posix(), runtime=runtime, manifest_schema=1))
    # 完成后删除该模型的下载副本；修复优先复用当前版本，未完成时保留 .part。
    downloads=safe_child(root,"downloads/"+algorithm)
    if downloads.is_dir():shutil.rmtree(downloads)
    update(file=None, downloaded_bytes=total, total_bytes=total)
    return runtime


def begin_install(algorithm, device="auto"):
    if algorithm not in CATALOG:
        raise AppError(422, "未知模型", "unknown_segmenter")
    if os.name != "nt" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise AppError(409, "当前支持 Windows x64", "model_install_unsupported")
    return start_job(lambda: install_model(algorithm, device), algorithm=algorithm, action="install")


def begin_test(algorithm):
    if algorithm not in CATALOG:
        raise AppError(422,"未知模型","unknown_segmenter")
    def action():
        managed = managed_model(algorithm)
        if managed:
            directory,python = managed
        elif algorithm == "sam3":
            from .vision.sam3_install import local_paths
            python,directory = local_paths()
        else:
            from .vision.local_models import lab_root,python_path
            directory=lab_root();python=python_path(directory)
        for asset in CATALOG[algorithm]['assets']:
            file=safe_child(directory,asset['path'])
            if not file.is_file() or digest(file)!=asset['sha256']:
                raise RuntimeError('模型文件校验失败：'+asset['path'])
        from .vision.inference_runtime import requested_device
        update(stage="verify")
        runtime=verify_worker(algorithm,resource_root(),directory,python,requested_device())
        update(device=runtime['device'],precision=runtime['precision'])
    return start_job(action,algorithm=algorithm,action="test")


def unpack_offline(archive, target):
    """只接受固定清单中的模型文件，限制解压尺寸并拒绝符号链接和重复路径。"""
    with zipfile.ZipFile(archive) as bundle:
        if bundle.getinfo("manifest.json").file_size > 1024**2:
            raise ValueError("离线清单过大")
        manifest = json.loads(bundle.read("manifest.json"))
        if manifest.get("format") != "flamesense-model-pack-v1" or manifest.get("algorithm") not in CATALOG:
            raise ValueError("不是受支持的 FlameSense 模型资源包")
        allowed = manifest.get("files", {})
        names = set()
        normalized = set()
        total = 0
        for item in bundle.infolist():
            if item.is_dir():
                continue
            name = item.filename
            path = safe_child(target, name)
            canonical = path.relative_to(target.resolve()).as_posix().casefold()
            if canonical in normalized or (item.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("离线包包含重复或链接文件")
            normalized.add(canonical)
            names.add(name)
            total += item.file_size
            if total > 15 * 1024**3:
                raise ValueError("离线包解压体积超过限制")
            if name != "manifest.json" and (name not in allowed or not name.startswith(("assets/", "wheelhouse/", "python/"))):
                raise ValueError("离线包包含未声明文件")
            if shutil.disk_usage(target).free < item.file_size + 512 * 1024**2:
                raise ValueError("磁盘空间不足以导入离线包")
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(item) as source, path.open("wb") as dest:
                shutil.copyfileobj(source, dest, length=1024*1024)
            if name != "manifest.json" and digest(path) != allowed[name]:
                raise ValueError(f"离线文件校验失败：{name}")
        if set(allowed) != names - {"manifest.json"}:
            raise ValueError("离线包缺少文件")
    return manifest


def begin_offline(path):
    archive = Path(path).expanduser().resolve()
    if not archive.is_file() or archive.suffix.lower() != ".zip":
        raise AppError(422, "请选择 ZIP 格式的离线资源包", "invalid_offline_pack")
    def action():
        root = initialize_root(resource_root())
        target = root / "downloads" / ("offline-" + uuid.uuid4().hex)
        target.mkdir()
        try:
            update(stage="importing")
            manifest = unpack_offline(archive, target)
            update(algorithm=manifest["algorithm"])
            install_model(manifest["algorithm"], manifest["device"], offline=target, root=root)
        finally:
            shutil.rmtree(target)
    return start_job(action, action="offline-import")
