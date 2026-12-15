import type { AnalysisFrame } from "../../../analysisTypes";

export function matchingPreview(preview: AnalysisFrame | null, time: number, fps: number) {
  return preview && Math.abs(preview.time_s - time) <= 1 / fps ? preview : null;
}

export function nearestSample(
  frames: AnalysisFrame[],
  time: number,
  sampleInterval: number,
  fps: number,
): AnalysisFrame | null {
  if (!frames.length) return null;

  // 帧按时间排序。先找播放头之后的第一帧，再与它的前一帧比较。
  let left = 0;
  let right = frames.length - 1;
  while (left < right) {
    const middle = Math.floor((left + right) / 2);
    if (frames[middle].time_s < time) left = middle + 1;
    else right = middle;
  }

  const before = frames[Math.max(0, left - 1)];
  const after = frames[left];
  const nearest = Math.abs(before.time_s - time) < Math.abs(after.time_s - time) ? before : after;
  const tolerance = sampleInterval / 2 + 1 / fps;
  return Math.abs(nearest.time_s - time) <= tolerance ? nearest : null;
}
