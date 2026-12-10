// 文件职责：管理当前素材的标线草稿、试跑、运行历史与采样读取。
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { AnalysisConfig, AnalysisFrame, AnalysisRun, ConfigPayload, EditMode } from "../analysisTypes";
import type { MediaAsset } from "../types";
import { analysisApi } from "../analysisApi";
import { useLatestList } from "./useLatestList";

// 草稿和服务端回传的对象可能有不同的字段顺序。比较值，避免保存后仍显示未保存。
function configSignature(config: AnalysisConfig) {
  return JSON.stringify(config, (_key, value: unknown) =>
    value && typeof value === "object" && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([first], [second]) => first.localeCompare(second)))
      : value);
}

// 配置修改供下一次运行使用。历史曲线仍绑定已选运行和当时的标定，
// 以便追溯原始测量。
export function useAnalysis(media: MediaAsset | null, toast: (kind: "success" | "error" | "info", text: string, detail?: string) => void, view?: {start:number;end:number}|null, revision=0, requestedRunId:string|null=null) {
  const [payload, setPayload] = useState<ConfigPayload | null>(null);
  const [config, setConfig] = useState<AnalysisConfig | null>(null);
  const [runs, setRuns] = useState<AnalysisRun[]>([]);
  const [runId, setRunId] = useState<string | null>(null);

  const [trial, setTrial] = useState<{ config: AnalysisConfig; frame: AnalysisFrame } | null>(null);
  const [trialPending, setTrialPending] = useState(false);
  const [mode, setMode] = useState<EditMode>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [progressError, setProgressError] = useState<string | null>(null);
  const generation = useRef(0);

  const savedConfig = payload?.config;
  const settingsChanged = useMemo(() => !!config && !!savedConfig &&
    config !== savedConfig && configSignature(config) !== configSignature(savedConfig), [config, savedConfig]);
  // 试跑期间仍可修改设置，只有当前草稿对应的预览能叠加到播放器。
  const preview = trial && trial.config === config ? trial.frame : null;
  const clearPreview = () => setTrial(null);
  const activeRun = runs.find((run) => run.id === runId) ?? null;
  const persistedFrames = activeRun?.persisted_frames ?? activeRun?.processed_frames;
  // 可见窗口决定查询范围，视频和运行 ID 决定数据归属。缩放可继续显示同一运行的旧数据，切换运行立即隐藏旧结果。
  const loadFrames = useCallback((signal: AbortSignal) =>
    media && runId ? analysisApi.frames(media.id, runId, view, signal) : Promise.resolve([]),
    [media?.id, runId, view?.start, view?.end, persistedFrames, revision]);
  const frameResource = useLatestList<AnalysisFrame>(media && runId ? JSON.stringify([media.id, runId]) : null, loadFrames, 80);
  const { data: loadedFrames, setData: setFrames } = frameResource;
  // 曲线需要在当前窗口外额外读取一个短边界，避免局部趋势在窗口边缘断掉；
  // 播放器/标注层仍只消费当前可见窗口的数据。
  const frames = useMemo(() => view
    ? loadedFrames.filter(frame => frame.time_s >= view.start && frame.time_s <= view.end)
    : loadedFrames, [loadedFrames, view?.start, view?.end]);


  useEffect(() => {
    const epoch = ++generation.current;
    setPayload(null); setConfig(null); setRuns([]); setRunId(null); setFrames([]); setTrial(null); setTrialPending(false);
    setMode(null); setError(null); setProgressError(null); setBusy(false);
    if (!media) return;
    Promise.all([analysisApi.config(media.id), analysisApi.runs(media.id)]).then(([loaded, list]) => {
      if (epoch !== generation.current) return;
      setPayload(loaded); setConfig(loaded.config); setRuns(list);
      setRunId(requestedRunId ? list.find(run=>run.id===requestedRunId)?.id??null : list[0]?.id ?? null);
      if(requestedRunId&&!list.some(run=>run.id===requestedRunId))setError("对应分析记录已不存在，请手动选择历史记录。");
    }).catch((failure: Error) => { if (epoch === generation.current) setError(failure.message); });
    return () => { generation.current++; };
  }, [media?.id, media?.file_path, media?.duration_s,revision,requestedRunId]);

  const running = runs.some((run) => run.resume_queued || ["running", "pausing", "cancelling"].includes(run.status));
  useEffect(() => {
    if (!media || !running) return;
    const controller = new AbortController();
    let timer: number;
    const refreshProgress = async () => {
      try {
        const list = await analysisApi.runs(media.id, controller.signal);
        if (!controller.signal.aborted) {
          setRuns(list);
          setProgressError(null);
        }
      } catch (failure) {
        if (!controller.signal.aborted) setProgressError((failure as Error).message);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refreshProgress, 250);
      }
    };
    timer = window.setTimeout(refreshProgress, 250);
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [media?.id, running]);

  // 记录请求开始时的项目媒体代次。切换素材后，旧操作回调不能更新新素材的错误或忙碌状态。
  const perform = useCallback(async (operation: () => Promise<void>) => {
    const epoch = generation.current;
    setBusy(true); setError(null);
    try { await operation(); return epoch === generation.current; }
    catch (failure) { if (epoch === generation.current) { setError((failure as Error).message); toast("error", "分析操作失败", (failure as Error).message); } return false; }
    finally { if (epoch === generation.current) setBusy(false); }
  }, [toast]);

  const save = () => perform(async () => {
    if (!media || !config) return;
    const epoch = generation.current;
    const result = await analysisApi.save(media.id, config);
    if (epoch !== generation.current) return;
    setPayload(result); toast("success", "分析设置已保存");
  });
  const savePrompt = async (mediaId: string, prompt: string) => {
    const epoch = generation.current;
    const result = await analysisApi.savePrompt(mediaId, prompt);
    if (mediaId === media?.id && epoch === generation.current) {
      setPayload(result);
      setConfig(current => current && { ...current, sam3_prompt: result.config.sam3_prompt });
    }
    return result;
  };
  const suggest = (time: number) => perform(async () => {
    if (!media || !config) return;
    const epoch = generation.current;
    const result = await analysisApi.suggest(media.id, time);
    if (epoch !== generation.current) return;
    setConfig({ ...config, width: result.config.width, height: result.config.height,
      calibration: config.width===result.config.width && config.height===result.config.height ? config.calibration : null,
      axis_start: result.config.axis_start, axis_end: result.config.axis_end,
      zero_point: result.config.zero_point, roi: result.config.roi });
    setTrial(null); toast("info", result.axis_detected?"已识别轴线":"请手动设置轴线");
  });
  const inspect = (time: number) => perform(async () => {
    if (!media || !config) return;
    const epoch = generation.current;
    setTrial(null); setTrialPending(true);
    try {
      const frame = await analysisApi.preview(media.id, config, time);
      if (epoch === generation.current) { setTrial({ config, frame }); setMode(null); }
    } finally {
      if (epoch === generation.current) setTrialPending(false);
    }
  });
  const start = () => perform(async () => {
    if (!media || !config) return;
    const epoch = generation.current;
    const created = await analysisApi.start(media.id, config);
    if (epoch !== generation.current) return;
    // 开始分析的接口同步保存配置。更新比较基准，同时保留请求期间可能继续编辑的草稿。
    setPayload(previous => previous && { ...previous, config: created.config, saved: true, source_matches: true });
    setRuns((previous) => [created, ...previous]); setRunId(created.id); setTrial(null); setMode(null);
    // runId 变化会触发窗口读取，避免用上一个运行的 setter 提交新数据。
    toast("success", "已开始分析");
  });
  const cancel = () => perform(async () => {
    if (!media || !activeRun) return;
    const epoch = generation.current;
    const updated = await analysisApi.cancel(media.id, activeRun.id);
    if (epoch === generation.current) setRuns((previous) => previous.map((run) => run.id === updated.id ? updated : run));
  });
  const controlRun = (action: "pause" | "resume") => perform(async () => {
    if (!media || !activeRun) return;
    const epoch = generation.current;
    const updated = await analysisApi[action](media.id, activeRun.id);
    if (epoch !== generation.current) return;
    setRuns(previous => previous.map(run => run.id === updated.id ? updated : run));
    setTrial(null);
  });
  const removeRun = (id: string) => perform(async () => {
    if (!media) return;
    const epoch = generation.current;
    await analysisApi.remove(media.id, id);
    if (epoch !== generation.current) return;
    const remaining = runs.filter(run => run.id !== id);
    setRuns(previous => previous.filter(run => run.id !== id));
    setRunId(current => current === id ? remaining[0]?.id ?? null : current);
    setTrial(null);
    setMode(null);
    toast("success", "分析记录已删除");
  });
  return { config, setConfig, payload, settingsChanged, runs, runId, setRunId, activeRun, frames, trendFrames: loadedFrames, preview, trialPending,
    clearPreview, mode, setMode, busy, error: error ?? progressError, framesError: frameResource.error, framesLoading: frameResource.loading, retryFrames: frameResource.retry, running, save, savePrompt, suggest, inspect, start, cancel,
    pause: () => controlRun("pause"), resume: () => controlRun("resume"), removeRun };
}

export type AnalysisController = ReturnType<typeof useAnalysis>;
