import { useCallback, useEffect, useMemo, useState } from "react";
import type { MediaAsset, OpenTab } from "../../../types";
import type { ResultTarget } from "../types";

// 媒体标签页会话：维护概览页、打开的媒体标签和当前选中媒体。
// 媒体来源发生变化时通过 sourceVersion 提醒分析和底部面板刷新。
export const OVERVIEW_TAB_ID = "overview";
const OVERVIEW_TAB: OpenTab = { id: OVERVIEW_TAB_ID, kind: "overview", title: "项目概览", closable: false };
const tabId = (mediaId: string) => `media:${mediaId}`;

export function useMediaSession(media: MediaAsset[]) {
  const mediaById = useMemo(() => new Map(media.map(asset => [asset.id, asset])), [media]);
  const [openIds, setOpenIds] = useState<string[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [target, setTarget] = useState<ResultTarget | null>(null);
  const [sourceVersion, setSourceVersion] = useState(0);
  const activeMedia = activeId ? mediaById.get(activeId) ?? null : null;
  const activeTab = activeId ? tabId(activeId) : OVERVIEW_TAB_ID;
  const targetForActiveMedia = target?.mediaId === activeMedia?.id ? target : null;
  const tabs = useMemo(() => {
    const result = [OVERVIEW_TAB];
    for (const id of openIds) {
      const asset = mediaById.get(id);
      if (asset) result.push({ id: tabId(id), kind: "media", mediaId: id, title: asset.display_name, closable: true });
    }
    return result;
  }, [mediaById, openIds]);

  useEffect(() => {
    // 外部刷新可能移除媒体：同时清理失效标签和结果目标，防止当前标签指向不存在的资源。
    setOpenIds(previous => previous.every(id => mediaById.has(id)) ? previous : previous.filter(id => mediaById.has(id)));
    setTarget(previous => previous && !mediaById.has(previous.mediaId) ? null : previous);
  }, [mediaById]);

  function open(mediaId: string, result: ResultTarget | null = null) {
    // 仅允许打开当前项目仍存在的媒体；同一媒体重复打开复用标签，并可附带指定分析/事件结果。
    if (!mediaById.has(mediaId)) return false;
    setOpenIds(previous => previous.includes(mediaId) ? previous : [...previous, mediaId]);
    setActiveId(mediaId);
    setTarget(result);
    return true;
  }

  function activate(tab: string) {
    setActiveId(tabs.find(item => item.id === tab)?.mediaId ?? null);
  }

  const showOverview = useCallback(() => setActiveId(null), []);

  function close(tab: string) {
    const index = tabs.findIndex(item => item.id === tab);
    const id = tabs[index]?.mediaId;
    if (!id) return;
    setOpenIds(previous => previous.filter(openId => openId !== id));
    setTarget(previous => previous?.mediaId === id ? null : previous);
    if (activeId !== id) return;
    // 关闭当前媒体时优先切到它左侧的已开标签；没有可回退的媒体时返回概览。
    const nextId = tabs[index - 1]?.mediaId ?? null;
    setActiveId(nextId);
    return nextId ? "media" : "overview";
  }

  function remove(removed: ReadonlySet<string>) {
    setOpenIds(previous => previous.filter(id => !removed.has(id)));
    setTarget(previous => previous && removed.has(previous.mediaId) ? null : previous);
    if (!activeId || !removed.has(activeId)) return false;
    showOverview();
    return true;
  }

  return {
    mediaById, activeMedia, activeTab, targetForActiveMedia, tabs, sourceVersion,
    activeMissing: activeId !== null && activeMedia === null,
    open, activate, showOverview, close, remove,
    // 资源路径或元数据变动时递增，供播放器和分析流程将旧来源数据视为过期。
    sourceChanged: () => setSourceVersion(value => value + 1),
  };
}

export type MediaSession = ReturnType<typeof useMediaSession>;
