"""独立加载 SAM 3，每次处理一个 BGR 裁剪并返回原尺寸掩膜。

CPU 使用 FP32；保留 CUDA 原有的 BF16 策略，不改提示词、输入及阈值。
"""
import struct
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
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
from app.runtime.performance import configured_percent
from app.vision.inference_runtime import configure_device, ensure_cpu_memory


def segment_mask(model, processor, inputs, sizes, threshold, mask_threshold):
    outputs = model(**inputs)
    if inputs["pixel_values"].is_cuda:
        # 同一评分、插值和阈值，只处理通过评分的掩膜，并避免创建原尺寸的 int64 实例掩膜。
        scores = outputs.pred_logits.sigmoid()
        if outputs.presence_logits is not None:
            scores = scores * outputs.presence_logits.sigmoid()
        masks = outputs.pred_masks[0][scores[0] > threshold].sigmoid()
        if not len(masks):
            return None
        height, width = sizes[0]
        # 限制插值暂存；低置信度阈值也可能保留大量实例。
        bytes_per_mask = height * width * (masks.element_size() + 1)
        chunk_size = max(1, (96 * 1024**2) // bytes_per_mask)
        combined = torch.zeros((height, width), dtype=torch.bool, device=masks.device)
        for chunk in masks.split(chunk_size):
            resized = torch.nn.functional.interpolate(
                chunk.unsqueeze(0), size=(height, width), mode="bilinear", align_corners=False
            ).squeeze(0)
            combined |= (resized > mask_threshold).any(dim=0)
        return combined
    result = processor.post_process_instance_segmentation(
        outputs, threshold=threshold, mask_threshold=mask_threshold, target_sizes=sizes
    )[0]
    masks = result["masks"]
    return masks.bool().any(dim=0) if len(masks) else None


@torch.inference_mode()
def main():
    device = configure_device(torch)
    dtype = torch.bfloat16 if device == "cuda" and torch.cuda.is_bf16_supported() else torch.float32
    checkpoint = sys.argv[1]
    weights_bytes = (Path(checkpoint) / "model.safetensors").stat().st_size
    # CUDA 模型加载时也会在主存暂存权重。
    ensure_cpu_memory(int(weights_bytes * 1.25) + 1024**3 if device == "cpu" else weights_bytes + 512 * 1024**2)
    processor = Sam3Processor.from_pretrained(checkpoint, local_files_only=True)
    model = Sam3Model.from_pretrained(checkpoint, local_files_only=True,
                                      use_safetensors=True, dtype=dtype).to(device).eval()

    @lru_cache(maxsize=4)
    def encode_prompt(prompt):
        tokens = processor(text=prompt, return_tensors="pt").to(device)
        attention = tokens.get("attention_mask")
        return model.get_text_features(**tokens, return_dict=True), attention

    gpu_limit = configured_percent("FLAMESENSE_SAM3_GPU_DUTY_PERCENT") if device == "cuda" else None
    if gpu_limit is not None:
        gpu_start = torch.cuda.Event(enable_timing=True)
        gpu_end = torch.cuda.Event(enable_timing=True)
        next_frame_at = 0.0
        print(f"SAM 3 CUDA 帧间节流目标：{gpu_limit}%", file=sys.stderr)
    output.write(f"ready {device} {str(dtype).removeprefix('torch.')}\n".encode("ascii"))
    output.flush()
    source = sys.stdin.buffer

    def prepare(header):
        height, width = struct.unpack("<II", header)
        threshold, mask_threshold, prompt_size = struct.unpack("<ddH", source.read(18))
        prompt = source.read(prompt_size).decode("utf-8")
        pixels = source.read(height * width * 3)
        image = Image.fromarray(np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)[:, :, ::-1])
        ensure_cpu_memory(1024**3 if device == "cpu" else max(128 * 1024**2, 12 * height * width))
        inputs = processor(images=image, return_tensors="pt") if device == "cuda" else processor(
            images=image, text=prompt, return_tensors="pt"
        )
        sizes = inputs.pop("original_sizes").tolist()
        return inputs, sizes, prompt, threshold, mask_threshold

    def infer(prepared):
        nonlocal next_frame_at
        inputs, sizes, prompt, threshold, mask_threshold = prepared
        if gpu_limit is not None:
            wait = next_frame_at - perf_counter()
            if wait > 0:
                sleep(wait)
            frame_started = perf_counter()
            gpu_start.record()
        inputs = {name: tensor.to(device=device, dtype=dtype if tensor.is_floating_point() else tensor.dtype)
                  for name, tensor in inputs.items()}
        if device == "cuda":
            inputs["text_embeds"], inputs["attention_mask"] = encode_prompt(prompt)
        try:
            combined = segment_mask(model, processor, inputs, sizes, threshold, mask_threshold)
        except torch.OutOfMemoryError:
            if device != "cuda":
                raise
            retry = True
        else:
            retry = False
        if retry:
            # 等失败调用栈释放引用后清理缓存，用相同输入重试一次。
            torch.cuda.empty_cache()
            combined = segment_mask(model, processor, inputs, sizes, threshold, mask_threshold)
        if gpu_limit is not None:
            gpu_end.record()
        mask = combined.cpu().numpy() if combined is not None else np.zeros(tuple(sizes[0]), dtype=bool)
        if gpu_limit is not None:
            gpu_end.synchronize()
            gpu_seconds = gpu_start.elapsed_time(gpu_end) / 1000
            next_frame_at = frame_started + gpu_seconds * 100 / gpu_limit
        output.write(memoryview(np.packbits(mask)))
        output.flush()

    def prepare_next():
        # torch.inference_mode 是线程局部的。
        with torch.inference_mode():
            return prepare(source.read(8))

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="sam3-preprocess") as reader:
        while header := source.read(8):
            height, width = struct.unpack("<II", header)
            if height:
                infer(prepare(header))
            elif width == 0:
                if device == "cuda":
                    torch.cuda.empty_cache()
            elif width == 2:
                first = prepare_next()
                pending = reader.submit(prepare_next)
                infer(first)
                infer(pending.result())
            else:
                raise ValueError("未知的 SAM 3 推理请求")


if __name__ == "__main__":
    main()
