import { useCallback, useEffect, useRef, useState } from "react";
import type { MediaAsset } from "../../../types";
import type { PlayerHandle, PlayerPreferences } from "../../Player";

// 播放控制层：统一管理播放器引用、播放头、偏好设置、快捷键和定位操作。
export function usePlaybackController(media: MediaAsset | null, sourceVersion: number) {
  const playerRef = useRef<PlayerHandle>(null);
  const [playhead, setPlayhead] = useState({ time: 0, duration: 0, playing: false });
  const [preferences, setPreferences] = useState<PlayerPreferences>({ rate: 1, volume: 1, muted: true });

  const mediaId = media?.id;
  const duration = media?.duration_s;
  useEffect(() => {
    // 切换媒体、时长更新或重新关联文件都会将播放头归零，避免显示上一来源的位置。
    setPlayhead({ time: 0, duration: duration ?? 0, playing: false });
  }, [mediaId, duration, sourceVersion]);

  const updatePreferences = useCallback((patch: Partial<PlayerPreferences>) => {
    setPreferences(previous => ({ ...previous, ...patch }));
  }, []);

  const pause = useCallback(() => playerRef.current?.pause(), []);
  const seek = useCallback((time: number) => {
    playerRef.current?.seek(time);
    setPlayhead(previous => ({ ...previous, time }));
  }, []);

  useEffect(() => {
    if (!mediaId) return;

    const handleKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      // 输入控件、可编辑区域、弹窗和按钮正在处理按键时不截获播放快捷键。
      if (tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable) return;
      if (target?.closest('[role="dialog"]') || (tag === "button" && event.code === "Space")) return;

      if (event.code === "Space") {
        event.preventDefault();
        playerRef.current?.toggle();
      } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        const direction = event.key === "ArrowLeft" ? -1 : 1;
        if (event.shiftKey) playerRef.current?.nudge(direction);
        else playerRef.current?.step(direction);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [mediaId]);

  return { playerRef, playhead, onProgress: setPlayhead, preferences, updatePreferences, pause, seek };
}
