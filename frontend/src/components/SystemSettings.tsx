// 文件职责：统一展示项目资料、AI 设置和诊断。项目写入后由工作区刷新摘要。
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { Health, MediaAsset, ProjectSummary, SystemInfo, ValidationReport } from "../types";
import type { AnalysisController } from "../hooks/useAnalysis";
import { formatDateTime } from "../utils";
import { Modal } from "./Modal";
import { AISettings } from "./AISettings";
import { SegmentationSettings } from "./SegmentationSettings";
import { ResourceSettings } from "./ResourceSettings";
import { ProjectTransfer } from "./ProjectTransfer";
import { PerformanceSettings } from "./PerformanceSettings";

export type SettingsTab="project"|"ai"|"segmentation"|"performance"|"storage"|"diagnostics";
// 项目名称与备注是本地表单草稿。保存后刷新项目摘要，诊断数据通过现有校验接口读取。
export function SystemSettings({initialTab,project,media,activeMediaId,info,health,validation,onValidate,onRefresh,onResetLayout,onSegmentationChange,onSavePrompt,onClose}:{
  initialTab:SettingsTab;project:ProjectSummary;info:SystemInfo|null;health:Health|null;validation:ValidationReport|null;
  media:MediaAsset[];activeMediaId:string|null;
  onValidate:()=>Promise<void>;onRefresh:()=>Promise<void>;onResetLayout:()=>void;onSegmentationChange:()=>void;
  onSavePrompt:AnalysisController["savePrompt"];onClose:()=>void;
}) {
  const [tab,setTab]=useState(initialTab),[name,setName]=useState(project.name),[description,setDescription]=useState(project.description);
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[message,setMessage]=useState("");
  useEffect(()=>setTab(initialTab),[initialTab]);
  const host=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const previous=document.activeElement as HTMLElement|null;
    const modal=host.current!.closest('.modal')!;
    const trap=(e:Event)=>{
      const keyEvent=e as KeyboardEvent;if(keyEvent.key!=="Tab")return;
      const focusable=[...modal.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),summary')].filter(n=>n.getClientRects().length>0),index=focusable.indexOf(document.activeElement as HTMLElement);
      if(keyEvent.shiftKey&&index===0){e.preventDefault();focusable.at(-1)?.focus();}else if(!keyEvent.shiftKey&&index===focusable.length-1){e.preventDefault();focusable[0]?.focus();}
    };
    modal.addEventListener("keydown",trap);
    host.current?.querySelector<HTMLButtonElement>('[aria-selected="true"]')?.focus();
    return()=>{modal.removeEventListener("keydown",trap);if(previous?.isConnected)previous.focus();};
  },[]);
  const perform=async(action:()=>Promise<void>,success="")=>{setBusy(true);setError("");setMessage("");try{await action();setMessage(success);}catch(failure){setError((failure as Error).message);}finally{setBusy(false);}};
  return <Modal title="设置" onClose={onClose} width={860}>
    <div className="system-settings" ref={host}>
      <nav className="settings-tabs" role="tablist" aria-label="设置分类">{([["project","项目"],["ai","AI 服务"],["segmentation","分割"],["performance","性能"],["storage","存储"],["diagnostics","诊断"]] as const).map(([id,label])=><button key={id} id={`settings-tab-${id}`} role="tab" aria-selected={tab===id} aria-controls={`settings-panel-${id}`} onClick={()=>setTab(id)}>{label}</button>)}</nav>
      <div className="settings-panels">
        <section id="settings-panel-project" role="tabpanel" aria-labelledby="settings-tab-project" hidden={tab!=="project"}>
          <form className="settings-form" onSubmit={e=>{e.preventDefault();void perform(async()=>{await api.updateProject({name:name.trim(),description:description.trim()});await onRefresh();},"项目设置已保存");}}>
            <h3>项目</h3><label className="field"><span>项目名称</span><input aria-label="设置项目名称" value={name} required maxLength={200} disabled={busy} onChange={e=>setName(e.target.value)}/></label>
            <label className="field"><span>备注</span><textarea aria-label="设置项目备注" rows={2} value={description} disabled={busy} maxLength={2000} onChange={e=>setDescription(e.target.value)}/></label>
            <button type="submit" className="btn primary" disabled={busy||!name.trim()}>保存项目设置</button>
          </form>
          <section className="settings-section"><h3>存储位置</h3><dl className="diagnostic-list"><div><dt>项目文件夹</dt><dd>{project.root_path}</dd></div><div><dt>数据库</dt><dd>{project.db_path}</dd></div><div><dt>项目清单</dt><dd>{project.manifest_path}</dd></div></dl><button className="btn compact" disabled={busy} onClick={()=>void perform(async()=>{await api.reveal(project.root_path);})}>打开项目文件夹</button></section>
          <section className="settings-section settings-validation"><h3>项目校验</h3><div className="settings-inline"><span className={validation?.ok?"settings-success":""}>{validation?validation.ok?"项目结构完整":`${validation.issues.length} 项提示`:"尚未校验"}</span><button className="btn compact" disabled={busy} onClick={()=>void perform(onValidate)}>重新校验</button></div>
            {validation&&<><span className="settings-note">{formatDateTime(validation.checked_at)}</span>{validation.issues.length>0&&<ul>{validation.issues.map((issue,i)=><li key={i}>{issue.message}</li>)}</ul>}</>}
          </section>
          <section className="settings-section"><h3>工作区布局</h3><button className="btn compact" disabled={busy} onClick={()=>{onResetLayout();setMessage("工作区布局已重置");}}>恢复默认布局</button></section>
          {error&&<p className="form-error" role="alert">{error}</p>}{message&&<p className="settings-success" role="status">{message}</p>}
        </section>
        <section id="settings-panel-ai" role="tabpanel" aria-labelledby="settings-tab-ai" hidden={tab!=="ai"}><AISettings/></section>
        <section id="settings-panel-segmentation" role="tabpanel" aria-labelledby="settings-tab-segmentation" hidden={tab!=="segmentation"}>{tab==="segmentation" && <SegmentationSettings media={media} activeMediaId={activeMediaId} onChange={onSegmentationChange} onSavePrompt={onSavePrompt}/>}</section>
        <section id="settings-panel-storage" role="tabpanel" aria-labelledby="settings-tab-storage" hidden={tab!=="storage"}>{tab==="storage" && <><ResourceSettings section="storage"/><ProjectTransfer canBackup={true} onImported={onRefresh}/></>}</section>
        <section id="settings-panel-performance" role="tabpanel" aria-labelledby="settings-tab-performance" hidden={tab!=="performance"}>{tab==="performance" && <PerformanceSettings/>}</section>
        <section id="settings-panel-diagnostics" role="tabpanel" aria-labelledby="settings-tab-diagnostics" hidden={tab!=="diagnostics"}><h3>诊断信息</h3><dl className="diagnostic-list"><div><dt>版本 / 数据结构</dt><dd>{info?.app_version??"—"} / v{project.schema_version}</dd></div><div><dt>Python / OpenCV</dt><dd>{health?.python??"—"} / {health?.opencv??info?.opencv_version??"—"}</dd></div><div><dt>运行模式</dt><dd>{info?.electron_available?"Electron":"Web 工作台"}</dd></div><div><dt>后端连接</dt><dd>{health?"已连接":"未响应"}</dd></div></dl>{tab==="diagnostics" && <ResourceSettings section="diagnostics"/>}</section>
      </div>
    </div>
  </Modal>;
}
