// 文件职责：通过本地目录 API 选择多个源视频，可同时指定导入归属。
import { useEffect, useRef, useState } from "react";
import { request } from "../api";
import { Modal } from "./Modal";
import type { ExperimentGroup } from "../types";
import { GroupDestinationFields, type GroupDestination } from "./GroupDestinationFields";

interface Entry {name:string;path:string;directory:boolean}
interface Folder {path:string;parent:string|null;locations:{label:string;path:string}[];entries:Entry[];offset:number;has_more:boolean}

// 目录读取与选中文件分开保存，切换目录不会丢失其他目录已选视频。提交时统一指定实验组与工况。
export function LocalVideoPicker({groups,onClose,onImport}:{groups:ExperimentGroup[];onClose:()=>void;onImport:(paths:string[],options?:{groupId?:string;conditionId?:string})=>Promise<void>}) {
  const [destination,setDestination]=useState<GroupDestination>({groupId:"",conditionId:""});
  const [folder,setFolder]=useState<Folder|null>(null),[target,setTarget]=useState<string|null>(null),[address,setAddress]=useState("");
  const [query,setQuery]=useState(""),[search,setSearch]=useState(""),[offset,setOffset]=useState(0),[revision,setRevision]=useState(0);
  const [selected,setSelected]=useState<Map<string,string>>(new Map()),[loading,setLoading]=useState(true),[importing,setImporting]=useState(false),[error,setError]=useState<string|null>(null);
  const alive=useRef(true);
  // 地址框可在读取目录时继续编辑。使用编辑标记和导航序号，防止返回结果覆盖新地址或把旧目录写回列表。
  const addressEdited=useRef(false),navigation=useRef(0);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useEffect(()=>{const timer=window.setTimeout(()=>{setSearch(query);setOffset(0);},200);return()=>window.clearTimeout(timer);},[query]);
  useEffect(()=>{
    const controller=new AbortController();
    const generation=navigation.current;
    setLoading(true);setError(null);
    const params=new URLSearchParams({query:search,offset:String(offset)});
    if(target)params.set("path",target);
    void request<Folder>(`/system/browse-videos?${params}`,{signal:controller.signal}).then(result=>{
      if(controller.signal.aborted||generation!==navigation.current)return;setFolder(result);if(!addressEdited.current)setAddress(result.path);
    }).catch(failure=>{if(!controller.signal.aborted&&generation===navigation.current)setError((failure as Error).message);})
      .finally(()=>{if(!controller.signal.aborted&&generation===navigation.current)setLoading(false);});
    return()=>controller.abort();
  },[target,search,offset,revision]);
  const navigate=(path:string)=>{navigation.current++;addressEdited.current=false;setTarget(path);setAddress(path);setQuery("");setSearch("");setOffset(0);setRevision(n=>n+1);};
  const toggle=(entry:Entry)=>setSelected(previous=>{const next=new Map(previous);if(next.has(entry.path))next.delete(entry.path);else next.set(entry.path,entry.name);return next;});
  const submit=async()=>{
    if(!selected.size||importing)return;setImporting(true);setError(null);
    try{await onImport([...selected.keys()],{groupId:destination.groupId||undefined,conditionId:destination.conditionId||undefined});}
    catch(failure){if(alive.current)setError((failure as Error).message);}
    finally{if(alive.current)setImporting(false);}
  };
  return <Modal title="选择本地视频" subtitle="可跨文件夹选择。原视频保留在原位置。" width={820} onClose={()=>{if(!importing)onClose();}} footer={<>
    <span className="picker-count" role="status">已选 {selected.size} 个视频{importing?"　正在读取视频信息…":""}</span>
    <button className="btn ghost" disabled={importing} onClick={onClose}>取消</button>
    <button className="btn primary" disabled={!selected.size||importing} onClick={()=>void submit()}>{importing?"导入中…":`导入所选视频${selected.size?`（${selected.size}）`:""}`}</button>
  </>}>
    <div className="local-video-picker">
      <nav className="picker-locations" aria-label="本机位置">{folder?.locations.map(item=><button className={`btn ghost ${folder.path===item.path?"active":""}`} key={item.path} disabled={importing} onClick={()=>navigate(item.path)}>{item.label}</button>)}{!folder&&<span>正在读取常用位置…</span>}</nav>
      <div className="picker-content">
        <section className="picker-destination" aria-label="导入归属"><span>导入到</span><GroupDestinationFields groups={groups} value={destination} onChange={setDestination} disabled={importing} labelPrefix="导入"/></section>
        <form className="picker-address" onSubmit={e=>{e.preventDefault();const value=e.currentTarget.querySelector('input')!.value.trim();if(value)navigate(value);}}>
          <button type="button" className="btn ghost compact" disabled={!folder?.parent||loading||importing} onClick={()=>folder?.parent&&navigate(folder.parent)} title="上一级文件夹">↑ 上一级</button>
          <input aria-label="当前文件夹地址" value={address} disabled={importing} onChange={e=>{addressEdited.current=true;setAddress(e.target.value);}} placeholder="当前文件夹"/>
          <button className="btn ghost compact" disabled={!address.trim()||importing}>前往</button>
        </form>
        <input className="picker-search" aria-label="搜索当前文件夹" placeholder="搜索当前文件夹中的视频或文件夹" value={query} disabled={importing} onChange={e=>setQuery(e.target.value)}/>
        {error&&<div className="form-error" role="alert">{error}</div>}
        <div className="picker-files" aria-label="本地文件列表" aria-busy={loading}>
          {loading?<div className="picker-empty"><span className="spinner"/>正在读取文件夹…</div>:error?<div className="picker-empty">请选择左侧其他位置，或返回上一级。</div>:<>
            {folder?.entries.map(entry=>entry.directory?<button className="picker-directory" key={entry.path} disabled={importing} onClick={()=>navigate(entry.path)} title={entry.path}><span>📁</span><strong>{entry.name}</strong><span>打开 ›</span></button>:<label className={`picker-file ${selected.has(entry.path)?"selected":""}`} key={entry.path} title={entry.path}><input type="checkbox" checked={selected.has(entry.path)} disabled={importing} onChange={()=>toggle(entry)}/><span>▶</span><strong>{entry.name}</strong><span>{entry.name.split('.').at(-1)?.toUpperCase()}</span></label>)}
            {!folder?.entries.length&&!error&&<div className="picker-empty">{search?"没有匹配的文件夹或视频":"此文件夹没有视频；可从左侧切换位置，或打开子文件夹。"}</div>}
          </>}
        </div>
        <div className="picker-pagination"><button className="btn ghost compact" disabled={loading||offset===0||importing} onClick={()=>setOffset(n=>Math.max(0,n-200))}>上一页</button><span>第 {Math.floor(offset/200)+1} 页　仅显示视频及文件夹</span><button className="btn ghost compact" disabled={loading||!folder?.has_more||importing||offset>=10000} onClick={()=>setOffset(n=>n+200)}>下一页</button></div>
        {selected.size>0&&<div className="picker-selected" aria-label="已选视频">{[...selected].map(([path,name])=><button key={path} title={`移除 ${path}`} disabled={importing} onClick={()=>setSelected(previous=>{const next=new Map(previous);next.delete(path);return next;})}>{name} ×</button>)}</div>}
      </div>
    </div>
  </Modal>;
}
