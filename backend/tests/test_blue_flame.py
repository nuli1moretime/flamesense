import cv2
import numpy as np

from app.vision.blue_flame import BlueFlameRing
from app.vision.config import AnalysisConfig


def _config():
    return AnalysisConfig(
        width=200,
        height=300,
        axis_start={"x": 100, "y": 270},
        axis_end={"x": 100, "y": 20},
        zero_point={"x": 100, "y": 270},
        roi={"x": 0, "y": 0, "width": 200, "height": 300},
        detect_blue_flame=True,
    )


def _frame(two_arcs=True):
    frame = np.zeros((300, 200, 3), dtype=np.uint8)
    # Main flame body (orange, BGR).
    cv2.ellipse(frame, (100, 215), (52, 55), 0, 0, 360, (35, 80, 220), -1)
    # Thin blue arcs at the bottom, separated by the cable centre band.
    cv2.rectangle(frame, (74, 247), (86, 266), (160, 50, 20), -1)
    if two_arcs:
        cv2.rectangle(frame, (114, 247), (126, 266), (160, 50, 20), -1)
    return frame


def _main_mask():
    mask = np.zeros((300, 200), dtype=np.uint8)
    cv2.ellipse(mask, (100, 215), (52, 55), 0, 0, 360, 1, -1)
    return mask


def test_blue_ring_requires_two_lateral_arcs_and_measures_width():
    config = _config()
    candidate = BlueFlameRing.find(_frame(), _main_mask(), config, 0, 0)
    assert candidate is not None

    second_stage = np.zeros((300, 200), dtype=np.uint8)
    cv2.rectangle(second_stage, (74, 247), (86, 266), 1, -1)
    cv2.rectangle(second_stage, (114, 247), (126, 266), 1, -1)
    assert candidate.width(second_stage) is not None
    assert candidate.width(second_stage) > 30


def test_blue_ring_is_nullable_when_one_arc_is_missing():
    assert BlueFlameRing.find(_frame(two_arcs=False), _main_mask(), _config(), 0, 0) is None
