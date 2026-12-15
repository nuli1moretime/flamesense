"""隔离验证本地模型 CPU/CUDA 掩膜一致性与逐帧耗时。

仅写入 --out；不切换用户偏好，不创建或修改用户分析记录。
一致性指标不是人工真值精度；速度只代表运行本脚本的电脑和输入。
"""
import argparse
import json
import os
from pathlib import Path
import sys
from time import perf_counter


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[1]
    os.environ["FLAMESENSE_HOME"] = str(out / "home")
    sys.path[:0] = [str(root / "vendor/python"), str(root / "backend")]
    import cv2
    import numpy as np
    from app.runtime.video_runtime import open_capture
    from app.vision.config import AnalysisConfig
    from app.vision.local_segmenter import LocalModelSegmenter
    from app.vision.local_models import PIPELINES

    # 两个真实视频，包含脱离火焰及慢熔滴区间；保留原始帧尺寸。
    video_root = Path.home() / "Desktop/燃烧视频"
    samples = []
    for name, times in [("熔滴.mp4", (9.5, 10.5)), ("m4-2.MP4", (247, 250))]:
        cap = open_capture(str(video_root / name))
        try:
            if not cap.isOpened():
                raise RuntimeError(f"无法打开 {name}")
            fps = cap.get(cv2.CAP_PROP_FPS)
            for seconds in times:
                cap.set(cv2.CAP_PROP_POS_FRAMES, round(seconds * fps))
                ok, image = cap.read()
                if not ok:
                    raise RuntimeError(f"无法读取 {name} {seconds}s")
                h, w = image.shape[:2]
                config = AnalysisConfig(width=w, height=h, axis_start={"x": 0, "y": h-1},
                    axis_end={"x": 0, "y": 0}, zero_point={"x": 0, "y": h-1},
                    roi={"x": 0, "y": 0, "width": w, "height": h})
                samples.append((f"{Path(name).stem}-{seconds}", image, config))
        finally:
            cap.release()
    rows = []
    for algorithm in PIPELINES:
        masks = {}
        row = {"algorithm": algorithm, "devices": {}, "samples": []}
        for device in ("cpu", "cuda"):
            os.environ["FLAMESENSE_INFERENCE_DEVICE"] = device
            segmenter = LocalModelSegmenter(algorithm)
            try:
                start = perf_counter()
                segmenter.load()
                load = perf_counter() - start
                runtime = segmenter.runtime_status()
                assert runtime["device"] == device and runtime["precision"] == "float32", runtime
                times = []
                device_masks = []
                for sample_id, image, config in samples:
                    start = perf_counter()
                    result = segmenter.segment(image, config)
                    elapsed = perf_counter() - start
                    times.append(elapsed)
                    device_masks.append(result.mask > 0)
                    cv2.imencode(".png", result.mask*255)[1].tofile(out / f"{algorithm}-{device}-{sample_id}.png")
                    print(json.dumps(dict(model=algorithm, device=device, sample=sample_id,
                                         seconds=round(elapsed, 3), area=result.area_px)), flush=True)
                masks[device] = device_masks
                row["devices"][device] = dict(load_seconds=load, frame_seconds=times,
                    mean_frame_seconds=sum(times)/len(times), runtime=runtime)
            finally:
                segmenter.close()
        for i, (sample_id, image, _) in enumerate(samples):
            cpu, gpu = masks["cpu"][i], masks["cuda"][i]
            union = np.count_nonzero(cpu | gpu)
            row["samples"].append(dict(id=sample_id, shape=list(image.shape[:2]),
                mask_iou=float(np.count_nonzero(cpu & gpu)/union) if union else 1.0,
                different_pixels=int(np.count_nonzero(cpu != gpu)),
                cpu_area=int(cpu.sum()), cuda_area=int(gpu.sum())))
        rows.append(row)
        (out / "results.json").write_text(json.dumps({"models": rows,
            "comparison": "CPU vs CUDA; not ground-truth accuracy", "production_data_modified": False},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
