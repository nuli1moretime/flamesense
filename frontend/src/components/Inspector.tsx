// 文件职责：显示当前素材或项目属性，提供元数据查看、分组、文件关联和素材管理入口。
import { useEffect, useState } from "react";
import type { ExperimentGroup, MediaAsset, ProjectSummary } from "../types";
import { api } from "../api";
import { formatBytes, formatDateTime, formatDuration, fpsLabel } from "../utils";
import {
  AlertIcon,
  FolderIcon,
  LinkIcon,
  RefreshIcon,
  TrashIcon,
} from "./Icons";

interface InspectorProps {
  media: MediaAsset | null;
  project: ProjectSummary;
  groups: ExperimentGroup[];
  onRename: (id: string, name: string) => Promise<void>;
  onAssign: (id: string, patch: { groupId?: string | null; conditionId?: string | null }) => Promise<void>;
  onRelink: (media: MediaAsset) => void;
  onDelete: (media: MediaAsset) => void;
  onReprobe: (media: MediaAsset) => void;
  onReveal: (path: string) => void;
  onOpenFolder: () => void;
}

// 显示选中素材的来源和属性。重命名、改分组及重新关联等写操作由父组件提供。
export function Inspector({
  media,
  project,
  groups,
  onRename,
  onAssign,
  onRelink,
  onDelete,
  onReprobe,
  onReveal,
  onOpenFolder,
}: InspectorProps) {
  const [name, setName] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [saving, setSaving] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setName(media?.display_name ?? "");
    setConfirmDelete(false);
    setCopied(false);
  }, [media?.id, media?.display_name]);

  if (!media) {
    return (
      <aside className="inspector">
        <div className="inspector-head">
          <span>项目属性</span>
        </div>
        <div className="inspector-body">
          <div className="project-panel">
            <div className="project-emblem">{project.name.slice(0, 1)}</div>
            <h3>{project.name}</h3>
            <p>{project.description || "未填写项目备注"}</p>
          </div>
          <dl className="meta-list">
            <Meta label="视频素材" value={`${project.media_count} 条`} />
            <Meta label="实验组" value={`${project.group_count} 个`} />
            <Meta label="Schema" value={`v${project.schema_version}`} />
            <Meta label="创建时间" value={formatDateTime(project.created_at)} />
            <Meta label="更新时间" value={formatDateTime(project.updated_at)} />
          </dl>
          <div className="inspector-section">
            <div className="section-label">项目路径</div>
            <div className="path-box mono">{project.root_path}</div>
            <div className="inspector-buttons">
              <button className="btn ghost compact full" onClick={onOpenFolder}>
                <FolderIcon size={14} /> 在资源管理器中打开
              </button>
            </div>
          </div>
        </div>
      </aside>
    );
  }

  const group = groups.find((g) => g.id === media.group_id) ?? null;
  const conditions = groups.find((g) => g.id === (media.group_id ?? group?.id))?.conditions ?? [];
  const missing = media.status !== "online";

  const commitName = async () => {
    const trimmed = name.trim();
    if (!trimmed || trimmed === media.display_name) {
      setName(media.display_name);
      return;
    }
    setSaving(true);
    try {
      await onRename(media.id, trimmed);
    } catch {
      // 父组件显示失败原因，属性栏恢复上次保存的名称。
      setName(media.display_name);
    } finally {
      setSaving(false);
    }
  };

  const copyPath = async () => {
    try {
      await navigator.clipboard.writeText(media.file_path);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  return (
    <aside className="inspector">
      <div className="inspector-head">
        <span>素材属性</span>
        <span className={`status-pill ${missing ? "danger" : "ok"}`}>
          {missing ? "文件离线" : "文件在线"}
        </span>
      </div>
      <div className="inspector-body">
        <div className="inspector-thumb">
          {missing ? (
            <div className="inspector-thumb-missing">
              <AlertIcon size={20} />
              <span>无法读取缩略图</span>
            </div>
          ) : (
            <img
              src={api.thumbnailUrl(media.id, Math.min(2, (media.duration_s ?? 2) * 0.2), 480)}
              alt={media.display_name}
            />
          )}
          <span className="thumb-time">{formatDuration(media.duration_s)}</span>
        </div>

        <label className="field name-field">
          <span>素材名称</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={commitName}
            onKeyDown={(e) => {
              if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              if (e.key === "Escape") setName(media.display_name);
            }}
            disabled={saving}
          />
        </label>

        <div className="inspector-section">
          <div className="section-label">媒体信息</div>
          <dl className="meta-list tight">
            <Meta label="时长" value={formatDuration(media.duration_s)} mono />
            <Meta label="分辨率" value={`${media.width ?? "?"} × ${media.height ?? "?"}`} mono />
            <Meta label="帧率" value={fpsLabel(media.fps)} mono />
            <Meta label="总帧数" value={(media.frame_count ?? 0).toLocaleString() || "—"} mono />
            <Meta label="编码" value={media.codec ?? "未知"} />
            <Meta label="容器" value={media.container?.toUpperCase() ?? "—"} />
            <Meta label="文件体积" value={formatBytes(media.size_bytes)} />
            <Meta label="导入时间" value={formatDateTime(media.imported_at)} />
          </dl>
        </div>

        <div className="inspector-section">
          <div className="section-label">归属</div>
          <label className="field compact">
            <span>实验组</span>
            <select
              value={media.group_id ?? ""}
              onChange={(e) => void onAssign(media.id, { groupId: e.target.value || null }).catch(() => undefined)}
            >
              <option value="">未分配</option>
              {groups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field compact">
            <span>工况</span>
            <select
              value={media.condition_id ?? ""}
              onChange={(e) => void onAssign(media.id, { conditionId: e.target.value || null }).catch(() => undefined)}
              disabled={conditions.length === 0}
            >
              <option value="">未分配</option>
              {conditions.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          {conditions.length === 0 && (
            <div className="field-note">该实验组还没有工况，可在左侧实验组行点击“+”添加。</div>
          )}
        </div>

        <div className="inspector-section">
          <div className="section-label">文件</div>
          <div className="path-box mono" title={media.file_path}>
            {media.file_path}
          </div>
          <div className="inspector-buttons">
            <button className="btn ghost compact" onClick={copyPath}>
              {copied ? "已复制" : "复制路径"}
            </button>
            <button className="btn ghost compact" onClick={() => onReveal(media.file_path)}>
              定位文件
            </button>
            <button className="btn ghost compact" onClick={() => onReprobe(media)}>
              <RefreshIcon size={13} /> 重新探测
            </button>
          </div>
          {missing && (
            <div className="inline-alert">
              <AlertIcon size={14} />
              <span>文件不可访问，可重新关联到移动后的位置。</span>
              <button className="btn primary compact" onClick={() => onRelink(media)}>
                <LinkIcon size={13} /> 重新关联
              </button>
            </div>
          )}
        </div>

        <div className="inspector-section danger-zone">
          <div className="section-label">移除素材</div>
          <p className="danger-note">仅从项目中移除索引，不会删除磁盘上的视频文件。</p>
          {confirmDelete ? (
            <div className="confirm-row">
              <button className="btn danger compact" onClick={() => onDelete(media)}>
                确认移除
              </button>
              <button className="btn ghost compact" onClick={() => setConfirmDelete(false)}>
                取消
              </button>
            </div>
          ) : (
            <button className="btn ghost compact danger-text" onClick={() => setConfirmDelete(true)}>
              <TrashIcon size={13} /> 从项目移除
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}

function Meta({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="meta-row">
      <dt>{label}</dt>
      <dd className={mono ? "mono" : undefined} title={value}>
        {value}
      </dd>
    </div>
  );
}
