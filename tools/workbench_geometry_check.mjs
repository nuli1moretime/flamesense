// 文件职责：验证时间和图像坐标的纯计算，覆盖缩放、平移和旋转。
// Pure transform/range regression checks; no browser or source media required.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import ts from "../node_modules/typescript/lib/typescript.js";
const source=fs.readFileSync(path.resolve('frontend/src/viewGeometry.ts'),'utf8');
const compiled=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText;
const g=await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
const geometryUrl=`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`;
const layoutSource=fs.readFileSync(path.resolve('frontend/src/eventLayout.ts'),'utf8');
const layoutCode=ts.transpileModule(layoutSource,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText.replaceAll('"./viewGeometry"',JSON.stringify(geometryUrl));
const {clusterEventMarkers}=await import(`data:text/javascript;base64,${Buffer.from(layoutCode).toString('base64')}`);
let checks=0;
const close=(a,b)=>assert.ok(Math.abs(a-b)<1e-7,`${a} != ${b}`);
// Every combination of rotation and mirrors maps the same source point back.
for(const rotation of [0,90,180,270])for(const mirrorX of [false,true])for(const mirrorY of [false,true]){
  const view={...g.initialImageView,rotation,mirrorX,mirrorY,zoom:3.2,panX:70,panY:-40};
  const fit=g.imageFit(1920,1080,920,620,rotation),point={x:1274.5,y:319.25};
  const x=(point.x-960)*fit*view.zoom*(mirrorX?-1:1),y=(point.y-540)*fit*view.zoom*(mirrorY?-1:1),theta=rotation*Math.PI/180;
  const screenX=460+view.panX+x*Math.cos(theta)-y*Math.sin(theta),screenY=310+view.panY+x*Math.sin(theta)+y*Math.cos(theta);
  const restored=g.sourcePoint(screenX,screenY,460,310,1920,1080,fit,view);
  close(restored.x,point.x);close(restored.y,point.y);checks++;
}
const image={...g.initialImageView,panX:30,panY:-80};
const zoomed=g.zoomImage(image,4,170,-130);
close((170-zoomed.panX)/zoomed.zoom,(170-image.panX)/image.zoom);
close((-130-zoomed.panY)/zoomed.zoom,(-130-image.panY)/image.zoom);checks++;
assert.equal(g.zoomImage(image,200).zoom,16);assert.equal(g.zoomImage(image,0).zoom,.25);checks++;
const view={start:10,end:50},zoom=g.zoomTime(view,100,.25,.3);
close(zoom.end-zoom.start,10);close(zoom.start+(zoom.end-zoom.start)*.3,22);checks++;
assert.deepEqual(g.normalizeWindow({start:-10,end:10},100),{start:0,end:20});
assert.deepEqual(g.normalizeWindow({start:95,end:115},100),{start:80,end:100});checks++;
close(g.timeAt(300,100,400,{start:20,end:40}),30);checks++;
for(const total of [.02,.5,30,14400])for(const factor of [.001,.5,2,1000]){
  const result=g.zoomTime({start:0,end:total},total,factor,.8);
  assert.ok(result.start>=0&&result.end<=total+1e-8&&result.end>result.start);checks++;
}
const dense=Array.from({length:137},(_,i)=>({id:`event-${i}`,start_s:i*.01,end_s:i*.01+.1}));
const original=JSON.stringify(dense);
const clusters=clusterEventMarkers(dense,{start:0,end:2},500);
assert.ok(clusters.length<=Math.ceil(500/34));
assert.equal(clusters.flatMap(group=>group.events).length,137);
assert.equal(JSON.stringify(dense),original);
for(let i=1;i<clusters.length;i++)assert.ok(clusters[i].left-clusters[i-1].left>=34);
checks++;
const longAndShort=[{id:"long",start_s:0,end_s:20},{id:"short",start_s:16,end_s:16.1}];
assert.equal(clusterEventMarkers(longAndShort,{start:0,end:20},500).length,2);checks++;
const edge=clusterEventMarkers([{id:'end',start_s:19.9,end_s:20}],{start:10,end:20},500)[0];
assert.equal(edge.left,470);checks++;
const clipped=clusterEventMarkers([{id:'across',start_s:8,end_s:12}],{start:10,end:20},1000)[0];
assert.equal(clipped.left,0);checks++;
assert.deepEqual(clusterEventMarkers([{id:'outside',start_s:30,end_s:31}],{start:0,end:20},1000),[]);checks++;
const chartCode=ts.transpileModule(fs.readFileSync('frontend/src/chartGeometry.ts','utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText;
const {chartLayout,axisTicks}=await import(`data:text/javascript;base64,${Buffer.from(chartCode).toString('base64')}`);
const shortChart=chartLayout(800,120,[0,10,20]),tallChart=chartLayout(800,400,[0,10,20]);
assert.ok(tallChart.ticks.length>shortChart.ticks.length);assert.equal(tallChart.bottom-shortChart.bottom,280);checks++;
for(const values of [[],[0],[5,5],[-10,-5],[NaN,Infinity,1],[.0001,.0002]]) {
 const chart=chartLayout(300,90,values);assert.ok(chart.max>chart.min);assert.ok(chart.ticks.every(Number.isFinite));
 for(const value of values.filter(Number.isFinite))assert.ok(value>=chart.min&&value<=chart.max);
 checks++;
}
assert.deepEqual(axisTicks(2,2,5),[]);assert.ok(axisTicks(6.3,6.8,6).every(value=>value>=6.3&&value<=6.8));checks++;
console.log(JSON.stringify({passed:checks,scope:'coordinate inverses, anchored zoom, time bounds, and single-row event clusters'}));
