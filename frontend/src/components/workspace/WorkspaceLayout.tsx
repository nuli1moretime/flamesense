import type { CSSProperties, ReactNode } from "react";
import type { useWorkspaceLayout } from "../../hooks/useWorkspaceLayout";
import type { WorkspaceArea } from "../Chrome";
import type { DockTab } from "../BottomDock";

// 工作区布局壳：根据可用宽度和当前区域组合标题栏、侧栏、舞台、检查器和底部面板。
interface WorkspaceLayoutProps {
  area: WorkspaceArea;
  overviewActive: boolean;
  focusView: boolean;
  showMediaDetails: boolean;
  reviewDataOpen: boolean;
  dockTab: DockTab;
  sizes: ReturnType<typeof useWorkspaceLayout>;
  titleBar: ReactNode;
  activityRail: ReactNode;
  sidebar: ReactNode;
  stage: ReactNode;
  inspector: ReactNode;
  dock: ReactNode;
  statusBar: ReactNode;
  dialogs: ReactNode;
}

export function WorkspaceLayout({
  area, overviewActive, focusView, showMediaDetails, reviewDataOpen, dockTab, sizes,
  titleBar, activityRail, sidebar, stage, inspector, dock, statusBar, dialogs,
}: WorkspaceLayoutProps) {
  const reviewing = area === "events";
  const stackedPanel = sizes.viewportWidth <= (reviewing ? 900 : 840);
  const dockPart = dockTab === "timeline" ? "timeline" : "dock";
  const dockHeight = reviewing ? Math.min(sizes.layout[dockPart], 240) : sizes.layout[dockPart];
  const classes = ["app-shell"];
  if (focusView) classes.push("focus-view");
  if (area === "media") classes.push(showMediaDetails ? "media-details-open" : "media-details-hidden");
  if (area === "analysis" || reviewing) classes.push("analysis-active");
  if (reviewing) {
    classes.push("review-active");
    if (!reviewDataOpen) classes.push("review-data-hidden");
  }
  if (area === "tasks" || area === "export" || area === "assistant") classes.push("tasks-active");
  if (overviewActive) classes.push("overview-active");

  const style = {
    "--sidebar-width": `${sizes.layout.sidebar}px`,
    "--inspector-width": `${reviewing ? sizes.layout.review : sizes.layout.inspector}px`,
    "--dock-height": `${dockHeight}px`,
    "--preview-height": `${sizes.layout.preview}px`,
  } as CSSProperties;

  return (
    <div className={classes.join(" ")} style={style}>
      {titleBar}
      <div className="app-main">
        <div className="workspace-splitter sidebar-splitter" {...sizes.bind("sidebar")} title="拖动调整素材区，双击复原" />
        <div
          className="workspace-splitter inspector-splitter"
          {...sizes.bind(stackedPanel ? "preview" : reviewing ? "review" : "inspector")}
          title="拖动调整工作区，双击复原"
        />
        {(!reviewing || reviewDataOpen) && (
          <div className="workspace-splitter dock-splitter" {...sizes.bind(dockPart)} title="拖动调整数据区高度，双击复原" />
        )}
        {activityRail}
        {sidebar}
        {stage}
        {inspector}
        {dock}
      </div>
      {statusBar}
      {dialogs}
    </div>
  );
}
