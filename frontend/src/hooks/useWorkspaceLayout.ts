// 文件职责：管理工作区分隔条及窗口约束。布局状态用于设置面板尺寸。
import {useEffect,useRef,useState,type PointerEvent,type KeyboardEvent} from "react";
import {bounded} from "../viewGeometry";
type Part="sidebar"|"inspector"|"review"|"dock"|"timeline"|"preview";
interface Layout {sidebar:number;inspector:number;review:number;dock:number;timeline:number;preview:number}
const defaults:Layout={sidebar:230,inspector:420,review:360,dock:240,timeline:152,preview:240};
const dockPart=(part:string)=>part==="dock"||part==="timeline";
// 管理各分隔条的位置。尺寸约束按窗口宽高和当前布局计算，为播放器及复核操作保留可用空间。
export function useWorkspaceLayout() {
  const [layout,setLayout]=useState<Layout>(()=>{
    try {
      const value=JSON.parse(localStorage.getItem("flamesense.workspace.layout")??"{}");
      return Object.fromEntries(Object.entries(defaults).map(([key,fallback])=>{
        // 旧布局会自动保存初始宽度。迁移旧默认值，保留其他手动宽度。
        if(!Number.isFinite(value[key])||(key==="inspector"&&value[key]===340)||(key==="review"&&value[key]===600))return [key,fallback];
        return [key,bounded(value[key],key==="timeline"?144:key==="dock"?160:180,dockPart(key)?650:850)];
      })) as unknown as Layout;
    } catch { return defaults; }
  });
  const [viewportWidth,setViewportWidth]=useState(window.innerWidth);
  const drag=useRef<{part:Part;x:number;y:number;value:number}|null>(null);
  const limit=(part:Part,value:number)=>{
    if(dockPart(part)){
      const min=part==="timeline"?144:160;
      return bounded(value,min,Math.max(min,window.innerHeight-(viewportWidth<=900?layout.preview+236:300)));
    }
    if(part==="preview")return bounded(value,180,Math.max(180,window.innerHeight-Math.max(layout.dock,layout.timeline)-236));
    if(part==="sidebar")return bounded(value,180,400);
    const rail=viewportWidth>1250?64:56;
    const min=part==="review"?310:300;
    const sourceWidth=420;
    const sidebar=part==="inspector"&&viewportWidth>1250?layout.sidebar:0;
    return bounded(value,min,Math.max(min,viewportWidth-sidebar-rail-sourceWidth));
  };
  useEffect(()=>{const timer=window.setTimeout(()=>{try{localStorage.setItem("flamesense.workspace.layout",JSON.stringify(layout));}catch{/* 保存布局偏好失败时，当前会话继续使用内存中的尺寸。 */}},180);return()=>window.clearTimeout(timer);},[layout]);
  useEffect(()=>{
    const resize=()=>{const narrow=window.innerWidth<=900;setViewportWidth(window.innerWidth);setLayout(current=>{
      if(narrow){const dock=bounded(current.dock,160,Math.max(160,window.innerHeight-416)),timeline=bounded(current.timeline,144,Math.max(144,window.innerHeight-416));return {...current,dock,timeline,preview:bounded(current.preview,180,Math.max(180,window.innerHeight-Math.max(dock,timeline)-236))};}
      return {...current,dock:bounded(current.dock,160,Math.max(160,window.innerHeight-300)),timeline:bounded(current.timeline,144,Math.max(144,window.innerHeight-300))};
    });};
    resize();window.addEventListener("resize",resize);return()=>window.removeEventListener("resize",resize);
  },[]);
  const bind=(part:Part)=>({
    role:"separator" as const,tabIndex:0,"aria-label":({sidebar:"调整素材区宽度",inspector:"调整属性区宽度",review:"调整事件复核区宽度",dock:"调整数据区高度",timeline:"调整时间轴高度",preview:"调整画面与面板高度"})[part],"aria-orientation":dockPart(part)||part==="preview"?"horizontal" as const:"vertical" as const,"aria-valuenow":limit(part,layout[part]),"aria-valuemin":limit(part,0),"aria-valuemax":limit(part,Number.MAX_SAFE_INTEGER),
    onPointerDown:(event:PointerEvent<HTMLDivElement>)=>{if(event.button!==0)return;event.preventDefault();event.currentTarget.setPointerCapture(event.pointerId);drag.current={part,x:event.clientX,y:event.clientY,value:limit(part,layout[part])};},
    onPointerMove:(event:PointerEvent<HTMLDivElement>)=>{const state=drag.current;if(!state||state.part!==part)return;const delta=part==="preview"?event.clientY-state.y:dockPart(part)?state.y-event.clientY:part==="sidebar"?event.clientX-state.x:state.x-event.clientX;setLayout(previous=>({...previous,[part]:limit(part,state.value+delta)}));},
    onPointerUp:()=>{drag.current=null;},onPointerCancel:()=>{drag.current=null;},onLostPointerCapture:()=>{drag.current=null;},
    onDoubleClick:()=>setLayout(previous=>({...previous,[part]:defaults[part]})),
    onKeyDown:(event:KeyboardEvent<HTMLDivElement>)=>{const delta=part==="preview"?event.key==="ArrowDown"?20:event.key==="ArrowUp"?-20:0:dockPart(part)?event.key==="ArrowUp"?20:event.key==="ArrowDown"?-20:0:part==="sidebar"?event.key==="ArrowRight"?20:event.key==="ArrowLeft"?-20:0:event.key==="ArrowLeft"?20:event.key==="ArrowRight"?-20:0;if(delta){event.preventDefault();event.stopPropagation();setLayout(previous=>({...previous,[part]:limit(part,limit(part,previous[part])+delta)}));}},
  });
  return {layout,bind,viewportWidth,reset:()=>setLayout({...defaults})};
}
