import { useCallback, useEffect, useState } from "react";
import type { ImportResponse, MediaAsset } from "../../../types";
import type { MediaMenuTarget } from "../../MediaContextMenu";
import type { SettingsTab } from "../../SystemSettings";

export type GroupPrompt = { kind: "group" } | { kind: "condition"; groupId: string };

// 工作区弹窗状态：集中管理设置、导入、右键菜单、批量操作和媒体单项操作。
export function useWorkspaceDialogs(pausePlayback: () => void) {
  // 每种交互分别保存状态而不是共用一个“当前弹窗”字段，便于不同操作携带各自数据，
  // 例如重关联需要目标媒体，批量分配则需要一组媒体 ID。
  const [settingsTab, setSettingsTab] = useState<SettingsTab | null>(null);
  const [importReport, setImportReport] = useState<ImportResponse | null>(null);
  const [videoPickerOpen, setVideoPickerOpen] = useState(false);
  const [menuTarget, setMenuTarget] = useState<MediaMenuTarget | null>(null);
  const [batchAssignIds, setBatchAssignIds] = useState<string[] | null>(null);
  const [batchRemoval, setBatchRemoval] = useState<MediaAsset[] | null>(null);
  const [mediaDialog, setMediaDialog] = useState<{ id: string; action: "assign" | "rename" | "remove" } | null>(null);
  const [relinkTarget, setRelinkTarget] = useState<MediaAsset | null>(null);
  const [prompt, setPrompt] = useState<GroupPrompt | null>(null);

  const openImport = useCallback(() => setVideoPickerOpen(true), []);
  const openMenu = useCallback((asset: MediaAsset, x: number, y: number, trigger: HTMLElement) => {
    setMenuTarget({ id: asset.id, x, y, trigger });
  }, []);
  const closeMenu = useCallback(() => setMenuTarget(null), []);
  const openGroupPrompt = () => setPrompt({ kind: "group" });

  const openSettings = (tab: SettingsTab = "project") => {
    // 设置面板会覆盖工作区交互；打开前停止播放并收起媒体菜单，避免焦点落在背景界面。
    pausePlayback();
    closeMenu();
    setSettingsTab(tab);
  };

  // Electron 菜单通过预加载桥接层通知渲染进程；网页模式没有 flameShell 时不注册监听。
  // onAction 返回的清理函数由 effect 用于卸载/依赖变化时取消订阅。
  useEffect(() => window.flameShell?.onAction(action => {
    if (action === "import-media") openImport();
    if (action === "open-diagnostics") {
      pausePlayback();
      setSettingsTab("diagnostics");
    }
  }), [openImport, pausePlayback]);

  return {
    settingsTab, openSettings, closeSettings: () => setSettingsTab(null),
    media: {
      importReport, videoPickerOpen, menuTarget, batchAssignIds, batchRemoval, mediaDialog, relinkTarget, prompt,
      openImport, openMenu, closeMenu, openGroupPrompt, setPrompt, setBatchAssignIds, setBatchRemoval,
      setMediaDialog, setRelinkTarget, setImportReport, setVideoPickerOpen,
    },
  };
}

export type MediaDialogs = ReturnType<typeof useWorkspaceDialogs>["media"];
