// 文件职责：展示素材树、分组与工况、多选及批量操作入口。
import { useEffect, useMemo, useState } from "react";
import type { ExperimentGroup, MediaAsset } from "../types";
import { formatDuration } from "../utils";
import {
  ChevronIcon,
  FolderIcon,
  LayersIcon,
  PlusIcon,
  SearchIcon,
  TrashIcon,
} from "./Icons";

interface MediaSidebarProps {
  groups: ExperimentGroup[];
  media: MediaAsset[];
  selectedId: string | null;
  onSelect: (mediaId: string) => void;
  onMenu:(media:MediaAsset,x:number,y:number,trigger:HTMLElement)=>void;
  onBatchAssign:(ids:string[])=>void;
  onBatchRemove:(ids:string[])=>void;
  selectionReset:number;
  onNewGroup: () => void;
  onNewCondition: (groupId: string) => void;
  onDeleteGroup: (group: ExperimentGroup) => void;
  onDeleteCondition: (conditionId: string) => void;
}

// 搜索只改变可见列表，多选仍以稳定素材 ID 表示。批量提交由工作区协调。
export function MediaSidebar({
  groups,
  media,
  selectedId,
  onSelect,
  onMenu,
  onBatchAssign,
  onBatchRemove,
  selectionReset,
  onNewGroup,
  onNewCondition,
  onDeleteGroup,
  onDeleteCondition,
}: MediaSidebarProps) {
  const [selecting,setSelecting]=useState(false),[checked,setChecked]=useState<string[]>([]);
  useEffect(()=>{setChecked(previous=>previous.filter(id=>media.some(item=>item.id===id)));},[media]);
  useEffect(()=>{setChecked([]);setSelecting(false);},[selectionReset]);
  const [query, setQuery] = useState("");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [showUnassigned, setShowUnassigned] = useState(true);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return media;
    return media.filter(
      (item) =>
        item.display_name.toLowerCase().includes(q) ||
        item.file_name.toLowerCase().includes(q) ||
        item.file_path.toLowerCase().includes(q),
    );
  }, [media, query]);

  const unassigned = filtered.filter((m) => !m.group_id && !m.condition_id);
  const byGroup = (groupId: string) => filtered.filter((m) => m.group_id === groupId && !m.condition_id);
  const byCondition = (conditionId: string) => filtered.filter((m) => m.condition_id === conditionId);

  const toggle = (id: string) => setCollapsed((prev) => ({ ...prev, [id]: !prev[id] }));

  const onCheck=(id:string)=>setChecked(previous=>previous.includes(id)?previous.filter(value=>value!==id):[...previous,id]);
  const renderMedia=(item:MediaAsset,indent=0)=><MediaRow key={item.id} media={item} active={selectedId===item.id} onSelect={onSelect} onMenu={onMenu} indent={indent} selecting={selecting} checked={checked.includes(item.id)} onCheck={onCheck}/>;

  return (
    <aside className="sidebar">
      <div className="sidebar-head">
        <div className="sidebar-title">
          实验素材
          <button className="batch-select-toggle" aria-pressed={selecting} onClick={()=>{setSelecting(value=>!value);setChecked([]);}}>{selecting?"完成":"多选"}</button>
        </div>
        <div className="search-box">
          <SearchIcon size={14} />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索视频 / 文件"
          />
          {query && (
            <button className="search-clear" onClick={() => setQuery("")} title="清除">
              ×
            </button>
          )}
        </div>
      </div>

      {selecting&&<div className="batch-media-toolbar">
        <div className="batch-media-selection"><label><input aria-label="全选素材" type="checkbox" checked={filtered.length>0&&filtered.every(item=>checked.includes(item.id))} onChange={e=>setChecked(previous=>e.target.checked?[...new Set([...previous,...filtered.map(item=>item.id)])]:previous.filter(id=>!filtered.some(item=>item.id===id)))}/>全选</label><span>已选 {checked.length}</span></div>
        <div className="batch-media-actions"><button className="btn primary compact" disabled={!checked.length||checked.length>500} onClick={()=>onBatchAssign(checked)}>移动分组</button><button className="btn ghost compact danger-text" disabled={!checked.length||checked.length>500} onClick={()=>onBatchRemove(checked)}>批量移除</button></div>
        {checked.length>500&&<small>单次最多 500 条</small>}
      </div>}
      <div className="tree">
        <button className="tree-row unassigned-row" onClick={() => setShowUnassigned((v) => !v)}>
          <span className={`tree-chevron ${showUnassigned ? "open" : ""}`}>
            <ChevronIcon size={12} />
          </span>
          <FolderIcon size={15} />
          <span className="tree-label">未分配素材</span>
        </button>
        {showUnassigned &&
          unassigned.map((item) => (
            renderMedia(item)
          ))}

        {groups.map((group) => {
          const isCollapsed = collapsed[group.id];
          const groupMedia = byGroup(group.id);
          return (
            <div key={group.id} className="tree-group">
              <div className="tree-row group-row">
                <button className="tree-main" onClick={() => toggle(group.id)}>
                  <span className={`tree-chevron ${isCollapsed ? "" : "open"}`}>
                    <ChevronIcon size={12} />
                  </span>
                  <LayersIcon size={15} />
                  <span className="tree-label" title={group.name}>
                    {group.name}
                  </span>
                </button>
                <div className="tree-actions">
                  <button
                    className="tree-action add-condition"
                    aria-label={`在${group.name}下新建工况`}
                    title="在此实验组下新建工况"
                    onClick={() => onNewCondition(group.id)}
                  >
                    <PlusIcon size={14} />
                  </button>
                  <button
                    className="tree-action remove-group"
                    title="删除实验组（保留视频）"
                    onClick={() => onDeleteGroup(group)}
                  >
                    <TrashIcon size={14} />
                  </button>
                </div>
              </div>

              {!isCollapsed && (
                <>
                  {groupMedia.map((item) => (
                    renderMedia(item,1)
                  ))}
                  {group.conditions.map((condition) => {
                    const condMedia = byCondition(condition.id);
                    const key = `${group.id}:${condition.id}`;
                    const condCollapsed = collapsed[key];
                    return (
                      <div key={condition.id}>
                        <div className="tree-row condition-row">
                          <button className="tree-main" onClick={() => toggle(key)}>
                            <span className={`tree-chevron ${condCollapsed ? "" : "open"}`}>
                              <ChevronIcon size={11} />
                            </span>
                            <span className="condition-dot" />
                            <span className="tree-label" title={condition.name}>
                              {condition.name}
                            </span>
                          </button>
                          <div className="tree-actions">
                            <button
                              className="tree-action remove-group"
                              title="删除工况（保留视频）"
                              onClick={() => onDeleteCondition(condition.id)}
                            >
                              <TrashIcon size={14} />
                            </button>
                          </div>
                        </div>
                        {!condCollapsed &&
                          condMedia.map((item) => (
                            renderMedia(item,2)
                          ))}
                      </div>
                    );
                  })}
                </>
              )}
            </div>
          );
        })}

        {media.length === 0 && (
          <div className="tree-empty">
            <p>还没有视频素材</p>
            <span>点击右上角“导入视频”选择本地实验录像</span>
          </div>
        )}
        {media.length > 0 && filtered.length === 0 && (
          <div className="tree-empty">
            <p>没有匹配的素材</p>
            <span>换个关键词试试</span>
          </div>
        )}
      </div>

      <div className="sidebar-foot">
        <button className="btn subtle full" onClick={onNewGroup}>
          <PlusIcon size={14} /> 新建实验组
        </button>
      </div>
    </aside>
  );
}

function MediaRow({
  media,
  active,
  onSelect,
  onMenu,
  indent = 0,
  selecting,checked,onCheck,
}: {
  media: MediaAsset;
  active: boolean;
  onSelect: (id: string) => void;
  onMenu:(media:MediaAsset,x:number,y:number,trigger:HTMLElement)=>void;
  indent?: number;
  selecting:boolean;checked:boolean;onCheck:(id:string)=>void;
}) {
  return (
    <div className={`media-item ${selecting?"selecting":""}`}><button
      data-media-id={media.id}
      className={`tree-row media-row ${active ? "active" : ""} ${media.status}`}
      style={{ paddingLeft: 12 + indent * 14 + (selecting?22:0) }}
      onClick={() => selecting?onCheck(media.id):onSelect(media.id)}
      onContextMenu={e=>{e.preventDefault();onMenu(media,e.clientX,e.clientY,e.currentTarget);}}
      onKeyDown={e=>{if(e.key==="ContextMenu"||(e.shiftKey&&e.key==="F10")){e.preventDefault();const r=e.currentTarget.getBoundingClientRect();onMenu(media,r.left+24,r.bottom,e.currentTarget);}}}
      title={`${media.display_name}\n${media.file_path}`}
    >
      <span className={`status-dot ${media.status}`} />
      <span className="media-name">{media.display_name}</span>
      <span className="media-meta">
        {media.status === "missing" ? "离线" : formatDuration(media.duration_s)}
      </span>
    </button>{selecting&&<input className="media-batch-check" style={{left:12+indent*14}} aria-label={`选择素材 ${media.display_name}`} type="checkbox" checked={checked} onChange={()=>onCheck(media.id)}/>}<button className="media-more" aria-label={`${media.display_name} 的更多操作`} aria-haspopup="menu" title="更多操作" onClick={e=>{const r=e.currentTarget.getBoundingClientRect();onMenu(media,r.right,r.bottom,e.currentTarget);}}><svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.5" fill="currentColor"/><circle cx="12" cy="12" r="1.5" fill="currentColor"/><circle cx="19" cy="12" r="1.5" fill="currentColor"/></svg></button></div>
  );
}
