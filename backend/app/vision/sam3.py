"""将本地 SAM 3 工作进程的掩膜转换为 FlameSense 的原图坐标。"""
from dataclasses import dataclass
from pathlib import Path
import os
import queue
import struct
import subprocess
import threading
from time import monotonic, perf_counter

import cv2
import numpy as np

from ..errors import AppError
from ..config import USER_HOME
from ..video_runtime import MemoryGuard
from .blue_flame import BlueFlameRing
from .sam3_install import available, local_paths, selected
from .segmenter import OpenCVSegmenter, Segmentation
from .inference_runtime import requested_device, accept_ready

VERSION = "sam3-flame-1"
IDLE_TIMEOUT_S = 90
BLUE_FLAME_METHOD = "sam3-base-ring-1"
BLUE_FLAME_PROMPT = b"blue flame"
BLUE_FLAME_SCORE = 0.25


@dataclass
class IdleWorker:
    key: tuple
    process: subprocess.Popen
    expires: float
    timer: threading.Timer | None = None


_idle_lock = threading.RLock()
_idle_worker: IdleWorker | None = None


def _close_process(process):
    try:
        with process:
            if process.poll() is None:
                process.kill()
    except OSError:
        # 子进程可在检查与关闭管道之间自行退出。
        if process.poll() is None:
            raise


def release_idle_sam3(expected: IdleWorker | None = None) -> bool:
    """释放空闲的工作进程。定时器只释放它对应的那次缓存。"""
    global _idle_worker
    with _idle_lock:
        worker = _idle_worker
        if worker is None or (expected is not None and expected is not worker):
            return False
        _idle_worker = None
        if worker.timer:
            worker.timer.cancel()
        _close_process(worker.process)
        return True


def _take_idle_worker(key):
    global _idle_worker
    with _idle_lock:
        worker = _idle_worker
        if worker is None:
            return None
        if worker.key != key or worker.process.poll() is not None or monotonic() >= worker.expires:
            release_idle_sam3(worker)
            return None
        _idle_worker = None
        if worker.timer:
            worker.timer.cancel()
        return worker.process


def _keep_idle_worker(key, process, algorithm="sam3") -> bool:
    global _idle_worker
    with _idle_lock:
        if selected() != algorithm:
            return False
        release_idle_sam3()
        worker = IdleWorker(key, process, monotonic() + IDLE_TIMEOUT_S)
        worker.timer = threading.Timer(IDLE_TIMEOUT_S, release_idle_sam3, args=(worker,))
        worker.timer.daemon = True
        worker.timer.start()
        _idle_worker = worker
        return True


def configured_segmenter(version=None):
    from .local_models import PIPELINES, algorithm_for_version, require_available
    algorithm = algorithm_for_version(version) if version is not None else selected()
    if algorithm in PIPELINES:
        from .local_segmenter import LocalModelSegmenter
        require_available(algorithm)
        return LocalModelSegmenter(algorithm)
    if version == VERSION or (version is None and selected() == "sam3"):
        if not available():
            raise AppError(503, "SAM 3 模型或运行环境缺失，请在设置中安装或检查模型目录", "sam3_unavailable")
        python, checkpoint = local_paths()
        return Sam3Segmenter(python.resolve(), checkpoint.resolve())
    return OpenCVSegmenter()


class Sam3Segmenter:
    algorithm = "sam3"
    supports_blue_flame = True
    def __init__(self, python, checkpoint):
        self.python = python
        self.checkpoint = checkpoint
        self.process = None
        self.key = None

    def status(self):
        return {"mode": "sam3_flame", "available": True, "version": VERSION,
                "trained_weights_available": True, "weight_status": "local", **self.runtime_status(),
                "message": "SAM 3", "prompt": "flame", "threshold": 0.5, "mask_threshold": 0.5,
                "supports_blue_flame": self.supports_blue_flame,
                "blue_flame_method": BLUE_FLAME_METHOD}

    def runtime_status(self):
        """加载前报告自动选择；加载后及复用时保留子进程实际设备与精度。"""
        return getattr(self.process, "flamesense_runtime", {"device": requested_device(), "precision": "auto"})

    def load(self):
        try:
            weights = (self.checkpoint / "model.safetensors").stat()
            worker = Path(__file__).with_name("sam3_worker.py")
            runtime = Path(__file__).with_name("inference_runtime.py")
            self.key = (self.python, self.checkpoint, weights.st_mtime_ns, weights.st_size,
                        worker.stat().st_mtime_ns, runtime.stat().st_mtime_ns, requested_device(),
                        os.environ.get("FLAMESENSE_INFERENCE_THREADS"))
            self.process = _take_idle_worker(self.key)
            if self.process is not None:
                return
            env = dict(os.environ)
            env.pop("PYTHONPATH", None)
            env.pop("PYTHONHOME", None)
            env["PYTHONIOENCODING"] = "utf-8"
            log = USER_HOME / "logs/sam3-segmentation.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("ab") as errors:
                self.process = subprocess.Popen(
                    [str(self.python), "-u", str(worker), str(self.checkpoint)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            response = queue.Queue(maxsize=1)
            process = self.process
            def handshake():
                try:
                    response.put(process.stdout.readline())
                except OSError:
                    response.put(b"")
            threading.Thread(target=handshake, daemon=True).start()
            accept_ready(process, response.get(timeout=300))
        except (OSError, RuntimeError, queue.Empty) as exc:
            self.close()
            raise AppError(503, "SAM 3 加载失败，请检查模型、推理环境及可用内存，详情见 sam3-segmentation.log", "sam3_unavailable") from exc

    def close(self, *, reuse: bool = False):
        process, self.process = self.process, None
        if process is None:
            return
        # 失败后的协议状态可能损坏。资源紧张或改用 OpenCV 时立即退出。
        if reuse and self.key is not None and process.poll() is None:
            try:
                low_memory = MemoryGuard().check()
                if not low_memory:
                    process.stdin.write(struct.pack("<II", 0, 0))
                    process.stdin.flush()
                    if _keep_idle_worker(self.key, process, self.algorithm):
                        return
            except (AppError, OSError, RuntimeError):
                pass
        _close_process(process)

    def frame_header(self, height, width, config, prompt):
        return struct.pack("<IIddH", height, width, config.sam3_score_threshold,
                           config.sam3_mask_threshold, len(prompt)) + prompt

    def _read_mask(self, height, width):
        raw = self.process.stdout.read(height * width)
        if len(raw) != height * width:
            raise AppError(503, "SAM 3 未返回完整掩膜，请检查内存、显存和分割日志", "sam3_inference_failed")
        return np.frombuffer(raw, np.uint8).reshape(height, width)

    def _request_mask(self, crop, header):
        self.process.stdin.write(header)
        self.process.stdin.write(crop.tobytes())
        self.process.stdin.flush()
        return self._read_mask(*crop.shape[:2])

    def _infer_masks(self, crop, config, x, y):
        """Run the main flame prompt, then gate a base-ring prompt.

        The colour/geometry screen never sends a blue prompt for ordinary
        frames.  When it finds two compatible blue arcs, the second prompt is
        sent through the same native worker protocol and its mask is measured
        only where it overlaps the arcs.  Thus a missing ring remains None.
        """
        height, width = crop.shape[:2]
        main = self._request_mask(crop, self.frame_header(
            height, width, config, config.sam3_prompt.encode("utf-8")))
        if not config.detect_blue_flame:
            return main, None
        candidate = BlueFlameRing.find(crop, main, config, x, y)
        if candidate is None:
            return main, None
        context = crop[candidate.context_rows, candidate.context_columns]
        height, width = context.shape[:2]
        header = (struct.pack("<IIddH", height, width, BLUE_FLAME_SCORE, .5,
                              len(BLUE_FLAME_PROMPT)) + BLUE_FLAME_PROMPT)
        return main, candidate.width(self._request_mask(context, header))

    def segment(self, frame, config):
        started = perf_counter()
        roi = config.roi
        x, y = int(roi.x), int(roi.y)
        right = min(config.width, int(np.ceil(roi.x + roi.width)))
        bottom = min(config.height, int(np.ceil(roi.y + roi.height)))
        crop = frame[y:bottom, x:right]
        try:
            local, blue_width = self._infer_masks(crop, config, x, y)
        except OSError as exc:
            raise AppError(503, "SAM 3 推理进程退出，请检查内存、显存和分割日志", "sam3_inference_failed") from exc
        mask = np.zeros(frame.shape[:2], np.uint8)
        mask[y:bottom, x:right] = local
        contours, _ = cv2.findContours(local, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        area = cv2.countNonZero(local)
        main_area = area
        main_bottom = None
        if len(contours) > 1:
            # 主焰状态只使用最大连通区域，独立小区域仍保留在原始掩膜和轮廓。
            main = max(contours, key=cv2.contourArea)
            left, top, w, h = cv2.boundingRect(main)
            component = np.zeros((h, w), np.uint8)
            cv2.drawContours(component, [main], 0, 1, cv2.FILLED, offset=(-left, -top))
            component = cv2.bitwise_and(component, local[top:top+h, left:left+w])
            main_area = cv2.countNonZero(component)
            if main_area:
                # 对主焰单独计算下缘，避免脱离的小区域触发跳跃。
                ys, xs = np.nonzero(component)
                gravity = config.gravity
                vertical = ((config.zero_point.x - left - x - xs) * gravity.x
                            + (config.zero_point.y - top - y - ys) * gravity.y)
                main_bottom = float(vertical.min() / np.hypot(gravity.x, gravity.y))
        polygons = []
        for contour in contours:
            simplified = cv2.approxPolyDP(contour, max(0.5, cv2.arcLength(contour, True) * .002), True)
            points = simplified.reshape(-1, 2)
            if len(points) > 200:
                points = points[np.linspace(0, len(points) - 1, 200).astype(int)]
            polygons.append((points + [x, y]).astype(float).tolist())
        return Segmentation(mask, polygons, area, None, (perf_counter() - started) * 1000,
                            main_area_px=main_area, main_bottom_px=main_bottom,
                            blue_flame_width_px=blue_width)
