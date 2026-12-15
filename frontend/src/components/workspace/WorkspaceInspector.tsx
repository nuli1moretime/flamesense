import type { ComponentProps } from "react";
import { AnalysisPanel } from "../AnalysisPanel";
import type { WorkspaceArea } from "../Chrome";
import { EventPanel } from "../EventPanel";
import { Inspector } from "../Inspector";

// 右侧检查器：分析区域显示分析面板，复盘区域显示事件面板，其余区域显示媒体属性。
interface WorkspaceInspectorProps {
  area: WorkspaceArea;
  analysis: ComponentProps<typeof AnalysisPanel>;
  review: ComponentProps<typeof EventPanel>;
  details: ComponentProps<typeof Inspector>;
}

export function WorkspaceInspector({ area, analysis, review, details }: WorkspaceInspectorProps) {
  const mediaId = details.media?.id;
  // 以媒体 ID 作为面板 key：切换素材时重置该素材专属的面板状态，避免旧编辑状态串到新素材。
  if (area === "events" && mediaId) return <EventPanel key={mediaId} {...review} />;
  if (area === "analysis" && mediaId) return <AnalysisPanel key={mediaId} {...analysis} />;
  return <Inspector key={mediaId ?? "project"} {...details} />;
}
