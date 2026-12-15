"""分割子进程的设备策略和启动协议；API 进程导入时不加载 PyTorch。

设备变化不改变模型、输入尺寸、阈值或后处理。CPU 固定 FP32，避免
用量化或降低分辨率换取速度。环境变量用于部署和强制 CPU 回归验证。
"""
import os
import sys
import ctypes


def requested_device():
    from ..resource_paths import read_settings
    value = os.environ.get("FLAMESENSE_INFERENCE_DEVICE", read_settings().get("device", "auto")).strip().lower()
    if value not in ("auto", "cpu", "cuda"):
        raise ValueError("FLAMESENSE_INFERENCE_DEVICE 必须是 auto、cpu 或 cuda")
    return value


def configure_device(torch):
    """优先使用可用 CUDA，否则使用 CPU；显式指定 CUDA 失败时报告错误。"""
    requested = requested_device()
    cuda = requested != "cpu" and torch.cuda.is_available()
    if requested == "cuda" and not cuda:
        raise RuntimeError("已指定 CUDA，但当前环境没有可用的 CUDA 设备")
    device = "cuda" if cuda else "cpu"
    if device == "cpu":
        # 留出线程给播放器和系统；单模型、单帧推理避免多任务争抢内存。
        cores = os.cpu_count() or 2
        default = min(8, max(1, cores // 2))
        raw = os.environ.get("FLAMESENSE_INFERENCE_THREADS", str(default))
        try:
            threads = int(raw)
        except ValueError as exc:
            raise ValueError("FLAMESENSE_INFERENCE_THREADS 必须是正整数") from exc
        if not 1 <= threads <= cores:
            raise ValueError(f"CPU 推理线程数必须在 1 至 {cores} 之间")
        torch.set_num_threads(threads)
        torch.set_num_interop_threads(1)
    print(f"分割推理设备：{device}，计算线程：{torch.get_num_threads()}", file=sys.stderr)
    return device


def ensure_cpu_memory(extra_bytes=0):
    """在模型加载或下一帧开始前检查系统余量，不等待内存耗尽再报错。

仅使用标准库，SAM 3 的独立环境不需要为内存检查额外安装 OpenCV。
这是帧间保护，无法约束一次前向传播的瞬时峰值。
    """
    if sys.platform != "win32":
        return
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
            (name, ctypes.c_uint64) for name in ("total", "available", "total_page", "available_page",
                                                "total_virtual", "available_virtual", "extended")]
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return
    reserve = max(512 * 1024**2, min(status.total // 8, 2 * 1024**3))
    required = reserve + extra_bytes
    if min(status.available, status.available_page) < required:
        raise RuntimeError(f"推理所需的系统内存不足：可用 {status.available / 1024**3:.1f} GiB，"
                           f"剩余提交额度 {status.available_page / 1024**3:.1f} GiB，"
                           f"本步骤预计至少需要 {required / 1024**3:.1f} GiB。"
                           "请关闭占用内存的程序，或改用较小的分割模型。")


def accept_ready(process, response):
    """握手只占一行，后续字节全部属于掩膜；保留旧工作进程的兼容性。"""
    if response == b"ready\n":
        process.flamesense_runtime = {"device": "unknown", "precision": "unknown"}
        return
    parts = response.decode("ascii", errors="replace").strip().split()
    if (len(parts) != 3 or parts[0] != "ready" or parts[1] not in ("cpu", "cuda")
            or parts[2] not in ("float32", "bfloat16")):
        raise RuntimeError("分割模型初始化失败，请查看分割日志")
    process.flamesense_runtime = {"device": parts[1], "precision": parts[2]}
