# 文件职责：准备隔离项目、媒体文件和测试客户端。测试写入不指向用户项目。
"""Test harness for the FlameSense backend.

Environment variables must be set before ``app.config`` is imported, so this
module prepares an isolated user home, token and runtime folder first.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PY_TMP = ROOT / ".pytest-tmp"
PY_TMP.mkdir(parents=True, exist_ok=True)

os.environ["FLAMESENSE_HOME"] = str(PY_TMP / "home")
os.environ["FLAMESENSE_RUNTIME_DIR"] = str(PY_TMP / "runtime")
os.environ["FLAMESENSE_TOKEN"] = "test-token"
os.environ["FLAMESENSE_DISABLE_DIALOGS"] = "1"

sys.path.insert(0, str(ROOT / "vendor" / "python"))
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402
from app.state import store  # noqa: E402

HEADERS = {"X-Flame-Token": "test-token"}


@pytest.fixture()
def client():
    store.close()
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers.update(HEADERS)
        yield c
    store.close()


@pytest.fixture()
def project_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "燃烧实验项目"
    folder.mkdir()
    return folder


@pytest.fixture(scope="session")
def synthetic_video(tmp_path_factory) -> Path:
    """A small, real MP4 written by OpenCV (not a fixture stub)."""
    import cv2
    import numpy as np

    folder = tmp_path_factory.mktemp("media")
    path = folder / "synthetic_flame.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, 15.0, (320, 240))
    assert writer.isOpened(), "OpenCV could not open a VideoWriter"
    for i in range(45):
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        frame[:, :] = (30, 28, 26)
        top = 200 - i
        cv2.rectangle(frame, (150, top), (170, 200), (40, 120, 230), -1)
        writer.write(frame)
    writer.release()
    assert path.stat().st_size > 0
    return path


@pytest.fixture(scope="session")
def experiment_video() -> Path:
    """真实录像需要显式指定，默认回归只读取合成素材。"""
    supplied = os.environ.get("FLAMESENSE_TEST_VIDEO")
    if not supplied:
        pytest.skip("set FLAMESENSE_TEST_VIDEO to run the optional real-footage check")
    candidate = Path(supplied).expanduser()
    if not candidate.is_file():
        pytest.fail("FLAMESENSE_TEST_VIDEO does not point to a file")
    return candidate


@pytest.fixture(autouse=True, scope="session")
def _cleanup():
    yield
    shutil.rmtree(PY_TMP / "runtime", ignore_errors=True)
