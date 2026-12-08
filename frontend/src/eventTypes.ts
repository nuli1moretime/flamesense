// 文件职责：事件候选、检测批次、复核修改和历史记录的接口类型与显示名称。
export const eventLabels = { extinguishment:"熄灭候选", reignition:"复燃候选", droplet:"熔滴候选", flame_jump:"火焰跳跃", strengthening:"火焰增强", weakening:"火焰减弱", morphology:"形态突变", flame_front:"前锋异常（历史）", pyrolysis_front:"热解前锋候选突变" };
export type EventType = keyof typeof eventLabels;
export const reviewLabels:Record<string,string> = {pending:"待复核",confirmed:"已确认",rejected:"已驳回"};
export interface EventRules { persistence_s:number; min_frames:number; extinction_fraction:number; reignition_fraction:number; min_main_area_px:number; include_shape_changes:boolean; area_ratio:number; morphology_ratio:number; droplet_min_area_px:number; droplet_motion_px:number; cooldown_s:number; jump_min_px:number; jump_speed_px_s:number; jump_hold_s:number }
export const defaultRules:EventRules = {persistence_s:1,min_frames:3,extinction_fraction:.15,reignition_fraction:.35,min_main_area_px:20,include_shape_changes:false,area_ratio:2,morphology_ratio:2,droplet_min_area_px:6,droplet_motion_px:6,cooldown_s:2,jump_min_px:20,jump_speed_px_s:100,jump_hold_s:.5};
export interface EventPass { id:string; analysis_run_id:string; status:string; progress:number; error_message:string|null; created_at:string; config:{rules:EventRules;geometry:{sample_interval_s:number};bottom_data_available?:boolean;droplet_data_available?:boolean} }
// ai_* 是检测时保存的候选，final_* 是人工修订，type 和起止时间供界面展示当前有效值。时间均为秒，evidence 同时保留源帧索引。
export interface VideoEvent { id:string;media_id:string;analysis_run_id:string;pass_id:string; ai_type:EventType;ai_start_s:number;ai_end_s:number;ai_confidence:number|null;ai_description:string; final_type:EventType|null;final_start_s:number|null;final_end_s:number|null; type:EventType;start_s:number;end_s:number;review_status:string;note:string|null;important:boolean;version:number;review_count:number;evidence:{time_s:number;frame_index:number}[];viewed_evidence:number[] }
// 提交时携带读取到的版本号，服务端用它拒绝对过期事件的覆盖。
export interface EventEdit {version:number;action:"edit"|"confirm"|"reject"|"undo";final_type?:EventType;final_start_s?:number;final_end_s?:number;note?:string}
export interface ReviewRecord {id:string;action:string;created_at:string;before:Record<string,unknown>;after:Record<string,unknown>;note:string}
