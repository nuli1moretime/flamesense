import { useCallback, useEffect, useMemo, useState } from "react";
import { analysisApi } from "../../../analysisApi";
import type { EditMode } from "../../../analysisTypes";
import { useAnalysis } from "../../../hooks/useAnalysis";
import type { MediaAsset } from "../../../types";
import type { MediaActionCallbacks } from "./useMediaActions";
import type { usePlaybackController } from "./usePlaybackController";
import type { ResultTarget } from "../types";
import { matchingPreview, nearestSample } from "../utils/frameMatching";

type TimeWindow = { start: number; end: number };

// 分析工作流编排：连接媒体、可见时间范围、配置、运行记录、帧采样和试跑预览。
export function useAnalysisWorkflow(
  media: MediaAsset | null, sourceVersion: number, target: ResultTarget | null,
  toast: MediaActionCallbacks["onToast"], playback: ReturnType<typeof usePlaybackController>,
) {
  const { pause, seek, playhead } = playback;
  const mediaId = media?.id;
  const [visibleRange, setVisibleRange] = useState<{ mediaId: string; sourceVersion: number; range: TimeWindow } | null>(null);
  // 时间轴缩放范围只属于产生它的媒体和来源版本；切换媒体/重关联后不沿用旧窗口。
  const view = visibleRange && visibleRange.mediaId === mediaId && visibleRange.sourceVersion === sourceVersion
    ? visibleRange.range : null;
  const setView = useCallback((range: TimeWindow) => {
    if (mediaId) setVisibleRange({ mediaId, sourceVersion, range });
  }, [mediaId, sourceVersion]);
  const analysis = useAnalysis(media, toast, view, target);
  const { refreshModel } = analysis;

  useEffect(() => {
    function refresh() { void refreshModel(); }
    window.addEventListener("flame:resources-changed", refresh);
    return () => window.removeEventListener("flame:resources-changed", refresh);
  }, [refreshModel]);

  const fps = media?.fps || 25;
  const previewFrame = matchingPreview(analysis.preview, playhead.time, fps);
  // 来源快照不匹配时，历史帧不能覆盖当前视频；只有试跑的当前帧仍可作为临时预览。
  const sourceMatches = analysis.activeRun?.source_matches !== false;
  const interval = analysis.activeRun?.config.sample_interval_s ?? 0.5;
  const frame = useMemo(() => sourceMatches ? nearestSample(analysis.frames, playhead.time, interval, fps) : null,
    [sourceMatches, analysis.frames, playhead.time, interval, fps]);

  function locate(time: number) {
    // 定位分析采样点时先暂停，避免播放进度立刻覆盖用户选中的时间。
    pause();
    seek(time);
  }

  function setMode(mode: EditMode) {
    pause();
    analysis.setMode(mode);
  }

  function toggleTrial() {
    if (previewFrame) {
      analysis.clearPreview();
    } else {
      pause();
      void analysis.inspect(playhead.time);
    }
  }

  return {
    analysis, fps, sourceMatches, frame, overlayFrame: previewFrame ?? frame, setView, setMode, locate,
    stillImageUrl: mediaId && !playhead.playing && (sourceMatches || previewFrame)
      ? analysisApi.frameUrl(mediaId, playhead.time) : null,
    trial: analysis.config ? {
      pending: analysis.trialPending,
      disabled: analysis.busy,
      status: previewFrame ? (previewFrame.flame.point ? "试跑预览" : "本帧未检出目标") : null,
      onToggle: toggleTrial,
    } : undefined,
  };
}
