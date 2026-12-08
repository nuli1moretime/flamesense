// 文件职责：管理播放画面的适配、缩放、平移和显示方向。原始标注坐标由调用方保持。
import {useEffect,useRef,useState} from "react";
import {bounded,imageFit,initialImageView,zoomImage,type ImageView} from "../viewGeometry";

// 管理图像视口变换。按素材保存旋转和镜像，缩放与平移只保留在当前视图。
export function useImageViewport(mediaId:string,width:number,height:number) {
  const ref=useRef<HTMLDivElement>(null),drag=useRef<{x:number;y:number;panX:number;panY:number}|null>(null);
  const [size,setSize]=useState({width:1,height:1});
  const [view,setView]=useState<ImageView>(()=>{
    try{const saved=JSON.parse(localStorage.getItem(`flamesense.orientation.${mediaId}`)??"null");if(saved&&[0,90,180,270].includes(saved.rotation))return {...initialImageView,rotation:saved.rotation,mirrorX:!!saved.mirrorX,mirrorY:!!saved.mirrorY};}catch{/* 本地偏好读取失败时使用默认方向。 */}
    return {...initialImageView};
  });
  const fit=imageFit(width,height,size.width,size.height,view.rotation);
  useEffect(()=>{
    const node=ref.current;if(!node)return;
    const measure=()=>setSize({width:node.clientWidth,height:node.clientHeight});measure();
    const observer=new ResizeObserver(measure);observer.observe(node);return()=>observer.disconnect();
  },[]);
  useEffect(()=>{try{localStorage.setItem(`flamesense.orientation.${mediaId}`,JSON.stringify({rotation:view.rotation,mirrorX:view.mirrorX,mirrorY:view.mirrorY}));window.dispatchEvent(new Event("flamesense-orientation"));}catch{/* 隐私模式可能限制本地偏好写入。 */}},[mediaId,view.rotation,view.mirrorX,view.mirrorY]);
  const constrain=(next:ImageView)=>{
    const swapped=next.rotation%180!==0;
    const scale=imageFit(width,height,size.width,size.height,next.rotation)*next.zoom;
    return {...next,panX:bounded(next.panX,-Math.max(0,((swapped?height:width)*scale+size.width)/2-40),Math.max(0,((swapped?height:width)*scale+size.width)/2-40)),
      panY:bounded(next.panY,-Math.max(0,((swapped?width:height)*scale+size.height)/2-40),Math.max(0,((swapped?width:height)*scale+size.height)/2-40))};
  };
  // 滚轮监听只注册一次，通过 ref 读取最新约束计算，避免每次缩放都解绑监听。
  const update=useRef({constrain,size});update.current={constrain,size};
  useEffect(()=>{
    const node=ref.current;if(!node)return;
    const wheel=(event:WheelEvent)=>{
      const delta=(event.deltaY||event.deltaX)*(event.deltaMode===1?16:event.deltaMode===2?node.clientHeight:1);
      if(!event.ctrlKey&&!event.shiftKey)return;
      event.preventDefault();const rect=node.getBoundingClientRect();
      setView(current=>update.current.constrain(event.ctrlKey?zoomImage(current,current.zoom*Math.exp(bounded(-delta*.002,-1,1)),event.clientX-rect.left-rect.width/2,event.clientY-rect.top-rect.height/2):{...current,panX:current.panX-delta}));
    };
    node.addEventListener("wheel",wheel,{passive:false});return()=>node.removeEventListener("wheel",wheel);
  },[]);
  return {ref,view,fit,size,setView,reset:()=>setView(current=>({...current,zoom:1,panX:0,panY:0})),zoom:(factor:number)=>setView(current=>constrain(zoomImage(current,current.zoom*factor))),
    pointerDown:(event:React.PointerEvent<HTMLDivElement>)=>{
      if(event.button!==1&&!(event.button===0&&event.altKey))return;
      event.preventDefault();event.stopPropagation();event.currentTarget.setPointerCapture(event.pointerId);
      drag.current={x:event.clientX,y:event.clientY,panX:view.panX,panY:view.panY};
    },
    pointerMove:(event:React.PointerEvent<HTMLDivElement>)=>{if(!drag.current)return;const start=drag.current;setView(current=>constrain({...current,panX:start.panX+event.clientX-start.x,panY:start.panY+event.clientY-start.y}));},
    pointerUp:()=>{drag.current=null;},
  };
}
