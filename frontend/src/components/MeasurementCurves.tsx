// 文件职责：绘制当前分析记录的测量曲线、事件标记和悬停读数。
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { AnalysisFrame, AnalysisRun, Metric } from "../analysisTypes";
import { eventLabels, type VideoEvent } from "../eventTypes";
import { formatDateTime } from "../utils";
import type { TimeWindow } from "../viewGeometry";

import { axisLabel, axisTicks, chartLayout } from "../chartGeometry";

const BLUE_FLAME_METRIC = "blue_flame_width" as const;
const BOTTOM_TREND_METRIC = "flame_bottom_trend_rate" as const;
const BOTTOM_TREND_HALF_WINDOW_S = 1;
const BOTTOM_TREND_MIN_SAMPLES = 5;
const BOTTOM_TREND_EPSILON = 1e-7;

// These two entries are deliberately local UI metrics. The blue-flame value is
// persisted by the backend, while the trend value is derived from saved frames
// and must never be mistaken for a persisted measurement field.
type CurveMetric = Metric | typeof BLUE_FLAME_METRIC | typeof BOTTOM_TREND_METRIC;

const metrics: { id: CurveMetric; label: string; color: string }[] = [
  {id:"flame_top",label:"火焰顶部位置",color:"#b5a9bc"},
  {id:"flame_bottom",label:"火焰底部位置",color:"#a1b5a8"},
  {id:"flame_bottom_rate",label:"火焰底部移动速率",color:"#a1b5a8"},
  {id:BOTTOM_TREND_METRIC,label:"火焰底部移动速率（2 秒趋势）",color:"#e3b779"},
  {id:"flame_height",label:"火焰高度",color:"#a2b3c5"},
  {id:"flame_width",label:"火焰宽度",color:"#9ba9c5"},
  {id:BLUE_FLAME_METRIC,label:"蓝焰宽度",color:"#75b9ff"},
  {id:"flame_area",label:"火焰面积",color:"#bdaca1"},
  {id:"flame_axial_distance",label:"沿轴火焰前锋位置",color:"#c1afa0"},
  {id:"flame_spread_rate",label:"沿轴可见前锋速率",color:"#c2b999"},
];

function isMeasurement(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

interface BottomCadence {
  cadence: number;
  maxGap: number;
}

interface BottomJump {
  frame_index: number;
  time_s: number;
  before_s: number;
  delta: number;
  unit: "mm" | "px";
}

function bottomTimeCadence(frames: AnalysisFrame[], interval: number | undefined): BottomCadence | null {
  if (frames.length < 2) return null;
  const times = frames.map(frame => frame.time_s);
  const steps: number[] = [];
  let sourceStep = 0;
  for (let index = 1; index < times.length; index++) {
    const elapsed = times[index] - times[index - 1];
    if (!Number.isFinite(elapsed) || elapsed <= 0) continue;
    steps.push(elapsed);
    const frameCount = frames[index].frame_index - frames[index - 1].frame_index;
    if (sourceStep === 0 && frameCount > 0) sourceStep = elapsed / frameCount;
  }
  if (!steps.length) return null;
  steps.sort((a, b) => a - b);
  const configured = isMeasurement(interval) && interval > 0 ? interval : steps[(steps.length - 1) >> 1];
  const cadence = Math.max(sourceStep, configured);
  if (!Number.isFinite(cadence) || cadence <= 0) return null;
  const rounded = sourceStep
    ? Math.ceil(cadence / sourceStep - BOTTOM_TREND_EPSILON) * sourceStep
    : cadence;
  return {
    cadence,
    maxGap: Math.max(1.5 * cadence, rounded) + BOTTOM_TREND_EPSILON,
  };
}

/**
 * Calculate a centered, two-second Theil–Sen slope from saved bottom positions.
 * A segment ends at a missing sample, a unit change, a time gap, or a manually
 * confirmed jump. This prevents interpolation across observations that the
 * operator has explicitly rejected.
 */
function bottomTrendRates(frames: AnalysisFrame[], interval: number | undefined, jumps: BottomJump[]): Map<number, number> {
  const rates = new Map<number, number>();
  const timing = bottomTimeCadence(frames, interval);
  if (!timing) return rates;

  const cuts = new Set(jumps.map(jump => jump.frame_index));
  const positions = frames.map(frame => frame.metrics.flame_bottom);
  const times = frames.map(frame => frame.time_s);
  const tolerance = timing.cadence / 2 + BOTTOM_TREND_EPSILON;
  let start = 0;

  while (start < frames.length) {
    if (!isMeasurement(positions[start])) {
      start++;
      continue;
    }

    let end = start + 1;
    while (
      end < frames.length &&
      isMeasurement(positions[end]) &&
      frames[end].unit === frames[end - 1].unit &&
      !cuts.has(frames[end].frame_index) &&
      times[end] > times[end - 1] &&
      times[end] - times[end - 1] <= timing.maxGap
    ) {
      end++;
    }

    let left = start;
    let right = start;
    for (let index = start; index < end; index++) {
      while (left < index && times[left] < times[index] - BOTTOM_TREND_HALF_WINDOW_S - BOTTOM_TREND_EPSILON) left++;
      while (right < end && times[right] <= times[index] + BOTTOM_TREND_HALF_WINDOW_S + BOTTOM_TREND_EPSILON) right++;

      // Keep the trend local and centered. At least five contiguous valid
      // samples are required, and edge windows that do not cover two seconds
      // are left blank rather than silently using a shorter interval.
      if (
        right - left < BOTTOM_TREND_MIN_SAMPLES ||
        times[index] - times[left] < BOTTOM_TREND_HALF_WINDOW_S - tolerance ||
        times[right - 1] - times[index] < BOTTOM_TREND_HALF_WINDOW_S - tolerance
      ) continue;

      const slopes: number[] = [];
      for (let a = left; a < right - 1; a++) {
        for (let b = a + 1; b < right; b++) {
          const elapsed = times[b] - times[a];
          if (elapsed > 0) slopes.push((positions[b]! - positions[a]!) / elapsed);
        }
      }
      if (!slopes.length) continue;
      slopes.sort((a, b) => a - b);
      const middle = slopes.length >> 1;
      const median = slopes.length % 2
        ? slopes[middle]
        : (slopes[middle - 1] + slopes[middle]) / 2;
      if (isMeasurement(median)) rates.set(frames[index].frame_index, median);
    }
    start = end;
  }
  return rates;
}

function bottomJumpAtTime(frames: AnalysisFrame[], time: number, timing: BottomCadence | null): BottomJump | null {
  if (!timing || !frames.length) return null;
  let left = 0;
  let right = frames.length;
  while (left < right) {
    const middle = (left + right) >> 1;
    if (frames[middle].time_s < time) left = middle + 1;
    else right = middle;
  }
  if (left > 0 && (left === frames.length || time - frames[left - 1].time_s < frames[left].time_s - time)) left--;

  const frame = frames[left];
  const previous = frames[left - 1];
  if (
    !frame ||
    !previous ||
    Math.abs(frame.time_s - time) > timing.maxGap / 2 ||
    frame.time_s <= previous.time_s ||
    frame.time_s - previous.time_s > timing.maxGap ||
    frame.unit !== previous.unit
  ) return null;

  const current = frame.metrics.flame_bottom;
  const before = previous.metrics.flame_bottom;
  if (!isMeasurement(current) || !isMeasurement(before)) return null;
  return {
    frame_index: frame.frame_index,
    time_s: frame.time_s,
    before_s: previous.time_s,
    delta: current - before,
    unit: frame.unit,
  };
}

function bottomJumpStorageKey(runId: string): string {
  return `flamesense.bottom-jumps.${runId}`;
}

function loadBottomJumps(runId: string | undefined): BottomJump[] {
  if (!runId || typeof window === "undefined") return [];
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(bottomJumpStorageKey(runId)) || "[]");
    if (!Array.isArray(saved)) return [];
    return saved.filter((jump): jump is BottomJump => {
      if (!jump || typeof jump !== "object") return false;
      const value = jump as Partial<BottomJump>;
      return Number.isInteger(value.frame_index) &&
        [value.time_s, value.before_s, value.delta].every(isMeasurement) &&
        (value.unit === "mm" || value.unit === "px");
    });
  } catch {
    return [];
  }
}

function bottomJumpLabel(jump: BottomJump): string {
  return `${jump.before_s.toFixed(2)}–${jump.time_s.toFixed(2)} s  Δ ${jump.delta > 0 ? "+" : ""}${jump.delta.toFixed(2)} ${jump.unit}`;
}

function metricValue(frame: AnalysisFrame, metric: CurveMetric, trendRates: Map<number, number>): number | null | undefined {
  if (metric === BOTTOM_TREND_METRIC) return trendRates.get(frame.frame_index);
  // The backend adds blue_flame_width independently of the original Metric
  // union; the cast keeps this component source-compatible with older clones
  // until the shared analysisTypes declaration is updated.
  return frame.metrics[metric as Metric];
}

interface MeasurementCurvesProps {
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  runs?: AnalysisRun[];
  onRun?: (id: string) => void;
  frames: AnalysisFrame[];
  trendFrames?: AnalysisFrame[];
  run: AnalysisRun | null;
  time: number;
  onSeek: (time: number) => void;
  events?: VideoEvent[];
  onSelectEvent?: (event: VideoEvent) => void;
  view?: TimeWindow;
}

export function MeasurementCurves({
  loading = false,
  error = null,
  onRetry,
  runs = [],
  onRun,
  frames,
  trendFrames = frames,
  run,
  time,
  onSeek,
  events = [],
  onSelectEvent = () => undefined,
  view,
}: MeasurementCurvesProps) {
  const host = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({width: 600, height: 120});
  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => {
      const {width, height} = entry.contentRect;
      setSize({width: Math.max(1, width), height: Math.max(1, height)});
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const clipId = useId().replace(/:/g, "");
  const [hover, setHover] = useState<AnalysisFrame | null>(null);
  const [metric, setMetric] = useState<CurveMetric>("flame_axial_distance");
  const selected = metrics.find(item => item.id === metric) ?? metrics[0];
  const calibration = run?.config.calibration;
  const runId = run?.id;
  const isBottomTrend = metric === BOTTOM_TREND_METRIC;
  const sampleInterval = run?.config.sample_interval_s;
  const [jumpState, setJumpState] = useState<{runId: string | undefined; marks: BottomJump[]}>(() => ({
    runId,
    marks: loadBottomJumps(runId),
  }));
  const [jumpError, setJumpError] = useState("");

  useEffect(() => {
    setJumpState({runId, marks: loadBottomJumps(runId)});
    setJumpError("");
  }, [runId]);

  const jumps = jumpState.runId === runId ? jumpState.marks : [];
  const timing = useMemo(
    () => isBottomTrend ? bottomTimeCadence(trendFrames, sampleInterval) : null,
    [isBottomTrend, trendFrames, sampleInterval],
  );
  const trendRates = useMemo(
    () => isBottomTrend ? bottomTrendRates(trendFrames, sampleInterval, jumps) : new Map<number, number>(),
    [isBottomTrend, trendFrames, sampleInterval, jumps],
  );
  const currentJump = isBottomTrend ? bottomJumpAtTime(trendFrames, time, timing) : null;
  const existingJump = isBottomTrend
    ? jumps.find(jump => currentJump
      ? jump.frame_index === currentJump.frame_index
      : Math.abs(jump.time_s - time) <= (timing?.maxGap ?? .1) / 2)
    : undefined;
  const selectedJump = existingJump ?? currentJump;

  const valueForFrame = (frame: AnalysisFrame): number | null | undefined => metricValue(frame, metric, trendRates);
  const unit = (frames[0]?.unit ?? "px") +
    (metric === "flame_area" ? "²" : metric.endsWith("rate") ? "/s" : "");
  const blueDetectionEnabled = Boolean((run?.config as {detect_blue_flame?: boolean} | undefined)?.detect_blue_flame);

  function toggleBottomJump() {
    if (!runId || !selectedJump) return;
    const marks = existingJump
      ? jumps.filter(jump => jump.frame_index !== selectedJump.frame_index)
      : [...jumps, selectedJump].sort((a, b) => a.time_s - b.time_s);
    try {
      window.localStorage.setItem(bottomJumpStorageKey(runId), JSON.stringify(marks));
      setJumpState({runId, marks});
      setJumpError("");
    } catch {
      setJumpError("暂时无法保存本机的跳变标记");
    }
  }

  // 样本记录的 unit 表示距离单位，速率和面积分别加上相应的后缀。
  // 可见样本决定纵轴范围，SVG 裁切限制绘制区域。缺测值应让路径断开，不能作为零值。
  const plot = useMemo(() => {
    const start = view?.start ?? frames[0]?.time_s ?? 0;
    const end = view?.end ?? frames[frames.length - 1]?.time_s ?? 1;
    const visible = frames.filter(frame => frame.time_s >= start && frame.time_s <= end);
    const values = visible.map(valueForFrame).filter(isMeasurement);
    const layout = chartLayout(size.width, size.height, values);
    const {left, right, top, bottom, min, max} = layout;
    const x = (timeValue: number) => left + (timeValue - start) / Math.max(.001, end - start) * (right - left);
    const y = (value: number) => bottom - (value - min) / (max - min) * (bottom - top);
    let path = "";
    let drawing = false;
    let hasMetric = false;
    const blueFlamePoints: {index: number; x: number; y: number}[] = [];

    for (const [index, frame] of frames.entries()) {
      const value = valueForFrame(frame);
      if (
        metric === BLUE_FLAME_METRIC &&
        isMeasurement(value) &&
        frame.time_s >= start &&
        frame.time_s <= end &&
        !isMeasurement(frames[index - 1]?.metrics[BLUE_FLAME_METRIC as Metric]) &&
        !isMeasurement(frames[index + 1]?.metrics[BLUE_FLAME_METRIC as Metric])
      ) {
        blueFlamePoints.push({index, x: x(frame.time_s), y: y(value)});
      }
      hasMetric ||= isBottomTrend ? "flame_bottom" in frame.metrics : metric in frame.metrics;
      if (!isMeasurement(value)) {
        drawing = false;
        continue;
      }
      path += `${drawing ? "L" : "M"}${x(frame.time_s).toFixed(2)},${y(value).toFixed(2)} `;
      drawing = true;
    }
    return {x, y, path, blueFlamePoints, hasMetric, start, end, ...layout};
  }, [frames, metric, view, size, trendRates]);

  useEffect(() => setHover(null), [frames, trendFrames, metric]);

  // 事件标记按当前屏幕距离合并显示。展开提示仍可查阅每个事件，时间轴保留实际区间。
  const eventGroups = useMemo(() => {
    const groups: {x: number; items: VideoEvent[]}[] = [];
    for (const event of [...events]
      .filter(item => item.start_s >= plot.start && item.start_s <= plot.end)
      .sort((a, b) => a.start_s - b.start_s)) {
      const x = plot.x(event.start_s);
      const last = groups.at(-1);
      if (last && x - last.x < 18) last.items.push(event);
      else groups.push({x, items: [event]});
    }
    return groups;
  }, [events, plot]);

  return <div className="measurement-curves">
    <div className="curve-toolbar">
      <select aria-label="曲线指标" value={metric} onChange={event => setMetric(event.target.value as CurveMetric)}>
        {metrics.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
      </select>
      <span title="缺测处断开">{unit}</span>
      <select aria-label="曲线分析记录" value={run?.id ?? ""} onChange={event => onRun?.(event.target.value)}>
        <option value="" disabled>选择分析记录</option>
        {runs.map((item, index) => <option key={item.id} value={item.id}>
          第 {runs.length - index} 次　{formatDateTime(item.created_at, "monthDay")}
        </option>)}
      </select>
      {isBottomTrend && <button
        type="button"
        className="btn compact"
        disabled={!runId || !selectedJump || (!existingJump && selectedJump.delta === 0)}
        title="在曲线上定位变化后的采样帧，回看画面确认后标记"
        onClick={toggleBottomJump}
      >{existingJump ? "撤销跳变标记" : "标记底部跳变"}</button>}
      {isBottomTrend && selectedJump && <span title="相邻采样帧的底部位置变化">{bottomJumpLabel(selectedJump)}</span>}
      {isBottomTrend && jumps.length > 0 && <select
        aria-label="已标记的底部跳变"
        value={existingJump?.frame_index ?? ""}
        onChange={event => {
          const jump = jumps.find(item => String(item.frame_index) === event.target.value);
          if (jump) onSeek(jump.time_s);
        }}
      >
        <option value="">已标记跳变（{jumps.length}）</option>
        {jumps.map(jump => <option key={jump.frame_index} value={jump.frame_index}>{bottomJumpLabel(jump)}</option>)}
      </select>}
      {isBottomTrend && jumpError && <span role="alert">{jumpError}</span>}
      {calibration && <span className="curve-calibration">{calibration.pixel_length.toFixed(2)} px = {calibration.real_length} {calibration.unit}</span>}
    </div>
    {error && <div className="form-error" role="alert">{error} <button className="btn ghost compact" onClick={onRetry}>重试</button></div>}
    <div className="curve-plot" ref={host} aria-busy={loading}>
      {!frames.length
        ? <div className="dock-empty">{loading ? "正在读取测量数据…" : error ? "" : run ? "当前范围无采样帧" : "尚无分析记录"}</div>
        : <svg
          viewBox={`0 0 ${size.width} ${size.height}`}
          role="img"
          aria-label={selected.label}
          onMouseLeave={() => setHover(null)}
          onMouseMove={event => {
            const bounds = event.currentTarget.getBoundingClientRect();
            const t = plot.start + Math.max(0, Math.min(1, (event.clientX - bounds.left - plot.left) / (plot.right - plot.left))) * (plot.end - plot.start);
            setHover(frames.reduce((best, frame) => Math.abs(frame.time_s - t) < Math.abs(best.time_s - t) ? frame : best, frames[0]));
          }}
          onClick={event => {
            const bounds = event.currentTarget.getBoundingClientRect();
            const t = plot.start + Math.max(0, Math.min(1, (event.clientX - bounds.left - plot.left) / (plot.right - plot.left))) * (plot.end - plot.start);
            const nearest = frames.reduce((best, frame) => Math.abs(frame.time_s - t) < Math.abs(best.time_s - t) ? frame : best, frames[0]);
            onSeek(nearest.time_s);
          }}
        >
          {plot.ticks.map(value => <g key={value}>
            <line x1={plot.left} x2={plot.right} y1={plot.y(value)} y2={plot.y(value)} stroke="#2a2a2e" />
            <text x={plot.left - 10} y={plot.y(value)} textAnchor="end" dominantBaseline="middle">{axisLabel(value)}</text>
          </g>)}
          {axisTicks(plot.start, plot.end, Math.max(1, Math.floor((plot.right - plot.left) / 100))).map(value => <g key={value}>
            <line x1={plot.x(value)} x2={plot.x(value)} y1={plot.top} y2={plot.bottom} stroke="#222225" />
            <text x={plot.x(value)} y={size.height - 7} textAnchor="middle">{axisLabel(value)} s</text>
          </g>)}
          <defs><clipPath id={clipId}><rect x={plot.left} y={plot.top - 6} width={plot.right - plot.left} height={plot.bottom - plot.top + 12} /></clipPath></defs>
          <g clipPath={`url(#${clipId})`}>
            <path d={plot.path} fill="none" stroke={selected.color} strokeWidth="2" />
            {plot.blueFlamePoints.map(point => <circle key={point.index} cx={point.x} cy={point.y} r="3" fill={selected.color} />)}
            {isBottomTrend && jumps
              .filter(jump => jump.time_s >= plot.start && jump.time_s <= plot.end)
              .map(jump => <g
                key={jump.frame_index}
                className="curve-event"
                role="button"
                tabIndex={0}
                aria-label={bottomJumpLabel(jump)}
                onClick={event => {event.stopPropagation(); onSeek(jump.time_s);}}
                onKeyDown={event => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    onSeek(jump.time_s);
                  }
                }}
              >
                <title>{bottomJumpLabel(jump)}</title>
                <line x1={plot.x(jump.time_s)} x2={plot.x(jump.time_s)} y1={plot.top} y2={plot.bottom} stroke="#e3b779" strokeDasharray="3 3" />
                <circle cx={plot.x(jump.time_s)} cy={plot.top} r="4" fill="#e3b779" />
              </g>)}
            {eventGroups.map(group => {
              const event = group.items[0];
              return <g
                key={event.id}
                className="curve-event"
                role="button"
                aria-label={`${group.items.length} 条事件，首条 ${eventLabels[event.type]}`}
                onClick={clickEvent => {clickEvent.stopPropagation(); onSelectEvent(event);}}
              >
                <title>{group.items.map(item => `${eventLabels[item.type]}　${item.start_s.toFixed(2)}s`).join("\n")}{group.items.length > 1 ? "\n点击定位首条，时间轴可查看全部" : ""}</title>
                <line x1={group.x} x2={group.x} y1={plot.top} y2={plot.bottom} stroke={event.review_status === "confirmed" ? "#a1b5a8" : "#b5a9bc"} strokeDasharray="2 3" opacity=".55" />
                <circle cx={group.x} cy={plot.top} r="4" fill="#b5a9bc" />
                {group.items.length > 1 && <text x={group.x + 6} y={plot.top + 4}>{group.items.length}</text>}
              </g>;
            })}
            <line x1={plot.x(time)} x2={plot.x(time)} y1={plot.top} y2={plot.bottom} stroke="#bac2cb" display={time < plot.start || time > plot.end ? "none" : undefined} />
          </g>
          {!plot.path && <text x={(plot.left + plot.right) / 2} y={(plot.top + plot.bottom) / 2} textAnchor="middle">
            {isBottomTrend
              ? "2 秒窗口内需要至少 5 个连续有效采样"
              : metric === BLUE_FLAME_METRIC
                ? (plot.hasMetric || blueDetectionEnabled ? "当前范围没有可用的蓝焰宽度" : "此分析未记录蓝焰宽度")
                : plot.hasMetric ? "没有可靠数据" : "旧分析未记录此指标，请重新分析"}
          </text>}
        </svg>}
      {hover && <div className="curve-readout">{hover.time_s.toFixed(3)} s　帧 {hover.frame_index}　{isMeasurement(valueForFrame(hover)) ? `${valueForFrame(hover)!.toFixed(3)} ${unit}` : "缺测"}</div>}
    </div>
    {isBottomTrend && <div className="curve-footnote">点击曲线定位原视频。确认实际跳变后，可标记时间和位移，趋势在该处断开。</div>}
    {(trendFrames.length >= 5000 || run?.source_matches === false) && <div className="curve-footnote">
      {trendFrames.length >= 5000 ? "仅显示前 5,000 个采样帧。缩小时间范围可查看更多。" : ""}
      {run?.source_matches === false ? "原视频已变化，仅显示历史数据。" : ""}
    </div>}
  </div>;
}
