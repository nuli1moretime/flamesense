import { useEffect, useState } from "react";
import type { Task } from "../../../taskApi";
import type { WorkspaceArea } from "../../Chrome";
import { OVERVIEW_TAB_ID, type MediaSession } from "./useMediaSession";

// 工作区导航：统一管理概览、媒体、分析和事件区域，以及标签页切换。
export function useWorkspaceNavigation(session: MediaSession, firstMediaId: string | undefined, pause: () => void) {
  const [area, setArea] = useState<WorkspaceArea>("overview");
  const [focusView, setFocusView] = useState(false);
  const { activeMissing, showOverview } = session;
  useEffect(() => {
    if (!activeMissing) return;
    showOverview();
    setArea("overview");
  }, [activeMissing, showOverview]);

  function openMedia(mediaId: string) {
    if (!session.open(mediaId)) return;
    setArea("media");
    setFocusView(false);
  }

  function openWork(mediaId: string, mode: "analysis" | "events", runId: string | null, passId?: string | null) {
    if (!session.open(mediaId, runId ? { mediaId, runId, passId: mode === "events" ? passId ?? null : null } : null)) return;
    setArea(mode);
    setFocusView(false);
  }

  function openResult(mediaId: string, task?: Task) {
    if (task?.task_type === "events" && task.run_id && task.payload.analysis_run_id) {
      openWork(mediaId, "events", task.payload.analysis_run_id, task.run_id);
    } else if (task?.task_type === "analysis" && task.run_id) {
      openWork(mediaId, "analysis", task.run_id);
    } else {
      openMedia(mediaId);
    }
  }

  function selectArea(next: WorkspaceArea) {
    setArea(next);
    setFocusView(false);
    if (next === "overview") {
      session.showOverview();
    } else if (next === "media" || next === "analysis" || next === "events") {
      if (!session.activeMedia && firstMediaId) session.open(firstMediaId);
      if (next !== "media") pause();
    } else {
      pause();
    }
  }

  function activateTab(tab: string) {
    session.activate(tab);
    setArea(tab === OVERVIEW_TAB_ID ? "overview" : "media");
  }

  function closeTab(tab: string) {
    const next = session.close(tab);
    if (next) setArea(next);
  }

  function removeTabs(removed: ReadonlySet<string>) {
    if (session.remove(removed)) setArea("overview");
  }

  return {
    area, focusView, toggleFocus: () => setFocusView(value => !value),
    openMedia, openWork, openResult, selectArea, activateTab, closeTab, removeTabs,
    enterReview: () => setArea("events"),
  };
}
