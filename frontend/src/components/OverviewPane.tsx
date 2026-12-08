// 文件职责：汇总项目进度、待处理任务和最近素材，跳转时保留对应的分析或检测记录。
import { useCallback } from "react";
import { api, request } from "../api";
import { useLatestList } from "../hooks/useLatestList";
import { analysisStatusLabels, type ExportCatalogEntry } from "../exportTypes";
import type { ExperimentGroup, MediaAsset, ProjectSummary } from "../types";
import { formatBytes, formatDuration } from "../utils";
import {
  AlertIcon,
  FilmIcon,
  ChartIcon,
  EventIcon,
} from "./Icons";

interface OverviewProps {
  project: ProjectSummary;
  media: MediaAsset[];
  groups: ExperimentGroup[];
  onSelectMedia: (id: string) => void;
  onMenu:(media:MediaAsset,x:number,y:number,trigger:HTMLElement)=>void;
  onWork:(id:string,mode:"analysis"|"events",runId:string|null,passId?:string|null)=>void;
  onImport: () => void;
  onRelink:(media:MediaAsset)=>void;
}

export function OverviewPane({
  project,
  media,
  groups,
  onSelectMedia,
  onMenu,
  onWork,
  onImport,
  onRelink,
}: OverviewProps) {
  // 概览沿用导出目录的统计口径，但始终按每条素材最近一次分析统计。
  const loadCatalog = useCallback((signal: AbortSignal) =>
    request<ExportCatalogEntry[]>("/exports/catalog?run_scope=latest", { signal }), [media]);
  const { data: catalog, error: catalogError, loading, retry } = useLatestList(project.id, loadCatalog);
  const catalogLoaded = !loading || catalog.length > 0;
  const totalDuration = media.reduce((sum, item) => sum + (item.duration_s ?? 0), 0);
  const totalBytes = media.reduce((sum, item) => sum + item.size_bytes, 0);
  const missing = media.filter((item) => item.status !== "online").length;

  return (
    <div className="overview">
      <div className="overview-head">
        <div>
          <h2>项目概览</h2>
          {project.description&&<p className="overview-sub">{project.description}</p>}
        </div>
      </div>

      <div className="project-progress analysis-summary" aria-label="项目分析进度" aria-busy={!catalogLoaded}>
        {!catalogLoaded?<div className="summary-placeholder">正在读取项目进度…</div>:catalogError&&!catalog.length?<div className="summary-placeholder">分析进度暂不可用</div>:<>
          <div className="summary-metric analyzed" title="最近一次分析已完成的视频数量"><div><span>已分析</span><strong>{catalog.filter(c=>c.latest_status==="completed").length}<small> / {media.length}</small></strong></div><ChartIcon size={20}/></div>
          <div className="summary-metric pending" title="最近分析下全部检测历史的待复核事件"><div><span>待复核</span><strong>{catalog.reduce((sum,c)=>sum+c.pending_events,0)}</strong></div><EventIcon size={20}/></div>
          <div className="summary-metric failed" title="最近分析失败或中断的视频数量"><div><span>分析异常</span><strong>{catalog.filter(c=>c.latest_status==="failed"||c.latest_status==="interrupted").length}</strong></div><AlertIcon size={20}/></div>
        </>}
      </div>
      {catalogError&&<p className="form-error" role="alert">无法读取分析进度：{catalogError} <button className="btn ghost compact" onClick={retry}>重试</button></p>}
      <section className="card project-next"><header className="card-head"><h3>待处理</h3></header>
        <div className="project-next-list">{media.map(item=>{const row=catalog.find(c=>c.media_id===item.id);if(!row)return null;
          const unfinished=!!row.latest_status&&row.latest_status!=="completed";
          if(row.calibrated&&row.run_count>0&&!unfinished&&!row.pending_events&&item.status==="online")return null;
          return <div key={item.id}><strong>{item.display_name}</strong>
            <div className="project-next-actions">
              {item.status!=="online"?<button className="status-action offline" onClick={()=>onRelink(item)}>已离线</button>:<>
                {!row.calibrated&&<button className="status-action uncalibrated" onClick={()=>onWork(item.id,"analysis",row.latest_run_id)}>未标定</button>}
                {!row.run_count&&<button className="status-action not-analyzed" onClick={()=>onWork(item.id,"analysis",null)}>未分析</button>}
                {unfinished&&<button className={`status-action ${row.latest_status==="running"||row.latest_status==="cancelling"?"running":"failed"}`} title={analysisStatusLabels[row.latest_status!]??row.latest_status!} onClick={()=>onWork(item.id,"analysis",row.latest_run_id)}>{row.latest_status==="running"?"分析中":row.latest_status==="cancelling"?"停止中":"需重试"}</button>}
                {row.pending_events>0&&<button className="status-action pending" title={`${row.pending_events} 条事件待复核`} onClick={()=>onWork(item.id,"events",row.latest_run_id,row.pending_pass_id)}>待复核</button>}
              </>}
            </div>
          </div>;})}</div>
        {!catalogError&&catalog.length>0&&catalog.every(c=>c.calibrated&&c.run_count>0&&!c.pending_events&&c.latest_status==="completed")&&missing===0&&<p className="task-muted">暂无待处理事项</p>}
      </section>
      <div className="stat-grid">
        <StatCard label="视频素材" value={String(media.length)} unit="条" hint={`${groups.length} 个实验组`} />
        <StatCard label="总时长" value={formatDuration(totalDuration)} unit="" />
        <StatCard label="素材体积" value={formatBytes(totalBytes)} unit="" />
        <StatCard
          label="离线文件"
          value={String(missing)}
          unit="条"
          hint={missing ? "需要重新关联" : "全部可播放"}
          tone={missing ? "danger" : "ok"}
        />
      </div>

      <div className="overview-columns">
        <section className="card media-card-list">
          <header className="card-head">
            <h3>最近导入</h3>
            <button className="link-button" onClick={onImport}>
              继续导入
            </button>
          </header>
          {media.length === 0 ? (
            <div className="empty-block">
              <FilmIcon size={28} />
              <p>项目还没有视频</p>
              <span>支持 MP4 / MOV / AVI / MKV 等格式，可一次选择多个文件</span>
              <button className="btn primary compact" onClick={onImport}>
                选择视频文件
              </button>
            </div>
          ) : (
            <div className="media-grid">
              {[...media].sort((a,b)=>b.imported_at.localeCompare(a.imported_at)).slice(0, 6).map((item) => (
                <button key={item.id} className="media-tile" onClick={() => onSelectMedia(item.id)} onContextMenu={e=>{e.preventDefault();onMenu(item,e.clientX,e.clientY,e.currentTarget);}}>
                  <div className="media-thumb">
                    {item.status === "online" ? (
                      <img
                        src={api.thumbnailUrl(item.id, Math.min(1, (item.duration_s ?? 1) * 0.1), 320)}
                        alt={item.display_name}
                        loading="lazy"
                      />
                    ) : (
                      <span className="thumb-missing">
                        <AlertIcon size={18} /> 文件离线
                      </span>
                    )}
                    <span className="thumb-duration">{formatDuration(item.duration_s)}</span>
                  </div>
                  <div className="media-tile-text">
                    <strong>{item.display_name}</strong>
                    <span>
                      {item.width}×{item.height}　{item.fps ?? "?"} fps　{item.codec ?? "未知"}
                    </span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </section>

      </div>
    </div>
  );
}

function StatCard({
  label,
  value,
  unit,
  hint,
  tone,
}: {
  label: string;
  value: string;
  unit: string;
  hint?: string;
  tone?: "ok" | "danger";
}) {
  return (
    <div className={`stat-card ${tone ?? ""}`}>
      <span className="stat-label">{label}</span>
      <div className="stat-value">
        {value}
        {unit && <em>{unit}</em>}
      </div>
      {hint&&<span className="stat-hint">{hint}</span>}
    </div>
  );
}
