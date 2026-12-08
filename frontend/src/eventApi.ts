// 文件职责：封装候选检测与复核接口。
import { request } from "./api";
import type { EventEdit, EventPass, EventRules, ReviewRecord, VideoEvent } from "./eventTypes";
const root=(id:string)=>`/media/${encodeURIComponent(id)}`;
const passes=(id:string,run:string)=>`${root(id)}/analysis/runs/${encodeURIComponent(run)}/event-passes`;
const json=(value:unknown,method="POST")=>({method,body:JSON.stringify(value)});
// 检测批次归属特定分析记录，判定操作按事件版本提交。
export const eventApi={
  passes:(id:string,run:string,signal?:AbortSignal)=>request<EventPass[]>(passes(id,run),{signal}),
  start:(id:string,run:string,rules:EventRules)=>request<EventPass>(passes(id,run),json(rules)),
  cancel:(id:string,run:string,pass:string)=>request(`${passes(id,run)}/${pass}/cancel`,{method:"POST"}),
  events:(id:string,run:string,pass:string,signal?:AbortSignal)=>request<VideoEvent[]>(`${passes(id,run)}/${pass}/events`,{signal}),
  edit:(id:string,event:string,edit:EventEdit)=>request<VideoEvent>(`${root(id)}/events/${event}`,json(edit,"PATCH")),
  batch:(id:string,items:{id:string;version:number}[],action:"confirm"|"reject")=>request<VideoEvent[]>(`${root(id)}/events/batch`,json({items,action})),
  history:(id:string,event:string)=>request<ReviewRecord[]>(`${root(id)}/events/${event}/history`),
};
