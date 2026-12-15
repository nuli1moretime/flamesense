import { useState } from "react";
import { api } from "../../../api";
import type { ExperimentGroup, ImportResponse, MediaAsset, ToastMessage } from "../../../types";
import type { MediaAction } from "../../MediaContextMenu";
import type { GroupPrompt, MediaDialogs } from "./useWorkspaceDialogs";

type Assignment = { groupId?: string | null; conditionId?: string | null };
type ImportDestination = { groupId?: string; conditionId?: string };

// 媒体操作层：统一处理导入、分组、批量分配、删除、重连和重新探测。
export interface MediaActionCallbacks {
  onImport: (paths: string[], options?: ImportDestination) => Promise<ImportResponse>;
  onRefresh: () => Promise<void>;
  onToast: (kind: ToastMessage["kind"], text: string, detail?: string) => void;
  onNewGroup: (name: string) => Promise<void>;
  onNewCondition: (groupId: string, name: string) => Promise<void>;
  onDeleteGroup: (group: ExperimentGroup) => Promise<void>;
  onDeleteCondition: (conditionId: string) => Promise<void>;
  onRename: (mediaId: string, name: string) => Promise<void>;
  onAssign: (mediaId: string, patch: Assignment) => Promise<void>;
  onDeleteMedia: (mediaId: string) => Promise<void>;
  onRelink: (mediaId: string, path: string) => Promise<void>;
  onReprobe: (mediaId: string) => Promise<void>;
}

interface MediaActionOptions {
  callbacks: MediaActionCallbacks;
  dialogs: MediaDialogs;
  mediaById: ReadonlyMap<string, MediaAsset>;
  onOpenMedia: (mediaId: string) => void;
  onShowProperties: () => void;
  onRemoved: (mediaId: string) => void;
  onBatchRemoved: (ids: ReadonlySet<string>) => void;
  onSourceChanged: () => void;
  pausePlayback: () => void;
}

export function useMediaActions({
  callbacks,
  dialogs,
  mediaById,
  onOpenMedia,
  onShowProperties,
  onRemoved,
  onBatchRemoved,
  onSourceChanged,
  pausePlayback,
}: MediaActionOptions) {
  const { onToast } = callbacks;
  const [importing, setImporting] = useState(false);
  const [selectionReset, setSelectionReset] = useState(0);
  const {
    openMenu, openGroupPrompt, setPrompt, setBatchAssignIds, setBatchRemoval, setMediaDialog,
    setRelinkTarget, setImportReport, setVideoPickerOpen,
  } = dialogs;

  const importSelected = async (paths: string[], options?: ImportDestination) => {
    setImporting(true);
    try {
      const report = await callbacks.onImport(paths, options);
      // 只在后端完成导入后关闭选择器并展示报告；导入数量和失败数共同决定通知类型。
      setVideoPickerOpen(false);
      setImportReport(report);
      if (report.imported > 0) {
        onToast("success", `已导入 ${report.imported} 条视频`, report.failed ? `${report.failed} 条失败` : undefined);
      } else if (report.failed > 0) {
        onToast("error", "没有视频被导入", `${report.failed} 条文件读取失败`);
      }
    } finally {
      setImporting(false);
    }
  };

  const deleteGroup = async (group: ExperimentGroup) => {
    if (!window.confirm(`删除实验组“${group.name}”？组内视频会移到“未分配素材”，不会被删除。`)) return;
    try {
      await callbacks.onDeleteGroup(group);
      onToast("success", "实验组已删除");
    } catch (error) {
      onToast("error", "删除失败", (error as Error).message);
    }
  };

  const deleteCondition = async (conditionId: string) => {
    if (!window.confirm("删除该工况？组内视频会保留，但会失去工况归属。")) return;
    try {
      await callbacks.onDeleteCondition(conditionId);
      onToast("success", "工况已删除");
    } catch (error) {
      onToast("error", "删除失败", (error as Error).message);
    }
  };

  const submitGroupPrompt = async (request: GroupPrompt, value: string) => {
    try {
      if (request.kind === "group") await callbacks.onNewGroup(value);
      else await callbacks.onNewCondition(request.groupId, value);
      onToast("success", request.kind === "group" ? "实验组已创建" : "工况已创建");
    } catch (error) {
      onToast("error", "创建失败", (error as Error).message);
      throw error;
    }
  };

  const relinkMedia = async (mediaId: string, path: string) => {
    await callbacks.onRelink(mediaId, path);
    setRelinkTarget(null);
    onToast("success", "文件已重新关联");
    // 重关联改变了视频来源；会话版本递增后，播放器、帧预览和分析缓存会重新对齐。
    onSourceChanged();
  };

  const reprobeMedia = async (asset: MediaAsset) => {
    try {
      await callbacks.onReprobe(asset.id);
      // 重新探测可能更新时长、帧率或尺寸，同样要让媒体源相关状态失效。
      onSourceChanged();
      onToast("success", "元数据已刷新");
    } catch (error) {
      onToast("error", "重新探测失败", (error as Error).message);
    }
  };

  const removeMedia = async (asset: MediaAsset) => {
    await callbacks.onDeleteMedia(asset.id);
    onRemoved(asset.id);
    onToast("success", `已从项目移除“${asset.display_name}”`);
  };

  const resolveAssets = (ids: string[]) => ids
    .map(id => mediaById.get(id))
    .filter((item): item is MediaAsset => item !== undefined);

  const openBatchRemoval = (ids: string[]) => {
    const assets = resolveAssets(ids);
    // 弹窗确认依据的是当前媒体对象；若列表在选择后发生变化，则中止而不对部分旧数据操作。
    if (assets.length !== ids.length) {
      onToast("error", "所选素材已变化，请重新选择");
      return;
    }
    pausePlayback();
    setBatchRemoval(assets);
  };

  const removeBatch = async (ids: string[]) => {
    const result = await api.removeMediaBatch(ids);
    // 后端删除已成功才更新标签和选择状态；后续刷新失败不会把已提交的删除伪装成失败。
    onBatchRemoved(new Set(ids));
    setSelectionReset(value => value + 1);
    // 删除已提交。刷新失败时保留结果，并提示用户重新刷新。
    let refreshFailed = false;
    try {
      await callbacks.onRefresh();
    } catch {
      refreshFailed = true;
    }
    let detail: string | undefined;
    if (refreshFailed) detail = "列表刷新失败，请刷新工作台。";
    else if (result.warnings.length) detail = "部分缓存未完全清理，原视频文件保留。";
    onToast(detail ? "warning" : "success", `已移除 ${result.removed} 个视频`, detail);
  };

  const assignBatch = async (ids: string[], destination: Required<Assignment>) => {
    const result = await api.assignMediaBatch(ids, destination);
    await callbacks.onRefresh();
    setSelectionReset(value => value + 1);
    onToast("success", `已移动 ${result.updated} 个视频`);
  };

  const assignMedia = async (id: string, patch: Assignment) => {
    await callbacks.onAssign(id, patch);
    onToast("success", "素材分组已更新");
  };

  const handleMenuAction = (asset: MediaAsset, action: MediaAction) => {
    if (action === "open" || action === "properties") {
      onOpenMedia(asset.id);
      if (action === "properties") onShowProperties();
    } else if (action === "reveal") {
      void api.reveal(asset.file_path).catch(error => onToast("error", "无法显示文件", error.message));
    } else {
      setMediaDialog({ id: asset.id, action });
    }
  };

  return {
    importing, onOpenMedia, handleMenuAction, importSelected, submitGroupPrompt, removeBatch,
    assignBatch, assignMedia, renameMedia: callbacks.onRename, relinkMedia, removeMedia, reprobeMedia,
    sidebarProps: {
      selectionReset,
      onMenu: openMenu,
      onBatchAssign: setBatchAssignIds,
      onBatchRemove: openBatchRemoval,
      onNewGroup: openGroupPrompt,
      onNewCondition: (groupId: string) => setPrompt({ kind: "condition", groupId }),
      onDeleteGroup: deleteGroup,
      onDeleteCondition: deleteCondition,
    },
  };
}
