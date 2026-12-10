// 文件职责：组合时间轴、事件区间和曲线，共享时间窗口和播放头回调。
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { MediaAsset } from "../types";
import { useMouseDrag } from "../hooks/useMouseDrag";
import { clamp, formatDuration, formatTimecode } from "../utils";
import { ChartIcon, FilmIcon, InfoIcon } from "./Icons";
import { useTimeViewport } from "../hooks/useTimeViewport";
import { normalizeWindow, timeAt } from "../viewGeometry";
import type { AnalysisFrame, AnalysisRun } from "../analysisTypes";
import { MeasurementCurves } from "./MeasurementCurves";
import { EventTrack } from "./EventTrack";
import type { VideoEvent } from "../eventTypes";

export type DockTab = "timeline" | "curves";

interface BottomDockProps {
  active: DockTab;
  onTabChange: (tab: DockTab) => void;
  media: MediaAsset | null;
  onViewChange?:(view:{start:number;end:number})=>void;
  time: number;
  duration: number;
  onSeek: (time: number) => void;
  onImport: () => void;
  analysisFrames?: AnalysisFrame[];
  /** Optional full saved-frame stream used by the derived bottom trend curve. */
  trendFrames?: AnalysisFrame[];
  framesLoading?: boolean;
  framesError?: string | null;
  onRetryFrames?: () => void;
  analysisRun?: AnalysisRun | null;
  analysisRuns?:AnalysisRun[];
  onAnalysisRun?:(id:string)=>void;
  events?: VideoEvent[];
  selectedEventId?: string|null;
  onSelectEvent?: (event:VideoEvent)=>void;
  onEventRange?: (event:VideoEvent,start:number,end:number)=>void;
  eventsLocked?: boolean;
  onResetLayout?:()=>void;
  importantOnly?:boolean;
  onImportantOnly?:(value:boolean)=>void;
}

const TABS: { id: DockTab; label: string; icon: ReactNode; badge?: string }[] = [
  { id: "timeline", label: "时间轴", icon: <FilmIcon size={13} /> },
  { id: "curves", label: "测量曲线", icon: <ChartIcon size={13} /> },
];

// 时间轴和测量曲线共用秒为单位的可见窗口。缩放或平移窗口本身不改变播放头。
export function BottomDock({ active,onTabChange,framesLoading=false,framesError=null,onRetryFrames,onViewChange,media, time, duration, onSeek, onImport, analysisFrames = [], trendFrames, analysisRun = null, analysisRuns=[], onAnalysisRun, events = [], selectedEventId=null, onSelectEvent=()=>undefined, onEventRange=()=>undefined, eventsLocked=false,onResetLayout,importantOnly=true,onImportantOnly }: BottomDockProps) {
  const [collapsed, setCollapsed] = useState(false);
  const trackRef = useRef<HTMLDivElement>(null);

  const fps = media?.fps ?? 25;
  const rawTotal = duration || media?.duration_s || 0;
  const total = Number.isFinite(rawTotal) && rawTotal > 0 ? rawTotal : 0;
  const viewport=useTimeViewport(total,media?.id??null),view=viewport.view,span=view.end-view.start;
  useEffect(()=>{onViewChange?.(view);},[view.start,view.end,onViewChange]);
  const shownEvents=importantOnly?events.filter(event=>event.important):events;
  const visibleEvents=shownEvents.filter(event=>event.start_s<=view.end&&event.end_s>=view.start);
  const pendingCount=visibleEvents.filter(event=>event.review_status==="pending").length;
  const focusEvent=(event:VideoEvent)=>{
    const interval=Math.max(.5,(event.end_s-event.start_s)*4),center=(event.start_s+event.end_s)/2;
    viewport.setView(normalizeWindow({start:center-interval/2,end:center+interval/2},total));
  };

  const ticks = useMemo(() => {
    if (!total) return [] as { ratio: number; label: string }[];
    const candidates = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];
    const interval = [.005,.01,.02,.05,.1,.2,...candidates].find((step) => span / step <= 12) ?? Math.ceil(span/10);
    const out: { ratio: number; label: string }[] = [];
    for (let t = Math.ceil(view.start/interval)*interval; t <= view.end + .000001; t += interval) {
      out.push({ ratio: clamp((t-view.start)/span, 0, 1), label: interval < 1 ? `${t.toFixed(interval<.1?3:1)}s` : formatDuration(t) });
    }
    return out;
  }, [total,view,span]);

  const seekFromEvent = (clientX: number) => {
    const node = trackRef.current;
    if (!node || !total) return;
    const rect = node.getBoundingClientRect();
    if (rect.width <= 0) return;
    onSeek(timeAt(clientX,rect.left,rect.width,view));
  };
  const beginDrag = useMouseDrag(seekFromEvent, `${media?.id}:${collapsed}:${active}`);

  return (
    <section className={`dock dock--${active} ${collapsed ? "collapsed" : ""}`} ref={viewport.ref} data-view-start={view.start} data-view-end={view.end}>
      <header className="dock-head">
        <div className="dock-tabs">
          {TABS.map((tab) => (
            <button
              key={tab.id}
              className={`dock-tab ${active === tab.id ? "active" : ""}`}
              onClick={() => {
                onTabChange(tab.id);
                setCollapsed(false);
              }}
            >
              {tab.icon}
              <span>{tab.label}</span>
              {tab.badge && <em>{tab.badge}</em>}
            </button>
          ))}
        </div>
        <div className="dock-right">
          <button className="icon-button tiny" title="恢复默认工作区布局" onClick={onResetLayout}>布局复原</button>
          {media && total > 0 && (
            <span className="dock-time mono">
              {formatTimecode(time, fps)} <i>/</i> {formatTimecode(total, fps)}
            </span>
          )}
          <button
            className="icon-button tiny"
            onClick={() => setCollapsed((v) => !v)}
            title={collapsed ? "展开面板" : "收起面板"}
          >
            {collapsed ? "▴" : "▾"}
          </button>
        </div>
      </header>

      {!collapsed && (
        <div className="dock-body">
          <div className="time-viewport-toolbar" aria-label="时间视图工具">
            <div className="time-window-tools"><button title="时间范围向左移动" onClick={()=>viewport.pan(-.25)}>←</button><button title="缩小时间视图" onClick={()=>viewport.zoom(1.5)}>−</button><button title="显示全部时间" onClick={viewport.reset}>全片</button><button title="放大时间视图" onClick={()=>viewport.zoom(1/1.5)}>＋</button><button title="时间范围向右移动" onClick={()=>viewport.pan(.25)}>→</button></div>
            <span className="time-window-label">{view.start.toFixed(2)}–{view.end.toFixed(2)} s</span>
            {active==="timeline"&&<span className="event-density-count">当前范围 <strong>{visibleEvents.length}</strong> 条，{pendingCount} 待复核</span>}
            {events.length>0&&<label className="time-important-filter"><input type="checkbox" checked={importantOnly} onChange={event=>onImportantOnly?.(event.target.checked)}/>仅重要事件</label>}
            {active==="curves"&&<span className="time-shortcuts">Ctrl+滚轮缩放，Shift+滚轮横移</span>}
          </div>
          {active === "timeline" && (
            <div className="timeline">
              {!media || total <= 0 ? (
                <div className="dock-empty">
                  <InfoIcon size={18} />
                  <span>
                    {media ? "该视频没有可用时长信息，无法绘制时间轴" : "打开一条视频后，这里会显示时间刻度与事件区间"}
                  </span>
                  {!media && (
                    <button className="btn ghost compact" onClick={onImport}>
                      导入视频
                    </button>
                  )}
                </div>
              ) : (
                <>
                  <div
                    className="timeline-track"
                    ref={trackRef}
                    onMouseDown={beginDrag}
                  >
                    <div className="ruler">
                      {ticks.map((tick) => (
                        <div className="tick" key={tick.label + tick.ratio} style={{ left: `${tick.ratio * 100}%` }}>
                          <span>{tick.label}</span>
                        </div>
                      ))}
                    </div>
                    <div className="playhead" style={{ left: `${(time-view.start)/span*100}%`,display:time<view.start||time>view.end?"none":undefined }}>
                      <span className="playhead-grip" />
                    </div>
                  </div>
                  <EventTrack events={shownEvents} total={total} time={time} selectedId={selectedEventId} onSelect={onSelectEvent} onRange={onEventRange} locked={eventsLocked} view={view} onZoomEvent={focusEvent}/>
                </>
              )}
            </div>
          )}

          {active === "curves" && (
            <MeasurementCurves loading={framesLoading} error={framesError} onRetry={onRetryFrames} runs={analysisRuns} onRun={onAnalysisRun} frames={analysisFrames} trendFrames={trendFrames ?? analysisFrames} run={analysisRun} time={time} onSeek={onSeek} events={shownEvents} onSelectEvent={onSelectEvent} view={view}/>
          )}



        </div>
      )}
    </section>
  );
}
