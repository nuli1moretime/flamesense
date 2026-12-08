# 文件职责：独立生成火焰分割对照样本、算法中间结果和人工掩膜评估指标。
from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from app.vision.config import AnalysisConfig
from app.vision.segmenter import OpenCVSegmenter


def save_png(path: Path, image: np.ndarray) -> None:
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError(f"无法保存图像：{path}")
    path.write_bytes(data.tobytes())


def grow_edges(hsv: np.ndarray, seed: np.ndarray) -> np.ndarray:
    """保留原掩膜，添加与它相连的暗暖色像素。无种子时返回空掩膜。"""
    if not seed.any():
        return seed.copy()
    hue, saturation, brightness = cv2.split(hsv)
    weak = ((hue <= 45) | (hue >= 170)) & (saturation >= 50) & (brightness >= 55)
    # 限制扩张距离，避免远处反光或暗红背景经细连线并入火焰。
    distance = cv2.distanceTransform((seed == 0).astype(np.uint8), cv2.DIST_L2, 5)
    allowed = (weak & (distance <= 64)) | (seed > 0)
    _, labels = cv2.connectedComponents(allowed.astype(np.uint8), connectivity=8)
    return np.isin(labels, np.unique(labels[seed > 0])).astype(np.uint8)


def compare(prediction: np.ndarray, target: np.ndarray) -> dict:
    """计算可见火焰的面积和向上前锋误差。灰色标签表示不参与评估。"""
    if target.shape != prediction.shape or not np.isin(target, [0, 128, 255]).all():
        raise ValueError("人工掩膜须与裁剪图同尺寸，只能使用 0、128、255")
    pred = (prediction > 0) & (target != 128)
    truth = target == 255
    union = int((pred | truth).sum())
    pred_y, true_y = np.flatnonzero(pred.any(axis=1)), np.flatnonzero(truth.any(axis=1))
    return {
        "iou": float((pred & truth).sum() / union) if union else None,
        "front_error_px": int(pred_y[0]) - int(true_y[0]) if pred_y.size and true_y.size else None,
        "missed_flame": bool(true_y.size and not pred_y.size),
        "false_flame": bool(pred_y.size and not true_y.size),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="原视频火焰掩膜对照")
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--x", type=int, required=True)
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--times", type=float, nargs="+", required=True)
    parser.add_argument("--labels", type=Path, help="同名人工掩膜目录，0 背景、255 火焰、128 不确定")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    blind, results = args.output / "blind", args.output / "results"
    blind.mkdir()
    results.mkdir()
    capture = cv2.VideoCapture(str(args.video))
    if not capture.isOpened():
        raise ValueError(f"无法打开视频：{args.video}")
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        width, height, count = (int(capture.get(key)) for key in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT, cv2.CAP_PROP_FRAME_COUNT))
        center = args.x + (args.width - 1) / 2
        config = AnalysisConfig(width=width, height=height, axis_start={"x": center, "y": height - 1},
                                axis_end={"x": center, "y": 0}, zero_point={"x": center, "y": height - 1},
                                roi={"x": args.x, "y": 0, "width": args.width, "height": height})
        if fps <= 0 or count <= 0:
            raise ValueError("视频帧率或帧数不可用")
        segmenter = OpenCVSegmenter()
        rows = []
        for index in sorted({round(time * fps) for time in args.times}):
            if not 0 <= index < count:
                raise ValueError(f"采样帧超出视频范围：{index}")
            started = perf_counter()
            capture.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = capture.read()
            decode_ms = 1000 * (perf_counter() - started)
            if not ok or frame.shape[:2] != (height, width):
                raise RuntimeError(f"无法读取尺寸一致的源帧：{index}")
            name = f"frame-{index:06d}.png"
            crop = frame[:, args.x:args.x + args.width]
            save_png(blind / name, crop)
            baseline = segmenter.segment(frame, config)
            seed = baseline.mask[:, args.x:args.x + args.width]
            started = perf_counter()
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
            grown = grow_edges(hsv, seed)
            growth_ms = 1000 * (perf_counter() - started)
            h, s, v = cv2.split(hsv)
            threshold = (((h <= config.flame_hue_max) | (h >= 170)) & (s >= config.flame_saturation_min) & (v >= config.flame_value_min)).astype(np.uint8)
            filtered = cv2.morphologyEx(cv2.morphologyEx(threshold, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
            for key, image in (("threshold", threshold), ("morphology", filtered), ("baseline", seed), ("grown", grown)):
                dest = results / key
                dest.mkdir(exist_ok=True)
                save_png(dest / name, image * 255)
            row = {"file": name, "frame": index, "time_s": index / fps, "seek_decode_ms": decode_ms,
                   "baseline_ms": baseline.elapsed_ms, "growth_extra_ms": growth_ms,
                   "baseline_px": int(seed.sum()), "grown_px": int(grown.sum())}
            if args.labels and (label_path := args.labels / name).is_file():
                label = cv2.imdecode(np.fromfile(label_path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
                if label is None:
                    raise ValueError(f"无法读取人工掩膜：{label_path}")
                row["evaluation"] = {"baseline": compare(seed, label), "grown": compare(grown, label)}
            rows.append(row)
        (args.output / "manifest.json").write_text(json.dumps({"video": str(args.video.resolve()), "fps": fps,
            "crop_origin_xy": [args.x, 0], "crop_size": [args.width, height], "config": config.model_dump(),
            "samples": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已完成 {len(rows)} 帧，输出目录：{args.output}")
    finally:
        capture.release()


if __name__ == "__main__":
    main()
