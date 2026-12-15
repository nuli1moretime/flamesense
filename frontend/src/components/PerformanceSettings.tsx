import { useEffect, useState } from "react";
import { request } from "../api";

// 性能设置面板：读取并保存本地分析进程的 CPU 配额与 SAM 3 双缓冲偏好。
interface PerformancePreferences {
  cpu_limit_percent: number | null;
  sam3_double_buffer: boolean;
}

interface PerformanceStatus extends PerformancePreferences {
  cpu_override: boolean;
  gpu_override: boolean;
  cpu_supported: boolean;
  cpu_limit_active: boolean;
  active_cpu_limit_percent: number | null;
  cpu_restart_required: boolean;
  effective_sam3_double_buffer: boolean;
}

const endpoint = "/system/performance";

export function PerformanceSettings() {
  const [status, setStatus] = useState<PerformanceStatus | null>(null);
  const [automatic, setAutomatic] = useState(true);
  const [limit, setLimit] = useState("75");
  const [doubleBuffer, setDoubleBuffer] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    request<PerformanceStatus>(endpoint, { signal: controller.signal }).then(data => {
      if (controller.signal.aborted) return;
      setStatus(data);
      setAutomatic(data.cpu_limit_percent === null);
      setLimit(String(data.cpu_limit_percent ?? 75));
      setDoubleBuffer(data.sam3_double_buffer);
    }).catch((failure: Error) => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [attempt]);

  if (!status) return <section className="settings-section">
    {error ? <><p role="alert" className="form-error">{error}</p><button type="button" className="btn compact"
      onClick={() => setAttempt(value => value + 1)}>重试</button></> : <p role="status">正在读取性能设置…</p>}
  </section>;

  const cpuLocked = !status.cpu_supported || status.cpu_override;
  const displayedAutomatic = status.cpu_override ? status.active_cpu_limit_percent === null : automatic;
  const cpuLimit = cpuLocked ? status.cpu_limit_percent : automatic ? null : Number(limit);
  const buffer = status.gpu_override ? status.sam3_double_buffer : doubleBuffer;
  const valid = cpuLimit === null || (Number.isInteger(cpuLimit) && cpuLimit >= 1 && cpuLimit <= 100);
  const changed = cpuLimit !== status.cpu_limit_percent || buffer !== status.sam3_double_buffer;

  async function save() {
    if (!valid || !changed || saving) return;
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      const preferences: PerformancePreferences = { cpu_limit_percent: cpuLimit, sam3_double_buffer: buffer };
      setStatus(await request<PerformanceStatus>(endpoint, { method: "PUT", body: JSON.stringify(preferences) }));
      setSaved(true);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return <form className="settings-form" onSubmit={event => { event.preventDefault(); void save(); }}>
    <h3>CPU 配额</h3>
    <label className="field"><span>配额模式</span>
      <select value={displayedAutomatic ? "auto" : "manual"} disabled={saving || cpuLocked}
        onChange={event => { setAutomatic(event.target.value === "auto"); setSaved(false); }}>
        <option value="auto">自动调节</option><option value="manual">手动限制</option>
      </select>
    </label>
    {!displayedAutomatic && <label className="field"><span>CPU 配额（%）</span>
      <input type="number" min={1} max={100} step={1} required
        value={status.cpu_override ? status.active_cpu_limit_percent ?? "" : limit} disabled={saving || cpuLocked}
        onChange={event => { setLimit(event.target.value); setSaved(false); }} />
    </label>}
    {!status.cpu_supported ? <p className="settings-note">CPU 配额仅在 Windows 上可用。</p> :
      <p className="settings-note">
        {status.cpu_limit_active ? status.active_cpu_limit_percent === null ? "当前使用自动调节。" : `当前固定配额为 ${status.active_cpu_limit_percent}%。`
          : "当前后端未应用 CPU 配额。"} {status.cpu_override ? "启动时指定的 CPU 配额优先。" : "CPU 配额作用于分析后端及其子进程，重启 FlameSense 后应用更改。"}
      </p>}
    {status.cpu_restart_required && <p role="status" className="settings-note">已保存的 CPU 配额将在重启后生效。</p>}
    <h3>GPU 双缓冲</h3>
    <label className="check-row"><input type="checkbox" checked={status.gpu_override ? status.effective_sam3_double_buffer : doubleBuffer}
      disabled={saving || status.gpu_override}
      onChange={event => { setDoubleBuffer(event.target.checked); setSaved(false); }}/>SAM 3 CUDA 双缓冲</label>
    <p className="settings-note">下一帧就绪时，预处理可以与当前帧推理并行。开启或关闭从下一次开始或继续分析时生效。</p>
    {status.gpu_override && <p className="settings-note">启动参数已{status.effective_sam3_double_buffer ? "开启" : "关闭"}双缓冲。</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {saved && <p className="settings-success" role="status">性能设置已保存。</p>}
    <button type="submit" className="btn primary" disabled={saving || !valid || !changed}>{saving ? "正在保存…" : "保存性能设置"}</button>
  </form>;
}
