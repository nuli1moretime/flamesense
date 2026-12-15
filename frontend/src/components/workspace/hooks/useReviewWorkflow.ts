import { useEffect, useState } from "react";
import type { VideoEvent } from "../../../eventTypes";
import { useEvents } from "../../../hooks/useEvents";
import type { ResultTarget } from "../types";
import { reviewClip } from "../utils/reviewClip";

// 事件复盘编排：加载事件、选择片段、定位播放器并控制复盘数据面板。
export function useReviewWorkflow(
  mediaId: string | null, runId: string | null, target: ResultTarget | null, sourceMatches: boolean,
  reviewing: boolean, enterReview: () => void, pause: () => void, seek: (time: number) => void,
) {
  const request = target?.runId === runId ? target : null;
  const events = useEvents(mediaId, runId, request);
  const [dataOpen, setDataOpen] = useState(false);
  const clip = events.selected ? reviewClip(events.selected) : undefined;
  const start = clip?.start;
  const selectedId = events.selected?.id;

  useEffect(() => {
    if (reviewing && selectedId && start !== undefined) {
      // 进入复盘或切换选中事件时自动暂停并跳到事件片段开头。
      pause();
      seek(start);
    }
  }, [reviewing, selectedId, start, pause, seek]);

  function selectEvent(event: VideoEvent) {
    // 写入操作进行中禁止切换目标，避免界面显示的选择与正在提交的事件不一致。
    if (events.busy) return;
    events.setSelectedId(event.id);
    if (reviewing && event.id === selectedId) {
      pause();
      seek(reviewClip(event).start);
    }
    enterReview();
  }

  function editEventRange(event: VideoEvent, start: number, end: number) {
    selectEvent(event);
    void events.edit(event, { action: "edit", final_start_s: start, final_end_s: end });
  }

  return {
    events, dataOpen, toggleData: () => setDataOpen(value => !value), selectEvent, editEventRange,
    // 仅展示与当前视频来源相符的复盘片段；来源不符或写入忙碌时锁定复核编辑。
    clip: reviewing && sourceMatches ? clip : undefined,
    visibleEvents: reviewing ? events.events.filter(event => event.review_status === "pending" || event.id === events.selectedId) : events.events,
    locked: events.busy || !sourceMatches,
  };
}
