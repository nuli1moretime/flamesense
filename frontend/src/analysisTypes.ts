// 文件职责：分析接口的类型约定。对齐后端配置与结果字段，供标注、曲线和人工复核共用。
// 几何点统一使用原视频像素，原点位于左上角。屏幕坐标由播放器和标注层换算。
export interface Point { x: number; y: number }
// 配置保存几何、标定与采样范围。距离字段按各自标注的像素或长度单位解释，带 _s 的字段为秒。
export interface AnalysisConfig {
  width: number; height: number;
  axis_start: Point; axis_end: Point; zero_point: Point;
  roi: { x: number; y: number; width: number; height: number };
  propagation_direction: 1 | -1;
  ignition_time_s: number;
  gravity: Point;
  gravity_basis: "image_vertical" | "manual";
  calibration: { pixel_length: number; real_length: number; unit: "mm" | "cm" | "m"; points: [Point, Point] | null } | null;
  sample_interval_s: number; start_s: number; end_s: number | null;
  sam3_prompt?: string; sam3_score_threshold?: number; sam3_mask_threshold?: number;
  // 蓝焰识别是按运行冻结的开关；旧配置没有该字段时按未启用处理。
  detect_blue_flame?: boolean;
  observe_droplets?: boolean;
  flame_hue_max: number; flame_saturation_min: number; flame_value_min: number;
  min_flame_area_px: number; pyrolysis_change_threshold: number; cable_band_px: number;
}
type AdditionalFlameMetric = "flame_top" | "flame_bottom" | "flame_width" | "flame_area" | "flame_bottom_rate";
export type Metric = AdditionalFlameMetric | "flame_axial_distance" | "flame_perpendicular_extent" | "flame_height" | "flame_spread_rate" | "pyrolysis_axial_distance" | "pyrolysis_spread_rate";
type MeasurementValues = Record<Exclude<Metric, AdditionalFlameMetric>, number | null> & Partial<Record<AdditionalFlameMetric, number | null>>;
export interface Front {
  status: "candidate" | "unknown" | "occluded" | "manual";
  point: [number, number] | null;
  contours?: number[][][];
  blue_contours?: number[][][];
  combined_contours?: number[][][];
  area_px?: number;
  heuristic_score?: number | null;
  reason?: string;
}
// metrics_px 保存像素尺度结果，metrics 保存报告尺度结果。速率的单位还需加上 /s。null 表示缺测；有人工修订时 original 保留原始采样。
export interface AnalysisFrame {
  frame_index: number; time_s: number; relative_time_s: number;
  flame: Front; pyrolysis: Front;
  metrics_px: MeasurementValues;
  metrics: MeasurementValues;
  unit: "px" | "mm"; reviewed: boolean;
  original?: AnalysisFrame;
}
// 每次运行带有自己的配置。source_matches 表示当前文件仍与分析时的来源匹配，决定能否叠加历史结果。
export interface AnalysisRun {
  id: string; media_id: string;
  status: "running" | "pausing" | "paused" | "cancelling" | "completed" | "cancelled" | "failed" | "interrupted";
  progress: number; processed_frames: number; error_message: string | null;
  created_at: string; config: AnalysisConfig; source_matches: boolean; algo_version: string;
  algorithm_name?: string; mode?: string;
  pause_supported?: boolean;
  can_resume?: boolean;
  resume_queued?: boolean;
  droplet_data_available?: boolean;
  has_frame_droplet_observations?: boolean;
  persisted_frames?: number;
  analysis_phase?: AnalysisPhase;
  remaining_seconds?: number | null;
}
export type AnalysisPhase = "loading" | "processing" | "finalizing";
export type EditMode = "axis" | "roi" | "zero" | "gravity" | "calibration" | null;
export interface ConfigPayload {
  config: AnalysisConfig;
  saved: boolean;
  source_matches: boolean;
  model: {
    mode: string;
    message: string;
    version: string;
    label?: string;
    // 当前推理后端是否实现蓝焰候选筛查与宽度测量。
    supports_blue_flame?: boolean;
    fixed_parameters?: boolean;
  };
}
