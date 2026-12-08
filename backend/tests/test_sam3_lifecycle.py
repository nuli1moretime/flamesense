"""验证 SAM 3 进程复用和回收，使用真实的握手及空闲指令格式。"""
from io import BytesIO
from pathlib import Path
import struct
from threading import Event

import numpy as np
import pytest

from app.vision import sam3
from app.vision.config import AnalysisConfig


class Worker:
    def __init__(self, handshake=b"ready\n"):
        self.stdin = BytesIO()
        self.stdout = BytesIO(handshake)
        self.closed = Event()

    def poll(self):
        return 0 if self.closed.is_set() else None

    def kill(self):
        self.closed.set()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stdin.close()
        self.stdout.close()


@pytest.fixture
def worker_factory(tmp_path, monkeypatch):
    starts = []

    def open_process(*args, **kwargs):
        worker = Worker()
        starts.append(worker)
        return worker

    monkeypatch.setattr(sam3.subprocess, "Popen", open_process)
    monkeypatch.setattr(sam3, "selected", lambda: "sam3")
    monkeypatch.setattr(sam3.MemoryGuard, "check", lambda self: False)
    (tmp_path / "model.safetensors").write_bytes(b"test weights")
    try:
        yield lambda: sam3.Sam3Segmenter(Path("python.exe"), tmp_path), starts
    finally:
        sam3.release_idle_sam3()


def test_sam3_hands_off_one_loaded_worker_and_discards_failed_run(worker_factory):
    create, starts = worker_factory
    first = create()
    first.load()
    worker = starts[0]
    first.close(reuse=True)
    assert worker.stdin.getvalue() == b"\0" * 8

    second = create()
    second.load()
    assert second.process is worker and len(starts) == 1
    assert not sam3.release_idle_sam3()
    second.close(reuse=False)
    assert worker.closed.is_set()

    third = create()
    third.load()
    assert len(starts) == 2
    third.close(reuse=True)


def test_sam3_releases_worker_after_idle_deadline(worker_factory, monkeypatch):
    create, starts = worker_factory
    monkeypatch.setattr(sam3, "IDLE_TIMEOUT_S", .02)
    first = create()
    first.load()
    first.close(reuse=True)
    assert starts[0].closed.wait(2)

    second = create()
    second.load()
    assert len(starts) == 2
    second.close()


def test_sam3_does_not_retain_worker_under_memory_pressure(worker_factory, monkeypatch):
    create, starts = worker_factory
    monkeypatch.setattr(sam3.MemoryGuard, "check", lambda self: True)
    segmenter = create()
    segmenter.load()
    segmenter.close(reuse=True)
    assert starts[0].closed.is_set()


def test_sam3_algorithm_switch_releases_idle_worker_and_leaves_active_one(worker_factory, monkeypatch):
    create, starts = worker_factory
    idle = create()
    idle.load()
    idle.close(reuse=True)
    assert sam3.release_idle_sam3() and starts[0].closed.is_set()

    active = create()
    active.load()
    monkeypatch.setattr(sam3, "selected", lambda: "opencv")
    assert not sam3.release_idle_sam3() and not starts[1].closed.is_set()
    active.close(reuse=True)
    assert starts[1].closed.is_set()


def test_sam3_sends_current_prompt_and_thresholds_on_same_worker(worker_factory):
    create, starts = worker_factory
    first = create()
    first.load()
    worker = starts[0]
    worker.stdout = BytesIO(bytes(12))
    frame = np.zeros((2, 3, 3), dtype=np.uint8)
    geometry = AnalysisConfig(width=3, height=2, axis_start={"x": 0, "y": 0},
                              axis_end={"x": 2, "y": 0}, zero_point={"x": 0, "y": 0},
                              roi={"x": 0, "y": 0, "width": 3, "height": 2})
    first.segment(frame, geometry)
    first.close(reuse=True)

    next_run = create()
    next_run.load()
    try:
        prompt = "electric arc"
        next_run.segment(frame, geometry.model_copy(update={"sam3_prompt": prompt,
                         "sam3_score_threshold": .1, "sam3_mask_threshold": .7}))
        pixels = frame.tobytes()
        assert worker.stdin.getvalue() == (struct.pack("<IIddH", 2, 3, .5, .5, 5) + b"flame" + pixels
                                          + bytes(8) + struct.pack("<IIddH", 2, 3, .1, .7, len(prompt))
                                          + prompt.encode() + pixels)
    finally:
        next_run.close()
