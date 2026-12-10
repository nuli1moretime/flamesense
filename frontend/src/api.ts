// 文件职责：本地 HTTP 接口的通用入口。读取启动参数、传递访问令牌、解析错误及构造资源地址。
import type {
  Condition,
  ExperimentGroup,
  Health,
  ImportResponse,
  MediaAsset,
  PickResult,
  ProjectSummary,
  ProjectTree,
  ProxyStatus,
  RecentProject,
  SystemInfo,
  ValidationReport,
} from "./types";
import type { ExcelExportOptions, ExcelExportResult } from "./exportTypes";

export interface BootInfo {
  token: string;
  appName: string;
  appVersion: string;
  mode: string;
  apiBase: string;
}

declare global {
  interface Window {
    __FLAME_BOOT__?: BootInfo;
    flameShell?: {
      isElectron: boolean;
      saveExcelExports?: (options: ExcelExportOptions) => Promise<ExcelExportResult>;
      pickFolder: (options: { title: string; initial?: string }) => Promise<PickResult>;
      pickFiles: (options: { title: string; initial?: string; multiple: boolean; kind?: "video" | "archive" }) => Promise<PickResult>;
      reveal: (target: string) => Promise<{ ok: boolean }>;
      onAction: (handler: (action: string) => void) => () => void;
    };
  }
}

export const boot: BootInfo = window.__FLAME_BOOT__ ?? {
  token: "",
  appName: "FlameSense",
  appVersion: "dev",
  mode: "browser",
  apiBase: "/api",
};

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, message: string, code = "error") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

// 所有 JSON 请求在这里附加本地服务令牌并统一解析 HTTP 错误。取消信号由页面或数据 hook 管理。
export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-Flame-Token", boot.token);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  // 先处理无法取得 HTTP 响应的错误，再解析服务端返回的业务错误。取消请求的调用方用自己的 signal 判断是否需要展示错误。
  let response: Response;
  try {
    response = await fetch(`${boot.apiBase}${path}`, { ...init, headers });
  } catch (error) {
    throw new ApiError(0, `无法连接本地后端：${(error as Error).message}`, "network_error");
  }
  if (!response.ok) {
    let detail = `请求失败 (${response.status})`;
    let code = "http_error";
    try {
      const body = await response.json();
      detail = body.detail ?? detail;
      code = body.code ?? code;
    } catch {
      /* 错误响应不是 JSON 时保留 HTTP 状态提示。 */
    }
    throw new ApiError(response.status, detail, code);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const json = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export const api = {
  health: () => request<Health>("/health"),
  systemInfo: () => request<SystemInfo>("/system/info"),
  logs: () => request<{ files: { file: string; tail: string }[] }>("/system/logs"),

  currentProject: () => request<ProjectSummary | null>("/project"),
  createProject: (name: string, path: string, description: string) =>
    request<ProjectSummary>("/project/create", json({ name, path, description })),
  openProject: (path: string) => request<ProjectSummary>("/project/open", json({ path })),
  closeProject: () => request<{ ok: boolean }>("/project/close", { method: "POST" }),
  updateProject: (patch: { name?: string; description?: string }) =>
    request<ProjectSummary>("/project", { method: "PATCH", body: JSON.stringify(patch) }),
  recentProjects: () => request<RecentProject[]>("/project/recent"),
  removeRecent: (path: string) =>
    request<{ ok: boolean }>("/project/recent/remove", json({ path })),
  validate: () => request<ValidationReport>("/project/validate"),
  tree: () => request<ProjectTree>("/project/tree"),
  suggestPath: (name: string, base?: string) =>
    request<{ path: string }>(
      `/project/suggest-path?name=${encodeURIComponent(name)}${
        base ? `&base=${encodeURIComponent(base)}` : ""
      }`,
    ),

  groups: () => request<ExperimentGroup[]>("/groups"),
  createGroup: (name: string, description = "") =>
    request<ExperimentGroup>("/groups", json({ name, description })),
  deleteGroup: (id: string) => request<{ ok: boolean }>(`/groups/${id}`, { method: "DELETE" }),
  createCondition: (groupId: string, name: string, paramsJson = "{}") =>
    request<Condition>("/conditions", json({ group_id: groupId, name, params_json: paramsJson })),
  deleteCondition: (id: string) =>
    request<{ ok: boolean }>(`/conditions/${id}`, { method: "DELETE" }),

  media: () => request<MediaAsset[]>("/media"),
  importMedia: (paths: string[], options: { groupId?: string; conditionId?: string } = {}) =>
    request<ImportResponse>(
      "/media/import",
      json({ paths, group_id: options.groupId ?? null, condition_id: options.conditionId ?? null }),
    ),
  updateMedia: (
    id: string,
    patch: { displayName?: string; groupId?: string | null; conditionId?: string | null },
  ) => {
    const body: Record<string, unknown> = {};
    if (patch.displayName !== undefined) body.display_name = patch.displayName;
    if (patch.groupId !== undefined) {
      body.group_id = patch.groupId;
      body.clear_group = patch.groupId === null;
    }
    if (patch.conditionId !== undefined) {
      body.condition_id = patch.conditionId;
      body.clear_condition = patch.conditionId === null;
    }
    return request<MediaAsset>(`/media/${id}`, { method: "PATCH", body: JSON.stringify(body) });
  },
  deleteMedia: (id: string) => request<{ ok: boolean }>(`/media/${id}`, { method: "DELETE" }),
  assignMediaBatch: (mediaIds:string[],destination:{groupId:string|null;conditionId:string|null}) =>
    request<{updated:number}>("/media/batch-assign",json({media_ids:mediaIds,group_id:destination.groupId,condition_id:destination.conditionId})),
  removeMediaBatch: (mediaIds:string[]) =>
    request<{removed:number;warnings:string[]}>("/media/batch-remove",json({media_ids:mediaIds,confirmed:true})),
  relinkMedia: (id: string, path: string) =>
    request<MediaAsset>(`/media/${id}/relink`, json({ path })),
  reprobeMedia: (id: string) =>
    request<MediaAsset>(`/media/${id}/reprobe`, { method: "POST" }),

  thumbnailUrl: (id: string, time: number, width = 320) =>
    `${boot.apiBase}/media/${id}/thumbnail?time=${time.toFixed(2)}&width=${width}&flame_token=${encodeURIComponent(boot.token)}`,
  streamUrl: (id: string) =>
    `${boot.apiBase}/media/${id}/stream?flame_token=${encodeURIComponent(boot.token)}`,
  proxyStreamUrl: (id: string) =>
    `${boot.apiBase}/media/${id}/proxy/stream?flame_token=${encodeURIComponent(boot.token)}`,

  proxyStatus: (id: string) => request<ProxyStatus>(`/media/${id}/proxy`),
  startProxy: (id: string) => request<ProxyStatus>(`/media/${id}/proxy`, { method: "POST" }),
  deleteProxy: (id: string) =>
    request<{ ok: boolean }>(`/media/${id}/proxy`, { method: "DELETE" }),

  pickFolder: (title: string, initial?: string) =>
    window.flameShell?.pickFolder({ title, initial }) ?? request<PickResult>("/system/pick-folder", json({ title, initial: initial ?? null })),
  pickFiles: (title: string, initial?: string, multiple = true, kind: "video" | "archive" = "video") =>
    window.flameShell?.pickFiles({ title, initial, multiple, kind }) ?? request<PickResult>("/system/pick-files", json({ title, initial: initial ?? null, multiple, kind })),
  reveal: (path: string) => request<{ ok: boolean }>("/system/reveal", json({ path })),
};
