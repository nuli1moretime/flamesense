// 文件职责：图像变换与时间窗口的纯计算。明确区分原视频像素、屏幕像素和视频秒数。
/** 显示变换只作用于视图，源坐标与测量值保持独立。 */
export interface ImageView {zoom:number;panX:number;panY:number;rotation:number;mirrorX:boolean;mirrorY:boolean}
export const initialImageView:ImageView={zoom:1,panX:0,panY:0,rotation:0,mirrorX:false,mirrorY:false};
export const bounded=(value:number,min:number,max:number)=>Math.max(min,Math.min(max,value));
export function imageFit(width:number,height:number,viewportWidth:number,viewportHeight:number,rotation:number) {
  const swapped=Math.abs(rotation%180)===90;
  return Math.max(.0001,Math.min(viewportWidth/(swapped?height:width),viewportHeight/(swapped?width:height)));
}
// 以鼠标相对视口中心的像素偏移为锚点。缩放后修正平移量，尽量让锚点下的图像位置不变。
export function zoomImage(view:ImageView,zoom:number,anchorX=0,anchorY=0):ImageView {
  const next=bounded(zoom,.25,16),ratio=next/view.zoom;
  return {...view,zoom:next,panX:anchorX-(anchorX-view.panX)*ratio,panY:anchorY-(anchorY-view.panY)*ratio};
}
export interface TimeWindow {start:number;end:number}
// 把秒为单位的窗口限制在视频范围内，供时间轴平移、缩放和事件定位共用。
export function normalizeWindow(value:TimeWindow,total:number):TimeWindow {
  if(!Number.isFinite(total)||total<=0)return {start:0,end:1};
  const span=bounded(value.end-value.start,Math.min(.05,total),total);
  const start=bounded(value.start,0,total-span);
  return {start,end:start+span};
}
export function zoomTime(value:TimeWindow,total:number,factor:number,anchorRatio:number):TimeWindow {
  anchorRatio=bounded(anchorRatio,0,1);
  const span=value.end-value.start,anchor=value.start+span*anchorRatio;
  const nextSpan=bounded(span*factor,Math.min(.05,total),Math.max(.05,total));
  return normalizeWindow({start:anchor-nextSpan*anchorRatio,end:anchor+nextSpan*(1-anchorRatio)},total);
}
export const timeAt=(clientX:number,left:number,width:number,view:TimeWindow)=>view.start+bounded((clientX-left)/Math.max(1,width),0,1)*(view.end-view.start);

/** 将居中、平移、旋转、镜像、适配和缩放的显示结果逆变换为原图坐标。 */
// 反向应用平移、缩放、旋转和镜像，将屏幕位置还原为原始视频像素坐标。
export function sourcePoint(screenX:number,screenY:number,centerX:number,centerY:number,width:number,height:number,fit:number,view:ImageView) {
  const x=(screenX-centerX-view.panX)/(fit*view.zoom),y=(screenY-centerY-view.panY)/(fit*view.zoom),angle=-view.rotation*Math.PI/180;
  return {x:(x*Math.cos(angle)-y*Math.sin(angle))*(view.mirrorX?-1:1)+width/2,
    y:(x*Math.sin(angle)+y*Math.cos(angle))*(view.mirrorY?-1:1)+height/2};
}
