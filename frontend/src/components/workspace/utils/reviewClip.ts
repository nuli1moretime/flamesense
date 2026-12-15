import type { VideoEvent } from "../../../eventTypes";

// 将事件时间范围扩展为适合回看的一段片段，并保留事件原始起止点供界面标记。
export function reviewClip(event: Pick<VideoEvent, "start_s" | "end_s">) {
  return {
    start: Math.max(0, event.start_s - 1),
    end: event.end_s + 1,
    eventStart: event.start_s,
    eventEnd: event.end_s,
  };
}
