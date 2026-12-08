// 文件职责：时码、时长、容量、日期和路径的显示格式。返回值仅供界面展示。
import type { AnalysisPhase } from "./analysisTypes";
// 把秒数显示为时、分、秒、帧。帧字段按帧率近似显示；精确证据使用后端帧索引。
export function formatTimecode(seconds: number, fps = 25): string {
  const safe = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
  const total = Math.floor(safe);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  // 例如 50 fps 的 207.02 秒，浮点减法可能让帧位略小于 1。
  const frames = Math.floor((safe - total) * (fps || 25) + 1e-7);
  const pad = (n: number, size = 2) => String(n).padStart(size, "0");
  return `${pad(h)}:${pad(m)}:${pad(s)}:${pad(frames)}`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return "—";
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function analysisProgressHint(phase?: AnalysisPhase, seconds?: number | null): string {
  if (phase === "loading") return "正在准备分析";
  if (phase === "finalizing") return "正在保存结果";
  if (seconds == null) return "正在估算剩余时间";
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const duration = hours > 0 ? `${hours} 小时 ${minutes} 分`
    : minutes > 0 ? `${minutes} 分 ${seconds % 60} 秒` : `${seconds} 秒`;
  return `预计剩余 ${duration}`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
}

const chinaDateTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

// 后端时间戳以 UTC 保存。旧记录若省略时区，也按 UTC 解析，避免依赖设备设置。
export function parseStoredDateTime(iso: string): number {
  const value = iso.trim();
  const withoutZone = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;
  return Date.parse(withoutZone.test(value) ? value.replace(" ", "T") + "Z" : value);
}

export function formatDateTime(
  value: string | Date | null | undefined,
  precision: "date" | "monthDay" | "minute" | "second" = "minute",
): string {
  const time = typeof value === "string" ? parseStoredDateTime(value) : value?.getTime();
  if (time === undefined || !Number.isFinite(time)) return "—";
  const {year,month,day,hour,minute,second} = Object.fromEntries(
    chinaDateTime.formatToParts(time).map(({type,value}) => [type,value]),
  );
  const date = `${year}-${month}-${day}`;
  if (precision === "date") return date;
  const clock = `${hour}:${minute}`;
  if (precision === "monthDay") return `${month}-${day} ${clock}`;
  return precision === "second" ? `${date} ${clock}:${second}` : `${date} ${clock}`;
}

export function formatRelative(iso: string | null | undefined): string {
  if (!iso) return "";
  const then = parseStoredDateTime(iso);
  if (Number.isNaN(then)) return "";
  const diff = Date.now() - then;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)} 天前`;
  return formatDateTime(iso);
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

// 同时识别 Windows 和正斜杠分隔符。这里只处理字符串，不访问本地磁盘。
export function fileDirectory(path: string): string {
  const index = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/"));
  return index > 0 ? path.slice(0, index) : path;
}

export function fileBaseName(path: string): string {
  const index = Math.max(path.lastIndexOf("\\"), path.lastIndexOf("/"));
  const name = index >= 0 ? path.slice(index + 1) : path;
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(0, dot) : name;
}

export function fpsLabel(fps: number | null | undefined): string {
  if (!fps) return "帧率未知";
  const rounded = Math.round(fps * 100) / 100;
  return `${rounded} fps`;
}
