// 文件职责：展示整批移除范围并收集确认。失败时保持弹窗和待处理选择。
import { useState } from "react";
import type { MediaAsset } from "../types";
import { Modal } from "./Modal";

// 使用打开确认框时选中的素材展示待移除清单。服务端负责验证当前任务状态和整批写入。
export function BatchRemovalDialog({media,onClose,onRemove}:{media:MediaAsset[];onClose:()=>void;onRemove:(ids:string[])=>Promise<void>}) {
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  // 提交后由调用方确认整批操作的结果。请求异常时保留确认框，用户可调整后重试。
  const submit=async()=>{
    if(busy||!media.length)return;
    setBusy(true);setError("");
    try{await onRemove(media.map(item=>item.id));onClose();}
    catch(failure){setError((failure as Error).message);}finally{setBusy(false);}
  };
  return <Modal title="批量移除素材" subtitle={`已选 ${media.length} 个视频`} width={520} onClose={()=>{if(!busy)onClose();}}
    footer={<><button autoFocus className="btn ghost" disabled={busy} onClick={onClose}>取消</button><button className="btn danger" disabled={busy||!media.length||media.length>500} onClick={()=>void submit()}>{busy?"正在移除…":`确认移除 ${media.length} 个视频`}</button></>}>
    <p className="batch-removal-notice">将从项目移除以下视频及其关联的分析、事件和人工复核记录。磁盘上的原视频文件会保留。</p>
    <ul className="batch-removal-list" aria-label="待移除素材">{media.map(item=><li key={item.id}>{item.display_name}</li>)}</ul>
    {error&&<p className="form-error" role="alert">{error}</p>}
  </Modal>;
}
