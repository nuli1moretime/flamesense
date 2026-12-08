// 文件职责：渲染素材上下文菜单，管理定位、键盘操作和焦点恢复。
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { MediaAsset } from "../types";
import { FolderIcon, LayersIcon, TrashIcon, FilmIcon, InfoIcon } from "./Icons";

export type MediaAction = "open" | "assign" | "rename" | "properties" | "reveal" | "remove";
export interface MediaMenuTarget { id:string; x:number; y:number; trigger:HTMLElement }

// 菜单位置限制在可视区域内，关闭后将焦点还给触发元素，便于键盘继续操作。
export function MediaContextMenu({media,target,onClose,onAction}:{media:MediaAsset;target:MediaMenuTarget;onClose:()=>void;onAction:(action:MediaAction)=>void}) {
  const ref=useRef<HTMLDivElement>(null);
  const [position,setPosition]=useState({x:target.x,y:target.y});
  useLayoutEffect(()=>{
    const box=ref.current!.getBoundingClientRect();
    setPosition({x:Math.max(8,Math.min(target.x,window.innerWidth-box.width-8)),y:Math.max(8,Math.min(target.y,window.innerHeight-box.height-8))});
    ref.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
  },[target.x,target.y]);
  useEffect(()=>{
    const outside=(event:PointerEvent)=>{if(!ref.current?.contains(event.target as Node))onClose();};
    const scroll=(event:Event)=>{if(!ref.current?.contains(event.target as Node))onClose();};
    window.addEventListener("pointerdown",outside,true);window.addEventListener("resize",onClose);document.addEventListener("scroll",scroll,true);
    return()=>{window.removeEventListener("pointerdown",outside,true);window.removeEventListener("resize",onClose);document.removeEventListener("scroll",scroll,true);};
  },[onClose]);
  const items:[MediaAction,string,React.ReactNode][]=[
    ["open","打开视频",<FilmIcon size={16}/>],["assign","调整分组…",<LayersIcon size={16}/>],
    ["rename","重命名…",<span className="rename-icon" aria-hidden>A</span>],["properties","素材属性",<InfoIcon size={16}/>],
    ["reveal","在文件夹中显示",<FolderIcon size={16}/>],["remove","从项目移除…",<TrashIcon size={16}/>],
  ];
  const dismiss=()=>{onClose();if(target.trigger.isConnected)target.trigger.focus();};
  return <div className="media-context-menu" ref={ref} role="menu" aria-label={`${media.display_name} 的操作`} style={{left:position.x,top:position.y}}
    onContextMenu={e=>e.preventDefault()} onKeyDown={e=>{
      if(e.key==="Escape"||e.key==="Tab"){e.preventDefault();e.stopPropagation();dismiss();return;}
      const buttons=[...ref.current!.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')],index=buttons.indexOf(document.activeElement as HTMLButtonElement);
      if(["ArrowDown","ArrowUp","Home","End"].includes(e.key)){e.preventDefault();e.stopPropagation();buttons[e.key==="Home"?0:e.key==="End"?buttons.length-1:(index+(e.key==="ArrowDown"?1:buttons.length-1))%buttons.length]?.focus();}
    }}>
    <div className="media-menu-title" title={media.display_name}>{media.display_name}</div>
    {items.map(([action,label,icon])=><button role="menuitem" key={action} data-action={action} className={action==="remove"?"menu-danger":""} onClick={()=>{onClose();onAction(action);}}>{icon}<span>{label}</span></button>)}
  </div>;
}
