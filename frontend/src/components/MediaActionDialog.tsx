// 文件职责：处理单素材重命名、移动分组与移除确认，写入失败时保留表单。
import { useState } from "react";
import type { ExperimentGroup, MediaAsset } from "../types";
import { Modal, PromptModal } from "./Modal";

// 分组、重命名和移除共用素材上下文。操作失败由弹窗保留输入和错误，便于重新提交。
export function MediaActionDialog({action,media,groups,onClose,onAssign,onRename,onRemove,onNewGroup}:{
  action:"assign"|"rename"|"remove";media:MediaAsset;groups:ExperimentGroup[];onClose:()=>void;
  onAssign:(id:string,patch:{groupId:string|null;conditionId:string|null})=>Promise<void>;
  onRename:(id:string,name:string)=>Promise<void>;onRemove:(media:MediaAsset)=>Promise<void>;onNewGroup:()=>void;
}) {
  const [groupId,setGroupId]=useState(media.group_id??""),[conditionId,setConditionId]=useState(media.condition_id??"");
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const conditions=groups.find(group=>group.id===groupId)?.conditions??[];
  if(action==="rename")return <PromptModal title="重命名素材" label="素材名称" initial={media.display_name} submitLabel="保存名称" onClose={onClose} onSubmit={async name=>{await onRename(media.id,name);onClose();}}/>;
  const submit=async()=>{
    setBusy(true);setError("");
    try{if(action==="remove")await onRemove(media);else await onAssign(media.id,{groupId:groupId||null,conditionId:conditionId||null});onClose();}
    catch(failure){setError((failure as Error).message);}finally{setBusy(false);}
  };
  return <Modal title={action==="assign"?"调整分组":"从项目移除素材"} subtitle={media.display_name} onClose={()=>{if(!busy)onClose();}} width={480}
    footer={<><button className="btn ghost" disabled={busy} onClick={onClose}>取消</button><button className={`btn ${action==="remove"?"danger":"primary"}`} disabled={busy} onClick={()=>void submit()}>{busy?"正在保存…":action==="remove"?"确认移除":"保存分组"}</button></>}>
    {action==="assign"?<div className="form-grid">
      <label className="field"><span>实验组</span><select autoFocus aria-label="素材实验组" value={groupId} disabled={busy} onChange={e=>{setGroupId(e.target.value);setConditionId("");}}><option value="">未分配素材</option>{groups.map(group=><option key={group.id} value={group.id}>{group.name}</option>)}</select></label>
      <label className="field"><span>工况</span><select aria-label="素材工况" value={conditionId} disabled={busy||!conditions.length} onChange={e=>setConditionId(e.target.value)}><option value="">不指定工况</option>{conditions.map(condition=><option key={condition.id} value={condition.id}>{condition.name}</option>)}</select></label>
      {!groups.length&&<div className="assignment-empty">尚无实验组。<button className="btn compact" disabled={busy} onClick={onNewGroup}>新建实验组</button></div>}
    </div>:<p className="remove-media-notice">将移除该素材及其关联的分析和复核记录。磁盘上的原视频文件会保留。</p>}
    {error&&<p className="form-error" role="alert">{error}</p>}
  </Modal>;
}
