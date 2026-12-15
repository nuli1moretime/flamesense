// 文件职责：封装测量配置、分析运行和采样接口。业务状态由 useAnalysis 管理。
import { boot, request } from "./api";
import type { AnalysisConfig, AnalysisFrame, AnalysisRun, ConfigPayload } from "./analysisTypes";

const root = (id: string) => `/media/${encodeURIComponent(id)}/analysis`;
const body = (value: unknown, method = "POST") => ({ method, body: JSON.stringify(value) });

// 分析 API 区分可编辑配置、已冻结的运行记录以及时间窗口采样。时间参数统一为秒。
export const analysisApi = {
  modelStatus: (signal?: AbortSignal) => request<ConfigPayload["model"]>("/vision/status", { signal }),
  config: (id: string, signal?: AbortSignal) => request<ConfigPayload>(`${root(id)}/config`, { signal }),
  save: (id: string, config: AnalysisConfig) => request<ConfigPayload>(`${root(id)}/config`, body(config, "PUT")),
  savePrompt: (id: string, prompt: string) => request<ConfigPayload>(`${root(id)}/config`, body({ sam3_prompt: prompt }, "PATCH")),
  suggest: (id: string, time: number) => request<{ config: AnalysisConfig; axis_detected: boolean; message: string }>(`${root(id)}/suggest?time_s=${time}`, { method: "POST" }),
  preview: (id: string, config: AnalysisConfig, time_s: number) => request<AnalysisFrame>(`${root(id)}/preview`, body({ config, time_s })),
  runs: (id: string, signal?: AbortSignal) => request<AnalysisRun[]>(`${root(id)}/runs`, { signal }),
  start: (id: string, config: AnalysisConfig) => request<AnalysisRun>(`${root(id)}/runs`, body(config)),
  remove: (id: string, run: string) => request<{ok:boolean}>(`${root(id)}/runs/${encodeURIComponent(run)}`, { method: "DELETE" }),
  cancel: (id: string, run: string) => request<AnalysisRun>(`${root(id)}/runs/${encodeURIComponent(run)}/cancel`, { method: "POST" }),
  pause: (id: string, run: string) => request<AnalysisRun>(`${root(id)}/runs/${encodeURIComponent(run)}/pause`, { method: "POST" }),
  resume: (id: string, run: string) => request<AnalysisRun>(`${root(id)}/runs/${encodeURIComponent(run)}/resume`, { method: "POST" }),
  frames: (id: string, run: string, view?: {start:number;end:number}|null, signal?: AbortSignal) => request<AnalysisFrame[]>(`${root(id)}/runs/${run}/frames?limit=5000&overview=true${view?`&start_s=${view.start}&end_s=${view.end}`:""}`, { signal }),
  frameUrl: (id: string, time: number) => `${boot.apiBase}${root(id)}/frame?time_s=${time}&flame_token=${encodeURIComponent(boot.token)}`,
};
