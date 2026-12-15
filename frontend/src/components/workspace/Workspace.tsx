import { useState, type ComponentProps } from "react";
import { api } from "../../api";
import { formatDuration } from "../../utils";
import { useWorkspaceLayout } from "../../hooks/useWorkspaceLayout";
import { ActivityRail, StatusBar, TitleBar } from "../Chrome";
import { MediaSidebar } from "../MediaSidebar";
import type { Player } from "../Player";
import { BottomDock, type DockTab } from "../BottomDock";
import { AnalysisOverlay } from "../AnalysisOverlay";
import { WorkspaceDialogs } from "./WorkspaceDialogs";
import { WorkspaceInspector } from "./WorkspaceInspector";
import { WorkspaceLayout } from "./WorkspaceLayout";
import { WorkspaceStage } from "./WorkspaceStage";
import { useMediaActions } from "./hooks/useMediaActions";
import { usePlaybackController } from "./hooks/usePlaybackController";
import { useWorkspaceDialogs } from "./hooks/useWorkspaceDialogs";
import { useAnalysisWorkflow } from "./hooks/useAnalysisWorkflow";
import { OVERVIEW_TAB_ID, useMediaSession } from "./hooks/useMediaSession";
import { useReviewWorkflow } from "./hooks/useReviewWorkflow";
import { useWorkspaceNavigation } from "./hooks/useWorkspaceNavigation";
import type { WorkspaceProps } from "./types";

/**
 * 项目工作区的顶层组装组件。
 *
 * 该组件负责连接媒体会话、播放控制、导航、分析、复盘等状态，并将它们
 * 分发到标题栏、侧栏、工作区舞台、检查器、底部面板和弹窗中。
 * 具体功能实现主要位于下方引入的自定义 Hook 和子组件中。
 */
export function Workspace(props: WorkspaceProps) {
  const { project, media, groups, validation, health, info, onToast } = props;

  // 工作区布局尺寸由单独的 Hook 管理，底部“重置布局”操作也会复用该状态。
  const workspaceLayout = useWorkspaceLayout();

  // 底部面板当前选中的标签，以及媒体属性面板是否显示。
  const [dockTab, setDockTab] = useState<DockTab>("timeline");
  const [showMediaDetails, setShowMediaDetails] = useState(false);

  // 媒体会话负责维护标签页、当前媒体和媒体源版本。
  const session = useMediaSession(media);
  const { activeMedia, activeTab, tabs, sourceVersion, targetForActiveMedia } = session;

  // 播放控制器统一管理播放器引用、播放进度、播放/暂停和定位。
  const playback = usePlaybackController(activeMedia, sourceVersion);
  const { playhead, pause, seek } = playback;

  // 导航状态决定当前位于概览、媒体、分析还是事件复盘区域。
  const navigation = useWorkspaceNavigation(session, media[0]?.id, pause);
  const { area, focusView, openMedia } = navigation;

  // 分析工作流与当前媒体和源媒体版本绑定；切换媒体或重设源后会刷新分析状态。
  const workflow = useAnalysisWorkflow(activeMedia, sourceVersion, targetForActiveMedia, onToast, playback);
  const { analysis } = workflow;

  // 复盘工作流依赖当前分析运行结果，并可通过播放器定位或播放指定事件片段。
  const review = useReviewWorkflow(
    activeMedia?.id ?? null, analysis.runId, targetForActiveMedia, workflow.sourceMatches,
    area === "events", navigation.enterReview, pause, seek,
  );
  const { events } = review;

  // 弹窗状态会在需要暂停播放时调用播放器控制器，避免弹窗操作时继续播放。
  const { settingsTab, openSettings, closeSettings, media: mediaDialogs } = useWorkspaceDialogs(pause);

  // 媒体操作集中处理导入、删除、重连、重新探测等功能，并提供给侧栏和弹窗使用。
  const mediaActions = useMediaActions({
    callbacks: props,
    dialogs: mediaDialogs,
    mediaById: session.mediaById,
    onOpenMedia: openMedia,
    onShowProperties: () => setShowMediaDetails(true),
    onRemoved: mediaId => navigation.closeTab(`media:${mediaId}`),
    onBatchRemoved: navigation.removeTabs,
    onSourceChanged: session.sourceChanged,
    pausePlayback: pause,
  });
  const { openImport, setRelinkTarget: openRelink } = mediaDialogs;

  // 将播放、分析和复盘状态组合成 Player 所需的属性。
  // activeMedia 不存在时不创建播放器，相关按钮和操作也随之隐藏。
  const player: ComponentProps<typeof Player> | null = activeMedia ? {
    ref: playback.playerRef,
    media: activeMedia,
    focusView,
    onFocusView: navigation.toggleFocus,
    showDetails: showMediaDetails,
    onToggleDetails: area === "media" ? () => setShowMediaDetails(value => !value) : undefined,
    onProgress: playback.onProgress,
    preferences: playback.preferences,
    onPreferencesChange: playback.updatePreferences,
    reviewClip: review.clip,
    stillImageUrl: area === "analysis" ? workflow.stillImageUrl : null,
    analysisMode: area === "analysis" ? analysis.mode : null,
    onFinishAnalysisEdit: () => analysis.setMode(null),
    trial: area === "analysis" ? workflow.trial : undefined,
    overlay: area === "analysis" && analysis.config ? (
      <AnalysisOverlay
        config={analysis.config}
        frame={workflow.overlayFrame}
        mode={analysis.mode}
        onChange={analysis.setConfig}
      />
    ) : null,
    onRequestRelink: () => openRelink(activeMedia),
    onReveal: () => api.reveal(activeMedia.file_path).catch(() => undefined),
  } : null;

  // 布局组件只负责渲染各个区域；业务状态和业务操作由上方的 Hook 和回调提供。
  return (
    <WorkspaceLayout
      area={area}
      overviewActive={activeTab === OVERVIEW_TAB_ID && area === "overview"}
      focusView={focusView}
      showMediaDetails={showMediaDetails}
      reviewDataOpen={review.dataOpen}
      dockTab={dockTab}
      sizes={workspaceLayout}
      titleBar={(
        <TitleBar
          project={project}
          info={info}
          onImport={openImport}
          onClose={props.onCloseProject}
          importing={mediaActions.importing}
          onOpenFolder={() => api.reveal(project.root_path).catch(() => undefined)}
        />
      )}
      activityRail={(
        <ActivityRail
          active={area}
          onSelect={navigation.selectArea}
          mediaCount={media.length}
          onSettings={() => openSettings()}
          settingsOpen={settingsTab !== null}
        />
      )}
      sidebar={(
        <MediaSidebar
          groups={groups}
          media={media}
          selectedId={activeMedia?.id ?? null}
          onSelect={openMedia}
          {...mediaActions.sidebarProps}
        />
      )}
      stage={(
        <WorkspaceStage
          area={area}
          tabs={{
            tabs,
            activeId: activeTab,
            onActivate: navigation.activateTab,
            onClose: navigation.closeTab,
          }}
          overview={{
            project, media, groups,
            onSelectMedia: openMedia,
            onRelink: openRelink,
            onMenu: mediaActions.sidebarProps.onMenu,
            onWork: navigation.openWork,
            onImport: openImport,
          }}
          player={player}
          sourceVersion={sourceVersion}
          onOpenResult={navigation.openResult}
          onOpenAiSettings={() => openSettings("ai")}
        />
      )}
      inspector={(
        <WorkspaceInspector
          area={area}
          analysis={{
            analysis, fps: workflow.fps, frame: workflow.frame, time: playhead.time,
            onMode: workflow.setMode,
            onLocate: workflow.locate,
          }}
          review={{
            controller: events,
            runs: analysis.runs,
            runId: analysis.runId,
            onRun: analysis.setRunId,
            onSelect: review.selectEvent,
            sourceMatches: workflow.sourceMatches,
            dataOpen: review.dataOpen,
            onToggleData: review.toggleData,
          }}
          details={{
            media: activeMedia, project, groups,
            onRename: props.onRename,
            onAssign: props.onAssign,
            onRelink: openRelink,
            onDelete: asset => { void mediaActions.removeMedia(asset).catch(() => undefined); },
            onReprobe: mediaActions.reprobeMedia,
            onReveal: path => api.reveal(path).catch(() => undefined),
            onOpenFolder: () => api.reveal(project.root_path).catch(() => undefined),
          }}
        />
      )}
      dock={(
        <BottomDock
          active={dockTab}
          onTabChange={setDockTab}
          onViewChange={workflow.setView}
          key={sourceVersion}
          media={activeMedia}
          time={playhead.time}
          duration={playhead.duration || activeMedia?.duration_s || 0}
          onSeek={seek}
          onImport={openImport}
          analysisFrames={analysis.frames}
          trendFrames={analysis.trendFrames}
          framesLoading={analysis.framesLoading}
          framesError={analysis.framesError}
          onRetryFrames={analysis.retryFrames}
          analysisRun={analysis.activeRun}
          analysisRuns={analysis.runs}
          onAnalysisRun={analysis.setRunId}
          events={review.visibleEvents}
          selectedEventId={events.selectedId}
          onSelectEvent={review.selectEvent}
          onEventRange={review.editEventRange}
          eventsLocked={review.locked}
          onResetLayout={workspaceLayout.reset}
          importantOnly={events.importantOnly}
          onImportantOnly={events.setImportantOnly}
        />
      )}
      statusBar={(
        <StatusBar
          info={info}
          project={project}
          mediaCount={media.length}
          opencv={health?.opencv ?? info?.opencv_version ?? null}
          timecode={formatDuration(playhead.time)}
          message={health ? null : "本地后端未响应"}
        />
      )}
      dialogs={(
        <WorkspaceDialogs
          groups={groups}
          mediaById={session.mediaById}
          mediaDialogs={mediaDialogs}
          actions={mediaActions}
          settingsTab={settingsTab}
          settings={{
            project, media, info, health, validation,
            activeMediaId: activeMedia?.id ?? null,
            onValidate: props.onValidate,
            onRefresh: props.onRefresh,
            onResetLayout: workspaceLayout.reset,
            onSegmentationChange: analysis.refreshModel,
            onSavePrompt: analysis.savePrompt,
            onClose: closeSettings,
          }}
        />
      )}
    />
  );
}
