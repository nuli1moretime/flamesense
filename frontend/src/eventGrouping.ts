// 文件职责：按时间相邻性、事件类型和复核状态生成浏览分组。每个候选仍独立复核。
import type { VideoEvent } from "./eventTypes";

/** 归组用于浏览相邻候选，每条仍有独立的判定记录。 */
export function groupEventCandidates(events: VideoEvent[], gapSeconds = 2): VideoEvent[][] {
  // 先复制并排序，避免就地修改调用方传入的事件列表。分组仅用于折叠浏览。
  const groups: VideoEvent[][] = [];
  for (const event of [...events].sort((a,b)=>a.start_s-b.start_s||a.id.localeCompare(b.id))) {
    const last=groups.at(-1), previous=last?.at(-1);
    if(previous&&previous.type===event.type&&previous.review_status===event.review_status&&event.start_s-previous.end_s<=gapSeconds)last!.push(event);
    else groups.push([event]);
  }
  return groups;
}
