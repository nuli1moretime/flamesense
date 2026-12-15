// 分开呈现下一次分析的设置与已保存的测量结果。
import { useEffect, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import type { AnalysisConfig, AnalysisFrame, AnalysisRun, EditMode } from "../analysisTypes";
import type { AnalysisController } from "../hooks/useAnalysis";
import { analysisProgressHint, formatDateTime, formatTimecode } from "../utils";
import { Modal } from "./Modal";

interface Props {
  analysis: AnalysisController;
  time: number;
  fps: number;
  frame: AnalysisFrame | null;
  onMode: (mode: EditMode) => void;
  onLocate: (time: number) => void;
}

const geometryTools: {mode: EditMode; label: string}[] = [
  {mode:"axis",label:"轴线"}, {mode:"roi",label:"分析区域"},
  {mode:"zero",label:"距离零点"}, {mode:"gravity",label:"重力方向"},
];
const statusText: Record<AnalysisRun["status"],string> = {
  pausing:"正在暂停",paused:"已暂停",running:"正在分析",cancelling:"正在取消",completed:"已完成",
  cancelled:"已取消",failed:"失败",interrupted:"已中断",
};
const frontStatus = {candidate:"火焰候选",unknown:"前锋缺测",occluded:"火焰遮挡",manual:"已修正"} as const;

// 复制设置只在当前应用会话内传递，不写入项目或用户配置。
// 点火时间和采样起止时间属于目标视频的时序参数，故明确排除在复制内容之外。
let analysisSettingsCopy: Omit<AnalysisConfig, "ignition_time_s" | "start_s" | "end_s"> | null = null;
const analysisSettingsListeners = new Set<() => void>();
function subscribeAnalysisSettings(listener: () => void) {
  analysisSettingsListeners.add(listener);
  return () => analysisSettingsListeners.delete(listener);
}
function getAnalysisSettingsCopy() { return analysisSettingsCopy; }
function copyAnalysisSettings(config: AnalysisConfig) {
  const { ignition_time_s: _ignition, start_s: _start, end_s: _end, ...settings } = config;
  analysisSettingsCopy = structuredClone(settings);
  analysisSettingsListeners.forEach(listener => listener());
}
function mergeAnalysisSettings(target: AnalysisConfig, settings: typeof analysisSettingsCopy) {
  if (!settings || target.width !== settings.width || target.height !== settings.height) return null;
  return { ...target, ...structuredClone(settings) };
}

function NumberField({label,value,onChange,step=.1,min,max}:{
  label:string;value:number;onChange:(value:number)=>void;step?:number;min?:number;max?:number;
}) {
  return <label className="field compact"><span>{label}</span><input type="number" step={step} min={min} max={max} value={value}
    onChange={event=>{
      const next=event.currentTarget.valueAsNumber;
      if(Number.isFinite(next)&&(min==null||next>=min)&&(max==null||next<=max))onChange(next);
    }}/></label>;
}

export function AnalysisPanel({ analysis:a, time, fps, frame, onMode, onLocate }: Props) {
  const copiedSettings = useSyncExternalStore(subscribeAnalysisSettings, getAnalysisSettingsCopy);
  const [copyStatus, setCopyStatus] = useState("");
  useEffect(() => setCopyStatus(""), [a.payload]);
  const [tab,setTab]=useState<"settings"|"results">("settings");
  const [customSampling,setCustomSampling]=useState(false);
  const [deleteTarget,setDeleteTarget]=useState<AnalysisRun|null>(null);
  const c=a.config;
  const sam3=a.payload?.model.mode==="sam3_flame";
  const opencv=a.payload?.model.mode==="opencv_baseline";
  const modelName=a.payload?.model.label??(sam3?"SAM 3":opencv?"OpenCV 基线":a.payload?.model.message??"加载中");
  const run=a.activeRun;
  const inProgress=!!run&&["running","pausing","cancelling"].includes(run.status);
  const canApplyCopy=!!c&&!!copiedSettings&&c.width===copiedSettings.width&&c.height===copiedSettings.height;
  const offSample=!!frame&&Math.round(frame.time_s*fps)!==Math.round(time*fps);
  const custom=!!c&&(customSampling||![.25,.5].includes(c.sample_interval_s));
  const update=(patch:Partial<AnalysisConfig>)=>{if(c)a.setConfig({...c,...patch});};
  const selectTab=(next:typeof tab)=>{if(tab!==next){setTab(next);onMode(null);}};
  const toolButton=(mode:EditMode,label:string)=>{
    const gravitySet=mode==="gravity"&&c?.gravity_basis==="manual";
    return <button key={mode} type="button" className="btn compact" aria-pressed={a.mode===mode}
      data-configured={gravitySet||undefined} title={gravitySet?"已手动设置重力方向":undefined}
      onClick={()=>onMode(a.mode===mode?null:mode)}>{label}</button>;
  };
  const number=(label:string,value:number,onChange:(n:number)=>void,step?:number)=>
    <NumberField label={label} value={value} onChange={onChange} step={step}/>;

  return <aside className="inspector analysis-panel analysis-inspector">
    <div className="inspector-head"><span>分析</span><span className="analysis-model">{tab==="results"&&run?.algorithm_name?run.algorithm_name:modelName}</span></div>
    {c&&<nav className="analysis-tabs" aria-label="分析视图">
      <button type="button" aria-pressed={tab==="settings"} onClick={()=>selectTab("settings")}>设置</button>
      <button type="button" aria-pressed={tab==="results"} onClick={()=>selectTab("results")}>结果</button>
    </nav>}
    <div className="inspector-body">
      <div className="analysis-content">
        {a.error&&<div className="form-error" role="alert">{a.error}</div>}
        {!c&&!a.error&&<span>正在读取分析设置…</span>}
        {c&&tab==="settings"&&<>
          {a.payload?.source_matches===false&&<div className="form-error">原视频已变化，请重新设置标线和标定。</div>}
          <section className="analysis-section">
            <div className="analysis-section-head"><h3>标线与区域</h3><button type="button" className="btn compact analysis-suggest"
              disabled={a.busy} onClick={()=>void a.suggest(time)}>自动识别</button></div>
            <div className="analysis-actions-inline">{geometryTools.map(tool=>toolButton(tool.mode,tool.label))}</div>
            <div className="analysis-actions-inline">
              <button type="button" className="btn compact" disabled={a.busy||a.payload?.source_matches===false}
                onClick={()=>{copyAnalysisSettings(c);setCopyStatus("已复制，可在同尺寸视频中套用。");}}>复制分析设置</button>
              <button type="button" className="btn compact" disabled={a.busy||!canApplyCopy||a.payload?.source_matches===false}
                onClick={()=>{if(!canApplyCopy)return;const merged=mergeAnalysisSettings(c,copiedSettings);if(!merged)return;a.setConfig(merged);a.clearPreview();onMode(null);setCopyStatus("已套用。请核对标线和标定，再保存设置。");}}>套用分析设置</button>
            </div>
            <small className="analysis-context" role="status">
              {copiedSettings&&!canApplyCopy?"已复制的设置与此视频尺寸不同。":copyStatus}
            </small>
            <div className="analysis-fields">
              <label className="field compact"><span>传播方向</span>
                <select value={c.propagation_direction} onChange={event=>update({propagation_direction:Number(event.target.value) as 1|-1})}>
                  <option value={1}>A → B</option><option value={-1}>B → A</option>
                </select>
              </label>
              {number("点火时间（秒）",c.ignition_time_s,ignition_time_s=>update({ignition_time_s}))}
            </div>
          </section>
          <section className="analysis-section">
            <div className="analysis-section-head">
              <h3>尺寸标定</h3>
              <button type="button" className="btn compact analysis-suggest" aria-pressed={a.mode==="calibration"}
                onClick={()=>onMode(a.mode==="calibration"?null:"calibration")}>画标尺</button>
            </div>
            <label className="check-row"><input type="checkbox" checked={!!c.calibration}
              onChange={event=>{update({calibration:event.target.checked?{pixel_length:0,real_length:0,unit:"mm",points:null}:null});
                if(!event.target.checked&&a.mode==="calibration")onMode(null);}}/>使用标尺</label>
            {c.calibration&&<div className="analysis-fields calibration-fields">
                {number("图上长度（px）",c.calibration.pixel_length,pixel_length=>update({calibration:{...c.calibration!,pixel_length,points:null}}))}
                {number("实际长度",c.calibration.real_length,real_length=>update({calibration:{...c.calibration!,real_length}}))}
                <label className="field compact"><span>单位</span>
                  <select value={c.calibration.unit} onChange={event=>update({calibration:{...c.calibration!,unit:event.target.value as "mm"|"cm"|"m"}})}>
                    <option>mm</option><option>cm</option><option>m</option>
                  </select>
                </label>
              </div>}
          </section>
          {sam3&&<section className="analysis-section">
            <h3>SAM 3 识别参数</h3>
            <div className="analysis-fields">
              <NumberField label="目标置信度阈值" value={c.sam3_score_threshold??.5} step={.01} min={0} max={1}
                onChange={sam3_score_threshold=>update({sam3_score_threshold})}/>
              <NumberField label="掩膜阈值" value={c.sam3_mask_threshold??.5} step={.01} min={0} max={1}
                onChange={sam3_mask_threshold=>update({sam3_mask_threshold})}/>
            </div>
          </section>}
          <section className="analysis-section">
            <h3>采样</h3>
            <label className="check-row" title="为熔滴检测记录采样点之间的亮斑，开启后会增加分析耗时">
              <input type="checkbox" checked={!!c.observe_droplets} disabled={a.busy}
                onChange={event=>update({observe_droplets:event.target.checked})}/>
              逐帧亮斑观察（用于熔滴检测）
            </label>
            <label className="check-row" title={a.payload?.model.supports_blue_flame?undefined:"使用支持蓝焰识别的 SAM 3 时可用"}>
              <input type="checkbox" checked={!!c.detect_blue_flame}
                disabled={a.busy||!a.payload?.model.supports_blue_flame}
                onChange={event=>update({detect_blue_flame:event.target.checked})}/>
              识别蓝色火焰
            </label>
            <div className="analysis-fields">
              {number("开始（秒）",c.start_s,start_s=>update({start_s}))}
              <label className="field compact"><span>结束（秒）</span><input type="number" min="0" step=".1" placeholder="片尾"
                value={c.end_s??""} onChange={event=>{const end=event.target.valueAsNumber;update({end_s:end>0?end:null});}}/></label>
            </div>
            <div className="analysis-actions-inline" aria-label="采样间隔">
              {[.25,.5].map(interval=><button type="button" className="btn compact" key={interval}
                title={interval===.25?"常规采样":"快速概览"} aria-pressed={!custom&&c.sample_interval_s===interval}
                onClick={()=>{setCustomSampling(false);update({sample_interval_s:interval});}}>{interval} 秒</button>)}
              <button type="button" className="btn compact" aria-pressed={custom} onClick={()=>setCustomSampling(true)}>自定义</button>
            </div>
            {custom&&<div className="analysis-fields">{number("采样间隔（秒）",c.sample_interval_s,sample_interval_s=>update({sample_interval_s}),.01)}</div>}
            {opencv&&<details className="analysis-advanced"><summary>识别参数</summary><div className="analysis-fields">
              {number("最大色相",c.flame_hue_max,flame_hue_max=>update({flame_hue_max}),1)}
              {number("最小饱和度",c.flame_saturation_min,flame_saturation_min=>update({flame_saturation_min}),1)}
              {number("最小亮度",c.flame_value_min,flame_value_min=>update({flame_value_min}),1)}
              {number("最小火焰面积（px²）",c.min_flame_area_px,min_flame_area_px=>update({min_flame_area_px}),1)}
            </div></details>}
          </section>
        </>}
        {c&&tab==="results"&&<>
          <section className="analysis-section">
            <h3>分析记录</h3>
            <div className="analysis-history-actions">
              <select className="analysis-run-select" aria-label="分析记录" value={a.runId??""}
                onChange={event=>{a.setRunId(event.target.value||null);a.clearPreview();onMode(null);}}>
                <option value="">选择分析记录</option>
                {a.runs.map((item,index)=><option key={item.id} value={item.id}>
                  第 {a.runs.length-index} 次　{item.algorithm_name??item.algo_version}　{item.resume_queued?"等待继续":statusText[item.status]}　{formatDateTime(item.created_at,"monthDay")}
                </option>)}
              </select>
              {run&&<button type="button" className="btn compact ghost" disabled={a.busy||a.running}
                onClick={()=>setDeleteTarget(run)}>删除记录</button>}
            </div>
            {run&&<>
              <div className="analysis-run-summary"><strong>{run.resume_queued?"等待继续":statusText[run.status]}</strong>
                <span>{run.processed_frames.toLocaleString()} 个采样帧</span>
                {inProgress&&<span>{Math.floor(run.progress*100)}%</span>}
                {run.status==="running"&&<span>{analysisProgressHint(run.analysis_phase,run.remaining_seconds)}</span>}
              </div>
              {inProgress&&<progress aria-label="分析进度" max={1} value={run.progress}/>}
              {run.error_message&&<div className="form-error">{run.error_message}</div>}
              {!run.source_matches&&<div className="form-error">原视频已变化，历史测量只能查看。</div>}
            </>}
          </section>
          {run?.source_matches&&<section className="analysis-section">
            <h3>采样帧</h3>
            {frame?<div className="analysis-sample">
              <strong>{formatTimecode(frame.time_s,fps)}</strong><span>{frontStatus[frame.flame.status]}</span>
              {offSample&&<button type="button" className="btn compact" onClick={()=>onLocate(frame.time_s)}>定位到该帧</button>}
            </div>:run?.status==="completed"&&<small className="analysis-context">在曲线上选择采样帧。</small>}
          </section>}
        </>}
      </div>
    </div>
    {c&&(tab==="settings"||inProgress||!run||run.can_resume||run.resume_queued||["interrupted","cancelled","failed"].includes(run.status))&&<footer className="analysis-footer">
      <div className="analysis-content">
        {tab==="settings"&&<>
          {a.settingsChanged&&<button type="button" className="btn compact ghost" disabled={a.busy} onClick={()=>void a.save()}>保存设置</button>}
          <button type="button" className="btn compact primary" disabled={a.busy||a.running}
            onClick={async()=>{if(await a.start())selectTab("results");}}>开始分析</button>
        </>}
        {tab==="results"&&<>
          {run?.pause_supported&&(run.status==="running"||run.status==="pausing")&&<button type="button" className="btn compact" disabled={a.busy||run.status==="pausing"}
            onClick={()=>void a.pause()}>{run.status==="pausing"?"正在保存检查点…":"暂停分析"}</button>}
          {(run?.can_resume||run?.resume_queued)&&<button type="button" className="btn compact primary" disabled={a.busy||run.resume_queued}
            onClick={()=>void a.resume()}>{run.resume_queued?"等待继续…":"继续分析"}</button>}
          {(!run||(["interrupted","cancelled","failed"].includes(run.status)&&!run.can_resume&&!run.resume_queued))&&<button type="button" className="btn compact primary" disabled={a.busy||a.running}
            onClick={()=>void a.start()}>{run?"开始新分析":"开始分析"}</button>}
          {(run?.status==="running"||run?.status==="cancelling")&&<button type="button" className="btn compact" disabled={a.busy||run.status==="cancelling"}
            onClick={()=>void a.cancel()}>取消分析</button>}
        </>}
      </div>
    </footer>}
    {deleteTarget&&a.runs.some(item=>item.id===deleteTarget.id)&&createPortal(<Modal title="删除分析记录" width={460}
      subtitle={`${formatDateTime(deleteTarget.created_at,"second")}　${deleteTarget.id.slice(0,8)}`}
      onClose={()=>{if(!a.busy)setDeleteTarget(null);}}
      footer={<><button type="button" className="btn ghost" disabled={a.busy} onClick={()=>setDeleteTarget(null)}>取消</button>
        <button type="button" className="btn danger" disabled={a.busy}
          onClick={async()=>{if(await a.removeRun(deleteTarget.id))setDeleteTarget(null);}}>{a.busy?"正在删除…":"确认删除"}</button></>}>
      <p>这次分析的测量、检测批次和人工复核会一起删除。原视频和其他分析记录会保留。</p>
      {a.error&&<p className="form-error" role="alert">{a.error}</p>}
    </Modal>,document.body)}
  </aside>;
}
