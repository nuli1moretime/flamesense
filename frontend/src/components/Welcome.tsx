// 文件职责：展示最近项目和创建、打开入口。目录选择器返回路径后由 App 切换项目。
import { useEffect, useMemo, useState } from "react";
import type { RecentProject, SystemInfo } from "../types";
import { formatRelative } from "../utils";
import { FolderIcon, AlertIcon } from "./Icons";
import { Modal } from "./Modal";
import { LocalFolderPicker } from "./LocalFolderPicker";
import { BrandMark } from "./BrandMark";

interface WelcomeProps {
  info: SystemInfo | null;
  recent: RecentProject[];
  busy: boolean;
  onCreate: (name: string, path: string, description: string) => Promise<void>;
  onOpen: (path: string) => Promise<void>;
  onRemoveRecent: (path: string) => void;
  onSettings: () => void;
}

function sanitize(name: string): string {
  return name.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "").replace(/[. ]+$/, "").trim();
}

function joinPath(parent: string, name: string): string {
  if (!parent) return name;
  const trimmed = parent.replace(/[\\/]+$/, "");
  return `${trimmed}\\${name}`;
}

// 启动页只负责最近项目与创建、打开入口。实际项目切换交给 App，路径表单保留在各自的弹窗。
export function Welcome({
  info,
  recent,
  busy,
  onCreate,
  onOpen,
  onRemoveRecent,
  onSettings,
}: WelcomeProps) {
  const [newOpen, setNewOpen] = useState(false);
  const [openOpen, setOpenOpen] = useState(false);
  useEffect(() => window.flameShell?.onAction(action => {
    if (action === "open-project" && !busy) setOpenOpen(true);
  }), [busy]);

  return (
    <div className="welcome">
      <header className="welcome-top">
        <div className="brand">
          <BrandMark size={36} />
          <div className="brand-text">
            <strong>FlameSense</strong>
          </div>
        </div>
        <button type="button" className="btn compact" onClick={onSettings}>设置</button>
      </header>

      <main className="welcome-main">
        <section className="welcome-project-actions"><h1>项目</h1><div className="hero-actions">
          <button className="btn primary" onClick={()=>setNewOpen(true)} disabled={busy}><span aria-hidden="true" className="welcome-plus">+</span>创建项目</button>
          <button className="btn" onClick={()=>setOpenOpen(true)} disabled={busy}><FolderIcon size={16} />打开项目</button>
        </div></section>

        <aside className="welcome-side">
          <div className="side-head">
            <span>最近项目</span>
          </div>
          <div className="recent-list">
            {recent.length === 0 && (
              <div className="recent-empty">
                <FolderIcon size={26} />
                <p>还没有项目</p>
              </div>
            )}
            {recent.map((item) => (
              <div key={item.path} className={`recent-item ${item.exists ? "" : "missing"}`}>
                <button
                  className="recent-main"
                  onClick={() => item.exists && onOpen(item.path)}
                  title={item.exists ? item.path : "项目文件夹已移动或删除"}
                >
                  <span className="recent-project-icon" aria-hidden="true"><FolderIcon size={20} /></span>
                  <span className="recent-name">
                    {item.name}
                    {!item.exists && <em>已丢失</em>}
                  </span>
                  <span className="recent-path">{item.path}</span>
                  <span className="recent-time">{formatRelative(item.opened_at)}</span>
                </button>
                <button
                  className="btn ghost compact recent-remove"
                  aria-label={`从最近列表移除 ${item.name}，不删除项目文件`}
                  title="从最近列表移除，不删除项目文件"
                  onClick={() => onRemoveRecent(item.path)}
                >
                  移除记录
                </button>
              </div>
            ))}
          </div>

        </aside>
      </main>

      <footer className="welcome-foot">
        <span>v{info?.app_version ?? "0.5.0"}</span>
      </footer>

      {newOpen && (
        <NewProjectModal
          onClose={() => setNewOpen(false)}
          onCreate={async (name, path, description) => {
            await onCreate(name, path, description);
            setNewOpen(false);
          }}
          initialFolder={info?.user_home ?? ""}
        />
      )}
      {openOpen && (
        <OpenProjectModal
          recent={recent}
          onClose={() => setOpenOpen(false)}
          onOpen={async (path) => {
            await onOpen(path);
            setOpenOpen(false);
          }}
        />
      )}
    </div>
  );
}

// 默认用项目名推导目录。用户编辑完整项目路径后，该值优先于自动推导的结果。
function NewProjectModal({
  onClose,
  onCreate,
  initialFolder,
}: {
  onClose: () => void;
  onCreate: (name: string, path: string, description: string) => Promise<void>;
  initialFolder: string;
}) {
  const documents = useMemo(() => {
    const base = initialFolder || "";
    const guessed = base ? base.replace(/FlameSense$/, "") : "";
    return guessed ? joinPath(guessed, "Documents") : "";
  }, [initialFolder]);

  const [name, setName] = useState("阻燃电缆燃烧实验");
  const [parent, setParent] = useState(documents || "C:\\Users\\Public\\Documents");
  const [description, setDescription] = useState("");
  const [customPath, setCustomPath] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const safe = sanitize(name);
  const computedPath = safe ? joinPath(parent, safe) : "";
  const finalPath = customPath ?? computedPath;

  const [browsing, setBrowsing] = useState(false);

  const submit = async () => {
    if (!name.trim()) {
      setError("请填写项目名称");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onCreate(name.trim(), finalPath, description.trim());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  // 使用与打开项目相同的目录选择器，保留尚未提交的名称和备注。
  if (browsing) return <LocalFolderPicker
    initial={parent}
    onClose={() => setBrowsing(false)}
    onSelect={folder => { setParent(folder); setBrowsing(false); }}
  />;

  return (
    <Modal
      title="新建实验项目"
      onClose={onClose}
      width={580}
      footer={
        <>
          <button className="btn ghost" onClick={onClose}>
            取消
          </button>
          <button className="btn primary" onClick={submit} disabled={busy}>
            {busy ? "创建中…" : "创建项目"}
          </button>
        </>
      }
    >
      <div className="form-grid">
        <label className="field">
          <span>项目名称</span>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：阻燃电缆燃烧实验" />
        </label>
        <label className="field">
          <span>存放位置</span>
          <div className="input-row">
            <input value={parent} onChange={(e) => setParent(e.target.value)} />
            <button className="btn ghost compact" disabled={busy} onClick={() => setBrowsing(true)}>
              浏览…
            </button>
          </div>
        </label>
        <label className="field">
          <span>项目路径（可修改）</span>
          <input
            value={finalPath}
            onChange={(e) => setCustomPath(e.target.value)}
            className="mono"
          />
        </label>
        <label className="field">
          <span>备注（可选）</span>
          <textarea
            rows={3}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="实验目的、样品规格、点火方式等"
          />
        </label>
      </div>
      <div className="hint">
        <AlertIcon size={14} />
        需要选择一个空文件夹；已存在的非空目录不会被覆盖。
      </div>
      {error && <div className="form-error">{error}</div>}
    </Modal>
  );
}

function OpenProjectModal({
  recent,
  onClose,
  onOpen,
}: {
  recent: RecentProject[];
  onClose: () => void;
  onOpen: (path: string) => Promise<void>;
}) {
  const [path, setPath] = useState(recent[0]?.exists ? recent[0].path : "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [browsing, setBrowsing] = useState(false);

  useEffect(() => setError(null), [path]);

  const submit = async () => {
    if (!path.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await onOpen(path.trim());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (browsing) return <LocalFolderPicker initial={path} onClose={() => setBrowsing(false)} onSelect={selected => { setPath(selected); setBrowsing(false); }} />;

  return (
    <Modal
      title="打开项目"
      subtitle="选择 FlameSense 项目文件夹"
      onClose={onClose}
      width={560}
      footer={
        <>
          <button className="btn ghost" onClick={onClose}>
            取消
          </button>
          <button className="btn primary" onClick={submit} disabled={busy || !path.trim()}>
            {busy ? "打开中…" : "打开"}
          </button>
        </>
      }
    >
      <label className="field">
        <span>项目文件夹</span>
        <div className="input-row">
          <input
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="D:\\实验数据\\阻燃电缆-2026"
            className="mono"
            onKeyDown={(e) => e.key === "Enter" && submit()}
          />
          <button className="btn ghost compact" disabled={busy} onClick={() => setBrowsing(true)}>
            浏览…
          </button>
        </div>
      </label>
      {recent.length > 0 && (
        <div className="open-recent">
          <div className="panel-title">最近打开</div>
          {recent.slice(0, 5).map((item) => (
            <button
              key={item.path}
              className={`open-recent-row ${item.exists ? "" : "disabled"}`}
              onClick={() => item.exists && setPath(item.path)}
            >
              <FolderIcon size={15} />
              <span className="name">{item.name}</span>
              <span className="path">{item.path}</span>
            </button>
          ))}
        </div>
      )}
      {error && <div className="form-error">{error}</div>}
    </Modal>
  );
}
