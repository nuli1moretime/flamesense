// 文件职责：通过本地目录 API 浏览并选择文件夹，用于项目的创建及打开。
import { useEffect, useRef, useState } from "react";
import { request } from "../api";
import { FolderIcon } from "./Icons";
import { Modal } from "./Modal";

interface FolderPage {
  path: string;
  parent: string | null;
  locations: { label: string; path: string }[];
  entries: { name: string; path: string; directory: boolean }[];
  has_more: boolean;
}

/** 通过带访问令牌的只读接口浏览本机目录。 */
// 复用本机目录接口，只显示目录。返回选择结果后由调用方决定打开或创建项目。
export function LocalFolderPicker({ initial, onSelect, onClose }: {
  initial: string;
  onSelect: (path: string) => void;
  onClose: () => void;
}) {
  const [target, setTarget] = useState(initial);
  const [address, setAddress] = useState(initial);
  const [page, setPage] = useState<FolderPage | null>(null);
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const addressEdited = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    const params = new URLSearchParams({ offset: String(offset) });
    if (target) params.set("path", target);
    void request<FolderPage>(`/system/browse-videos?${params}`, { signal: controller.signal })
      .then(result => {
        if (controller.signal.aborted) return;
        setPage(result);
        if (!addressEdited.current) setAddress(result.path);
      })
      .catch(failure => {
        if (!controller.signal.aborted) setError((failure as Error).message);
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [target, offset, revision]);

  // 切换目标后先进入加载状态。在目录读取成功前，确认按钮不可用，避免返回上一个目录。
  const navigate = (path: string) => {
    addressEdited.current = false;
    setAddress(path);
    setTarget(path);
    setOffset(0);
    setRevision(value => value + 1);
    // 立即锁定选择，避免下一次读取尚未开始时确认旧目录。
    setLoading(true);
  };

  return <Modal title="选择项目文件夹" width={760} onClose={onClose} footer={<>
    <button className="btn ghost" onClick={onClose}>取消</button>
    <button className="btn primary" disabled={loading || !!error || !page} onClick={() => page && onSelect(page.path)}>选择此文件夹</button>
  </>}>
    <div className="local-video-picker folder-picker">
      <nav className="picker-locations" aria-label="本机位置">
        {page?.locations.map(location => <button className="btn ghost" key={location.path} onClick={() => navigate(location.path)}>{location.label}</button>)}
      </nav>
      <div className="picker-content">
        <form className="picker-address" onSubmit={event => {
          event.preventDefault();
          const value = event.currentTarget.querySelector("input")!.value.trim();
          if (value) navigate(value);
        }}>
          <button type="button" className="btn ghost compact" disabled={!page?.parent || loading} onClick={() => page?.parent && navigate(page.parent)}>↑ 上一级</button>
          <input autoFocus aria-label="文件夹地址" value={address} onChange={event => { addressEdited.current = true; setAddress(event.target.value); }} />
          <button className="btn ghost compact" disabled={!address.trim()}>前往</button>
        </form>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="picker-files" aria-label="本地文件夹列表" aria-busy={loading}>
          {loading ? <div className="picker-empty" role="status">正在读取文件夹…</div> : !error && <>
            {page?.entries.filter(entry => entry.directory).map(entry => <button className="picker-directory" key={entry.path} onClick={() => navigate(entry.path)}>
              <FolderIcon size={18} /><strong>{entry.name}</strong><span>›</span>
            </button>)}
            {!page?.entries.some(entry => entry.directory) && <div className="picker-empty">没有子文件夹</div>}
          </>}
        </div>
        <div className="picker-pagination">
          <button className="btn ghost compact" disabled={loading || !offset} onClick={() => { setLoading(true); setOffset(value => Math.max(0, value - 200)); }}>上一页</button>
          <span>第 {Math.floor(offset / 200) + 1} 页</span>
          <button className="btn ghost compact" disabled={loading || !!error || !page?.has_more || offset >= 10000} onClick={() => { setLoading(true); setOffset(value => value + 200); }}>下一页</button>
        </div>
      </div>
    </div>
  </Modal>;
}
