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
export function useAnalysis(
  media: MediaAsset | null,
  toast: (kind: "success" | "error" | "info", text: string, detail?: string) => void,
  view: {start:number;end:number} | null,
  request: {runId: string} | null,
) {
  const mediaId = media?.id;
  const scope = mediaId ? JSON.stringify([
    mediaId, media?.file_path, media?.duration_s, media?.width, media?.height, media?.fps, media?.frame_count,
  ]) : null;
  const [configScope, setConfigScope] = useState<string | null>(null);
  const [savedPayload, setPayload] = useState<ConfigPayload | null>(null);
  const [draft, setConfig] = useState<AnalysisConfig | null>(null);
  const [runsScope, setRunsScope] = useState<string | null>(null);
  const [storedRuns, setRuns] = useState<AnalysisRun[]>([]);
  const [selection, setSelection] = useState<{scope: string | null; request: typeof request; id: string | null} | null>(null);
  const [runsLoaded, setRunsLoaded] = useState(false);
  const config = configScope === scope ? draft : null;
  const payload = configScope === scope ? savedPayload : null;
  const runs = runsScope === scope ? storedRuns : [];
  const explicitSelection = selection?.scope === scope && selection.request === request;
  const requestedRun = request && runs.find(run => run.id === request.runId);
  const runId = explicitSelection ? selection.id : (request ? requestedRun?.id : runs[0]?.id) ?? null;
  const setRunId = (id: string | null) => setSelection({ scope, request, id });

  const [trial, setTrial] = useState<{ config: AnalysisConfig; frame: AnalysisFrame } | null>(null);
  const [trialPending, setTrialPending] = useState(false);
  const [mode, setMode] = useState<EditMode>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [configError, setConfigError] = useState<string | null>(null);
  const [modelError, setModelError] = useState<string | null>(null);
  const [progressError, setProgressError] = useState<string | null>(null);
  const generation = useRef(0);
  const runsGeneration = useRef(0);
  const modelRequest = useRef<AbortController | null>(null);
  const trialGeneration = useRef(0);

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
    mediaId && runId ? analysisApi.frames(mediaId, runId, view, signal) : Promise.resolve([]),
    [mediaId, runId, view?.start, view?.end, persistedFrames]);
  const frameResource = useLatestList<AnalysisFrame>(scope && runId ? JSON.stringify([scope, runId]) : null, loadFrames, 80);
  const { data: loadedFrames } = frameResource;
  // 曲线需要在当前窗口外额外读取一个短边界，避免局部趋势在窗口边缘断掉；
  // 播放器/标注层仍只消费当前可见窗口的数据。
  const frames = useMemo(() => view
    ? loadedFrames.filter(frame => frame.time_s >= view.start && frame.time_s <= view.end)
    : loadedFrames, [loadedFrames, view?.start, view?.end]);


  useEffect(() => {
    const epoch = ++generation.current;
    const controller = new AbortController();
    setConfigScope(scope); setPayload(null); setConfig(null); setTrial(null); setTrialPending(false);
    setMode(null); setError(null); setConfigError(null); setModelError(null); setBusy(false);
    if (mediaId) void analysisApi.config(mediaId, controller.signal).then(loaded => {
      if (epoch !== generation.current) return;
      setPayload(loaded);
      setConfig(loaded.config);
    }).catch((failure: Error) => { if (epoch === generation.current) setConfigError(failure.message); });
    return () => {
      generation.current++;
      controller.abort();
      modelRequest.current?.abort();
    };
  }, [mediaId, scope]);

  const refreshModel = useCallback(async () => {
    if (!mediaId) return;
    modelRequest.current?.abort();
    const controller = new AbortController();
    modelRequest.current = controller;
    setModelError(null);
    try {
      const model = await analysisApi.modelStatus(controller.signal);
      if (!controller.signal.aborted) {
        setPayload(previous => previous && { ...previous, model });
        trialGeneration.current++;
        setTrial(null);
        setTrialPending(false);
      }
    } catch (failure) {
      if (!controller.signal.aborted) setModelError((failure as Error).message);
    }
  }, [mediaId]);

  const running = runs.some((run) => run.resume_queued || ["running", "pausing", "cancelling"].includes(run.status));
  useEffect(() => {
    setRunsScope(scope);
    setRuns([]);
    setRunsLoaded(false);
    setSelection(null);
  }, [scope]);

  useEffect(() => {
    if (!mediaId) return;
    const id = mediaId;
    const controller = new AbortController();
    let timer: number | undefined;
    async function loadRuns() {
      const epoch = runsGeneration.current;
      try {
        const list = await analysisApi.runs(id, controller.signal);
        if (!controller.signal.aborted && epoch === runsGeneration.current) {
          setRuns(list);
          setRunsLoaded(true);
          setProgressError(null);
        }
      } catch (failure) {
        if (!controller.signal.aborted) setProgressError((failure as Error).message);
      } finally {
        if (running && !controller.signal.aborted) timer = window.setTimeout(loadRuns, 250);
      }
    }
    if (running) timer = window.setTimeout(loadRuns, 250);
    else void loadRuns();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [mediaId, scope, request, running]);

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
    const trialEpoch = ++trialGeneration.current;
    const current = () => epoch === generation.current && trialEpoch === trialGeneration.current;
    setTrial(null); setTrialPending(true);
    try {
      const frame = await analysisApi.preview(media.id, config, time);
      if (current()) { setTrial({ config, frame }); setMode(null); }
    } finally {
      if (current()) setTrialPending(false);
    }
  });
  const start = () => perform(async () => {
    if (!media || !config) return;
    const epoch = generation.current;
    const created = await analysisApi.start(media.id, config);
    if (epoch !== generation.current) return;
    // 开始分析的接口同步保存配置。更新比较基准，同时保留请求期间可能继续编辑的草稿。
    setPayload(previous => previous && { ...previous, config: created.config, saved: true, source_matches: true });
    runsGeneration.current++;
    setRuns(previous => [created, ...previous.filter(run => run.id !== created.id)]); setRunId(created.id); setTrial(null); setMode(null);
    // runId 变化会触发窗口读取，避免用上一个运行的 setter 提交新数据。
    toast("success", "已开始分析");
  });
  const cancel = () => perform(async () => {
    if (!media || !activeRun) return;
    const epoch = generation.current;
    const updated = await analysisApi.cancel(media.id, activeRun.id);
    if (epoch === generation.current) {
      runsGeneration.current++;
      setRuns(previous => previous.map(run => run.id === updated.id ? updated : run));
    }
  });
  const controlRun = (action: "pause" | "resume") => perform(async () => {
    if (!media || !activeRun) return;
    const epoch = generation.current;
    const updated = await analysisApi[action](media.id, activeRun.id);
    if (epoch !== generation.current) return;
    runsGeneration.current++;
    setRuns(previous => previous.map(run => run.id === updated.id ? updated : run));
    setTrial(null);
  });
  const removeRun = (id: string) => perform(async () => {
    if (!media) return;
    const epoch = generation.current;
    await analysisApi.remove(media.id, id);
    if (epoch !== generation.current) return;
    runsGeneration.current++;
    const remaining = runs.filter(run => run.id !== id);
    setRuns(previous => previous.filter(run => run.id !== id));
    setSelection(current => {
      if (current && (current.scope !== scope || current.request !== request || current.id !== id)) return current;
      return runId === id ? { scope, request, id: remaining[0]?.id ?? null } : current;
    });
    setTrial(null);
    setMode(null);
    toast("success", "分析记录已删除");
  });
  const missingRun = scope === runsScope && runsLoaded && request && !requestedRun && !explicitSelection;
  return { config, setConfig, payload, settingsChanged, runs, runId, setRunId, activeRun, frames, trendFrames: loadedFrames, preview, trialPending,
    clearPreview, mode, setMode, busy, error: error ?? configError ?? progressError ?? modelError ??
      (missingRun ? "对应分析记录已不存在，请手动选择历史记录。" : null), refreshModel,
    framesError: frameResource.error, framesLoading: frameResource.loading, retryFrames: frameResource.retry, running, save, savePrompt, suggest, inspect, start, cancel,
    pause: () => controlRun("pause"), resume: () => controlRun("resume"), removeRun };
}

export type AnalysisController = ReturnType<typeof useAnalysis>;
