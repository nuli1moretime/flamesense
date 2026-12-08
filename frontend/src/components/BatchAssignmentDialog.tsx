// 文件职责：为已选素材指定共同的分组和工况。调用方负责提交事务及刷新项目。
import { useState } from "react";
import type { ExperimentGroup, MediaAsset } from "../types";
import { Modal } from "./Modal";
import { GroupDestinationFields, type GroupDestination } from "./GroupDestinationFields";

// 确认后一次性提交所选素材和目标。移动到未分配和尚未选择目标是两种不同状态。
export function BatchAssignmentDialog({media,groups,onClose,onAssign}:{media:MediaAsset[];groups:ExperimentGroup[];onClose:()=>void;onAssign:(ids:string[],destination:{groupId:string|null;conditionId:string|null})=>Promise<void>}) {
  const [destination,setDestination]=useState<GroupDestination>({groupId:"__choose__",conditionId:""});
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  // 确认后才将界面中的空选项转换为服务端的 null。尚未选择目标时不发请求。
  const submit=async()=>{
    if(destination.groupId==="__choose__"||busy)return;
    setBusy(true);setError("");
    try{await onAssign(media.map(item=>item.id),{groupId:destination.groupId||null,conditionId:destination.conditionId||null});onClose();}
    catch(failure){setError((failure as Error).message);}finally{setBusy(false);}
  };
  return <Modal title="批量调整分组" subtitle={`已选 ${media.length} 个视频`} onClose={()=>{if(!busy)onClose();}} width={520} footer={<><button className="btn ghost" disabled={busy} onClick={onClose}>取消</button><button className="btn primary" disabled={busy||destination.groupId==="__choose__"||!media.length||media.length>500} onClick={()=>void submit()}>{busy?"正在移动…":`移动 ${media.length} 个视频`}</button></>}>
    <GroupDestinationFields groups={groups} value={destination} onChange={setDestination} disabled={busy} labelPrefix="批量" chooseTarget/>
    <details className="batch-assignment-list"><summary>所选视频</summary><ul>{media.map(item=><li key={item.id}>{item.display_name}</li>)}</ul></details>
    {error&&<p className="form-error" role="alert">{error}</p>}
  </Modal>;
}
