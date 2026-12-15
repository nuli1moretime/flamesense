from io import BytesIO
import struct
from types import SimpleNamespace

import cv2
import numpy as np

from app.vision.blue_flame import BlueFlameRing
from app.vision.config import AnalysisConfig
from app.vision.sam3 import Sam3Segmenter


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


def test_sam3_mask_transfer_handles_partial_byte():
    segmenter = Sam3Segmenter(None, None)
    mask = np.array([[0, 1, 0], [1, 0, 0], [1, 1, 1]], dtype=np.uint8)
    segmenter.process = SimpleNamespace(stdout=BytesIO(np.packbits(mask).tobytes()))
    assert np.array_equal(segmenter._read_mask(*mask.shape), mask)


def test_double_buffer_keeps_mask_order():
    first = _main_mask()
    second = np.roll(first, 7, axis=1)
    segmenter = Sam3Segmenter(None, None)
    segmenter.process = SimpleNamespace(
        stdin=BytesIO(),
        stdout=BytesIO(np.packbits(first).tobytes() + np.packbits(second).tobytes()),
    )
    config = _config().model_copy(update={"detect_blue_flame": False})
    results = segmenter.segment_pair(_frame(), _frame(), config)
    assert segmenter.process.stdin.getvalue().startswith(struct.pack("<II", 0, 2))
    assert np.array_equal(results[0].mask, first)
    assert np.array_equal(results[1].mask, second)


def test_blue_overlay_extends_display_without_changing_measurement_mask(monkeypatch):
    segmenter = Sam3Segmenter(None, None)
    main = _main_mask()
    cv2.rectangle(main, (70, 245), (130, 266), 0, -1)
    cv2.rectangle(main, (95, 245), (105, 269), 1, -1)
    monkeypatch.setattr(segmenter, "_request_mask", lambda crop, header:
                        np.ones(crop.shape[:2], np.uint8) if header.endswith(b"blue flame") else main)

    result = segmenter.segment(_frame(), _config())
    assert np.array_equal(result.mask, main)
    assert result.blue_flame_width_px > 30
    assert result.blue_contours
    assert result.combined_contours != result.contours
