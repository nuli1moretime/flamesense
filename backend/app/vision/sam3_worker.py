"""独立加载 SAM 3，每次处理一个 BGR 裁剪并返回原尺寸掩膜。

CPU 使用 FP32；保留 CUDA 原有的 BF16 策略，不改提示词、输入及阈值。
"""
import struct
import sys
from pathlib import Path
from time import perf_counter, sleep

# 标准输出专用于二进制协议，依赖库的日志进入标准错误。
output = sys.stdout.buffer
sys.stdout = sys.stderr
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np
import torch
from PIL import Image
from transformers import Sam3Model, Sam3Processor
from app.performance import configured_percent
from app.vision.inference_runtime import configure_device, ensure_cpu_memory


@torch.inference_mode()
def main():
    device = configure_device(torch)
    dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float32
    checkpoint = sys.argv[1]
    if device == "cpu":
        # 除常驻权重之外为加载暂存和推理留空间，避免普通电脑开始就换页卡死。
        ensure_cpu_memory(int((Path(checkpoint) / "model.safetensors").stat().st_size * 1.25) + 1024**3)
    processor = Sam3Processor.from_pretrained(checkpoint, local_files_only=True)
    model = Sam3Model.from_pretrained(checkpoint, local_files_only=True,
                                      use_safetensors=True, dtype=dtype).to(device).eval()
    gpu_limit = configured_percent("FLAMESENSE_SAM3_GPU_DUTY_PERCENT") if device == "cuda" else None
    if gpu_limit is not None:
        gpu_start = torch.cuda.Event(enable_timing=True)
        gpu_end = torch.cuda.Event(enable_timing=True)
        next_frame_at = 0.0
        print(f"SAM 3 CUDA 帧间节流目标：{gpu_limit}%", file=sys.stderr)
    output.write(f"ready {device} {str(dtype).removeprefix('torch.')}\n".encode("ascii"))
    output.flush()
    source = sys.stdin.buffer
    while header := source.read(8):
        height, width = struct.unpack("<II", header)
        if height == width == 0:
            # 空闲时还给系统未使用的显存，保留模型权重和 CUDA 上下文。
            if device == "cuda":
                torch.cuda.empty_cache()
            continue
        # 每帧携带本次运行的提示词和阈值，使复用进程也采用各素材自己的配置。
        threshold, mask_threshold, prompt_size = struct.unpack("<ddH", source.read(18))
        prompt = source.read(prompt_size).decode("utf-8")
        pixels = source.read(height * width * 3)
        image = Image.fromarray(np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)[:, :, ::-1])
        if device == "cpu":
            ensure_cpu_memory(1024**3)
        inputs = processor(images=image, text=prompt, return_tensors="pt")
        sizes = inputs.pop("original_sizes").tolist()
        if gpu_limit is not None:
            wait = next_frame_at - perf_counter()
            if wait > 0:
                sleep(wait)
            frame_started = perf_counter()
            gpu_start.record()
        inputs = {name: tensor.to(device=device, dtype=dtype if tensor.is_floating_point() else tensor.dtype)
                  for name, tensor in inputs.items()}
        result = processor.post_process_instance_segmentation(
            model(**inputs), threshold=threshold, mask_threshold=mask_threshold, target_sizes=sizes
        )[0]
        masks = result["masks"]
        combined = masks.bool().any(dim=0) if len(masks) else None
        if gpu_limit is not None:
            gpu_end.record()
        mask = combined.cpu().numpy() if combined is not None else np.zeros((height, width), dtype=bool)
        if gpu_limit is not None:
            gpu_end.synchronize()
            gpu_seconds = gpu_start.elapsed_time(gpu_end) / 1000
            next_frame_at = frame_started + gpu_seconds * 100 / gpu_limit
        output.write(mask.astype(np.uint8).tobytes())
        output.flush()


if __name__ == "__main__":
    main()
