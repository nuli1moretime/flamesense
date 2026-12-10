"""Optional resource budgets for the local analysis backend."""

import ctypes
from ctypes import wintypes
import os
import sys

_analysis_job = None


def configured_percent(name: str) -> int | None:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    try:
        percent = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} 必须为 1 到 100 的整数") from exc
    if not 1 <= percent <= 100:
        raise ValueError(f"{name} 必须为 1 到 100 的整数")
    return percent


def apply_analysis_cpu_limit(percent: int) -> None:
    """Set a Windows job CPU limit that also applies to future child processes."""
    global _analysis_job
    if sys.platform != "win32" or _analysis_job is not None:
        return

    class CpuRate(ctypes.Structure):
        _fields_ = [("flags", wintypes.DWORD), ("rate", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    kernel.GetCurrentProcess.argtypes = []
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        # JobObjectCpuRateControlInformation with ENABLE and HARD_CAP.
        limits = CpuRate(0x1 | 0x4, percent * 100)
        if not kernel.SetInformationJobObject(job, 15, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
    except OSError:
        kernel.CloseHandle(job)
        raise
    _analysis_job = job
