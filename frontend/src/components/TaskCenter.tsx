// 文件职责：显示队列与历史，组织批分析、失败重试及事件云端发送确认。
// 后端串行执行本地视觉任务，云端任务由独立队列调度。
// 本页根据持久化任务状态显示结果。
import {useEffect,useState} from "react";
import type {MediaAsset} from "../types";
import { useLatestList } from "../hooks/useLatestList";
import {boot} from "../api";
import {taskApi,type Task,type ProcessingOptions,type Preflight,type CloudState,type CloudPreview,type Candidate} from "../taskApi";
import {eventLabels,type EventType} from "../eventTypes";
import {Modal} from "./Modal";
import { analysisProgressHint, formatDateTime, parseStoredDateTime } from "../utils";

const statusLabels:Record<string,string>={blocked:"等待前序分析",queued:"排队中",running:"运行中",pausing:"正在暂停",paused:"已暂停",cancelling:"正在停止",cancelled:"已取消",completed:"已完成",failed:"失败",interrupted:"已中断",waiting:"等待配置或预算",skipped:"已跳过"};
const kinds:Record<string,string>={batch:"批量分析",analysis:"本地分析",events:"事件检测",cloud:"云端语义",proxy:"兼容代理"};
const defaults:ProcessingOptions={segment_s:30,adaptive:false,change_threshold:12,dense_interval_s:.04,dense_window_s:1};

export function TaskCenter({media,onOpen,onConfigure}:{media:MediaAsset[];onOpen:(id:string,task?:Task)=>void;onConfigure:()=>void}) {
 const [historyFilter,setHistoryFilter]=useState("all");
 const [tab,setTab]=useState<"queue"|"batch"|"cloud">("queue");
 const [selected,setSelected]=useState<string[]>([]),[options,setOptions]=useState(defaults),[detect,setDetect]=useState(true);
 const [checks,setChecks]=useState<Preflight[]|null>(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
 const [cloud,setCloud]=useState<CloudState|null>(null),[candidates,setCandidates]=useState<Candidate[]>([]),[eventIds,setEventIds]=useState<string[]>([]);
 const [cloudRead, setCloudRead] = useState({ loading: false, error: "" });
 const [cloudReload, setCloudReload] = useState(0);
 const [proxyPreview,setProxyPreview]=useState<string|null>(null);
 const [preview,setPreview]=useState<CloudPreview|null>(null),[retryId,setRetryId]=useState<string|null>(null),[approved,setApproved]=useState(false);
 const { data: tasks, loading: tasksLoading, error: taskReadError, retry: refreshTasks } =
   useLatestList("project-tasks", taskApi.list, 0, 1000);
 useEffect(() => {
   if (tab !== "cloud") return;
   let controller: AbortController | undefined;
   const load = () => {
     controller?.abort();
     const request = new AbortController();
     controller = request;
     setCloudRead({ loading: true, error: "" });
     void Promise.all([taskApi.cloud(request.signal), taskApi.candidates(request.signal)])
       .then(([config, items]) => {
         if (request.signal.aborted) return;
         setCloud(config);
         setCandidates(items);
         setCloudRead({ loading: false, error: "" });
       })
       .catch(failure => {
         if (!request.signal.aborted) setCloudRead({ loading: false, error: (failure as Error).message });
       });
   };
   load();
   window.addEventListener("flamesense-ai-settings", load);
   return () => { controller?.abort(); window.removeEventListener("flamesense-ai-settings", load); };
 }, [tab, cloudReload]);
 // 写入成功后让旧列表请求失效，避免轮询用较早的状态覆盖刚提交的操作。
 const perform = async (action: () => Promise<void>) => {
   if (busy) return;
   setBusy(true);
   setError("");
   try { await action(); refreshTasks(); }
   catch (failure) { setError((failure as Error).message); }
   finally { setBusy(false); }
 };
 const terminal=(task:Task)=>["completed","failed","cancelled","interrupted","skipped"].includes(task.status);
 const title=(task:Task)=>`${kinds[task.task_type]??task.task_type}　${task.payload.name??media.find(item=>item.id===task.payload.media_id)?.display_name??task.id.slice(0,8)}`;
 const resultLabel=(task:Task)=>task.task_type==="events"?"进入对应复核":task.task_type==="analysis"?"查看对应分析":"查看视频";
 const actions=(task:Task)=><div className="task-actions">{task.task_type==="proxy"&&task.checkpoint&&task.payload.media_id&&<button className="btn ghost compact" onClick={()=>setProxyPreview(task.payload.media_id!)}>预览首段</button>}{task.payload.media_id&&<button className="btn ghost compact task-result" onClick={()=>onOpen(task.payload.media_id!,task)}>{resultLabel(task)}</button>}{["blocked","queued","running","paused","waiting"].includes(task.status)&&task.task_type!=="batch"&&<button className="btn ghost compact" disabled={busy} onClick={()=>void perform(async()=>{await taskApi.action(task.id,"cancel");})}>取消</button>}{["paused","failed","cancelled","interrupted","waiting","skipped"].includes(task.status)&&task.task_type!=="batch"&&<button className="btn ghost compact" disabled={busy} onClick={()=>showRetry(task)}>{task.task_type==="cloud"?"预览并重试":task.task_type==="analysis"&&task.run_id?"从检查点继续":"重试"}</button>}</div>;
 const elapsed=(task:Task)=>{if(task.status==="paused")return "已暂停";if(!task.started_at)return terminal(task)?"未记录":"未开始";if(!task.finished_at)return "运行中";const seconds=Math.max(0,Math.round((parseStoredDateTime(task.finished_at)-parseStoredDateTime(task.started_at))/1000));return Number.isFinite(seconds)?`${Math.floor(seconds/60)}分 ${seconds%60}秒`:"未记录";};
 // 预检绑定当前素材和处理选项。改动后清除旧结果，要求按新条件重新预检。
 const toggle=(id:string)=>{setChecks(null);setSelected(values=>values.includes(id)?values.filter(item=>item!==id):[...values,id]);};
 const changeOption=(patch:Partial<ProcessingOptions>)=>{setOptions(value=>({...value,...patch}));setChecks(null);};
 const showRetry=(task:Task)=>void perform(async()=>{if(task.task_type==="cloud"&&task.payload.draft_id){setPreview(await taskApi.draft(task.payload.draft_id));setRetryId(task.id);setApproved(false);}else await taskApi.action(task.id,"resume");});
 return <section className="task-center" aria-label="任务中心">
  <header className="task-center-head"><div><h2>任务中心</h2></div><nav>{([["queue","任务记录"],["batch","批量分析"],["cloud","云端描述"]] as const).map(([id,label])=><button key={id} className={`btn ${tab===id?"primary":"ghost"}`} onClick={()=>{setTab(id);setError("");}}>{label}</button>)}</nav></header>
  {error&&<div className="form-error" role="alert">{error}</div>}
  {tab==="queue"&&taskReadError&&<div className="form-error" role="alert">{taskReadError} <button className="btn ghost compact" onClick={refreshTasks}>重试</button></div>}
  {tab==="queue"&&tasksLoading&&!tasks.length&&<p role="status">正在读取任务…</p>}
  <div className="task-center-body">
  {tab==="queue"&&<div className="task-list">
   <h3>进行中的任务　{tasks.filter(t=>!terminal(t)).length}</h3>
   {tasks.filter(t=>!terminal(t)).map(task=><article className="task-row" key={task.id} data-task-id={task.id}>
    <div className="task-row-title"><strong>{title(task)}</strong><span>{statusLabels[task.status]??task.status}</span></div>
    <progress value={task.progress} max={1}/><small className="task-identification">{formatDateTime(task.created_at,"second")}　记录 {task.id.slice(0,8)}</small>
    <div className="task-muted">{task.current_stage}　{Math.floor(task.progress*100)}%
      {task.analysis_phase&&<>　{task.processed_frames?.toLocaleString()} 个采样帧　{analysisProgressHint(task.analysis_phase,task.remaining_seconds)}</>}
      {task.retry_count>0&&<>　重试 {task.retry_count}</>}</div>{actions(task)}
   </article>)}
   {!tasksLoading&&!taskReadError&&!tasks.some(t=>!terminal(t))&&<p className="task-muted">暂无进行中的任务</p>}
   <div className="task-history-head"><h3>历史记录</h3><label>状态<select aria-label="任务历史筛选" value={historyFilter} onChange={e=>setHistoryFilter(e.target.value)}><option value="all">全部</option>{["completed","failed","cancelled","interrupted","skipped"].map(id=><option key={id} value={id}>{statusLabels[id]}</option>)}</select></label></div>
   <div className="task-table-scroll"><table className="task-history-table"><thead><tr><th>任务 / 记录</th><th>创建时间</th><th>耗时</th><th>状态</th><th>关联记录</th><th>结果 / 操作</th></tr></thead><tbody>
    {tasks.filter(t=>terminal(t)&&(historyFilter==="all"||t.status===historyFilter)).map(task=><tr className={task.status==="completed"?"task-completed":""} key={task.id} data-task-id={task.id}>
     <td><strong>{title(task)}</strong><small className="task-identification" title={task.id}>记录 {task.id.slice(0,8)}</small>{task.error_message&&<p className="form-error">{task.error_message}</p>}{task.result&&<details><summary>待核对的云端描述</summary><pre className="cloud-response">{task.result.response_text}</pre></details>}</td>
     <td>{formatDateTime(task.created_at,"second")}</td><td>{elapsed(task)}</td><td><span className={`task-status ${task.status}`}>{statusLabels[task.status]??task.status}</span></td>
     <td title={task.run_id??undefined}>{task.run_id?`${task.task_type==="events"?"检测":"分析"} ${task.run_id.slice(0,8)}`:"—"}{task.payload.analysis_run_id&&<small>分析 {task.payload.analysis_run_id.slice(0,8)}</small>}</td><td>{actions(task)}</td>
    </tr>)}
   </tbody></table></div>
   {!tasksLoading&&!taskReadError&&!tasks.some(t=>terminal(t)&&(historyFilter==="all"||t.status===historyFilter))&&<p className="task-muted">当前筛选无任务</p>}
  </div>}
  {tab==="batch"&&<div className="task-batch"><h3>选择视频</h3><p className="task-muted">使用每条视频已保存的轴线、ROI 与标定；异常素材会单独跳过。</p><div className="task-media-list">{media.map(item=><label key={item.id}><input type="checkbox" checked={selected.includes(item.id)} onChange={()=>toggle(item.id)}/>{item.display_name}</label>)}</div>
   <fieldset><legend>长视频处理</legend><label>检查点间隔（秒）<input type="number" min="0.1" max="600" step="1" value={options.segment_s} onChange={e=>changeOption({segment_s:Number(e.target.value)})}/></label><label><input type="checkbox" checked={options.adaptive} onChange={e=>changeOption({adaptive:e.target.checked})}/>变化时加密采样</label>{options.adaptive&&<div className="task-options"><label>变化阈值<input type="number" min="1" max="255" value={options.change_threshold} onChange={e=>changeOption({change_threshold:Number(e.target.value)})}/></label><label>加密间隔（秒）<input type="number" min="0.04" max="1" step="0.01" value={options.dense_interval_s} onChange={e=>changeOption({dense_interval_s:Number(e.target.value)})}/></label><label>持续加密（秒）<input type="number" min="0.1" max="10" step="0.1" value={options.dense_window_s} onChange={e=>changeOption({dense_window_s:Number(e.target.value)})}/></label></div>}<p className="task-muted">加密采样仍可能漏掉短暂熔滴。</p><label><input type="checkbox" checked={detect} onChange={e=>{setDetect(e.target.checked);setChecks(null);}}/>每条分析完成后检测候选事件（使用默认规则）</label></fieldset>
   <div className="task-actions"><button className="btn ghost" disabled={busy||!selected.length} onClick={()=>void perform(async()=>{setChecks(await taskApi.preflight(selected,options,detect));})}>检查所选视频</button><button className="btn primary" disabled={busy||!checks?.some(item=>item.ready)} onClick={()=>void perform(async()=>{await taskApi.batch(selected,options,detect);setChecks(null);setTab("queue");})}>加入批量队列</button></div>
   {checks&&<div className="preflight-results">{checks.map(item=><p key={item.media_id}><strong>{item.name??item.media_id}</strong>　{item.ready?"可以分析":"将跳过"}{item.algorithm_label&&<>　{item.algorithm_label}</>}　{item.error??item.warnings.join("；")}</p>)}</div>}
  </div>}
  {tab==="cloud"&&cloudRead.loading&&!cloud&&<p role="status">正在读取服务设置和事件…</p>}
  {tab==="cloud"&&cloudRead.error&&<div className="form-error" role="alert">{cloudRead.error} <button className="btn ghost compact" onClick={()=>setCloudReload(value=>value+1)}>重试</button></div>}
  {tab==="cloud"&&cloud&&<div className="cloud-settings"><div className="cloud-config-summary"><p>当前模型：{cloud.config.model||"尚未配置"}　密钥{cloud.has_key?"已保存":"未配置"}</p><button className="btn" onClick={onConfigure}>打开 AI 服务设置</button></div>
   <h3>选择待描述事件</h3><div className="cloud-candidate-list">{candidates.map(item=><label key={item.id}><input type="checkbox" checked={eventIds.includes(item.id)} onChange={()=>setEventIds(values=>values.includes(item.id)?values.filter(id=>id!==item.id):[...values,item.id])}/>{item.important?"★ ":""}{item.display_name}　{eventLabels[item.ai_type as EventType]??item.ai_type}　{item.ai_start_s.toFixed(2)}–{item.ai_end_s.toFixed(2)} s</label>)}</div><button className="btn primary" disabled={busy||!eventIds.length} onClick={()=>void perform(async()=>{setPreview(await taskApi.preview(eventIds));setRetryId(null);setApproved(false);})}>生成发送预览</button>
  </div>}
  </div>
  {proxyPreview&&<Modal title="兼容代理首段预览" width={820} onClose={()=>setProxyPreview(null)}><p>完整视频仍在处理中。</p><video className="proxy-segment-preview" controls src={`${boot.apiBase}/media/${encodeURIComponent(proxyPreview)}/proxy/preview?flame_token=${encodeURIComponent(boot.token)}`}/></Modal>}
  {preview&&<Modal title="确认云端发送内容" onClose={()=>{setPreview(null);setApproved(false);}} width={820}><div className="cloud-preview"><p>接收地址：{preview.endpoint}<br/>模型：{preview.model}　{preview.images.length} 张 JPEG　最大输出 {preview.max_output_tokens} token</p><p>{preview.prompt}</p><div className="cloud-preview-images">{preview.images.map((item,index)=><figure key={index}><img src={item.data_url} alt={`证据帧 ${item.time_s.toFixed(2)} 秒`}/><figcaption>{item.time_s.toFixed(2)} s　原帧 {item.frame_index}　{Math.ceil(item.bytes/1024)} KB</figcaption></figure>)}</div><details><summary>随图片发送的事件信息</summary><pre>{JSON.stringify(preview.events,null,2)}</pre></details><label><input type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/>我确认将上述图片与事件信息发送至该服务</label>{error&&<p className="form-error">{error}</p>}</div><div className="modal-foot"><button className="btn ghost" onClick={()=>setPreview(null)}>返回</button><button className="btn primary" disabled={!approved||busy} onClick={()=>void perform(async()=>{if(retryId)await taskApi.action(retryId,"retry",true);else await taskApi.submit(preview.draft_id);setPreview(null);setTab("queue");})}>{retryId?"确认重新发送":"确认发送"}</button></div></Modal>}
 </section>;
}
