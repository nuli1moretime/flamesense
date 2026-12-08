// 文件职责：绘制当前分析记录的测量曲线、事件标记和悬停读数。
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { AnalysisFrame, AnalysisRun, Metric } from "../analysisTypes";
import { eventLabels, type VideoEvent } from "../eventTypes";
import { formatDateTime } from "../utils";
import type { TimeWindow } from "../viewGeometry";

import { axisLabel, axisTicks, chartLayout } from "../chartGeometry";

const metrics: { id: Metric; label: string; color: string }[] = [
  {id:"flame_top",label:"火焰顶部位置",color:"#b5a9bc"},
  {id:"flame_bottom",label:"火焰底部位置",color:"#a1b5a8"},
  {id:"flame_bottom_rate",label:"火焰底部移动速率",color:"#a1b5a8"},
  {id:"flame_height",label:"火焰高度",color:"#a2b3c5"},
  {id:"flame_width",label:"火焰宽度",color:"#9ba9c5"},
  {id:"flame_area",label:"火焰面积",color:"#bdaca1"},
  {id:"flame_axial_distance",label:"沿轴火焰前锋位置",color:"#c1afa0"},
  {id:"flame_spread_rate",label:"沿轴可见前锋速率",color:"#c2b999"},
];

function isMeasurement(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function MeasurementCurves({loading=false,error=null,onRetry,runs=[],onRun,frames,run,time,onSeek,events=[],onSelectEvent=()=>undefined,view}:{loading?:boolean;error?:string|null;onRetry?:()=>void;runs?:AnalysisRun[];onRun?:(id:string)=>void;frames:AnalysisFrame[];run:AnalysisRun|null;time:number;onSeek:(time:number)=>void;events?:VideoEvent[];onSelectEvent?:(event:VideoEvent)=>void;view?:TimeWindow}) {
  const host = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({width: 600, height: 120});
  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => {
      const {width, height} = entry.contentRect;
      setSize({width: Math.max(1, width), height: Math.max(1, height)});
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const clipId=useId().replace(/:/g,"");
  const [hover,setHover]=useState<AnalysisFrame|null>(null);
  const [metric,setMetric] = useState<Metric>("flame_axial_distance");
  const selected = metrics.find(item=>item.id===metric)!;
  const calibration = run?.config.calibration;
  // 样本记录的 unit 表示距离单位，速率和面积分别加上相应的后缀。
  const unit = (frames[0]?.unit??"px") + (metric === "flame_area" ? "²" : metric.endsWith("rate") ? "/s" : "");
  // 可见样本决定纵轴范围，SVG 裁切限制绘制区域。缺测值应让路径断开，不能作为零值。
  const plot = useMemo(()=>{
    const start=view?.start??frames[0]?.time_s??0, end=view?.end??frames[frames.length-1]?.time_s??1;
    const visible=frames.filter(frame=>frame.time_s>=start&&frame.time_s<=end);
    const values = visible.map(frame=>frame.metrics[metric]).filter(isMeasurement);
    const layout = chartLayout(size.width, size.height, values);
    const {left, right, top, bottom, min, max} = layout;
    const x=(t:number)=>left+(t-start)/Math.max(.001,end-start)*(right-left);
    const y=(value:number)=>bottom-(value-min)/(max-min)*(bottom-top);
    let path="",drawing=false,hasMetric=false;
    for(const frame of frames){
      const value=frame.metrics[metric];
      hasMetric ||= metric in frame.metrics;
      if(!isMeasurement(value)){drawing=false;continue;}
      path+=`${drawing?"L":"M"}${x(frame.time_s).toFixed(2)},${y(value).toFixed(2)} `;
      drawing=true;
    }
    return {x,y,path,hasMetric,start,end,...layout};
  },[frames,metric,view,size]);
  useEffect(()=>setHover(null),[frames,metric]);
  // 事件标记按当前屏幕距离合并显示。展开提示仍可查阅每个事件，时间轴保留实际区间。
  const eventGroups=useMemo(()=>{
    const groups:{x:number;items:VideoEvent[]}[]=[];
    for(const event of [...events].filter(e=>e.start_s>=plot.start&&e.start_s<=plot.end).sort((a,b)=>a.start_s-b.start_s)) {
      const x=plot.x(event.start_s),last=groups.at(-1);
      if(last&&x-last.x<18)last.items.push(event);else groups.push({x,items:[event]});
    }
    return groups;
  },[events,plot]);
  return <div className="measurement-curves">
    <div className="curve-toolbar">
      <select aria-label="曲线指标" value={metric} onChange={event=>setMetric(event.target.value as Metric)}>
        {metrics.map(item=><option key={item.id} value={item.id}>{item.label}</option>)}
      </select><span title="缺测处断开">{unit}</span>
      <select aria-label="曲线分析记录" value={run?.id??""} onChange={event=>onRun?.(event.target.value)}>
        <option value="" disabled>选择分析记录</option>
        {runs.map((item,index)=><option key={item.id} value={item.id}>
          第 {runs.length-index} 次　{formatDateTime(item.created_at,"monthDay")}
        </option>)}
      </select>
      {calibration&&<span className="curve-calibration">{calibration.pixel_length.toFixed(2)} px = {calibration.real_length} {calibration.unit}</span>}
    </div>
    {error&&<div className="form-error" role="alert">{error} <button className="btn ghost compact" onClick={onRetry}>重试</button></div>}
    <div className="curve-plot" ref={host} aria-busy={loading}>
    {!frames.length?<div className="dock-empty">{loading?"正在读取测量数据…":error?"":run?"当前范围无采样帧":"尚无分析记录"}</div>:<svg viewBox={`0 0 ${size.width} ${size.height}`} role="img" aria-label={selected.label} onMouseLeave={()=>setHover(null)} onMouseMove={event=>{const b=event.currentTarget.getBoundingClientRect();const t=plot.start+Math.max(0,Math.min(1,(event.clientX-b.left-plot.left)/(plot.right-plot.left)))*(plot.end-plot.start);setHover(frames.reduce((best,f)=>Math.abs(f.time_s-t)<Math.abs(best.time_s-t)?f:best,frames[0]));}} onClick={event=>{
      const bounds=event.currentTarget.getBoundingClientRect();
      const t=plot.start+Math.max(0,Math.min(1,(event.clientX-bounds.left-plot.left)/(plot.right-plot.left)))*(plot.end-plot.start);
      const nearest=frames.reduce((best,frame)=>Math.abs(frame.time_s-t)<Math.abs(best.time_s-t)?frame:best,frames[0]);
      onSeek(nearest.time_s);
    }}>
      {plot.ticks.map(value=><g key={value}><line x1={plot.left} x2={plot.right} y1={plot.y(value)} y2={plot.y(value)} stroke="#2a2a2e"/><text x={plot.left-10} y={plot.y(value)} textAnchor="end" dominantBaseline="middle">{axisLabel(value)}</text></g>)}
      {axisTicks(plot.start,plot.end,Math.max(1,Math.floor((plot.right-plot.left)/100))).map(value=><g key={value}><line x1={plot.x(value)} x2={plot.x(value)} y1={plot.top} y2={plot.bottom} stroke="#222225"/><text x={plot.x(value)} y={size.height-7} textAnchor="middle">{axisLabel(value)} s</text></g>)}
      <defs><clipPath id={clipId}><rect x={plot.left} y={plot.top-6} width={plot.right-plot.left} height={plot.bottom-plot.top+12}/></clipPath></defs>
      <g clipPath={`url(#${clipId})`}>
      <path d={plot.path} fill="none" stroke={selected.color} strokeWidth="2"/>
      {eventGroups.map(group=>{const event=group.items[0];return <g key={event.id} className="curve-event" role="button" aria-label={`${group.items.length} 条事件，首条 ${eventLabels[event.type]}`} onClick={e=>{e.stopPropagation();onSelectEvent(event);}}><title>{group.items.map(item=>`${eventLabels[item.type]}　${item.start_s.toFixed(2)}s`).join("\n")}{group.items.length>1?"\n点击定位首条，时间轴可查看全部":""}</title><line x1={group.x} x2={group.x} y1={plot.top} y2={plot.bottom} stroke={event.review_status==="confirmed"?"#a1b5a8":"#b5a9bc"} strokeDasharray="2 3" opacity=".55"/><circle cx={group.x} cy={plot.top} r="4" fill="#b5a9bc"/>{group.items.length>1&&<text x={group.x+6} y={plot.top+4}>{group.items.length}</text>}</g>;})}
      <line x1={plot.x(time)} x2={plot.x(time)} y1={plot.top} y2={plot.bottom} stroke="#bac2cb" display={time<plot.start||time>plot.end?"none":undefined}/>
      </g>
      {!plot.path&&<text x={(plot.left+plot.right)/2} y={(plot.top+plot.bottom)/2} textAnchor="middle">{plot.hasMetric?"没有可靠数据":"旧分析未记录此指标，请重新分析"}</text>}
    </svg>}
    {hover&&<div className="curve-readout">{hover.time_s.toFixed(3)} s　帧 {hover.frame_index}　{isMeasurement(hover.metrics[metric])?`${hover.metrics[metric].toFixed(3)} ${unit}`:"缺测"}</div>}
    </div>
    {(frames.length>=5000||run?.source_matches===false)&&<div className="curve-footnote">
      {frames.length>=5000?"当前范围最多显示 5,000 个采样点，放大可查看细节。":""}
      {run?.source_matches===false?"原视频已变化，仅显示历史数据。":""}
    </div>}
  </div>;
}
