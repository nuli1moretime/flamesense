// 文件职责：组织 AI 对话、关联视频选择和设置入口。关联选择独立于导出范围。
import { useState } from "react";
import type { MediaAsset } from "../types";
import { ChatPanel } from "./ChatPanel";

// 独立维护此次对话的关联素材 ID。设置浮窗在工作区管理，打开设置时不卸载对话草稿。
export function AssistantWorkspace({media,onSettings}:{media:MediaAsset[];onSettings:()=>void}) {
  const [selected,setSelected]=useState<string[]>([]);
  return <section className="assistant-workspace export-page"><header className="export-actions"><div><h2>AI 助手</h2></div><button onClick={onSettings}>AI 服务设置</button></header>
    <div>
      <details className="assistant-context" open><summary>关联视频（{selected.length} 条）</summary>
        <div className="export-media-list">{media.map(m=><label key={m.id} className="export-media-option"><input type="checkbox" checked={selected.includes(m.id)} onChange={e=>setSelected(p=>e.target.checked?[...p,m.id]:p.filter(id=>id!==m.id))}/>{m.display_name}</label>)}</div>
        <p>仅发送问题、所选视频的统计摘要和勾选的历史对话。</p>
      </details><ChatPanel mediaIds={selected}/>
    </div>
  </section>;
}
