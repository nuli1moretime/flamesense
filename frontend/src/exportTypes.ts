// 文件职责：导出目录统计与分析状态的界面契约。概览和导出面板共用。
// 导出范围内的逐素材统计，供导出与项目概览共用。测量行数用于预估导出量，不能换算成帧数。
export interface ExportCatalogEntry {
  media_id: string;
  run_count: number;
  latest_status: string | null;
  latest_run_id: string | null;
  pending_events: number;
  pending_pass_id: string | null;
  event_count: number;
  measurement_count: number;
  measurement_review_count: number;
  event_review_count: number;
  units: string | null;
  calibrated: boolean;
}

export const analysisStatusLabels: Record<string, string> = {
  completed: "已完成", running: "分析中", cancelling: "正在取消",
  cancelled: "已取消", failed: "失败", interrupted: "已中断",
  pausing: "正在暂停", paused: "已暂停",
};

export interface ExcelExportOptions {
  videos: { id: string; name: string }[];
  run_scope: "latest" | "all";
  include_measurements: boolean;
  include_events: boolean;
  include_reviews: boolean;
}

export type ExcelExportResult = { canceled: true } | {
  canceled?: false;
  folder: string;
  files: string[];
  failures: { name: string; message: string }[];
};
