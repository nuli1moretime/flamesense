"""Random access to frames in the original video."""

import cv2

from ..errors import bad_request
from ..media import ProbeError
from ..runtime.video_runtime import open_capture
from .source import source_identity


# 按原视频帧索引解码，供证据和测量共用。
# 读取完成或失败时都释放解码器。
def read_frame(row: dict, frame_index: int):
    if frame_index < 0 or frame_index >= (row["frame_count"] or 0):
        raise bad_request("帧索引超出视频范围", "invalid_frame")
    source_identity(row)
    capture = open_capture(row["file_path"])
    try:
        if not capture.isOpened():
            raise ProbeError("原视频无法解码")
        capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        ok, frame = capture.read()
        if not ok or frame is None:
            raise ProbeError(f"无法解码原视频第 {frame_index} 帧")
        if (frame.shape[1], frame.shape[0]) != (row["width"], row["height"]):
            raise bad_request("视频画面尺寸已变化，请重新探测素材", "geometry_mismatch")
        return frame
    except cv2.error as exc:
        raise ProbeError(f"原视频抽帧失败：{exc}") from exc
    finally:
        capture.release()


# 将秒数映射到合法的原视频帧索引，返回索引和解码图像。
def frame_at_time(row: dict, time_s: float) -> tuple[int, object]:
    fps = row["fps"] or 0
    if fps <= 0 or not row["frame_count"]:
        raise bad_request("原视频缺少有效帧率或帧数", "metadata_required")
    index = min(row["frame_count"] - 1, max(0, round(time_s * fps)))
    return index, read_frame(row, index)
