// 显示用户级分割偏好，并在安装期间轮询后端阶段。
import { useCallback, useEffect, useState } from "react";
import { request } from "../api";
import { analysisApi } from "../analysisApi";
import type { AnalysisController } from "../hooks/useAnalysis";
import type { MediaAsset } from "../types";
import { ResourceSettings } from "./ResourceSettings";

type Algorithm = "opencv" | "sam3" | "yolov8s_tinysam" | "firesegunet" | "segformer_b0_flame";
type ModelOption = { id: Algorithm; label: string; available: boolean; reason: string | null };
type Status = { algorithm: Algorithm; sam3_available: boolean; override: boolean; stage: string; error: string | null; models: ModelOption[] };
const endpoint = "/system/segmentation";
const stages: Record<string, string> = { preparing: "正在准备", runtime: "正在安装推理环境", model: "正在下载模型并校验权重", verify: "正在验证模型能否加载", migrating: "正在迁移", importing: "正在导入", stopping:"正在停止" };

function Sam3PromptForm({ mediaId, onSave }: {
  mediaId: string;
  onSave: AnalysisController["savePrompt"];
}) {
  const [original, setOriginal] = useState<string | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const value = draft ?? original ?? "";

  useEffect(() => {
    const controller = new AbortController();
    void analysisApi.config(mediaId, controller.signal).then(result => {
      if (!controller.signal.aborted) setOriginal(result.config.sam3_prompt ?? "flame");
    }).catch(failure => {
      if (!controller.signal.aborted) setError((failure as Error).message);
    });
    return () => controller.abort();
  }, [mediaId]);

  async function save() {
    setBusy(true);
    setError("");
    try {
      const result = await onSave(mediaId, value.trim());
      setOriginal(result.config.sam3_prompt ?? "flame");
      setDraft(null);
      setSaved(true);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <form className="settings-form" onSubmit={event => { event.preventDefault(); void save(); }}>
    <label className="field">
      <span>英文提示词</span>
      <input value={value} disabled={original === null || busy} maxLength={120} required spellCheck={false}
        onChange={event => { setDraft(event.currentTarget.value); setSaved(false); }}/>
    </label>
    <button type="submit" className="btn primary" disabled={original === null || busy || !value.trim() || value.trim() === original}>
      保存提示词
    </button>
    {error && <p className="form-error" role="alert">{error}</p>}
    {saved && <p className="settings-success" role="status">提示词已保存</p>}
  </form>;
}

export function SegmentationSettings({ media, activeMediaId, onChange, onSavePrompt }: {
  media: MediaAsset[];
  activeMediaId: string | null;
  onChange: () => void;
  onSavePrompt: AnalysisController["savePrompt"];
}) {
  const [status, setStatus] = useState<Status>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selection, setSelection] = useState(activeMediaId);
  const mediaId = media.find(item => item.id === selection)?.id ?? media[0]?.id;
  const installing = !!(status && stages[status.stage]);
  // 安装/移除后立即刷新算法选项，不能只更新分析区而留下禁用的旧下拉项。
  const resourcesChanged=useCallback(()=>{
    void request<Status>(endpoint).then(setStatus).catch(failure=>setError((failure as Error).message));
    onChange();
  },[onChange]);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const next = await request<Status>(endpoint);
        if (active) {
          setStatus(next);
          setError("");
          if (stages[next.stage]) timer = setTimeout(refresh, 1500);
          else if (installing && next.stage === "done") onChange();
        }
      } catch (failure) {
        if (active) {
          setError((failure as Error).message);
          timer = setTimeout(refresh, 3000);
        }
      }
    };
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [installing, onChange]);

  async function update(path: string, init: RequestInit) {
    setBusy(true);
    setError("");
    try {
      setStatus(await request<Status>(path, init));
      onChange();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <>
  <div className="settings-form">
    <h3>分割</h3>
    <label className="field">
      <span>默认算法</span>
      <select value={status?.algorithm ?? "opencv"} disabled={!status || busy || installing || status.override}
        onChange={event => void update(endpoint, { method: "PUT", body: JSON.stringify({ algorithm: event.target.value }) })}>
        {status?.models.map(model => <option key={model.id} value={model.id} disabled={!model.available}>
          {model.label}{model.available ? "" : "（未就绪）"}
        </option>)}
      </select>
    </label>
    <ResourceSettings section="models" onChange={resourcesChanged}/>
    {status?.override && <p className="settings-note">当前启动参数已锁定 OpenCV。</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
  </div>
  {status?.algorithm === "sam3" && <section className="settings-section settings-form">
    <h3>SAM 3 提示词</h3>
    {mediaId ? <>
      <label className="field">
        <span>素材</span>
        <select value={mediaId} onChange={event => setSelection(event.currentTarget.value)}>
          {media.map(item => <option value={item.id} key={item.id}>{item.display_name}</option>)}
        </select>
      </label>
      <Sam3PromptForm key={mediaId} mediaId={mediaId} onSave={onSavePrompt}/>
    </> : <p className="settings-note">导入素材后可设置提示词。</p>}
  </section>}
  </>;
}
