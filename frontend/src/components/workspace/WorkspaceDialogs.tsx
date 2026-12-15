import { useState, type ComponentProps } from "react";
import type { ExperimentGroup, ImportResponse, MediaAsset } from "../../types";
import { api } from "../../api";
import { BatchAssignmentDialog } from "../BatchAssignmentDialog";
import { BatchRemovalDialog } from "../BatchRemovalDialog";
import { AlertIcon, CheckIcon, FilmIcon, InfoIcon } from "../Icons";
import { LocalVideoPicker } from "../LocalVideoPicker";
import { MediaActionDialog } from "../MediaActionDialog";
import { MediaContextMenu } from "../MediaContextMenu";
import { Modal, PromptModal } from "../Modal";
import { SystemSettings, type SettingsTab } from "../SystemSettings";
import type { useMediaActions } from "./hooks/useMediaActions";
import type { MediaDialogs } from "./hooks/useWorkspaceDialogs";

// 工作区弹窗出口：按当前对话框状态渲染设置、导入、分组、媒体操作和文件重关联界面。
export function WorkspaceDialogs({
  groups,
  mediaById,
  mediaDialogs,
  actions,
  settingsTab,
  settings,
}: {
  groups: ExperimentGroup[];
  mediaById: ReadonlyMap<string, MediaAsset>;
  mediaDialogs: MediaDialogs;
  actions: ReturnType<typeof useMediaActions>;
  settingsTab: SettingsTab | null;
  settings: Omit<ComponentProps<typeof SystemSettings>, "initialTab">;
}) {
  const { menuTarget, batchRemoval, batchAssignIds, mediaDialog, prompt, importReport, videoPickerOpen, relinkTarget } = mediaDialogs;

  // 对话框状态保存的是媒体 ID；渲染前从最新列表查找对象，媒体被删除/刷新后就不会拿旧对象继续操作。
  const menuAsset = menuTarget && mediaById.get(menuTarget.id);
  const actionAsset = mediaDialog && mediaById.get(mediaDialog.id);
  // 批量选择期间媒体列表可能变化，因此过滤已不存在的项再交给弹窗。
  const batchAssets = batchAssignIds?.map(id => mediaById.get(id)).filter((item): item is MediaAsset => item !== undefined);

  return (
    <>
      {/* 设置、右键菜单与批量操作各自受独立状态控制，关闭某个弹窗不会误清其他对话框的数据。 */}
      {settingsTab && <SystemSettings initialTab={settingsTab} {...settings} />}
      {menuTarget && menuAsset && (
        <MediaContextMenu key={menuAsset.id} target={menuTarget} media={menuAsset}
          onClose={mediaDialogs.closeMenu} onAction={action => actions.handleMenuAction(menuAsset, action)} />
      )}
      {batchRemoval && <BatchRemovalDialog media={batchRemoval} onClose={() => mediaDialogs.setBatchRemoval(null)} onRemove={actions.removeBatch} />}
      {batchAssets && <BatchAssignmentDialog media={batchAssets} groups={groups} onClose={() => mediaDialogs.setBatchAssignIds(null)} onAssign={actions.assignBatch} />}
      {mediaDialog && actionAsset && (
        <MediaActionDialog key={`${actionAsset.id}:${mediaDialog.action}`} media={actionAsset}
          action={mediaDialog.action} groups={groups} onClose={() => mediaDialogs.setMediaDialog(null)}
          onAssign={actions.assignMedia} onRemove={actions.removeMedia} onRename={actions.renameMedia}
          onNewGroup={() => {
            // 先收起媒体操作弹窗再打开名称输入框，避免两个模态窗口同时抢焦点。
            mediaDialogs.setMediaDialog(null);
            mediaDialogs.openGroupPrompt();
          }} />
      )}
      {prompt && (
        <PromptModal
          title={prompt.kind === "group" ? "新建实验组" : "新建工况"}
          label={prompt.kind === "group" ? "实验组名称" : "工况名称"}
          placeholder={prompt.kind === "group" ? "例如：1.5 mm² 阻燃电缆" : "例如：30° 倾角 / 20 kW 火源"}
          onClose={() => mediaDialogs.setPrompt(null)}
          onSubmit={value => actions.submitGroupPrompt(prompt, value)}
        />
      )}
      {importReport && <ImportReportModal report={importReport} onClose={() => mediaDialogs.setImportReport(null)} onOpen={actions.onOpenMedia} />}
      {videoPickerOpen && <LocalVideoPicker onClose={() => mediaDialogs.setVideoPickerOpen(false)} onImport={actions.importSelected} groups={groups} />}
      {relinkTarget && <RelinkModal media={relinkTarget} onClose={() => mediaDialogs.setRelinkTarget(null)} onSubmit={path => actions.relinkMedia(relinkTarget.id, path)} />}
    </>
  );
}

function ImportReportModal({
  report,
  onClose,
  onOpen,
}: {
  report: ImportResponse;
  onClose: () => void;
  onOpen: (mediaId: string) => void;
}) {
  return (
    <Modal
      title="导入结果"
      subtitle={`成功 ${report.imported}　失败 ${report.failed}　重复 ${report.duplicates}`}
      onClose={onClose}
      width={620}
      footer={
        <button className="btn primary" onClick={onClose}>
          完成
        </button>
      }
    >
      <div className="import-report">
        {/* 每个结果项按成功、重复或失败显示不同样式；成功导入的素材可直接打开。 */}
        {report.items.map((item, index) => (
          <div key={`${item.path}:${index}`} className={`import-row ${item.ok ? "ok" : item.duplicate ? "dup" : "fail"}`}>
            <span className="import-icon">
              {item.ok ? <CheckIcon size={14} /> : <AlertIcon size={14} />}
            </span>
            <div className="import-text">
              <strong>{item.media?.display_name ?? item.path.split(/[\\/]/).pop()}</strong>
              <span className="mono">{item.path}</span>
              {item.error && <em>{item.error}</em>}
            </div>
            {item.media && (
              <button
                className="btn ghost compact"
                onClick={() => {
                  onOpen(item.media!.id);
                  onClose();
                }}
              >
                <FilmIcon size={13} /> 打开
              </button>
            )}
          </div>
        ))}
      </div>
    </Modal>
  );
}

function RelinkModal({
  media,
  onClose,
  onSubmit,
}: {
  media: MediaAsset;
  onClose: () => void;
  onSubmit: (path: string) => Promise<void>;
}) {
  const [path, setPath] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // 浏览器选择文件与后端重新探测是两个异步阶段，用独立标记防止它们重复触发。
  const [browsing, setBrowsing] = useState(false);
  const browse = async () => {
    if (busy || browsing) return;
    setBrowsing(true);
    setError(null);
    try {
      const picked = await api.pickFiles("选择视频文件", media.file_path, false);
      if (!picked.cancelled && picked.paths[0]) setPath(picked.paths[0]);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBrowsing(false);
    }
  };

  const submit = async () => {
    // 路径为空或仍在选择文件/提交时不允许重复提交；实际错误留在弹窗内反馈。
    if (!path.trim() || busy || browsing) return;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(path.trim());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="重新关联视频文件"
      subtitle={media.display_name}
      onClose={onClose}
      width={600}
      footer={
        <>
          <button className="btn ghost" onClick={onClose}>
            取消
          </button>
          <button className="btn primary" onClick={submit} disabled={busy || browsing || !path.trim()}>
            {busy ? "关联中…" : "关联文件"}
          </button>
        </>
      }
    >
      <div className="relink-old">
        <span>原路径</span>
        <code>{media.file_path}</code>
      </div>
      <label className="field">
        <span>新文件路径</span>
        <div className="input-row">
          <input value={path} onChange={(e) => setPath(e.target.value)} className="mono" disabled={busy || browsing} placeholder="选择移动后的视频文件" />
          <button className="btn ghost compact" disabled={busy || browsing} onClick={browse}>
            {browsing ? "等待选择…" : "浏览…"}
          </button>
        </div>
      </label>
      {error && <div className="form-error">{error}</div>}
      <div className="hint">
        <InfoIcon size={14} /> 关联后将重新读取视频信息。
      </div>
    </Modal>
  );
}
