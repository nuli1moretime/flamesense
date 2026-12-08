// 文件职责：在视频上绘制几何、轮廓与编辑手柄，并把指针位置换算回原始像素。
import { useContext, useEffect, useRef, useState } from "react";
import { ImageViewContext } from "./ImageViewContext";
import type { AnalysisConfig, AnalysisFrame, EditMode, Point } from "../analysisTypes";
import { clamp } from "../utils";

interface Props {
  config: AnalysisConfig;
  frame: AnalysisFrame | null;
  mode: EditMode;
  onChange: (config: AnalysisConfig) => void;
}

// 在播放器上显示测量轮廓和标线手柄。拖动手柄只更新分析配置草稿。
export function AnalysisOverlay({ config, frame, mode, onChange }: Props) {
  const view=useContext(ImageViewContext);
  const svgRef = useRef<SVGSVGElement>(null);
  const drag = useRef<{ start: Point; config: AnalysisConfig; kind: string } | null>(null);
  const [rect, setRect] = useState({ left: 0, top: 0, width: 0, height: 0 });
  useEffect(() => {
    const parent = svgRef.current?.parentElement;
    if (!parent) return;
    const measure = () => {
      const scale = Math.min(parent.clientWidth / config.width, parent.clientHeight / config.height);
      const width = config.width * scale, height = config.height * scale;
      setRect({ left: (parent.clientWidth-width)/2, top: (parent.clientHeight-height)/2, width, height });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(parent);
    return () => observer.disconnect();
  }, [config.width, config.height]);

  const position = (event: React.PointerEvent<SVGSVGElement>): Point => {
    // 外接矩形无法反推出旋转和镜像。SVG 屏幕矩阵包含完整的父级变换，
    // 取逆后可以把指针位置还原为原视频像素。
    const matrix = event.currentTarget.getScreenCTM();
    if (!matrix) return config.zero_point;
    const point = new DOMPoint(event.clientX,event.clientY).matrixTransform(matrix.inverse());
    return {x:clamp(point.x,0,config.width-1),y:clamp(point.y,0,config.height-1)};
  };
  // 每次移动都以拖动开始时的配置为基准，避免 React 多次渲染后重复累加位移。边界约束以原图尺寸计算。
  const move = (point: Point) => {
    const state = drag.current;
    if (!state) return;
    const base = state.config;
    if (state.kind === "axis_start" || state.kind === "axis_end") {
      const other = state.kind === "axis_start" ? base.axis_end : base.axis_start;
      if (Math.hypot(point.x-other.x, point.y-other.y) >= 2) onChange({ ...base, [state.kind]: point });
    } else if (state.kind === "roi_move") {
      onChange({ ...base, roi: { ...base.roi,
        x: clamp(base.roi.x+point.x-state.start.x, 0, base.width-base.roi.width),
        y: clamp(base.roi.y+point.y-state.start.y, 0, base.height-base.roi.height) } });
    } else if (state.kind === "roi_resize") {
      onChange({ ...base, roi: { ...base.roi,
        width: clamp(point.x-base.roi.x, 2, base.width-base.roi.x),
        height: clamp(point.y-base.roi.y, 2, base.height-base.roi.y) } });
    } else if (mode === "axis" && Math.hypot(point.x-state.start.x,point.y-state.start.y)>=2) {
      onChange({ ...base, axis_start: state.start, axis_end: point });
    } else if (mode === "roi") {
      const x = Math.min(state.start.x,point.x), y = Math.min(state.start.y,point.y);
      onChange({ ...base, roi: { x, y, width: Math.min(base.width-x, Math.max(2, Math.abs(point.x-state.start.x))),
        height: Math.min(base.height-y, Math.max(2, Math.abs(point.y-state.start.y))) } });
    } else if (mode === "calibration" && Math.hypot(point.x-state.start.x,point.y-state.start.y)>=1) {
      onChange({ ...base, calibration: { real_length: base.calibration?.real_length ?? 0,
        unit: base.calibration?.unit ?? "mm", pixel_length: Math.hypot(point.x-state.start.x,point.y-state.start.y), points: [state.start,point] } });
    } else if (mode === "gravity" && Math.hypot(point.x-state.start.x,point.y-state.start.y)>=2) {
      onChange({ ...base, gravity_basis: "manual", gravity: { x: point.x-state.start.x, y: point.y-state.start.y } });
    }
  };
  // 手柄半径用目标屏幕尺寸除以显示倍率，避免画面放大时手柄遮住标注点。
  const screenScale=Math.max(.0001,view.fit*view.zoom);
  const radius = 5/screenScale;
  const label=(x:number,y:number,text:string)=><text transform={`translate(${x} ${y}) scale(${view.mirrorX?-1:1} ${view.mirrorY?-1:1}) rotate(${-view.rotation})`} className="overlay-text">{text}</text>;
  const gravityNorm = Math.hypot(config.gravity.x,config.gravity.y) || 1;
  const gravityLength = Math.min(config.width,config.height)*.16;
  const zero = config.zero_point;
  const flameFront = frame?.flame.point;
  const ruler = config.calibration?.points;
  return <svg ref={svgRef} className={`analysis-overlay ${mode ? "editing" : ""}`}
    style={{...rect,fontSize:11/screenScale}} viewBox={`0 0 ${config.width} ${config.height}`} aria-label="原视频坐标叠加与几何编辑"
    onPointerDown={(event) => {
      if (!mode || event.button !== 0) return;
      event.preventDefault(); event.stopPropagation();
      const point = position(event);
      if (mode === "zero") { onChange({ ...config, zero_point: point }); return; }
      event.currentTarget.setPointerCapture(event.pointerId);
      drag.current = { start: point, config, kind: (event.target as SVGElement).dataset.handle ?? "draw" };
    }}
    onPointerMove={(event) => { if (drag.current) move(position(event)); }}
    onPointerUp={(event) => { if (drag.current) move(position(event)); drag.current = null;
      if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId); }}
    onPointerCancel={() => { drag.current = null; }}>
    <defs><marker id="gravity-tip" markerWidth="7" markerHeight="7" refX="6" refY="3.5" orient="auto"><path d="M0,0 L7,3.5 L0,7" fill="#82b4ff" /></marker></defs>
    <rect x={config.roi.x} y={config.roi.y} width={config.roi.width} height={config.roi.height} className="roi-shape" data-handle={mode === "roi" ? "roi_move" : undefined} />
    <line x1={config.axis_start.x} y1={config.axis_start.y} x2={config.axis_end.x} y2={config.axis_end.y} className="axis-shape" />
    {[config.axis_start,config.axis_end].map((p,index) => <circle key={index} cx={p.x} cy={p.y} r={radius} className="axis-handle" data-handle={mode === "axis" ? index ? "axis_end" : "axis_start" : undefined} />)}
    {label(config.axis_start.x+radius*2,config.axis_start.y,"A")}
    {label(config.axis_end.x+radius*2,config.axis_end.y,"B")}
    {mode === "roi" && <circle cx={config.roi.x+config.roi.width} cy={config.roi.y+config.roi.height} r={radius*1.4} className="axis-handle" data-handle="roi_resize" />}
    <circle cx={zero.x} cy={zero.y} r={radius*.6} fill="#fff" pointerEvents="none" />
    {label(zero.x+radius*2,zero.y+radius*3,"零点")}
    <line x1={zero.x} y1={zero.y} x2={zero.x+config.gravity.x/gravityNorm*gravityLength} y2={zero.y+config.gravity.y/gravityNorm*gravityLength} className="gravity-shape" markerEnd="url(#gravity-tip)" />
    {frame?.flame.contours?.map((points,index) => <polygon key={index} points={points.map((p)=>p.join(",")).join(" ")} className="flame-shape" />)}
    {flameFront&&<g><circle cx={flameFront[0]} cy={flameFront[1]} r={radius*1.3} className="front-point flame"/>
      {label(flameFront[0]+radius*2,flameFront[1]-radius*2,"火焰前锋")}
    </g>}
    {ruler&&<g className="calibration-mark">
      <line x1={ruler[0].x} y1={ruler[0].y} x2={ruler[1].x} y2={ruler[1].y} className="calibration-shape" />
      {ruler.map((point,index)=><circle key={index} cx={point.x} cy={point.y} r={radius*.8} className="calibration-endpoint" />)}
    </g>}
  </svg>;
}
