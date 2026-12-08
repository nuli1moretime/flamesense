// 文件职责：编辑项目的服务地址、模型、凭据及调用额度。保存配置后通知其他工作区刷新。
import { useEffect, useRef, useState } from "react";
import { taskApi, type CloudConfig, type CloudState } from "../taskApi";

const limits:[keyof Pick<CloudConfig,"max_calls"|"max_images"|"max_output_tokens"|"budget"|"reserve_per_call">,string,number,number,number][]=[
  ["max_calls","最大请求次数",0,10000,1],["max_images","每次最多图片",1,30,1],
  ["max_output_tokens","最大输出 token",64,4000,1],["budget","调用预算",0,100000,.01],["reserve_per_call","每次预留额度",0,10000,.01],
];

export function AISettings() {
  const [cloud,setCloud]=useState<CloudState|null>(null),[key,setKey]=useState("");
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[message,setMessage]=useState(""),[reload,setReload]=useState(0);
  const savedConfig=useRef<CloudConfig|null>(null),alive=useRef(true);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  // 保存过的配置与表单草稿分开。单独删除密钥时不能顺带提交未保存的字段。
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    void taskApi.cloud(controller.signal).then(value => {
      if (controller.signal.aborted) return;
      setCloud(value);
      savedConfig.current = value.config;
    }).catch(failure => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [reload]);
  // 保存表单时省略空密钥字段，保持当前密钥。显式移除时传空值，并沿用上次已保存的配置。
  const save=async(removeKey=false)=>{
    if(!cloud||busy)return;setBusy(true);setError("");setMessage("");
    try {
      const value=await taskApi.configure(removeKey?savedConfig.current??cloud.config:cloud.config,removeKey?"":key||undefined);
      window.dispatchEvent(new Event("flamesense-ai-settings"));
      if(alive.current){setCloud(value);savedConfig.current=value.config;setKey("");setMessage(removeKey?"已移除密钥":"AI 服务设置已保存");}
    }catch(failure){if(alive.current)setError((failure as Error).message);}finally{if(alive.current)setBusy(false);}
  };
  if(!cloud)return <section className="ai-settings"><h3>AI 服务</h3>{error?<p className="form-error" role="alert">{error}<button className="btn compact" onClick={()=>setReload(n=>n+1)}>重试</button></p>:<p>正在读取设置…</p>}</section>;
  return <form className="ai-settings settings-form" onSubmit={e=>{e.preventDefault();void save();}}>
    <h3>AI 服务</h3>
    <label className="field"><span>服务方式</span><select disabled={busy} value={cloud.config.mode} onChange={e=>setCloud({...cloud,config:{...cloud.config,mode:e.target.value as CloudConfig["mode"]}})}><option value="personal">个人 API 密钥</option><option value="laboratory">实验室统一服务</option></select></label>
    {([["endpoint","服务地址","https://example.com/v1/chat/completions",2000],["model","模型名称","填写服务商提供的模型名称",200]] as const).map(([field,label,placeholder,max])=><label className="field" key={field}><span>{label}</span><input aria-label={label} disabled={busy} maxLength={max} value={cloud.config[field]} placeholder={placeholder} onChange={e=>setCloud({...cloud,config:{...cloud.config,[field]:e.target.value}})}/></label>)}
    <label className="field"><span>API Key <small>{cloud.has_key?"已保存，可留空":"未配置"}</small></span><input aria-label="API Key" type="password" autoComplete="off" disabled={busy} maxLength={4096} value={key} onChange={e=>setKey(e.target.value)}/></label>
    <details className="settings-limits"><summary>调用限制</summary><div className="settings-limit-grid">{limits.map(([field,label,min,max,step])=><label className="field" key={field}><span>{label}</span><input aria-label={label} required disabled={busy} type="number" min={min} max={max} step={step} value={cloud.config[field]} onChange={e=>setCloud({...cloud,config:{...cloud.config,[field]:Number(e.target.value)}})}/></label>)}</div>
      <p className="settings-note">预算为自定额度，用于限制本软件调用，不代表服务商账单。已预留 {cloud.reserved}，已调用 {cloud.calls_used} 次。</p></details>
    {error&&<p className="form-error" role="alert">{error}</p>}{message&&<p className="settings-success" role="status">{message}</p>}
    <div className="settings-form-actions"><button className="btn primary" disabled={busy} type="submit">{busy?"正在保存…":"保存 AI 设置"}</button><button className="btn ghost danger-text" type="button" disabled={busy||!cloud.has_key} onClick={()=>void save(true)}>移除已保存密钥</button></div>
  </form>;
}
