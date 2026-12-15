# 文件职责：模拟内存压力，验证视觉任务在占满系统内存前收到可识别的停止错误。
import pytest

from app.runtime import video_runtime
from app.errors import AppError


@pytest.mark.parametrize("available_mib,commit_mib,private_mib,worker_mib", [
    (400, 8000, 300, 0),
    (5000, 8000, 5500, 0),
    (5000, 1400, 300, 0),
    (5000, 8000, 2000, 3600),
])
def test_memory_pressure_stops_video_job(monkeypatch, available_mib, commit_mib, private_mib, worker_mib):
    mib = 1024 ** 2
    monkeypatch.setattr(video_runtime, "_memory_snapshot",
                        lambda: (16 * 1024 * mib, available_mib * mib, commit_mib * mib, private_mib * mib))
    monkeypatch.setattr(video_runtime, "_worker_private_memory", lambda pid: worker_mib * mib)
    guard = video_runtime.MemoryGuard()
    guard.worker_pid = 7
    with pytest.raises(AppError) as caught:
        guard.check()
    assert caught.value.code == "memory_pressure"


def test_memory_guard_allows_normal_work(monkeypatch):
    mib = 1024 ** 2
    monkeypatch.setattr(video_runtime, "_memory_snapshot", lambda: (16 * 1024 * mib, 5000 * mib, 8000 * mib, 1000 * mib))
    video_runtime.MemoryGuard().check()


@pytest.mark.parametrize("available_mib,expected", [(8000, 8), (3300, 4), (2800, 1)])
def test_decode_thread_tiers(monkeypatch, available_mib, expected):
    mib = 1024 ** 2
    monkeypatch.setattr(video_runtime.os, "cpu_count", lambda: 32)
    monkeypatch.setattr(video_runtime, "_memory_snapshot", lambda: (16384 * mib, available_mib * mib, 8000 * mib, 800 * mib))
    assert video_runtime.choose_decode_threads(2160, 3840) == expected
