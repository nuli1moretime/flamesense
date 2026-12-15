// 文件职责：显示检测历史、候选列表和视频复核操作。事件写入委托给事件控制器。
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { AnalysisRun } from "../analysisTypes";
import { groupEventCandidates } from "../eventGrouping";
import { eventApi } from "../eventApi";
import { eventLabels, reviewLabels, type EventType, type ReviewRecord, type VideoEvent, type EventRules } from "../eventTypes";
import type { EventController } from "../hooks/useEvents";
import { formatDateTime } from "../utils";
import { Modal } from "./Modal";

const passLabels:Record<string,string>={running:"检测中",cancelling:"正在取消",completed:"完成",cancelled:"已取消",failed:"失败",interrupted:"中断"};
interface EventPanelProps {
  controller: EventController;
  runs: AnalysisRun[];
  runId: string | null;
  onRun: (id: string) => void;
  onSelect: (event: VideoEvent) => void;
  sourceMatches: boolean;
  dataOpen: boolean;
  onToggleData: () => void;
}

export function EventPanel({controller:c,runs,runId,onRun,onSelect,sourceMatches,dataOpen,onToggleData}: EventPanelProps) {
  const [filter,setFilter]=useState("pending"),[typeFilter,setTypeFilter]=useState("all"),[checked,setChecked]=useState<string[]>([]);
  const {importantOnly,setImportantOnly}=c;
  const [grouped,setGrouped]=useState(true);
  const [autoNext,setAutoNext]=useState(true);
  const [editing,setEditing]=useState(false);
  const listRef=useRef<HTMLDivElement>(null);
  useEffect(()=>{setChecked([]);setTypeFilter("all");setEditing(false);},[c.passId]);
  const selected=c.selected;
  const pendingCount=c.events.filter(event=>event.review_status==="pending").length;
  const selection=useRef({passId:c.passId,eventId:selected?.id});
  selection.current={passId:c.passId,eventId:selected?.id};
  useEffect(()=>{
    setEditing(false);
    const list=listRef.current;
    const activeRow=list?.querySelector(".event-row.selected");
    if (!list || !activeRow) return;
    const row=activeRow.getBoundingClientRect(), viewport=list.getBoundingClientRect();
    if (row.top<viewport.top) list.scrollTop+=row.top-viewport.top;
    else if (row.bottom>viewport.bottom) list.scrollTop+=row.bottom-viewport.bottom;
  },[selected?.id]);
  const visible=c.events.filter(event=>(filter==="all"||event.review_status===filter)&&(typeFilter==="all"||event.type===typeFilter)&&(!importantOnly||event.important));
  const groups=grouped?groupEventCandidates(visible):visible.map(event=>[event]);
  // 批量判定只应用到当前筛选中的普通待复核事件。
  const batch=visible.filter(event=>checked.includes(event.id)&&!event.important&&event.review_status==="pending");
  const run=runs.find(item=>item.id===runId);
  const dropletAvailable=run?.droplet_data_available!==false;
  const pass=c.activePass;
  const passStatus=pass?.status==="running"
    ? pass.progress<.5?"读取测量与轮廓":"跟踪下落目标"
    : pass?passLabels[pass.status]:null;
  // 自动跳转和手动下一条采用相同的候选顺序和类型筛选。
  const current=c.events.findIndex(event=>event.id===c.selectedId);
  const matchesPending=(event:VideoEvent)=>event.review_status==="pending"&&(!importantOnly||event.important)&&(typeFilter==="all"||event.type===typeFilter);
  const pending=c.events.find(matchesPending);
  const nextPending=c.events.slice(current+1).find(matchesPending)??c.events.find(event=>event.id!==c.selectedId&&matchesPending(event));
  const nextEvent=nextPending??(!selected?pending:undefined);
  const decide=async(action:"confirm"|"reject")=>{
    if (!selected || !sourceMatches || c.busy) return;
    const saved=await c.edit(selected,{action});
    if (saved && autoNext && nextPending && selection.current.passId===c.passId && selection.current.eventId===selected.id) {
      onSelect(nextPending);
    }
  };
  const number=(key:Exclude<keyof EventRules,"include_shape_changes">,label:string,min:number,step:number,max?:number)=><label className="field compact" key={key}><span>{label}</span><input type="number" min={min} max={max} step={step} value={c.rules[key]} onChange={event=>c.setRules({...c.rules,[key]:Number(event.target.value)})}/></label>;
  return <aside className="inspector analysis-panel event-panel">
    <header className="inspector-head"><span>事件复核</span><span className="review-pending-count">{pendingCount} 条待复核</span><button className="btn compact review-data-toggle" aria-pressed={dataOpen} onClick={onToggleData}>{dataOpen?"收起数据区":"展开数据区"}</button></header>
    <details className="review-settings" open={!pass}><summary>检测来源与规则 <span>{pass?`${passStatus}　${Math.floor(pass.progress*100)}%`:"选择分析记录"}</span></summary>
    <div className="review-settings-body">
      <section className="inspector-section">
        <label className="field compact"><span>测量分析记录</span><select aria-label="事件分析记录" value={runId??""} onChange={event=>onRun(event.target.value)}><option value="" disabled>请先完成测量分析</option>{runs.map(item=><option value={item.id} key={item.id}>{formatDateTime(item.created_at,"second")}　{item.status==="completed"?"已完成":item.status}</option>)}</select></label>
        <details><summary>候选检测规则</summary><div className="event-rule-grid">
          {number("persistence_s","状态持续时间 s",.1,.1)}{number("min_frames","最少连续采样帧",2,1)}
          {number("extinction_fraction","熄灭面积比例（相对燃烧期）",.01,.01,.99)}
          {number("reignition_fraction","复燃面积比例（相对燃烧期）",.01,.01,1)}
          {number("min_main_area_px","有焰最小面积 px²",1,1)}
          {number("cooldown_s","同类事件冷却 s",0,.1)}
          {number("jump_min_px","跳跃最小抬升 px",1,1)}
          {number("jump_speed_px_s","跳跃触发速度 px/s",1,1)}
          {number("jump_hold_s","跳跃持续时间 s",.1,.1)}
          {dropletAvailable&&<>{number("droplet_min_area_px","熔滴最小面积 px²",3,1)}{number("droplet_motion_px","熔滴最小下移 px",1,1)}</>}
          <label className="check-row"><input type="checkbox" checked={c.rules.include_shape_changes} onChange={event=>c.setRules({...c.rules,include_shape_changes:event.target.checked})}/>检测面积及形态突变</label>
          {c.rules.include_shape_changes && <>{number("area_ratio","增强/减弱面积倍数",1.2,.1)}{number("morphology_ratio","形态宽高比倍数",1.2,.1)}</>}
        </div></details>
        <p className="field-note">采样间隔 {run?.config.sample_interval_s??"—"} s</p>
        <button className="btn primary compact" disabled={c.busy||c.running||run?.status!=="completed"||!sourceMatches} onClick={()=>void c.start()}>检测候选事件</button>
        {c.running&&<button className="btn ghost compact" disabled={c.busy} onClick={()=>void c.cancel()}>取消检测</button>}
        {c.passes.length>0&&<label className="field compact"><span>检测历史</span><select aria-label="事件检测历史" value={c.passId??""} onChange={event=>c.setPassId(event.target.value)}>{c.passes.map(item=><option value={item.id} key={item.id}>{formatDateTime(item.created_at,"second")}　{passLabels[item.status]} {Math.round(item.progress*100)}%</option>)}</select></label>}
        {c.activePass&&<details><summary>本次检测的冻结规则</summary><pre className="event-json">{JSON.stringify(c.activePass.config.rules,null,2)}</pre></details>}
        {c.activePass?.error_message&&<div className="form-error">{c.activePass.error_message}</div>}
        {!sourceMatches&&<div className="form-error">原视频已变化，本次记录仅供查看。</div>}
      </section>
    </div></details>
    {c.error&&<div className="form-error review-error" role="alert">{c.error}<button className="btn ghost compact" onClick={c.retry}>重试</button></div>}
    {run?.status==="completed"&&run.has_frame_droplet_observations===false&&<p className="review-data-note">
      {dropletAvailable
        ?"此分析仅用采样帧轮廓检测熔滴，可能漏掉采样点之间的短暂熔滴。"
        :"此分析缺少熔滴检测数据。请开启「逐帧亮斑观察」后重新分析。"}
    </p>}
    {c.activePass?.config.bottom_data_available===false&&<p className="review-data-note">该记录缺少火焰底部位置。重新分析视频后可检测火焰跳跃。</p>}
    <section className="inspector-section review-queue" aria-label="候选事件">
        <div className="event-filters"><select aria-label="事件复核状态筛选" value={filter} onChange={event=>setFilter(event.target.value)}><option value="all">全部状态</option>{Object.entries(reviewLabels).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select><select aria-label="事件类型筛选" value={typeFilter} onChange={event=>setTypeFilter(event.target.value)}><option value="all">全部类型</option>{Object.entries(eventLabels).filter(([id])=>id!=="flame_front"||c.events.some(event=>event.type===id)).map(([id,label])=><option key={id} value={id}>{label}</option>)}</select></div>
        <div className="review-queue-tools"><span className="section-label">{visible.length} 条候选</span>
        <details className="review-list-options"><summary>筛选选项</summary>
          <label className="check-row"><input type="checkbox" checked={importantOnly} onChange={event=>setImportantOnly(event.target.checked)}/>仅看重要事件</label>
          <label className="check-row"><input type="checkbox" checked={grouped} onChange={e=>setGrouped(e.target.checked)}/>合并相邻同类事件</label>
        </details></div>
        <div className="event-list" ref={listRef}>{groups.map(items=>{const rows=items.map(event=><div className={`event-row ${selected?.id===event.id?"selected":""}`} key={event.id}>
          <input aria-label={`选择批量事件 ${event.id}`} type="checkbox" disabled={event.important||event.review_status!=="pending"||c.busy} checked={checked.includes(event.id)} onChange={e=>setChecked(previous=>e.target.checked?[...previous,event.id]:previous.filter(id=>id!==event.id))}/>
          <button type="button" aria-pressed={selected?.id===event.id} disabled={c.busy} onClick={()=>onSelect(event)} title={event.ai_description}>
            <strong>{eventLabels[event.type]} {event.important&&<em>逐条</em>}</strong><span>{event.start_s.toFixed(2)}–{event.end_s.toFixed(2)} s　{reviewLabels[event.review_status]}</span></button>
        </div>);return items.length===1?rows:<details className="event-candidate-group" key={items[0].id} open={items.some(e=>e.id===selected?.id)||undefined}><summary>{eventLabels[items[0].type]}　{items.length} 条　{reviewLabels[items[0].review_status]}<span>{items[0].start_s.toFixed(2)}–{items.at(-1)!.end_s.toFixed(2)} s　展开逐条复核</span></summary>{rows}</details>;})}</div>
        {!visible.length&&c.loading&&<p role="status">正在读取事件…</p>}
        {!visible.length&&!c.loading&&!c.error&&<p className="field-note">{c.activePass?.status==="completed"?"当前筛选无候选":"尚无检测结果"}</p>}
        {visible.some(event=>!event.important&&event.review_status==="pending")&&<div className="review-batch-tools"><button className="btn ghost compact" disabled={c.busy} onClick={()=>setChecked(visible.filter(event=>!event.important&&event.review_status==="pending").map(event=>event.id))}>选择可批量项</button><div className="analysis-actions"><button className="btn ghost compact" disabled={!batch.length||c.busy||!sourceMatches} onClick={()=>void c.batch(batch,"confirm")}>批量确认 {batch.length||""}</button><button className="btn ghost compact" disabled={!batch.length||c.busy||!sourceMatches} onClick={()=>void c.batch(batch,"reject")}>批量驳回</button></div></div>}
    </section>
    <section className="event-detail review-decision-bar" aria-label="当前事件复核" data-event-id={selected?.id}>
      {selected&&<>
        <header className="review-selection">
          <div><h3>{eventLabels[selected.type]}</h3><span>{selected.start_s.toFixed(2)}–{selected.end_s.toFixed(2)} s</span></div>
          <span className={`review-status ${selected.review_status}`}>{reviewLabels[selected.review_status]}</span>
          <button type="button" className="btn ghost compact" disabled={!sourceMatches||c.busy} onClick={()=>setEditing(true)}>编辑事件</button>
        </header>
        {!sourceMatches&&<p className="field-note">原视频已变化，复核已锁定。</p>}
        <div className="analysis-actions review-decision-actions">
          <button type="button" className="btn primary" disabled={!sourceMatches||c.busy||selected.review_status==="confirmed"}
            onClick={()=>void decide("confirm")}>确认事件</button>
          <button type="button" className="btn" disabled={!sourceMatches||c.busy||selected.review_status==="rejected"}
            onClick={()=>void decide("reject")}>驳回事件</button>
        </div>
      </>}
      <div className="review-decision-options">
        {selected?<label className="check-row"><input type="checkbox" checked={autoNext} disabled={c.busy} onChange={e=>setAutoNext(e.target.checked)}/>复核后自动下一条</label>
          :<span className="field-note">选择候选事件</span>}
        <button type="button" className="btn ghost compact" disabled={c.busy||!nextEvent}
          onClick={()=>{if(nextEvent)onSelect(nextEvent);}}>下一条待复核</button>
      </div>
    </section>
    {editing&&selected&&createPortal(<EventEditor key={`${selected.id}:${selected.version}`} event={selected} controller={c}
      locked={!sourceMatches} onClose={()=>setEditing(false)}/>,document.body)}
  </aside>;
}

function EventEditor({event,controller:c,locked,onClose}: {
  event: VideoEvent; controller: EventController; locked: boolean; onClose: () => void;
}) {
  const [type,setType]=useState<EventType>(event.type);
  const [start,setStart]=useState(String(event.start_s));
  const [end,setEnd]=useState(String(event.end_s));
  const [note,setNote]=useState(event.note??"");
  const [history,setHistory]=useState<ReviewRecord[]>([]);
  const [historyError,setHistoryError]=useState<string|null>(null);
  useEffect(()=>{
    let active=true;
    void eventApi.history(event.media_id,event.id).then(rows=>{if(active)setHistory(rows);})
      .catch((error: Error)=>{if(active)setHistoryError(error.message);});
    return ()=>{active=false;};
  },[event.media_id,event.id,event.version]);

  const from=Number(start), to=Number(end);
  const invalid=!start.trim()||!end.trim()||!Number.isFinite(from)||!Number.isFinite(to)||from<0||to<from;
  const changed=type!==event.type||from!==event.start_s||to!==event.end_s||note!==(event.note??"");
  const apply=async(action:"edit"|"undo")=>{
    const saved=await c.edit(event,action==="undo"?{action}:{action,final_type:type,final_start_s:from,final_end_s:to,note});
    if (saved) onClose();
  };

  return <Modal title="编辑事件" onClose={()=>{if(!c.busy)onClose();}}
    footer={<>
      <button type="button" className="btn ghost" disabled={locked||c.busy||!history.length||history.at(-1)?.action==="undo"}
        onClick={()=>void apply("undo")}>撤销最近操作</button>
      <button type="button" className="btn primary" disabled={locked||c.busy||invalid||!changed}
        onClick={()=>void apply("edit")}>保存修改</button>
    </>}>
    <div className="review-edit-form">
      <label className="field compact"><span>事件类型</span>
        <select value={type} onChange={e=>setType(e.target.value as EventType)}>
          {Object.entries(eventLabels).filter(([id])=>id!=="flame_front"||event.type===id)
            .map(([id,label])=><option value={id} key={id}>{label}</option>)}
        </select>
      </label>
      <div className="event-rule-grid">
        <label className="field compact"><span>起点（秒）</span>
          <input type="number" min="0" step=".01" value={start} onChange={e=>setStart(e.target.value)}/>
        </label>
        <label className="field compact"><span>终点（秒）</span>
          <input type="number" min="0" step=".01" value={end} onChange={e=>setEnd(e.target.value)}/>
        </label>
      </div>
      <label className="field compact"><span>复核备注</span>
        <textarea maxLength={2000} value={note} onChange={e=>setNote(e.target.value)}/>
      </label>
      {invalid&&<div className="form-error" role="alert">请填写有效的起止时间，终点应在起点之后或与起点相同。</div>}
      {c.error&&<div className="form-error" role="alert">{c.error}</div>}
      <details className="review-original">
        <summary>检测结果</summary>
        <p>{eventLabels[event.ai_type]}　{event.ai_start_s.toFixed(2)}–{event.ai_end_s.toFixed(2)} s</p>
        <p>{event.ai_description}</p>
      </details>
      <details>
        <summary>复核历史（{history.length}）</summary>
        {historyError&&<p className="form-error">{historyError}</p>}
        {history.map(row=><div className="event-audit" key={row.id}>
          <strong>{({edit:"修改",confirm:"确认",reject:"驳回",undo:"撤销"} as Record<string,string>)[row.action]}　{formatDateTime(row.created_at,"second")}</strong>
          {row.note&&<span>{row.note}</span>}
        </div>)}
      </details>
    </div>
  </Modal>;
}
