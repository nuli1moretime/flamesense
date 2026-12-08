// 文件职责：备份和恢复项目。ZIP 在后端流式写入选定目录，不将原视频整包读入浏览器内存。
import { useState } from "react";
import { api, request } from "../api";

export function ProjectTransfer({ canBackup, onImported }: { canBackup: boolean; onImported: () => Promise<void> }) {
  const [includeVideos,setIncludeVideos]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [result,setResult]=useState("");
  async function backup(){
    setBusy(true);setError("");setResult("");
    try{
      const directory=await api.pickFolder("选择项目之外的备份文件夹");
      if(directory.cancelled||!directory.paths[0])return;
      const response=await request<{path:string}>("/project/archive",{method:"POST",body:JSON.stringify({destination:directory.paths[0],include_videos:includeVideos})});
      setResult(response.path);
    }catch(failure){setError((failure as Error).message);}finally{setBusy(false);}
  }
  async function restore(){
    setBusy(true);setError("");setResult("");
    try{
      const archive=await api.pickFiles("选择 FlameSense 项目备份",undefined,false,"archive");
      if(archive.cancelled||!archive.paths[0])return;
      const directory=await api.pickFolder("选择空的项目恢复文件夹");
      if(directory.cancelled||!directory.paths[0])return;
      await request("/project/restore",{method:"POST",body:JSON.stringify({archive:archive.paths[0],target:directory.paths[0]})});
      await onImported();
    }catch(failure){setError((failure as Error).message);}finally{setBusy(false);}
  }
  return <section className="settings-section settings-form"><h3>项目备份与恢复</h3>
    {canBackup&&<label><input type="checkbox" checked={includeVideos} disabled={busy} onChange={e=>setIncludeVideos(e.target.checked)}/> 包含原视频</label>}
    <div className="resource-actions">{canBackup&&<button className="btn" disabled={busy} onClick={()=>void backup()}>备份当前项目</button>}
      <button className="btn" disabled={busy} onClick={()=>void restore()}>从备份恢复</button></div>
    {busy&&<p role="status">正在处理项目文件…</p>}
    {result&&<p className="settings-success" role="status">已保存：{result}</p>}
    {error&&<p className="form-error" role="alert">{error}</p>}
  </section>;
}
