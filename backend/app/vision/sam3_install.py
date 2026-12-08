"""管理用户级分割偏好和可重试的 SAM 3 后台安装。"""
import os
from pathlib import Path
import shutil
import subprocess
import threading

from ..config import USER_HOME
from ..errors import AppError
from .inference_runtime import requested_device

ROOT = USER_HOME / "sam3"
PYTHON = ROOT / "env/Scripts/python.exe"
MODEL = ROOT / "model"
PREFERENCE = USER_HOME / "segmentation.txt"
MODEL_URL = "https://huggingface.co/Biodiversitas/sam3/resolve/main/"
WEIGHT_HASH = "6d06f0a5f84e435071fe6603e61d0b4cc7b40e0d39d487cfd4d67d8cc11cc14a"
UV_URL = "https://releases.astral.sh/github/uv/releases/download/0.11.16/uv-x86_64-pc-windows-msvc.zip"
UV_HASH = "dd9d6d6554bfab265bfa98aa8e8a406c5c3a7b97582f93de1f4d48d9154a0395"
FILES = ("LICENSE", "config.json", "processor_config.json", "special_tokens_map.json",
         "tokenizer_config.json", "tokenizer.json", "vocab.json", "merges.txt", "model.safetensors")
ALGORITHMS = ("opencv", "sam3", "yolov8s_tinysam", "firesegunet", "segformer_b0_flame")
_lock = threading.Lock()
_install = {"stage": "idle", "error": None}


def local_paths():
    # 四个模型共用同一个实验目录发现规则，避免迁移到 D 盘后只丢失 SAM 3。
    from .local_models import lab_root
    from ..resource_paths import managed_model
    managed = managed_model("sam3")
    if managed:
        default_model, default_python = managed
        return (Path(os.environ.get("FLAMESENSE_SAM3_PYTHON", default_python)),
                Path(os.environ.get("FLAMESENSE_SAM3_MODEL", default_model)))
    lab = lab_root()
    if (ROOT / "ready").is_file() and PYTHON.is_file():
        default_python, default_model = PYTHON, MODEL
    else:
        default_python, default_model = lab / ".venv-sam3/Scripts/python.exe", lab / "models/sam3"
    return (Path(os.environ.get("FLAMESENSE_SAM3_PYTHON", default_python)),
            Path(os.environ.get("FLAMESENSE_SAM3_MODEL", default_model)))


def available():
    python, model = local_paths()
    return python.is_file() and all((model / name).is_file() for name in FILES)


def selected():
    if os.environ.get("FLAMESENSE_SEGMENTER") == "opencv":
        return "opencv"
    if PREFERENCE.is_file():
        value = PREFERENCE.read_text(encoding="utf-8").strip()
        if value in ALGORITHMS:
            return value
    return "sam3" if available() else "opencv"


def _status():
    from .local_models import catalog
    models = [{"id": "opencv", "label": "OpenCV 基线", "available": True, "reason": None},
              {"id": "sam3", "label": "SAM 3", "available": available(), "reason": None if available() else "尚未安装"}] + catalog()
    from ..model_deployment import status as deployment_status
    job = deployment_status()
    job = {"install_algorithm": job.get("algorithm"), **{k:v for k,v in job.items() if k != "algorithm"}}
    return {"algorithm": selected(), "sam3_available": available(),
            "override": os.environ.get("FLAMESENSE_SEGMENTER") == "opencv", "models": models,
            **(_install if job['stage'] == 'idle' else job)}


def status():
    with _lock:
        return _status()


def select(algorithm):
    from .local_models import PIPELINES, availability
    if algorithm not in ALGORITHMS:
        raise AppError(422, "未知分割模型", "unknown_segmenter")
    with _lock:
        if os.environ.get("FLAMESENSE_SEGMENTER") == "opencv":
            raise AppError(409, "启动参数已锁定 OpenCV", "segmentation_override")
        if algorithm == "sam3" and not available():
            raise AppError(409, "请先安装 SAM 3", "sam3_unavailable")
        if algorithm in PIPELINES:
            ready, reason = availability(algorithm)
            if not ready:
                raise AppError(409, reason, "local_model_unavailable")
        PREFERENCE.parent.mkdir(parents=True, exist_ok=True)
        pending = PREFERENCE.with_suffix(".tmp")
        pending.write_text(algorithm, encoding="utf-8")
        pending.replace(PREFERENCE)
        return _status()






def _torch_index():
    """未安装 PyTorch 时先探测 NVIDIA 驱动；普通电脑安装纯 CPU 轮子。

驱动探测只决定下载渠道，最终可用设备仍由工作进程的 PyTorch 检测。
用户明确要求 CUDA 时不静默更换，以便暴露部署配置问题。
    """
    requested = requested_device()
    use_cuda = requested == "cuda"
    if requested == "auto":
        executable = shutil.which("nvidia-smi")
        if executable:
            try:
                result = subprocess.run([executable, "--query-gpu=name", "--format=csv,noheader"],
                                        capture_output=True, stdin=subprocess.DEVNULL, timeout=15,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                use_cuda = result.returncode == 0 and bool(result.stdout.strip())
            except (OSError, subprocess.TimeoutExpired):
                use_cuda = False
    return "https://download.pytorch.org/whl/" + ("cu128" if use_cuda else "cpu")




def install():
    from ..model_deployment import begin_install
    if available():
        return status()
    begin_install("sam3")
    return status()
