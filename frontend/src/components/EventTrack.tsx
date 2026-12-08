// 时间轴用固定高度的标记显示候选密度，并只展开当前选中的真实时间区间。
import {useEffect,useMemo,useRef,useState,type CSSProperties} from "react";
import {createPortal} from "react-dom";
import {eventLabels,reviewLabels,type VideoEvent} from "../eventTypes";
import {clusterEventMarkers} from "../eventLayout";
import {timeAt,type TimeWindow} from "../viewGeometry";

interface Props {
  events:VideoEvent[];total:number;time:number;selectedId:string|null;
  onSelect:(event:VideoEvent)=>void;onRange:(event:VideoEvent,start:number,end:number)=>void;
  locked?:boolean;view?:TimeWindow;onZoomEvent?:(event:VideoEvent)=>void;
}

export function EventTrack({events,total,time,selectedId,onSelect,onRange,locked=false,view={start:0,end:total||1},onZoomEvent}:Props) {
  const track = useRef<HTMLDivElement>(null);
  const [width,setWidth] = useState(1);
  const [opened,setOpened] = useState<string|null>(null);
  const [drag,setDrag] = useState<{side:"start"|"end";event:VideoEvent;start:number;end:number}|null>(null);
  useEffect(()=>{
    const node=track.current!;
    const observer=new ResizeObserver(()=>setWidth(node.clientWidth));
    observer.observe(node);
    return ()=>observer.disconnect();
  },[]);
  useEffect(()=>{setOpened(null);setDrag(null);},[events[0]?.pass_id,view.start,view.end,selectedId]);
  useEffect(()=>{
    if(!opened)return;
    const close=(event:PointerEvent)=>{
      if(event.target instanceof Element && !event.target.closest(".event-cluster-list, .compact-event-marker"))setOpened(null);
    };
    const key=(event:KeyboardEvent)=>{if(event.key==="Escape")setOpened(null);};
    document.addEventListener("pointerdown",close);
    document.addEventListener("keydown",key);
    return ()=>{document.removeEventListener("pointerdown",close);document.removeEventListener("keydown",key);};
  },[opened]);
  const clusters=useMemo(()=>clusterEventMarkers(events,view,width),[events,view,width]);
  const group=clusters.find(item=>item.events[0].id===opened);
  const bounds=group?track.current?.getBoundingClientRect():null;
  const selected=events.find(event=>event.id===selectedId);
  const span=Math.max(.000001,view.end-view.start);
  const position=(t:number)=>Math.max(0,Math.min(width,(t-view.start)/span*width));
  const start=drag?.start??selected?.start_s??0,end=drag?.end??selected?.end_s??0;
  const clampedWidth=Math.max(1,position(end)-position(start));
  const visible=selected&&end>=view.start&&start<=view.end;
  return <div className="event-track readable-event-track compact-event-track" ref={track} aria-label="候选事件时间轴"
    onKeyDown={e=>{if(e.key==="Escape")setOpened(null);}}
    onPointerMove={e=>{
      if(!drag||!track.current||!total)return;
      const bounds=track.current.getBoundingClientRect();
      const t=Math.max(0,Math.min(total,timeAt(e.clientX,bounds.left,bounds.width,view)));
      setDrag({...drag,...(drag.side==="start"?{start:Math.min(t,drag.end)}:{end:Math.max(t,drag.start)})});
    }}
    onPointerUp={()=>{
      if(!drag)return;
      const {event,start,end}=drag;
      if(Math.abs(start-event.start_s)>.001||Math.abs(end-event.end_s)>.001)onRange(event,start,end);
      setDrag(null);
    }}
    onPointerCancel={()=>setDrag(null)} onLostPointerCapture={()=>setDrag(null)}>
    {!clusters.length&&<span className="event-track-empty">{events.length?"当前时间范围没有候选事件":"尚无候选事件"}</span>}
    {clusters.map(item=>{
      const first=item.events[0], multiple=item.events.length>1;
      const label=multiple?`${item.events.length} 条候选　${first.start_s.toFixed(2)} s 起`:`${eventLabels[first.type]}　${first.start_s.toFixed(2)} s`;
      const active=item.events.some(event=>event.id===selectedId);
      const densityHeight=multiple?Math.min(30,9+Math.log2(item.events.length)*5):5;
      const tone=item.events.every(event=>event.type===first.type)?first.type:"mixed";
      return <button type="button" key={first.id} className={`compact-event-marker ${tone} ${multiple?"cluster":""} ${active?"selected":""}`}
        style={{left:item.left,"--density-height":`${densityHeight}px`} as CSSProperties} data-event-id={multiple?undefined:first.id} aria-label={label} title={label} aria-expanded={multiple?opened===first.id:undefined}
        onClick={()=>multiple?setOpened(opened===first.id?null:first.id):onSelect(first)}
        onDoubleClick={()=>{if(!multiple)onZoomEvent?.(first);}}/>;
    })}
    {visible&&<div className={`event-block selected ${selected.review_status}`} data-event-id={selected.id}
      data-duration={end-start} data-range-width={clampedWidth} style={{left:position(start),width:clampedWidth,bottom:8,height:6}}
      title={`${eventLabels[selected.type]}　${start.toFixed(2)}–${end.toFixed(2)} s`}>
      <div className="event-duration-bar" aria-label="选中事件区间">
        {(["start","end"] as const).filter(side=>side==="start"?start>=view.start:end<=view.end).map(side=>
          <button key={side} className={`event-handle ${side}`} aria-label={`拖动事件${side==="start"?"起点":"终点"}`} disabled={locked}
            onPointerDown={e=>{e.preventDefault();track.current?.setPointerCapture(e.pointerId);setDrag({side,event:selected,start,end});}}/>)}
      </div>
    </div>}
    <div className="event-playhead" style={{left:`${(time-view.start)/span*100}%`,display:time<view.start||time>view.end?"none":undefined}}/>
    {group&&bounds&&createPortal(<div className="event-cluster-list" style={{
      left:Math.max(8,Math.min(bounds.left+group.left,window.innerWidth-244)),
      bottom:window.innerHeight-bounds.top+6,
      maxHeight:Math.min(250,Math.max(80,bounds.top-12)),
    }} aria-label="同一区域的候选">
      <strong>{group.events.length} 条候选</strong>
      {group.events.map(event=><button type="button" key={event.id} onClick={()=>{onSelect(event);setOpened(null);}}>
        <span>{eventLabels[event.type]}</span><small>{event.start_s.toFixed(2)} s　{reviewLabels[event.review_status]}</small>
      </button>)}
    </div>,document.body)}
  </div>;
}
