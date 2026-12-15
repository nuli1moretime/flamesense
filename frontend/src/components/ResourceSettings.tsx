// 文件职责：在首次配置和系统设置中复用资源管理，进度只轮询轻量操作接口。
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, boot, request } from "../api";
import { Modal } from "./Modal";
import { LocalFolderPicker } from "./LocalFolderPicker";
import { ProjectTransfer } from "./ProjectTransfer";
import { PerformanceSettings } from "./PerformanceSettings";

type Device = "auto" | "cpu" | "cuda";
type Job = { stage: string; action?: string; algorithm?: string; error?: string | null; file?: string;
  downloaded_bytes?: number; total_bytes?: number; speed_bytes_s?: number };
type Resource = { root: string; logs_path: string; settings_path: string; disk_free_bytes: number;
  sizes: Record<string, number | null>; usage_pending: boolean; device: Device; setup_seen: boolean; root_override: boolean;
  hardware: { cpu_threads: number; memory_bytes: number | null; available_memory_bytes: number | null; gpu: string | null; detecting_gpu?: boolean };
  models: { id: string; label: string; available: boolean; origin: string; download_bytes: number; path: string | null }[];
  operation: Job };
const endpoint = "/system/resources";
const active = new Set(["preparing", "runtime", "model", "verify", "migrating", "importing", "stopping"]);
const stages: Record<string, string> = { preparing: "正在准备", runtime: "正在安装推理环境", model: "正在准备模型文件",
  verify: "正在测试模型", migrating: "正在迁移资源", importing: "正在导入离线包", stopping: "正在停止", done: "操作已完成", interrupted: "操作已中断", failed: "操作未完成" };
function bytes(value: number | null | undefined) {
  if (value == null) return "—";
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1)} GB`;
  return `${(value / 1024 ** 2).toFixed(1)} MB`;
}

/** 不依赖项目状态，欢迎页也能安装、修复模型和配置资源目录。 */
export function ResourceSettings({ section = "all", onChange, onConfigured, footerTarget }: {
  section?: "all" | "models" | "storage" | "diagnostics";
  onChange?: () => void;
  onConfigured?: () => void;
  footerTarget?: HTMLDivElement | null;
}) {
  const [data, setData] = useState<Resource>();
  const [job, setJob] = useState<Job>({ stage: "idle" });
  const [directory, setDirectory] = useState("");
  const lastRoot=useRef("");
  const [device, setDevice] = useState<Device>("auto");
  const [algorithm, setAlgorithm] = useState("opencv");
  const [folderOpen, setFolderOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const running = active.has(job.stage);
  const disabled = busy || running;
  const directoryChanged=!!data&&directory.trim()!==data.root;
  const modelDisabled=disabled||directoryChanged;
  const refresh = useCallback(async () => {
    const next = await request<Resource>(endpoint);
    const oldRoot=lastRoot.current;
    setDirectory(previous=>!previous||previous===oldRoot?next.root:previous);
    lastRoot.current=next.root;
    setData(next); setJob(next.operation); setDevice(next.device);
    const preference = await request<{algorithm:string}>("/system/segmentation");
    setAlgorithm(preference.algorithm);
  }, []);
  useEffect(() => { void refresh().catch(f => setError((f as Error).message)); }, [refresh]);
  useEffect(()=>{
    if(!data?.usage_pending)return;
    let active=true;let timer:ReturnType<typeof setTimeout>;
    const poll=async()=>{
      try{const result=await request<{sizes:Resource["sizes"];pending:boolean}>(endpoint+"/usage");
        if(active){setData(old=>old?{...old,sizes:result.sizes,usage_pending:result.pending}:old);if(result.pending)timer=setTimeout(poll,2500);}
      }catch{if(active)timer=setTimeout(poll,3000);}
    };
    timer=setTimeout(poll,1500);return()=>{active=false;clearTimeout(timer);};
  },[data?.usage_pending]);
  // GPU 驱动探测可能较慢，单独更新硬件信息，不重置用户正在编辑的目录草稿。
  useEffect(()=>{
    if(!data?.hardware.detecting_gpu)return;
    let active=true;let timer:ReturnType<typeof setTimeout>;
    const poll=async()=>{
      try{const hardware=await request<Resource["hardware"]>(endpoint+"/hardware");
        if(active){setData(old=>old?{...old,hardware}:old);if(hardware.detecting_gpu)timer=setTimeout(poll,1500);}
      }catch{if(active)timer=setTimeout(poll,3000);}
    };
    timer=setTimeout(poll,1500);return()=>{active=false;clearTimeout(timer);};
  },[data?.hardware.detecting_gpu]);
  useEffect(() => {
    if (!running) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const next = await request<Job>(endpoint + "/operation");
        if (cancelled) return;
        setJob(next);
        if (active.has(next.stage)) timer = setTimeout(poll, 1000);
        else { await refresh(); onChange?.(); }
      } catch (failure) {
        if (!cancelled) { setError((failure as Error).message); timer = setTimeout(poll, 2500); }
      }
    };
    timer = setTimeout(poll, 500);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [running, refresh, onChange]);
  async function mutate(path: string, method: string, payload?: unknown) {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await request<Resource | Job>(endpoint + path, { method, body: payload === undefined ? undefined : JSON.stringify(payload) });
      if ("stage" in result) {setJob(result);if(!active.has(result.stage))await refresh();}
      else {const oldRoot=lastRoot.current;setDirectory(previous=>!previous||previous===oldRoot?result.root:previous);lastRoot.current=result.root;
        setData(result);setDevice(result.device);setJob(result.operation);}
      onChange?.();
      return true;
    } catch (failure) { setError((failure as Error).message); return false; }
    finally { setBusy(false); }
  }
  async function importPack() {
    setError("");
    try {
      const selection = await api.pickFiles("选择 FlameSense 离线资源包", undefined, false, "archive");
      if (!selection.cancelled && selection.paths[0]) await mutate("/offline", "POST", { path: selection.paths[0] });
    } catch (failure) { setError((failure as Error).message); }
  }
  async function diagnostics() {
    setBusy(true); setError("");
    try {
      const response = await fetch(`${boot.apiBase}${endpoint}/diagnostics`, { method: "POST", headers: { "X-Flame-Token": boot.token } });
      if (!response.ok) throw new Error("诊断包生成失败");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a"); link.href = url; link.download = "FlameSense-diagnostics.zip";
      link.click(); setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch (failure) { setError((failure as Error).message); }
    finally { setBusy(false); }
  }
  if (!data) return <p role="status">{error || "正在读取资源信息…"}</p>;
  return <div className={`resource-settings ${onConfigured?"is-setup":""}`}>
    {(section === "all" || section === "storage") && <section className="settings-form">
      <h3>资源存储</h3>
      <label className="field"><span>模型与推理环境</span><div className="resource-path">
        <input value={directory} disabled={disabled || data.root_override} onChange={e => setDirectory(e.target.value)}/>
        <button className="btn" disabled={disabled || data.root_override} onClick={() => setFolderOpen(true)}>浏览</button>
      </div></label>
      <div className="resource-actions"><button className="btn" disabled={disabled || !directory.trim() || directory === data.root || data.root_override}
        onClick={() => { if (window.confirm("迁移将重建推理环境，可能需要联网。验证通过后切换目录，原目录会保留。是否继续？")) void mutate("", "PUT", { root: directory }); }}>应用存储位置</button>
        {directoryChanged&&<button className="btn" disabled={disabled} onClick={()=>setDirectory(data.root)}>取消更改</button>}
        <button className="btn" disabled={disabled} onClick={() => void api.reveal(directory).catch(f => setError((f as Error).message))}>打开文件夹</button></div>
      {directoryChanged&&<p className="settings-note" role="status">请先应用存储位置</p>}
      {!onConfigured && <><div className="resource-storage-grid">{Object.entries({ models: "模型", envs: "推理环境", python: "Python", cache: "缓存", downloads: "下载文件" }).map(([key, label]) =>
        <div key={key}><span>{label}</span><strong>{bytes(data.sizes[key])}</strong></div>)}</div>
      <div className="resource-actions"><span className="settings-note">磁盘可用 {bytes(data.disk_free_bytes)}</span>
        <button className="btn compact" disabled={modelDisabled} onClick={() => { if (window.confirm("清理下载、缓存及未启用的模型版本？当前模型、项目和原视频会保留。")) void mutate("/clean-cache", "POST"); }}>清理缓存</button></div></>}
    </section>}
    {(section === "all" || section === "models") && <section className="settings-form settings-section">
      <div className="resource-section-title"><h3>模型管理</h3><button className="btn compact" disabled={modelDisabled} onClick={() => void importPack()}>导入离线包</button></div>
      <label className="field"><span>推理设备</span><select value={device} disabled={disabled} onChange={e => { const value = e.target.value as Device; setDevice(value); void mutate("", "PUT", { device: value }); }}>
        <option value="auto">自动选择</option><option value="cpu">CPU</option><option value="cuda" disabled={!data.hardware.gpu}>NVIDIA GPU</option>
      </select></label>
      <p className="settings-note">{data.hardware.cpu_threads} 线程 CPU / 内存 {bytes(data.hardware.memory_bytes)} / {data.hardware.gpu || (data.hardware.detecting_gpu?"正在检测 GPU":"未检测到 NVIDIA GPU")}</p>
      <div className="resource-model-list">{data.models.map(model => <article key={model.id} className="resource-model">
        <div><strong>{model.label}</strong><span className={model.available ? "settings-success" : "settings-note"}>{model.available ? model.origin === "external" ? "外部环境" : "已就绪" : "未安装"}</span>
          <small>模型文件 {bytes(model.download_bytes)}</small></div>
        <div className="resource-actions"><button className="btn compact" disabled={modelDisabled} onClick={() => void mutate(`/models/${model.id}/install`, "POST", { device })}>
          {model.origin === "external" ? "独立安装" : model.available ? "修复" : "安装"}</button>
          {model.available && <button className="btn compact" disabled={modelDisabled} onClick={()=>void mutate(`/models/${model.id}/test`,"POST")}>测试</button>}
          {model.origin === "managed" && <button className="btn compact" disabled={modelDisabled} onClick={() => { if (window.confirm(`移除 ${model.label}？项目和分析结果会保留。`)) void mutate(`/models/${model.id}`, "DELETE"); }}>移除</button>}</div>
      </article>)}</div>
      <p className="settings-note">首次安装另需下载推理依赖。模型安装后，请在默认算法中选择。</p>
      {section === "all" && <label className="field"><span>默认算法</span><select value={algorithm} disabled={disabled} onChange={async e => {
        const value=e.target.value;
        try { await request("/system/segmentation",{method:"PUT",body:JSON.stringify({algorithm:value})});setAlgorithm(value); }
        catch(failure){setError((failure as Error).message);}
      }}><option value="opencv">暂不启用模型</option>{data.models.map(model=><option key={model.id} value={model.id} disabled={!model.available}>{model.label}</option>)}</select></label>}
    </section>}
    {job.stage !== "idle" && <section className={`resource-operation ${job.stage === "failed" ? "has-error" : ""}`} role="status">
      <strong>{stages[job.stage] || job.stage}</strong>{job.file && <small>{job.file}</small>}
      {!!job.total_bytes && <><progress max={job.total_bytes} value={job.downloaded_bytes || 0}/><span>{bytes(job.downloaded_bytes)} / {bytes(job.total_bytes)}{running && job.speed_bytes_s ? `，${bytes(job.speed_bytes_s)}/s` : ""}</span></>}
      {job.error && <p className={job.stage==="failed"?"form-error":"settings-note"}>{job.error}</p>}
      {running && <button className="btn compact" disabled={busy||job.stage==="stopping"} onClick={()=>void mutate("/cancel","POST")}>停止操作</button>}
      {(job.stage === "failed" || job.stage === "interrupted") && job.action === "install" && job.algorithm && <button className="btn compact" disabled={disabled} onClick={() => void mutate(`/models/${job.algorithm}/install`, "POST", { device })}>重试安装</button>}
    </section>}
    {((section === "all" && !onConfigured) || section === "diagnostics") && <section className="settings-section settings-form">
      <h3>诊断</h3><div className="resource-actions"><button className="btn" disabled={busy} onClick={() => void diagnostics()}>导出诊断包</button>
        <button className="btn" onClick={() => void api.reveal(data.logs_path).catch(f => setError((f as Error).message))}>打开日志文件夹</button></div>
    </section>}
    {onConfigured && footerTarget && createPortal(<div className="resource-actions setup-footer"><button className="btn" disabled={disabled} onClick={async () => {
      if(await mutate("", "PUT", { setup_seen: true })) onConfigured();
    }}>稍后配置</button><button className="btn primary" disabled={modelDisabled || !data.models.some(m => m.available && m.id===algorithm)} onClick={async () => {
      if(await mutate("", "PUT", { setup_seen: true, setup_completed: true })) onConfigured();
    }}>完成配置</button></div>,footerTarget)}
    {error && <p className="form-error" role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    {folderOpen && <LocalFolderPicker initial={directory} onSelect={path => { setDirectory(path); setFolderOpen(false); }} onClose={() => setFolderOpen(false)}/>}
  </div>;
}

export function ResourceDialog({ onClose, onImported, projectOpen, initialTab="models" }: { onClose: () => void; onImported: () => Promise<void>; projectOpen: boolean; initialTab?: string }) {
  const [tab,setTab]=useState(initialTab);
  useEffect(()=>setTab(initialTab),[initialTab]);
  const [footerTarget,setFooterTarget]=useState<HTMLDivElement|null>(null);
  const close=()=>{void request(endpoint,{method:"PUT",body:JSON.stringify({setup_seen:true})}).catch(()=>{});onClose();};
  return <Modal title="设置" width={780} onClose={close} footer={tab==="models"?<div className="resource-footer-host" ref={setFooterTarget}/>:undefined}>
    <nav className="resource-dialog-tabs" aria-label="设置分类">{[["models","模型"],["performance","性能"],["storage","存储"],["diagnostics","诊断"],["projects","项目恢复"]].map(([id,label])=><button key={id} type="button" className={`btn compact ${tab===id?"primary":""}`} onClick={()=>setTab(id)}>{label}</button>)}</nav>
    {tab==="models"&&<ResourceSettings key={tab} onConfigured={onClose} footerTarget={footerTarget}/>}
    {tab==="performance"&&<PerformanceSettings/>}
    {tab==="storage"&&<ResourceSettings key={tab} section="storage"/>}
    {tab==="diagnostics"&&<ResourceSettings key={tab} section="diagnostics"/>}
    {tab==="projects"&&<ProjectTransfer canBackup={projectOpen} onImported={onImported}/>}
  </Modal>;
}
