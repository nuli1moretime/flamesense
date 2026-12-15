// 文件职责：管理特定分析运行的检测批次、候选、选中项与复核写入。
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLatestList } from "./useLatestList";
import { eventApi } from "../eventApi";
import { defaultRules, type EventEdit, type EventPass, type EventRules, type VideoEvent } from "../eventTypes";

// 列表归属特定检测批次。同一批次刷新时保留候选，切换批次时清除选择，
// 并隔离前一批次迟到的写入结果。
export function useEvents(mediaId: string | null, runId: string | null, request: {passId: string | null} | null) {
  const scope = useMemo(() => ({ mediaId, runId, request }), [mediaId, runId, request]);
  const [loadedScope, setLoadedScope] = useState<typeof scope | null>(null);
  const [storedPasses,setPasses]=useState<EventPass[]>([]),[storedPassId,setPassId]=useState<string|null>(null);
  const [storedSelectedId,setSelectedId]=useState<string|null>(null);
  const passes = loadedScope === scope ? storedPasses : [];
  const passId = loadedScope === scope ? storedPassId : null;
  const selectedId = loadedScope === scope ? storedSelectedId : null;
  const [importantOnly,setImportantOnly]=useState(true);
  const [rules,setRules]=useState<EventRules>(defaultRules),[busy,setBusy]=useState(false),[error,setError]=useState<string|null>(null);
  const [passReload, setPassReload] = useState(0);
  const [progressError, setProgressError] = useState<string | null>(null);
  // generation 用于隔离素材与分析记录的旧操作，listGeneration 进一步隔离检测批次及其状态变化。
  const generation=useRef(0), listGeneration=useRef(0);
  const activePass=passes.find(item=>item.id===passId)??null;
  const loadEvents=useCallback((signal:AbortSignal)=>mediaId&&runId&&passId
    ? eventApi.events(mediaId,runId,passId,signal):Promise.resolve([]),[mediaId,runId,passId,activePass?.status]);
  const eventResource=useLatestList<VideoEvent>(mediaId&&runId&&passId?JSON.stringify([mediaId,runId,passId]):null,loadEvents);
  const {data:events,setData:setEvents}=eventResource;

  const running=passes.some(item=>["running","cancelling"].includes(item.status));
  useEffect(()=>{
    const epoch=++generation.current;
    const controller = new AbortController();
    const requestedPassId = request?.passId;
    setLoadedScope(scope);
    setPasses([]);setPassId(null);setEvents([]);setSelectedId(null);setBusy(false);setError(null);setProgressError(null);setRules(defaultRules);
    if(mediaId&&runId) void eventApi.passes(mediaId,runId,controller.signal).then(rows=>{
      if(epoch===generation.current){const target=requestedPassId?rows.find(row=>row.id===requestedPassId):rows[0];setPasses(rows);setPassId(target?.id??null);if(target)setRules({...defaultRules,...target.config.rules});if(requestedPassId&&!target)setError("对应检测历史已不存在，请手动选择检测记录。");}
    }).catch(failure=>{if(epoch===generation.current)setError(failure.message);});
    return ()=>{generation.current++;controller.abort();};
  },[mediaId,runId,scope,request,passReload]);
  useEffect(()=>{
    ++listGeneration.current;
    return ()=>{listGeneration.current++;};
  },[mediaId,runId,passId,activePass?.status]);
  useEffect(() => { setSelectedId(null); }, [mediaId,runId,passId]);
  useEffect(()=>{
    if(!mediaId||!runId||!running)return;
    const controller = new AbortController();
    let timer: number;
    const refreshProgress = async () => {
      try {
        const rows = await eventApi.passes(mediaId, runId, controller.signal);
        if (!controller.signal.aborted) {
          setPasses(rows);
          setProgressError(null);
        }
      } catch (failure) {
        if (!controller.signal.aborted) setProgressError((failure as Error).message);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refreshProgress, 750);
      }
    };
    timer = window.setTimeout(refreshProgress, 750);
    return () => { controller.abort(); window.clearTimeout(timer); };
  },[mediaId,runId,scope,running]);
  const perform=async(operation:()=>Promise<void>)=>{
    const epoch=generation.current;setBusy(true);setError(null);
    try{await operation();return epoch===generation.current;}catch(failure){if(epoch===generation.current)setError((failure as Error).message);return false;}
    finally{if(epoch===generation.current)setBusy(false);}
  };
  return {passes,passId,setPassId,events,selectedId,setSelectedId,selected:events.find(item=>item.id===selectedId)??null,rules,setRules,busy,error:error??progressError??eventResource.error,loading:eventResource.loading,retry:()=>{setError(null);if(passId)eventResource.retry();else setPassReload(value=>value+1);},running,activePass,importantOnly,setImportantOnly,
    start:()=>perform(async()=>{if(!mediaId||!runId)return;const epoch=generation.current;const row=await eventApi.start(mediaId,runId,rules);if(epoch===generation.current){setPasses(previous=>[row,...previous]);setPassId(row.id);}}),
    cancel:()=>perform(async()=>{if(!mediaId||!runId)return;const row=passes.find(item=>["running","cancelling"].includes(item.status));if(row)await eventApi.cancel(mediaId,runId,row.id);}),
    edit:(event:VideoEvent,patch:Omit<EventEdit,"version">)=>perform(async()=>{if(!mediaId)return;const epoch=generation.current,listEpoch=listGeneration.current;const row=await eventApi.edit(mediaId,event.id,{version:event.version,...patch});if(epoch===generation.current&&listEpoch===listGeneration.current)setEvents(previous=>previous.map(item=>item.id===row.id?row:item));}),
    batch:(items:VideoEvent[],action:"confirm"|"reject")=>perform(async()=>{if(!mediaId)return;const epoch=generation.current,listEpoch=listGeneration.current;const rows=await eventApi.batch(mediaId,items.map(item=>({id:item.id,version:item.version})),action);if(epoch===generation.current&&listEpoch===listGeneration.current)setEvents(previous=>previous.map(item=>rows.find(row=>row.id===item.id)??item));}),
  };
}
export type EventController=ReturnType<typeof useEvents>;
