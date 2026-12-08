// 文件职责：管理指定视频的可见时间窗口。时间轴与曲线共享缩放、平移和全片复位。
import {useEffect,useRef,useState} from "react";
import {normalizeWindow,zoomTime,type TimeWindow} from "../viewGeometry";

/** 时间轴、曲线和事件区间共享一个时间窗口。 */
export function useTimeViewport(total:number,identity:string|null) {
  // 以视频时长限制窗口范围，切换视频时重新初始化。视窗更新只改变所见区间。
  const ref=useRef<HTMLElement>(null);
  const [view,setView]=useState<TimeWindow>({start:0,end:total||1});
  useEffect(()=>setView({start:0,end:total||1}),[identity,total]);
  useEffect(()=>{
    const node=ref.current;if(!node)return;
    const wheel=(event:WheelEvent)=>{
      if(!event.ctrlKey&&!event.shiftKey||total<=0)return;
      event.preventDefault();
      const bounds=node.getBoundingClientRect(),delta=(event.deltaY||event.deltaX)*(event.deltaMode===1?16:event.deltaMode===2?bounds.width:1);
      if(event.ctrlKey)setView(current=>zoomTime(current,total,Math.exp(Math.max(-1,Math.min(1,delta*.002))),(event.clientX-bounds.left)/Math.max(1,bounds.width)));
      else setView(current=>{const shift=delta/bounds.width*(current.end-current.start);return normalizeWindow({start:current.start+shift,end:current.end+shift},total);});
    };
    node.addEventListener("wheel",wheel,{passive:false});
    return()=>node.removeEventListener("wheel",wheel);
  },[total]);
  return {ref,view,setView,reset:()=>setView({start:0,end:total||1}),zoom:(factor:number)=>setView(current=>zoomTime(current,total,factor,.5)),pan:(ratio:number)=>setView(current=>{const shift=(current.end-current.start)*ratio;return normalizeWindow({start:current.start+shift,end:current.end+shift},total);})};
}
