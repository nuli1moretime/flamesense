import type { ComponentProps } from "react";
import type { Task } from "../../taskApi";
import { AssistantWorkspace } from "../AssistantWorkspace";
import { TabStrip, type WorkspaceArea } from "../Chrome";
import { ExportPanel } from "../ExportPanel";
import { OverviewPane } from "../OverviewPane";
import { Player } from "../Player";
import { TaskCenter } from "../TaskCenter";

// 中间舞台：根据工作区区域切换概览、播放器、任务中心、导出或 AI 工作区。
interface WorkspaceStageProps {
  area: WorkspaceArea;
  tabs: ComponentProps<typeof TabStrip>;
  overview: ComponentProps<typeof OverviewPane>;
  player: ComponentProps<typeof Player> | null;
  sourceVersion: number;
  onOpenResult: (mediaId: string, task?: Task) => void;
  onOpenAiSettings: () => void;
}

export function WorkspaceStage({
  area, tabs, overview, player, sourceVersion, onOpenResult, onOpenAiSettings,
}: WorkspaceStageProps) {
  const { groups, media } = overview;
  let content;
  switch (area) {
    case "assistant":
      content = <AssistantWorkspace media={media} onSettings={onOpenAiSettings} />;
      break;
    case "export":
      content = <ExportPanel media={media} groups={groups} />;
      break;
    case "tasks":
      content = <TaskCenter media={media} onOpen={onOpenResult} onConfigure={onOpenAiSettings} />;
      break;
    default:
      // 媒体切换或来源版本变化时重建播放器，避免复用旧视频解码器/帧状态。
      content = player
        ? <Player key={`${player.media.id}:${sourceVersion}`} {...player} />
        : <OverviewPane {...overview} />;
  }

  return (
    <div className="center">
      {area !== "tasks" && area !== "export" && area !== "assistant" && <TabStrip {...tabs} />}
      <div className="stage">{content}</div>
    </div>
  );
}
