// 文件职责：项目、素材、分组与系统状态的共享接口类型。字段名对应本地 API 的响应。
export interface ProjectSummary {
  id: string;
  name: string;
  description: string;
  root_path: string;
  created_at: string;
  updated_at: string;
  schema_version: number;
  media_count: number;
  group_count: number;
  db_path: string;
  manifest_path: string;
}

export interface RecentProject {
  id: string;
  name: string;
  path: string;
  opened_at: string;
  exists: boolean;
}

export type MediaStatus = "online" | "missing" | "unreadable";

// 素材 ID 是项目内稳定标识，file_path 是可重新关联的源路径。无法探测的尺寸或时长用 null 表示。
export interface MediaAsset {
  id: string;
  display_name: string;
  file_path: string;
  file_name: string;
  size_bytes: number;
  duration_s: number | null;
  fps: number | null;
  width: number | null;
  height: number | null;
  frame_count: number | null;
  codec: string | null;
  container: string | null;
  status: MediaStatus;
  probe_error: string | null;
  group_id: string | null;
  condition_id: string | null;
  imported_at: string;
  updated_at: string;
  file_exists: boolean;
}

export interface Condition {
  id: string;
  group_id: string;
  name: string;
  description: string;
  params_json: string;
  sort_order: number;
  media_count: number;
}

export interface ExperimentGroup {
  id: string;
  name: string;
  description: string;
  sort_order: number;
  conditions: Condition[];
  media_count: number;
}

export interface ProjectTree {
  groups: ExperimentGroup[];
  unassigned: number;
  media_total: number;
}

export interface ImportItemResult {
  path: string;
  ok: boolean;
  media: MediaAsset | null;
  error: string | null;
  duplicate: boolean;
}

export interface ImportResponse {
  imported: number;
  failed: number;
  duplicates: number;
  items: ImportItemResult[];
}

export interface ValidationIssue {
  level: "info" | "warning" | "error";
  code: string;
  message: string;
  media_id: string | null;
  path: string | null;
}

export interface ValidationReport {
  ok: boolean;
  project_id: string | null;
  media_total: number;
  media_missing: number;
  issues: ValidationIssue[];
  checked_at: string;
}

export interface Health {
  status: string;
  app: string;
  version: string;
  project_open: boolean;
  python: string;
  opencv: string | null;
  platform: string;
  uptime_s: number;
}

export interface SystemInfo {
  app_version: string;
  repo_root: string;
  runtime_dir: string;
  user_home: string;
  platform: string;
  python_version: string;
  opencv_version: string | null;
  ffmpeg_available: boolean;
  dialogs_available: boolean;
  frontend_built: boolean;
  electron_available: boolean;
  electron_note: string;
}

export interface PickResult {
  paths: string[];
  cancelled: boolean;
}

export interface ProxyStatus {
  media_id: string;
  status: "idle" | "running" | "ready" | "failed";
  progress: number;
  message: string;
  output: string | null;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  ffmpeg_available: boolean;
  ffmpeg_path: string | null;
  proxy_url: string;
}

export interface ToastMessage {
  id: number;
  kind: "info" | "success" | "error" | "warning";
  text: string;
  detail?: string;
}

export interface OpenTab {
  id: string;
  kind: "overview" | "media";
  mediaId?: string;
  title: string;
  closable: boolean;
}
