// 文件职责：管理导出范围、内容和格式选择。显示统计并把生成文件交给浏览器下载。
// 统计按当前分析范围计算。导出保留原始值、最终值、单位与复核状态，
// 数据库的一致快照由后端负责。
import { useCallback, useState } from "react";
import { useLatestList } from "../hooks/useLatestList";
import { boot, request } from "../api";
import { analysisStatusLabels, type ExportCatalogEntry } from "../exportTypes";
import { formatBytes, formatDateTime } from "../utils";
import type { MediaAsset, ExperimentGroup } from "../types";

function excelFileStem(videoName: string): string {
  const clean = videoName.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_")
    .replace(/\.(mp4|mov|m4v|avi|mkv|wmv|webm|mpeg|mpg|mts|m2ts|flv|ts|3gp)$/i, "")
    .replace(/^[ .]+|[ .]+$/g, "");
  const stem = Array.from(clean).slice(0, 90).join("").replace(/[ .]+$/g, "");
  if (/^(con|prn|aux|nul|conin\$|conout\$|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)/i.test(stem)) return "_" + stem;
  return stem || "视频";
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 60000);
}

export function ExportPanel({media,groups}:{media:MediaAsset[];groups:ExperimentGroup[]}) {
  const [selectionGroup,setSelectionGroup]=useState("");
  const [selected,setSelected]=useState<string[]>([]);
  const [format,setFormat]=useState("xlsx");
  const [runScope,setRunScope]=useState<"latest" | "all">("latest");
  const [contents,setContents]=useState({include_measurements:true,include_events:true,include_reviews:true});
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState(""),[failed,setFailed]=useState(false);
  // 统计的身份包含导出范围。切换范围时旧计数不能充当新范围的预览。
  const loadCatalog = useCallback((signal: AbortSignal) =>
    request<ExportCatalogEntry[]>(`/exports/catalog?run_scope=${runScope}`, { signal }), [media, runScope]);
  const { data: catalog, error: catalogError, loading, retry } = useLatestList(runScope, loadCatalog);
  const totals=catalog.filter(row=>selected.includes(row.media_id)).reduce((sum,row)=>({measurements:sum.measurements+row.measurement_count,events:sum.events+row.event_count,reviews:sum.reviews+row.measurement_review_count+row.event_review_count}),{measurements:0,events:0,reviews:0});

  async function fetchExport(mediaIds: string[], fileFormat: "xlsx" | "csv") {
    const response = await fetch(boot.apiBase + "/exports", {
      method: "POST",
      headers: { "X-Flame-Token": boot.token, "Content-Type": "application/json" },
      body: JSON.stringify({ format: fileFormat, media_ids: mediaIds, run_scope: runScope, ...contents }),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      throw new Error(typeof error?.detail === "string" ? error.detail : "导出失败");
    }
    return response.blob();
  }

  async function download() {
    setBusy(true);setMessage("");setFailed(false);
    try {
      if (format === "csv") {
        const blob = await fetchExport(selected, "csv");
        const filename = "FlameSense-" + runScope + "-" + formatDateTime(new Date(), "date") + ".zip";
        downloadBlob(blob, filename);
        setMessage("已导出 " + selected.length + " 个视频（" + formatBytes(blob.size) + "）");
        return;
      }

      const videos = selected.map(id => ({ id, name: media.find(item => item.id === id)?.display_name ?? id }));
      if (window.flameShell?.saveExcelExports) {
        const result = await window.flameShell.saveExcelExports({ videos, run_scope: runScope, ...contents });
        if (result.canceled) return;
        const summary = "已保存 " + result.files.length + " 份 Excel 到 " + result.folder;
        if (result.failures.length) {
          setFailed(true);
          setMessage(summary + "。失败项 " + result.failures.map(item => item.name + "（" + item.message + "）").join("、"));
        } else {
          setMessage(summary);
        }
        return;
      }

      const names = new Set<string>();
      const failures: string[] = [];
      let downloaded = 0;
      for (const video of videos) {
        try {
          const blob = await fetchExport([video.id], "xlsx");
          const stem = excelFileStem(video.name);
          let filename = stem + ".xlsx";
          for (let suffix = 2; names.has(filename.toLowerCase()); suffix++) {
            filename = stem + " (" + suffix + ").xlsx";
          }
          names.add(filename.toLowerCase());
          downloadBlob(blob, filename);
          downloaded++;
        } catch (error) {
          failures.push(video.name + "（" + (error as Error).message + "）");
        }
      }
      setFailed(failures.length > 0);
      setMessage("已发送 " + downloaded + " 份 Excel 下载" + (failures.length ? "。失败项 " + failures.join("、") : ""));
    } catch(error){setFailed(true);setMessage((error as Error).message);} finally {setBusy(false);}
  }
  return <section className="export-page"><h2>数据导出</h2>
    <label className="export-toolbar">分析记录 <select aria-label="导出分析记录范围" disabled={busy} value={runScope} onChange={e=>setRunScope(e.target.value === "all" ? "all" : "latest")}><option value="latest">每个视频最近一次分析</option><option value="all">全部历史分析</option></select></label>
    <div className="export-actions">{([["include_measurements","测量数据"],["include_events","事件日志"],["include_reviews","人工复核记录"]] as const).map(([key,label])=><label key={key}><input type="checkbox" checked={contents[key]} disabled={busy} onChange={e=>setContents(p=>({...p,[key]:e.target.checked}))}/>{label}</label>)}<span>始终包含素材信息与分析配置</span></div>
    <label className="export-toolbar">格式 <select value={format} disabled={busy} onChange={e=>setFormat(e.target.value)}><option value="xlsx">每个视频一份 Excel (.xlsx)</option><option value="csv">CSV 数据表合集 (.zip，UTF-8)</option></select></label>
    <p className="export-actions"><button disabled={busy} onClick={()=>{setSelected(media.map(m=>m.id));setSelectionGroup("all");}}>全选</button> <button disabled={busy} onClick={()=>{setSelected([]);setSelectionGroup("");}}>清空</button></p>
    {catalogError&&<p className="form-error" role="alert">无法读取统计：{catalogError} <button onClick={retry}>重试</button></p>}
    <label className="export-toolbar">按实验组或工况选择 <select aria-label="导出范围" value={selectionGroup} disabled={busy} onChange={e=>{setSelectionGroup(e.target.value);setSelected(media.filter(m=>e.target.value==="all"||m.group_id===e.target.value||m.condition_id===e.target.value).map(m=>m.id));}}><option value="" disabled>自定义选择</option><option value="all">全部视频</option>{groups.map(g=><optgroup key={g.id} label={g.name}><option value={g.id}>{g.name}　全组</option>{g.conditions.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</optgroup>)}</select></label><div className="export-media-list">{media.map(item=><label key={item.id} className="export-media-option"><input type="checkbox" disabled={busy} checked={selected.includes(item.id)} onChange={e=>{setSelectionGroup("");setSelected(previous=>e.target.checked?[...previous,item.id]:previous.filter(id=>id!==item.id));}}/>{item.display_name}<small className="export-video-status">{(()=>{const c=catalog.find(row=>row.media_id===item.id);return c?`${analysisStatusLabels[c.latest_status??""]??"尚未分析"}　${c.run_count} 次历史分析　测量 ${c.measurement_count} 行　事件 ${c.event_count} 条　待复核 ${c.pending_events} 条　${c.units??"暂无测量单位"}`:loading?"正在读取分析信息":"统计不可用";})()}</small></label>)}</div>

    <div className="export-summary" aria-live="polite">已选 {selected.length} 个视频　{runScope==="latest"?"最近一次分析":"全部历史分析"}{!loading&&!catalogError&&<>　测量 {contents.include_measurements?totals.measurements:0} 行　事件 {contents.include_events?totals.events:0} 条　复核记录 {contents.include_reviews?totals.reviews:0} 条</>}</div>
    <button className="export-submit" disabled={busy||!selected.length} onClick={()=>void download()}>{busy?"正在生成…":`导出 ${selected.length} 个视频`}</button><p className={failed?"form-error":"export-result"} role={failed?"alert":"status"}>{message}</p>

  </section>;
}
