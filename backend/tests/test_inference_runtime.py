"""CPU 设备分流、安装渠道及工作进程元数据的回归，不导入大型模型。"""
from types import SimpleNamespace
from io import BytesIO
import pytest

from app.vision import inference_runtime as runtime, sam3_install, sam3
from app.errors import AppError


def fake_torch(cuda):
    calls = []
    return SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: cuda),
                           set_num_threads=lambda n: calls.append(("threads", n)),
                           set_num_interop_threads=lambda n: calls.append(("interop", n)),
                           get_num_threads=lambda: 4), calls


@pytest.mark.parametrize("gpu,expected", [(True, "cuda"), (False, "cpu")])
def test_auto_selects_available_device_without_replacing_model(monkeypatch, gpu, expected):
    monkeypatch.delenv("FLAMESENSE_INFERENCE_DEVICE", raising=False)
    monkeypatch.delenv("FLAMESENSE_INFERENCE_THREADS", raising=False)
    monkeypatch.setattr(runtime.os, "cpu_count", lambda: 8)
    torch, calls = fake_torch(gpu)
    assert runtime.configure_device(torch) == expected
    assert calls == ([("threads", 4), ("interop", 1)] if not gpu else [])


def test_forced_cpu_does_not_query_cuda(monkeypatch):
    monkeypatch.setenv("FLAMESENSE_INFERENCE_DEVICE", "cpu")
    monkeypatch.setenv("FLAMESENSE_INFERENCE_THREADS", "1")
    torch, calls = fake_torch(True)
    torch.cuda.is_available = lambda: pytest.fail("CPU 模式不应初始化 CUDA")
    assert runtime.configure_device(torch) == "cpu"
    assert calls == [("threads", 1), ("interop", 1)]


def test_explicit_cuda_error_and_invalid_cpu_threads(monkeypatch):
    torch, _ = fake_torch(False)
    monkeypatch.setenv("FLAMESENSE_INFERENCE_DEVICE", "cuda")
    with pytest.raises(RuntimeError, match="没有可用"):
        runtime.configure_device(torch)
    monkeypatch.setenv("FLAMESENSE_INFERENCE_DEVICE", "cpu")
    for value in ("0", "-1", "many", "999999"):
        monkeypatch.setenv("FLAMESENSE_INFERENCE_THREADS", value)
        with pytest.raises(ValueError):
            runtime.configure_device(torch)


@pytest.mark.parametrize("gpu", [False, True])
def test_install_chooses_cpu_or_cuda_wheels(monkeypatch, gpu):
    monkeypatch.delenv("FLAMESENSE_INFERENCE_DEVICE", raising=False)
    monkeypatch.setattr(sam3_install.shutil, "which", lambda _: "nvidia-smi" if gpu else None)
    monkeypatch.setattr(sam3_install.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=b"GPU\n"))
    assert sam3_install._torch_index().endswith("/cu128" if gpu else "/cpu")


def test_broken_driver_probe_and_forced_cpu_install(monkeypatch):
    monkeypatch.setattr(sam3_install.shutil, "which", lambda _: "nvidia-smi")
    monkeypatch.setattr(sam3_install.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout=b""))
    monkeypatch.delenv("FLAMESENSE_INFERENCE_DEVICE", raising=False)
    assert sam3_install._torch_index().endswith("/cpu")
    monkeypatch.setenv("FLAMESENSE_INFERENCE_DEVICE", "cpu")
    monkeypatch.setattr(sam3_install.subprocess, "run", lambda *a, **k: pytest.fail("CPU 安装不探测 GPU"))
    assert sam3_install._torch_index().endswith("/cpu")


def test_handshake_does_not_consume_mask_bytes():
    process = SimpleNamespace(stdout=BytesIO(b"ready cpu float32\n\x00\x01"))
    runtime.accept_ready(process, process.stdout.readline())
    assert process.stdout.read() == b"\x00\x01"
    assert process.flamesense_runtime == {"device": "cpu", "precision": "float32"}
    with pytest.raises(RuntimeError):
        runtime.accept_ready(process, b"Traceback\n")


def test_selected_sam3_never_silently_becomes_opencv(monkeypatch):
    monkeypatch.setattr(sam3, "selected", lambda: "sam3")
    monkeypatch.setattr(sam3, "available", lambda: False)
    with pytest.raises(AppError, match="模型或运行环境缺失"):
        sam3.configured_segmenter()


def test_sam3_uses_same_external_model_root(tmp_path, monkeypatch):
    from app.vision import local_models
    monkeypatch.setattr(local_models, "lab_root", lambda: tmp_path)
    monkeypatch.setattr(sam3_install, "ROOT", tmp_path / "not-installed")
    monkeypatch.delenv("FLAMESENSE_SAM3_PYTHON", raising=False)
    monkeypatch.delenv("FLAMESENSE_SAM3_MODEL", raising=False)
    python, model = sam3_install.local_paths()
    assert python == tmp_path / ".venv-sam3/Scripts/python.exe"
    assert model == tmp_path / "models/sam3"


def test_cpu_memory_guard_reserves_system_memory(monkeypatch):
    gib = 1024**3
    available = 5 * gib
    def snapshot(pointer):
        pointer._obj.total = 16 * gib
        pointer._obj.available = available
        pointer._obj.available_page = available
        return 1
    monkeypatch.setattr(runtime.sys, "platform", "win32")
    monkeypatch.setattr(runtime.ctypes, "windll", SimpleNamespace(
        kernel32=SimpleNamespace(GlobalMemoryStatusEx=snapshot)), raising=False)
    runtime.ensure_cpu_memory(gib)
    with pytest.raises(RuntimeError, match="内存不足"):
        runtime.ensure_cpu_memory(4 * gib)
    available = gib
    with pytest.raises(RuntimeError, match="内存不足"):
        runtime.ensure_cpu_memory()


def test_cpu_runtime_survives_worker_reuse(worker_factory, monkeypatch):
    # 使用已验证的进程缓存夹具，切换设备时不可复用另一设备上的模型。
    create, starts = worker_factory
    monkeypatch.setenv("FLAMESENSE_INFERENCE_DEVICE", "cpu")
    first = create()
    first.load()
    starts[0].flamesense_runtime = {"device": "cpu", "precision": "float32"}
    first.close(reuse=True)
    second = create()
    second.load()
    assert second.runtime_status()["device"] == "cpu"
    second.close(reuse=True)
    monkeypatch.setenv("FLAMESENSE_INFERENCE_DEVICE", "cuda")
    third = create()
    third.load()
    assert len(starts) == 2 and starts[0].closed.is_set()
    third.close()


# pytest 只会自动发现 conftest 中的夹具，这里显式复用生命周期测试的夹具。
from test_sam3_lifecycle import worker_factory
