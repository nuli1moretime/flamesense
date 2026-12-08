"""公共视频流程基准：不加载分割模型，不写入项目，保存采样像素及亮斑摘要供回归。"""
import argparse
import cProfile
import hashlib
import json
import math
import os
from pathlib import Path
import pstats
import runpy
import sys
import threading
import time
from types import SimpleNamespace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", type=Path, required=True, help="原视频文件")
    parser.add_argument("--config", type=Path, required=True, help="分析记录的 config.json，或纯几何配置 JSON")
    parser.add_argument("--out", type=Path, required=True, help="尚不存在的结果目录，避免覆盖旧基准")
    parser.add_argument("--start", type=float, default=0, help="开始时间，单位秒")
    parser.add_argument("--seconds", type=float, default=10, help="测试区间长度，单位秒")
    parser.add_argument("--reference", type=Path, help="可选的旧版 _bright_regions Python 文件，仅用于开发回归")
    args = parser.parse_args()
    if not all(map(math.isfinite, (args.start, args.seconds))) or args.start < 0 or args.seconds <= 0:
        parser.error("开始时间须非负，区间长度须大于零")
    if not args.video.is_file():
        parser.error("原视频文件不存在")
    payload = json.loads(args.config.read_text(encoding="utf-8-sig"))
    geometry = payload.get("geometry", payload)
    geometry.update(start_s=args.start, end_s=args.start + args.seconds)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    os.environ["FLAMESENSE_HOME"] = str(out / "home")
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "vendor/python"), str(root / "backend")]

    import cv2
    from app.analysis import AnalysisManager, dumps
    from app.task_models import ProcessingOptions
    from app.video_runtime import MemoryGuard
    from app.vision.config import AnalysisConfig

    if args.reference:
        # 显式加载调用者提供的旧版实现；同时恢复逐帧新分配，重现优化前流程。
        from app import analysis
        from app.vision import events
        events._bright_regions = runpy.run_path(str(args.reference))["_bright_regions"]
        original = analysis.open_capture

        class FreshCapture:
            def __init__(self, capture):
                self.capture = capture

            def read(self, *_args):
                return self.capture.read()

            def __getattr__(self, name):
                return getattr(self.capture, name)

        analysis.open_capture = lambda *a, **k: FreshCapture(original(*a, **k))

    config = AnalysisConfig.model_validate(geometry)
    capture = cv2.VideoCapture(str(args.video))
    try:
        if not capture.isOpened():
            parser.error("无法打开原视频")
        fps = capture.get(cv2.CAP_PROP_FPS)
        count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    finally:
        capture.release()
    if fps <= 0:
        parser.error("原视频帧率无效")
    start, stop = round(config.start_s * fps), min(count, math.ceil(config.end_s * fps))
    if start >= stop:
        parser.error("测试区间内没有视频帧")
    row = dict(file_path=str(args.video.resolve()), fps=fps, frame_count=count)
    state = dict(next_index=start, previous=None, dense_until=-1)
    profile = {}
    digest, sample_digest = hashlib.sha256(), hashlib.sha256()
    samples, observations = [], 0
    iterator = AnalysisManager._prepare_frames(
        SimpleNamespace(cancel_event=threading.Event()), row, config, ProcessingOptions(),
        range(start, stop), state, MemoryGuard(), threading.Event(),
        nearest_frame=True, observe_droplets=True, profile=profile)
    timer = cProfile.Profile()
    started = time.perf_counter()
    timer.enable()
    try:
        for batch in iterator:
            if batch.sample is not None:
                samples.append(batch.index)
                sample_digest.update(memoryview(batch.sample))
            for index, blobs in batch.droplets:
                digest.update(dumps([index, [list(blob) for blob in blobs]]).encode())
                observations += len(blobs)
    finally:
        timer.disable()
        iterator.close()
    result = dict(
        wall_seconds=time.perf_counter()-started, profile=profile, samples=samples,
        sample_pixels_sha256=sample_digest.hexdigest(), observations=observations,
        observations_sha256=digest.hexdigest(), start_s=args.start, seconds=args.seconds,
        fps=fps, sample_interval_s=config.sample_interval_s,
        width=config.width, height=config.height)
    (out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    with (out / "profile.txt").open("w", encoding="utf-8") as stream:
        pstats.Stats(timer, stream=stream).sort_stats("cumtime").print_stats(22)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
