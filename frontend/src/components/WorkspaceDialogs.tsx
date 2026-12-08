// 文件职责：保存导入结果和文件重新关联弹窗的展示与局部状态。
/** 弹窗只管理展示和表单状态；项目写入、刷新及导航由 Workspace 通过回调协调。 */
import { useState } from "react";
import type { ImportResponse, MediaAsset } from "../types";
import { api } from "../api";
import { Modal } from "./Modal";
import { AlertIcon, CheckIcon, FilmIcon, InfoIcon } from "./Icons";

export function ImportReportModal({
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

export function RelinkModal({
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
