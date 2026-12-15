# 文件职责：限制 OpenCV 视频解码的缓冲和线程，并在 Windows 内存紧张时停止视觉任务。
import ctypes
import os
import sys
from time import monotonic

import cv2

from ..errors import AppError

_MIB = 1024 ** 2
_DECODE_THREADS = 2

# OpenCV 的线程池是进程级设置，应在模块载入时完成，避免在处理视频时反复修改。
cv2.setNumThreads(2)


def open_capture(path: str, threads: int = _DECODE_THREADS):
    """优先使用线程数受限的 FFmpeg，保留其他视频后端的兼容性。"""
    if hasattr(cv2, "CAP_PROP_N_THREADS"):
        capture = cv2.VideoCapture(path, cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, threads])
        if capture.isOpened():
            return capture
        capture.release()
    return cv2.VideoCapture(path)


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (name, ctypes.c_uint64) for name in ("total_physical", "available_physical", "total_page",
                                             "available_page", "total_virtual", "available_virtual", "extended")
    ]


class _ProcessMemory(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t) for name in ("peak_working", "working", "peak_paged", "paged",
                                            "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile", "private")
    ]


def _private_memory(handle):
    process = _ProcessMemory()
    process.size = ctypes.sizeof(process)
    measured = ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(handle), ctypes.byref(process), process.size)
    return process.private if measured else 0


def _worker_private_memory(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel.OpenProcess
    open_process.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    open_process.restype = ctypes.c_void_p
    handle = open_process(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return 0
    try:
        return _private_memory(handle)
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def _memory_snapshot():
    if sys.platform != "win32":
        return None
    kernel = ctypes.windll.kernel32
    system = _MemoryStatus()
    system.length = ctypes.sizeof(system)
    if not kernel.GlobalMemoryStatusEx(ctypes.byref(system)):
        return None
    return system.total_physical, system.available_physical, system.available_page, _private_memory(-1)


def _memory_headroom(snapshot, worker_private=0):
    total, available, available_commit, private = snapshot
    reserve = max(512 * _MIB, min(total // 8, 2048 * _MIB))
    budget = max(512 * _MIB, total // 3)
    return min(available - reserve, available_commit - reserve, budget - private - worker_private)


def choose_decode_threads(width: int, height: int, worker_pid: int | None = None) -> int:
    """按任务启动时的余量选择档位，为解码缓冲和视觉算法保留空间。"""
    snapshot = _memory_snapshot()
    if snapshot is None:
        return _DECODE_THREADS
    cores = os.cpu_count() or 2
    # 用源画面估算每个解码线程的额外缓冲，另外给分析临时数组预留空间。
    per_thread = max(32 * _MIB, width * height * 12)
    worker_private = _worker_private_memory(worker_pid) if worker_pid is not None else 0
    headroom = _memory_headroom(snapshot, worker_private) - 768 * _MIB
    return next((n for n in (8, 4, 2) if n <= max(1, cores // 2) and n * per_thread <= headroom), 1)


def reduce_capture_threads(capture, path: str, threads: int, cursor: int):
    """先释放旧缓冲，再以更少线程从下一待解码帧继续。"""
    capture.release()
    capture = open_capture(path, threads)
    if not capture.isOpened() or not capture.set(cv2.CAP_PROP_POS_FRAMES, cursor):
        capture.release()
        raise AppError(503, "内存紧张，降低解码线程后无法恢复原视频位置。", "memory_pressure")
    return capture


class MemoryGuard:
    """定期检查系统物理内存、提交余量和分析进程组的私有内存。"""

    def __init__(self):
        self.next_check = 0.0
        self.worker_pid = None
        self.pressure = False

    def check(self):
        now = monotonic()
        if now < self.next_check:
            return
        self.next_check = now + 0.25
        snapshot = _memory_snapshot()
        if snapshot is None:
            return
        worker_private = _worker_private_memory(self.worker_pid) if self.worker_pid is not None else 0
        headroom = _memory_headroom(snapshot, worker_private)
        if headroom < 512 * _MIB:
            # 先回收空闲模型占用的主存和显存，再决定是否降档或停止任务。
            from ..vision.sam3 import release_idle_sam3
            if release_idle_sam3():
                refreshed = _memory_snapshot()
                if refreshed is not None:
                    headroom = _memory_headroom(refreshed, worker_private)
        if headroom < 0:
            raise AppError(503, "内存不足，已停止视觉任务。可关闭占用内存的程序后重试，或缩小分析区域。", "memory_pressure")
        self.pressure = headroom < 512 * _MIB
        return self.pressure
