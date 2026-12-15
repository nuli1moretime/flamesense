"""Optional resource budgets for the local analysis backend."""

# 性能运行时负责读取用户偏好，并在 Windows 上为分析进程应用 CPU 配额。
import ctypes
from ctypes import wintypes
import json
import logging
import os
import sys
from time import monotonic

_analysis_job = None
_automatic_cpu = False
_startup_cpu_limit = None
log = logging.getLogger(__name__)


class CpuRate(ctypes.Structure):
    _fields_ = [("flags", wintypes.DWORD), ("rate", wintypes.DWORD)]


def _set_limit(kernel, job, percent):
    limits = CpuRate(0x1 | 0x4, percent * 100)
    if not kernel.SetInformationJobObject(job, 15, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())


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


def _preferences_path():
    from ..config import USER_HOME
    return USER_HOME / "performance.json"


def read_preferences():
    defaults = {"cpu_limit_percent": None, "sam3_double_buffer": True}
    try:
        data = json.loads(_preferences_path().read_text(encoding="utf-8"))
        cpu = data["cpu_limit_percent"]
        buffering = data["sam3_double_buffer"]
        if cpu is not None and (type(cpu) is not int or not 1 <= cpu <= 100):
            raise ValueError("invalid CPU limit")
        if type(buffering) is not bool:
            raise ValueError("invalid double-buffer setting")
        return {"cpu_limit_percent": cpu, "sam3_double_buffer": buffering}
    except FileNotFoundError:
        return defaults
    except (OSError, ValueError, TypeError, KeyError):
        log.warning("无法读取性能设置，已使用默认值", exc_info=True)
        return defaults


def save_preferences(cpu_limit_percent, sam3_double_buffer):
    from ..resource_paths import atomic_json
    atomic_json(_preferences_path(), {"cpu_limit_percent": cpu_limit_percent,
                                      "sam3_double_buffer": sam3_double_buffer})


def sam3_double_buffer_enabled():
    override = os.environ.get("FLAMESENSE_SAM3_DOUBLE_BUFFER")
    return override != "0" if override is not None else read_preferences()["sam3_double_buffer"]


def preferences_status():
    saved = read_preferences()
    cpu_override = bool(os.environ.get("FLAMESENSE_CPU_LIMIT_PERCENT", "").strip())
    gpu_override = os.environ.get("FLAMESENSE_SAM3_DOUBLE_BUFFER") is not None
    return {
        **saved,
        "cpu_override": cpu_override,
        "gpu_override": gpu_override,
        "cpu_supported": sys.platform == "win32",
        "cpu_limit_active": _analysis_job is not None,
        "active_cpu_limit_percent": _startup_cpu_limit,
        "cpu_restart_required": (sys.platform == "win32" and not cpu_override
                                 and saved["cpu_limit_percent"] != _startup_cpu_limit),
        "effective_sam3_double_buffer": sam3_double_buffer_enabled() if gpu_override else saved["sam3_double_buffer"],
    }


def apply_analysis_cpu_limit(percent: int, *, automatic=False) -> None:
    """Set a Windows job CPU limit that also applies to future child processes."""
    global _analysis_job, _automatic_cpu, _startup_cpu_limit
    if sys.platform != "win32" or _analysis_job is not None:
        return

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
        _set_limit(kernel, job, percent)
        if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
    except OSError:
        kernel.CloseHandle(job)
        raise
    _analysis_job = (kernel, job)
    _automatic_cpu = automatic
    _startup_cpu_limit = None if automatic else percent


def _cpu_times():
    times = [wintypes.FILETIME() for _ in range(3)]
    if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(value) for value in times)):
        raise ctypes.WinError()
    idle, kernel, user = [value.dwLowDateTime | (value.dwHighDateTime << 32) for value in times]
    return idle, kernel + user


class AnalysisCpuBudget:
    """Adjust the analysis job using sustained whole-system load."""

    def __init__(self):
        self.active = _automatic_cpu
        self.percent = 100
        self.previous = None
        self.next_check = 0.0
        self.streak = 0
        self.changes = []

    def update(self):
        now = monotonic()
        if not self.active or now < self.next_check:
            return
        self.next_check = now + .5
        try:
            current = _cpu_times()
            previous, self.previous = self.previous, current
            if previous is None or current[1] <= previous[1]:
                return
            load = 100 * (1 - (current[0] - previous[0]) / (current[1] - previous[1]))
            if load >= 92:
                self.streak = max(self.streak, 0) + 1
            elif load <= 80:
                self.streak = min(self.streak, 0) - 1
            else:
                self.streak = 0
            target = self.percent
            if self.streak >= 2:
                target = max(75, self.percent - (10 if load >= 96 else 5))
            elif self.streak <= -6:
                target = min(100, self.percent + 5)
            if target != self.percent:
                _set_limit(*_analysis_job, target)
                self.percent = target
                self.changes.append(target)
                self.streak = 0
        except OSError:
            log.warning("CPU 自动调节失败", exc_info=True)
            self.restore()
            self.active = False

    def restore(self):
        if self.percent < 100:
            try:
                _set_limit(*_analysis_job, 100)
                self.percent = 100
            except OSError:
                log.warning("恢复空闲 CPU 配额失败", exc_info=True)
