// 文件职责：任务队列、批处理预检及云端请求的接口契约和请求方法。
import {request} from "./api";
// 分段、加密采样间隔和窗口使用秒。变化阈值对应后端灰度差判定。
export interface ProcessingOptions {segment_s:number;adaptive:boolean;change_threshold:number;dense_interval_s:number;dense_window_s:number}
import type { AnalysisPhase } from "./analysisTypes";
export interface Task {id:string;task_type:string;parent_task_id:string|null;status:string;progress:number;current_stage:string;checkpoint:string|null;retry_count:number;error_message:string|null;run_id:string|null;created_at:string;started_at:string|null;finished_at:string|null;payload:{name?:string;media_id?:string;draft_id?:string;analysis_run_id?:string};result:{response_text:string;usage_json:string}|null;processed_frames?:number;analysis_phase?:AnalysisPhase;remaining_seconds?:number|null}
export interface Preflight {media_id:string;name?:string;ready:boolean;error?:string;warnings:string[];algorithm_label?:string}
export interface CloudConfig {mode:"personal"|"laboratory";endpoint:string;model:string;max_calls:number;max_images:number;max_output_tokens:number;budget:number;reserve_per_call:number}
export interface CloudState {config:CloudConfig;has_key:boolean;calls_used:number;reserved:number;protocol:string}
export interface Candidate {id:string;ai_type:string;ai_start_s:number;ai_end_s:number;review_status:string;important:number;display_name:string}
export interface CloudPreview {draft_id:string;endpoint:string;model:string;prompt:string;events:unknown[];max_output_tokens:number;images:{event_id:string;time_s:number;frame_index:number;data_url:string;bytes:number}[]}
const body=(value:unknown,method="POST")=>({method,body:JSON.stringify(value)});
export const taskApi={
 list:(signal?:AbortSignal)=>request<Task[]>("/tasks",{signal}),
 preflight:(media_ids:string[],options:ProcessingOptions,detect_events:boolean)=>request<Preflight[]>("/tasks/preflight",body({media_ids,options,detect_events})),
 batch:(media_ids:string[],options:ProcessingOptions,detect_events:boolean)=>request<{parent_task_id:string}>("/tasks/batch",body({media_ids,options,detect_events})),
 action:(id:string,action:string,approved=false)=>request(`/tasks/${encodeURIComponent(id)}/${action}`,body({approved})),
 cloud:(signal?:AbortSignal)=>request<CloudState>("/cloud/config",{signal}),
 configure:(config:CloudConfig,api_key?:string)=>request<CloudState>("/cloud/config",body({config,...(api_key===undefined?{}:{api_key})},"PUT")),
 candidates:(signal?:AbortSignal)=>request<Candidate[]>("/cloud/candidates",{signal}),
 preview:(event_ids:string[])=>request<CloudPreview>("/cloud/preview",body({event_ids})),
 draft:(id:string)=>request<CloudPreview>(`/cloud/preview/${encodeURIComponent(id)}`),
 submit:(draft_id:string)=>request("/cloud/submit",body({draft_id,approved:true})),
};
