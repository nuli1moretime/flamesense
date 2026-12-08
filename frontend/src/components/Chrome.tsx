// 文件职责：渲染应用导航、项目标题栏、素材标签和状态栏。工作模式和操作状态由上层传入。
import type { ReactNode } from "react";
import type { OpenTab, ProjectSummary, SystemInfo } from "../types";
import { BrandMark } from "./BrandMark";
import {
  ChartIcon,
  ChatIcon,
  CloseIcon,
  EventIcon,
  ExportIcon,
  FilmIcon,
  GridIcon,
  PlusIcon,
  TasksIcon,
  SettingsIcon,
} from "./Icons";

export type WorkspaceArea = "overview" | "media" | "analysis" | "events" | "export" | "tasks" | "assistant";

const RAIL_ITEMS: { id: WorkspaceArea; label: string; icon: ReactNode }[] = [
  { id: "overview", label: "概览", icon: <GridIcon size={19} /> },
  { id: "media", label: "素材", icon: <FilmIcon size={19} /> },
  { id: "analysis", label: "分析", icon: <ChartIcon size={19} /> },
  { id: "events", label: "事件", icon: <EventIcon size={19} /> },
  { id: "export", label: "导出", icon: <ExportIcon size={19} /> },
  { id: "assistant", label: "AI 助手", icon: <ChatIcon size={19} /> },
  { id: "tasks", label: "任务", icon: <TasksIcon size={19} /> },
];

export function ActivityRail({
  active,
  onSelect,
  mediaCount,
  onSettings,
  settingsOpen,
}: {
  active: WorkspaceArea;
  onSelect: (area: WorkspaceArea) => void;
  mediaCount: number;
  onSettings:()=>void;
  settingsOpen:boolean;
}) {
  return (
    <nav className="rail">
      <div className="rail-items">
        {RAIL_ITEMS.map((item) => (
          <button
            key={item.id}
            className={`rail-item ${active === item.id ? "active" : ""}`}
            aria-current={active === item.id ? "page" : undefined}
            onClick={() => onSelect(item.id)}
            title={item.label}
          >
            {item.icon}
            <span>{item.label}</span>
            {item.id === "media" && mediaCount > 0 && <i className="rail-badge">{mediaCount}</i>}
          </button>
        ))}
      </div>
      <div className="rail-bottom"><button className="rail-item rail-settings" title="设置" aria-haspopup="dialog" aria-expanded={settingsOpen} onClick={onSettings}><SettingsIcon size={20}/><span>设置</span></button></div>
    </nav>
  );
}

export function TitleBar({
  project,
  info,
  onImport,
  onClose,
  importing,
  onOpenFolder,
}: {
  project: ProjectSummary;
  info: SystemInfo | null;
  onImport: () => void;
  onClose: () => void;
  importing: boolean;
  onOpenFolder: () => void;
}) {
  return (
    <header className="titlebar">
      <div className="titlebar-left">
        <span className="titlebar-logo">
          <BrandMark size={28} />
        </span>
        <div className="titlebar-project">
          <strong>{project.name}</strong>
          <button className="path-link" onClick={onOpenFolder} title={project.root_path}>
            {project.root_path}
          </button>
        </div>
      </div>
      <div className="titlebar-right">
        <span className="mode-chip" title={info?.electron_note}>
          {info?.electron_available ? "Electron" : "Edge App"}
        </span>
        <button className="btn primary compact" onClick={onImport} disabled={importing}>
          {importing ? <span className="spinner" /> : <PlusIcon size={15} />}
          {importing ? "导入中…" : "导入视频"}
        </button>
        <button className="btn ghost compact" onClick={onClose} title="关闭项目">
          <CloseIcon size={14} />
        </button>
      </div>
    </header>
  );
}

// 标签由工作区管理。关闭按钮阻止点击事件继续触发标签切换。
export function TabStrip({
  tabs,
  activeId,
  onActivate,
  onClose,
}: {
  tabs: OpenTab[];
  activeId: string;
  onActivate: (id: string) => void;
  onClose: (id: string) => void;
}) {
  return (
    <div className="tabstrip">
      {tabs.map((tab) => (
        <div
          key={tab.id}
          className={`tab ${activeId === tab.id ? "active" : ""}`}
          onClick={() => onActivate(tab.id)}
          title={tab.title}
        >
          <span className="tab-icon">
            {tab.kind === "overview" ? <GridIcon size={13} /> : <FilmIcon size={13} />}
          </span>
          <span className="tab-title">{tab.title}</span>
          {tab.closable && (
            <button
              className="tab-close"
              aria-label={`关闭标签：${tab.title}`}
              onClick={(event) => {
                event.stopPropagation();
                onClose(tab.id);
              }}
              title="关闭标签"
            >
              <CloseIcon size={16} />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

export function StatusBar({
  info,
  project,
  mediaCount,
  opencv,
  timecode,
  message,
}: {
  info: SystemInfo | null;
  project: ProjectSummary;
  mediaCount: number;
  opencv: string | null;
  timecode: string;
  message: string | null;
}) {
  return (
    <footer className="statusbar">
      <div className="status-left">
        <span className={`status-dot ${!message ? "online" : "warning"}`} />
        <span>{message ?? "本地后端已连接"}</span>
      </div>
      <div className="status-right">
        <span>{mediaCount} 个视频</span>
        <span className="status-sep" />
        <span>{project.group_count} 个实验组</span>
        <span className="status-sep" />
        <span className="mono">{timecode}</span>
      </div>
    </footer>
  );
}
