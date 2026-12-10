// =====================================================================
// Workspace.tsx —— 打开项目之后的整个工作台。
// 它是"总装配车间"：把标题栏、素材树、播放器、分析面板、事件面板、
// 时间轴曲线和各种弹窗拼到一个界面上，并协调它们之间的联动。
// 注意：这里基本不写算法和业务逻辑——
//   数据的加载/轮询在 useAnalysis / useEvents 这些 hook 里；
//   具体界面细节在各子组件里；Workspace 只负责"谁显示在哪、点了以后谁响应"。
// 两个最容易混淆的状态（定义见组件内部）：
//   area      = 当前工作模式（概览/素材/分析/事件/任务/导出/助手）
//   activeTab = 当前打开的视频标签页（决定"操作哪个视频"）
// =====================================================================
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import type {
  ExperimentGroup,
  Health,
  ImportResponse,
  MediaAsset,
  OpenTab,
  ProjectSummary,
  SystemInfo,
  ValidationReport,
} from "../types";
import { api } from "../api";
import { formatDuration } from "../utils";
import { ActivityRail, StatusBar, TabStrip, TitleBar, type WorkspaceArea } from "./Chrome";
import { MediaSidebar } from "./MediaSidebar";
import { OverviewPane } from "./OverviewPane";
import { Player, type PlayerHandle, type PlayerPreferences } from "./Player";
import { Inspector } from "./Inspector";
import { BottomDock, type DockTab } from "./BottomDock";
import { PromptModal } from "./Modal";
import { ImportReportModal, RelinkModal } from "./WorkspaceDialogs";
import { useAnalysis } from "../hooks/useAnalysis";
import { AnalysisOverlay } from "./AnalysisOverlay";
import { AnalysisPanel } from "./AnalysisPanel";
import { analysisApi } from "../analysisApi";
import type { EditMode } from "../analysisTypes";
import { useEvents } from "../hooks/useEvents";
import { EventPanel } from "./EventPanel";
import type { Task } from "../taskApi";
import type { VideoEvent } from "../eventTypes";
import { TaskCenter } from "./TaskCenter";
import { MediaContextMenu, type MediaAction, type MediaMenuTarget } from "./MediaContextMenu";
import { BatchAssignmentDialog } from "./BatchAssignmentDialog";
import { BatchRemovalDialog } from "./BatchRemovalDialog";
import { MediaActionDialog } from "./MediaActionDialog";
import { SystemSettings, type SettingsTab } from "./SystemSettings";
import { AssistantWorkspace } from "./AssistantWorkspace";
import { ExportPanel } from "./ExportPanel";
import { LocalVideoPicker } from "./LocalVideoPicker";
import { useWorkspaceLayout } from "../hooks/useWorkspaceLayout";

// App 传进来的数据和操作回调。数据用于显示；回调用于素材增删改——
// 真正干活的代码在 App.tsx 里，这里只负责把用户的操作转交上去。
interface WorkspaceProps {
  project: ProjectSummary;
  media: MediaAsset[];
  groups: ExperimentGroup[];
  validation: ValidationReport | null;
  health: Health | null;
  info: SystemInfo | null;
  onImport: (paths: string[], options?: { groupId?: string; conditionId?: string }) => Promise<ImportResponse>;
  onRefresh: () => Promise<void>;
  onCloseProject: () => void;
  onValidate: () => Promise<void>;
  onToast: (kind: "info" | "success" | "error" | "warning", text: string, detail?: string) => void;
  onNewGroup: (name: string) => Promise<void>;
  onNewCondition: (groupId: string, name: string) => Promise<void>;
  onDeleteGroup: (group: ExperimentGroup) => Promise<void>;
  onDeleteCondition: (conditionId: string) => Promise<void>;
  onRename: (mediaId: string, name: string) => Promise<void>;
  onAssign: (mediaId: string, patch: { groupId?: string | null; conditionId?: string | null }) => Promise<void>;
  onDeleteMedia: (mediaId: string) => Promise<void>;
  onRelink: (mediaId: string, path: string) => Promise<void>;
  onReprobe: (mediaId: string) => Promise<void>;
}

// "项目概览"标签页的定义：永远存在、不可关闭
const OVERVIEW_TAB: OpenTab = {
  id: "overview",
  kind: "overview",
  title: "项目概览",
  closable: false,
};

// Workspace 组件本体。
// 分工原则：远端数据的加载/轮询交给 useAnalysis、useEvents 这些 hook；
// 各子组件只管显示和发出回调；这里负责导航切换和跨面板的联动协调。
export function Workspace(props: WorkspaceProps) {
  const { project, media, groups, validation, health, info, onToast } = props;
  // 布局 hook：管理各面板宽度/高度的拖动调整，返回当前尺寸和拖动把手的事件绑定
  const workspaceLayout=useWorkspaceLayout();
  // 底部数据区的标签：时间轴 or 曲线
  const [dockTab,setDockTab]=useState<DockTab>("timeline");
  const dockPart=dockTab==="timeline"?"timeline":"dock";

  // focusView: 全屏看画面; showMediaDetails: 显示素材详情栏; reviewDataOpen: 事件复核页是否展开底部数据区
  const [focusView,setFocusView]=useState(false),[showMediaDetails,setShowMediaDetails]=useState(false),[reviewDataOpen,setReviewDataOpen]=useState(false);
  // 当前打开的设置弹窗标签页（null = 没打开）
  const [settingsTab,setSettingsTab]=useState<SettingsTab|null>(null);
  // 右键菜单的目标素材和位置（null = 没打开菜单）
  const [menuTarget,setMenuTarget]=useState<MediaMenuTarget|null>(null);
  // 批量分组选中的素材 ID; selectionReset: 计数器，用来通知素材树"清空勾选"
  const [batchAssignIds,setBatchAssignIds]=useState<string[]|null>(null),[selectionReset,setSelectionReset]=useState(0);
  // 批量移除确认框里的素材列表（null = 弹窗没开）
  const [batchRemoval,setBatchRemoval]=useState<MediaAsset[]|null>(null);
  // 单个素材的操作弹窗（分组/重命名/移除）
  const [mediaDialog,setMediaDialog]=useState<{id:string;action:"assign"|"rename"|"remove"}|null>(null);
  // 从"任务记录"打开历史结果时钉住的记录 ID。没有它就会默认读"最新一次分析"，历史就串了
  const [resultTarget,setResultTarget]=useState<{mediaId:string;runId:string|null;passId:string|null}|null>(null);
  // 顶部标签页列表。"项目概览"永远第一个，且不可关闭
  const [tabs, setTabs] = useState<OpenTab[]>([OVERVIEW_TAB]);
  // 当前激活的标签页 ID："overview" 或 "media:素材ID"
  const [activeTab, setActiveTab] = useState("overview");
  // 当前工作模式（左侧竖排按钮）：概览/素材/分析/事件/任务/导出/助手
  const [area, setArea] = useState<WorkspaceArea>("overview");
  // 窗口太窄时，右侧栏改成上下堆叠（而不是左右并排）
  const stackedPanel=workspaceLayout.viewportWidth<=(area==="events"?900:840);
  // 底部数据区高度；事件复核页限高 240，避免挤压复核列表
  const dockHeight=area==="events"?Math.min(workspaceLayout.layout[dockPart],240):workspaceLayout.layout[dockPart];
  // 播放头的唯一数据源：当前时间/总时长/是否播放中。播放器不断上报，时间轴和曲线都读它
  const [playhead, setPlayhead] = useState({ time: 0, duration: 0, playing: false });
  const [importing, setImporting] = useState(false);                              // 正在导入视频（按钮转圈）
  const [importReport, setImportReport] = useState<ImportResponse | null>(null); // 导入完成后的报告弹窗
  const [videoPickerOpen, setVideoPickerOpen] = useState(false);                  // 本地文件选择窗口是否打开
  // 监听 Electron 菜单动作：点"导入视频"→开文件选择窗口；点"打开诊断"→暂停视频并打开诊断设置
  useEffect(() => window.flameShell?.onAction(action => {
    if (action === "import-media") setVideoPickerOpen(true);
    if (action === "open-diagnostics") {playerRef.current?.pause();setSettingsTab("diagnostics");}
  }), []);
  // 重新关联文件弹窗的目标素材（视频文件被移动后重新指定路径）
  const [relinkTarget, setRelinkTarget] = useState<MediaAsset | null>(null);
  // "新建实验组/工况"的输入弹窗（kind 决定建哪个）
  const [prompt, setPrompt] = useState<{ kind: "group" | "condition"; groupId?: string } | null>(null);
  // dockKey：重新关联/刷新元数据后 +1，强制播放器和底部数据区整个重建（重新读取视频信息）
  const [dockKey, setDockKey] = useState(0);
  // 播放器的用户偏好：倍速/音量/静音
  const [playerPreferences, setPlayerPreferences] = useState<PlayerPreferences>({ rate: 1, volume: 1, muted: true });
  const updatePlayerPreferences = useCallback((patch: Partial<PlayerPreferences>) => {
    setPlayerPreferences((previous) => ({ ...previous, ...patch }));
  }, []);

  // playerRef：直接"遥控"播放器用的把手，可以不经 React 状态就调用播放器的播放/暂停/跳转。
  // 典型场景：切换工作模式时暂停视频、选中事件时跳到事件前一秒。
  const playerRef = useRef<PlayerHandle>(null);
  // 素材 ID → 素材对象的字典，把逐个查找变成一次直达
  const mediaById = useMemo(() => new Map(media.map((item) => [item.id, item])), [media]);

  const menuMedia=menuTarget?mediaById.get(menuTarget.id):null;      // 右键菜单指向的素材
  const dialogMedia=mediaDialog?mediaById.get(mediaDialog.id):null;  // 操作弹窗指向的素材
  const openMenu=useCallback((asset:MediaAsset,x:number,y:number,trigger:HTMLElement)=>setMenuTarget({id:asset.id,x,y,trigger}),[]);
  const closeMenu=useCallback(()=>setMenuTarget(null),[]);
  const openSettings=(tab:SettingsTab="project")=>{playerRef.current?.pause();setMenuTarget(null);setSettingsTab(tab);};
  // 当前正在操作的素材：概览页没有素材（null）；视频标签页把 "media:xxx" 前缀去掉，用 xxx 查素材。
  // 这是全工作区最核心的一个变量——分析面板、事件面板、底部时间轴全都围绕它工作。
  const activeMedia =
    activeTab === "overview" ? null : mediaById.get(activeTab.replace(/^media:/, "")) ?? null;
  // 曲线当前显示的时间范围（拖动/缩放曲线后记录的范围）
  const [analysisView,setAnalysisView]=useState<{start:number;end:number}|null>(null);
  // 算法/模型配置的"版本号"。+1 会让 useAnalysis 重新加载算法信息
  const [analysisRevision,setAnalysisRevision]=useState(0);
  const refreshSegmentation=useCallback(()=>setAnalysisRevision(value=>value+1),[]);
  // 在资源设置里安装/更换分割模型后，App 广播事件到这里，触发版本号 +1，分析面板立刻反映新模型
  useEffect(()=>{
    window.addEventListener("flame:resources-changed",refreshSegmentation);
    return()=>window.removeEventListener("flame:resources-changed",refreshSegmentation);
  },[refreshSegmentation]);
  // 两条核心数据线（真正的数据加载、轮询、操作都在这两个 hook 里，Workspace 只是转交）：
  // analysis：当前素材的分析数据（配置、运行记录、采样帧、曲线数据）
  //   最后一个参数：如果用户从任务记录打开了某次"历史分析"，就只读那一次的记录
  const analysis = useAnalysis(activeMedia, onToast,analysisView,analysisRevision,resultTarget?.mediaId===activeMedia?.id?resultTarget?.runId??null:null);
  // events：当前分析跑出来的候选事件列表和复核状态
  //   最后一个参数同理：钉住历史"检测批次"，防止读到最新批次
  const events = useEvents(activeMedia?.id??null, analysis.runId,resultTarget?.mediaId===activeMedia?.id&&resultTarget?.runId===analysis.runId?resultTarget?.passId??null:null);
  // 试跑预览帧：用户在分析页点了"试跑"后，若预览时间与播放头一致（误差不超过一帧）就在画面上叠加。
  // 注意：试跑只是画着看，不保存；正式结果永远读数据库里已保存的采样。
  const previewFrame = analysis.preview && Math.abs(analysis.preview.time_s-playhead.time) <= 1/(activeMedia?.fps||25)
    ? analysis.preview : null;
  // 已保存的采样帧里，找离播放头最近的一帧（二分查找，帧多也快）。
  // 找到的帧必须"足够近"（采样间隔的一半 + 一帧时长以内）才采用，否则返回 null——
  // 播放到没有采样的时间点时，画面上就不叠加测量结果。
  const analysisFrame = useMemo(() => {
    if (!analysis.frames.length || analysis.activeRun?.source_matches === false) return null;
    let left = 0, right = analysis.frames.length-1;
    while (left < right) { const mid = Math.floor((left+right)/2); if (analysis.frames[mid].time_s<playhead.time) left=mid+1; else right=mid; }
    const before = analysis.frames[Math.max(0,left-1)], after = analysis.frames[left];
    const nearest = Math.abs(before.time_s-playhead.time)<Math.abs(after.time_s-playhead.time)?before:after;
    const tolerance = (analysis.activeRun?.config.sample_interval_s??.5)/2+1/(activeMedia?.fps||25);
    return Math.abs(nearest.time_s-playhead.time)<=tolerance?nearest:null;
  }, [analysis.frames, analysis.activeRun, playhead.time, activeMedia?.fps]);
  // 进入"编辑轴线/ROI"等标注模式前先暂停视频，避免一边播放一边拖
  const setAnalysisMode = (mode: EditMode) => {
    playerRef.current?.pause();
    analysis.setMode(mode);
  };

  // 打开某个视频：没有它的标签页就新建一个，然后激活它、切到"素材"模式。
  // 全软件所有"想看某个视频"的地方最终都调用这个函数。
  const openMedia = useCallback(
    (mediaId: string) => {
      setResultTarget(null);setFocusView(false);
      const asset = mediaById.get(mediaId);
      if (!asset) return;
      const tabId = `media:${mediaId}`;
      setTabs((prev) =>
        prev.some((tab) => tab.id === tabId)
          ? prev
          : [...prev, { id: tabId, kind: "media", mediaId, title: asset.display_name, closable: true }],
      );
      setActiveTab(tabId);
      setArea("media");
    },
    [mediaById],
  );

  // 从"任务记录"点开一条历史结果：打开对应视频，并钉住这条任务对应的分析/事件记录 ID。
  // 为什么必须钉住：这条视频后来可能又跑过新分析，"最新记录"已经不是用户点的那条了。
  const openResult=(mediaId:string,task?:Task)=>{
    openMedia(mediaId);setAnalysisRevision(value=>value+1);
    if(task?.task_type==="events"&&task.run_id&&task.payload.analysis_run_id){
      setResultTarget({mediaId,runId:task.payload.analysis_run_id,passId:task.run_id});setArea("events");
    }else if(task?.task_type==="analysis"&&task.run_id){
      setResultTarget({mediaId,runId:task.run_id,passId:null});setArea("analysis");
    }
  };

  // 关闭标签页。如果关的是当前页，自动切到左边相邻的标签（没有就回到概览页）。
  const closeTab = useCallback(
    (tabId: string) => {
      // 状态更新函数保持纯计算，React 可能调用两次。
      const index = tabs.findIndex((tab) => tab.id === tabId);
      const next = tabs.filter((tab) => tab.id !== tabId);
      setTabs(next);
      if (activeTab === tabId) {
        const fallback = next[Math.max(0, index - 1)] ?? OVERVIEW_TAB;
        setActiveTab(fallback.id);
        setArea(fallback.kind === "overview" ? "overview" : "media");
      }
    },
    [activeTab, tabs],
  );

  // 数据刷新后同步标签页：素材改名 → 标签标题跟着改；素材被删除 → 对应标签自动关掉。
  // 如果当前正开着被删除的素材，就退回概览页。
  useEffect(() => {
    setTabs((prev) => {
      const kept = prev.filter((tab) => tab.kind === "overview" || mediaById.has(tab.mediaId!));
      return kept.map((tab) =>
        tab.kind === "media"
          ? { ...tab, title: mediaById.get(tab.mediaId!)?.display_name ?? tab.title }
          : tab,
      );
    });
    if (activeTab !== "overview" && !mediaById.has(activeTab.replace(/^media:/, ""))) {
      setActiveTab("overview");
      setArea("overview");
    }
  }, [mediaById, activeTab]);

  // 项目里一个视频都没有了 → 只留概览标签
  useEffect(() => {
    if (!media.length && tabs.length > 1) setTabs([OVERVIEW_TAB]);
  }, [media.length, tabs.length]);

  // 换视频（或视频重新关联）后，播放头归零、时长重置
  useEffect(() => {
    setPlayhead({ time: 0, duration: activeMedia?.duration_s ?? 0, playing: false });
  }, [activeMedia?.id, activeMedia?.duration_s, dockKey]);

  // 跳转到指定时间：既命令播放器跳，也同步更新 playhead 状态（时间轴/曲线立刻跟上）。
  const seek = useCallback((time: number) => {
    playerRef.current?.seek(time);
    setPlayhead((prev) => ({ ...prev, time }));
  }, []);
  // ---- 事件复核相关 ----
  // 选中事件后，播放头停在"事件开始前 1 秒"，让复核者先看到事件发生前的状态。
  const selectedEvent = events.selected;
  const selectedEventId = selectedEvent?.id;
  const reviewStart = selectedEvent ? Math.max(0, selectedEvent.start_s - 1) : 0;
  // 选中事件的唯一入口：时间轴、曲线、复核列表三个地方点事件都走这里，保证三处永远同步。
  const selectEvent = (event: VideoEvent) => {
    if (events.busy) return;
    events.setSelectedId(event.id);
    if (area === "events" && event.id === selectedEventId) {
      playerRef.current?.pause();
      seek(reviewStart);
    }
    setArea("events");
  };

  // 进入事件复核页（或换了选中事件）时，自动暂停并跳到事件前一秒。
  useEffect(() => {
    if (area === "events" && selectedEventId) {
      playerRef.current?.pause();
      seek(reviewStart);
    }
  }, [area, selectedEventId, reviewStart, seek]);

  // 点击左侧竖排导航按钮（概览/素材/分析/事件/任务/导出/助手）。
  // 除了切模式，还要兜底：进"分析/事件"页时如果没打开任何视频，自动打开第一个视频。
  const selectArea = (next: WorkspaceArea) => {
    setArea(next);setFocusView(false);
    if (next === "overview") {
      setActiveTab("overview");
      return;
    }
    if (next === "media") {
      if (activeTab === "overview" && media[0]) openMedia(media[0].id);
      return;
    }
    if (next === "analysis" || next === "events") {
      if (!activeMedia && media[0]) openMedia(media[0].id);
      playerRef.current?.pause();
      setArea(next);
      return;
    }
    if (next === "tasks" || next === "export" || next === "assistant") { playerRef.current?.pause(); return; }
  };

  // 全局键盘快捷键：
  //   空格 = 播放/暂停；← → = 逐帧进退；Shift+← → = 跳 1 秒。
  // 输入框/下拉框/正在打字的地方不响应，弹窗里的按钮按空格也不触发播放，
  // 否则用户在重命名框里打空格会让视频突然开始播。
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable) return;
      if (target?.closest('[role="dialog"]') || tag === "button" && event.code === "Space") return;
      if (!activeMedia) return;
      if (event.code === "Space") {
        event.preventDefault();
        playerRef.current?.toggle();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        if (event.shiftKey) playerRef.current?.nudge(-1);
        else playerRef.current?.step(-1);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        if (event.shiftKey) playerRef.current?.nudge(1);
        else playerRef.current?.step(1);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [activeMedia]);

  // 打开本地文件选择窗口（导入视频的第一步）
  const runImport = () => setVideoPickerOpen(true);
  // 用户在文件选择窗口选好视频、点了导入：调 App 的导入 → 关窗口 → 弹导入报告（成功几条/失败几条）
  const importSelected = async (paths: string[],options?:{groupId?:string;conditionId?:string}) => {
    setImporting(true);
    try {
      const report = await props.onImport(paths,options);
      setVideoPickerOpen(false);
      setImportReport(report);
      if (report.imported > 0) onToast("success", `已导入 ${report.imported} 条视频`, report.failed ? `${report.failed} 条失败` : undefined);
      else if (report.failed > 0) onToast("error", "没有视频被导入", `${report.failed} 条文件读取失败`);
    } finally { setImporting(false); }
  };

  // 删除实验组：先确认再删。组内视频只是变回"未分配"，文件不会被删。
  const handleDeleteGroup = async (group: ExperimentGroup) => {
    if (!window.confirm(`删除实验组“${group.name}”？组内视频会移到“未分配素材”，不会被删除。`)) return;
    try {
      await props.onDeleteGroup(group);
      onToast("success", "实验组已删除");
    } catch (error) {
      onToast("error", "删除失败", (error as Error).message);
    }
  };

  // 删除工况：同样只解除归属关系，不动视频文件。
  const handleDeleteCondition = async (conditionId: string) => {
    if (!window.confirm("删除该工况？组内视频会保留，但会失去工况归属。")) return;
    try {
      await props.onDeleteCondition(conditionId);
      onToast("success", "工况已删除");
    } catch (error) {
      onToast("error", "删除失败", (error as Error).message);
    }
  };

  // 视频文件被移动/改名后，重新指定它的实际路径。
  // 成功后 dockKey+1 强制播放器和底部数据区整个重建，避免继续引用旧路径的加载状态。
  const handleRelink = async (mediaId: string, path: string) => {
    // 失败交由重新关联弹窗提示，输入仍可继续编辑。
    await props.onRelink(mediaId, path);
    setRelinkTarget(null);
    onToast("success", "文件已重新关联");
    setDockKey((v) => v + 1);
  };

  // 移除单个素材：删数据库记录 → 关掉它的标签页 → 弹通知（只移出项目，原视频文件不删）
  const removeMedia=async(asset:MediaAsset)=>{await props.onDeleteMedia(asset.id);closeTab(`media:${asset.id}`);onToast("success",`已从项目移除“${asset.display_name}”`);};
  // 打开批量移除确认框：先核对所选素材还都存在，然后暂停播放再弹窗
  const openBatchRemoval=(ids:string[])=>{
    const assets=ids.map(id=>mediaById.get(id)).filter((item):item is MediaAsset=>!!item);
    if(assets.length!==ids.length){onToast("error","所选素材已变化，请重新选择");return;}
    playerRef.current?.pause();setBatchRemoval(assets);
  };
  // 批量移除的执行（在确认框里点"移除"后走这里）：
  //   1. 调后端批量删除数据库记录；
  //   2. 关掉被删视频的标签页；如果当前正看着其中之一，退回概览页；
  //   3. 通知素材树清空勾选；4. 刷新数据。
  // 注意顺序：数据库删除已经完成，即使最后刷新失败也不回滚，只提示用户手动刷新。
  const removeBatch=async(ids:string[])=>{
    const result=await api.removeMediaBatch(ids),removed=new Set(ids);
    setTabs(previous=>previous.filter(tab=>tab.kind==="overview"||!removed.has(tab.mediaId!)));
    if(activeMedia&&removed.has(activeMedia.id)){setActiveTab("overview");setArea("overview");setResultTarget(null);}
    setSelectionReset(value=>value+1);
    let refreshFailed=false;
    try{await props.onRefresh();}catch{refreshFailed=true;}
    onToast(refreshFailed||result.warnings.length?"warning":"success",`已移除 ${result.removed} 个视频`,refreshFailed?"列表刷新失败，请刷新工作台。":result.warnings.length?"部分缓存未完全清理，原视频文件保留。":undefined);
  };
  // 右键菜单的动作分发："打开/属性"→开标签页；"在文件夹中显示"→调系统资源管理器；
  // 其余（重命名/分组/移除）→打开对应弹窗。
  const handleMediaAction=(asset:MediaAsset,action:MediaAction)=>{
    if(action==="open"||action==="properties"){openMedia(asset.id);if(action==="properties")setShowMediaDetails(true);}
    else if(action==="reveal"){void api.reveal(asset.file_path).catch(error=>onToast("error","无法显示文件",error.message));}
    else setMediaDialog({id:asset.id,action});
  };
  const activeTimecode = formatDuration(playhead.time);

  // ===================== 界面装配 =====================
  // 根元素挂一堆条件 class，CSS 据此决定各面板显示/隐藏/占位（如 focus-view = 全屏看画面）。
  // style 里把面板尺寸写成 CSS 变量：拖动分隔条时只需改变量，布局自动跟随。
  return (
    <div className={`app-shell ${focusView?"focus-view":""} ${area==="media"?(showMediaDetails?"media-details-open":"media-details-hidden"):""} ${area==="events"&&!reviewDataOpen?"review-data-hidden":""} ${area==="tasks"||area==="export"||area==="assistant"?"tasks-active":""} ${area === "analysis" || area === "events" ? "analysis-active" : ""} ${area==="events"?"review-active":""} ${activeTab==="overview"&&area==="overview"?"overview-active":""}`}
      style={{"--sidebar-width":`${workspaceLayout.layout.sidebar}px`,"--inspector-width":`${area==="events"?workspaceLayout.layout.review:workspaceLayout.layout.inspector}px`,"--dock-height":`${dockHeight}px`,"--preview-height":`${workspaceLayout.layout.preview}px`} as CSSProperties}>
      {/* 顶部标题栏：项目名、导入按钮、关闭项目 */}
      <TitleBar
        project={project}
        info={info}
        onImport={runImport}
        onClose={props.onCloseProject}
        importing={importing}
        onOpenFolder={() => api.reveal(project.root_path).catch(() => undefined)}
      />

      <div className="app-main">
        <div className="workspace-splitter sidebar-splitter" {...workspaceLayout.bind("sidebar")} title="拖动调整素材区，双击复原"/>
        <div className="workspace-splitter inspector-splitter" {...workspaceLayout.bind(stackedPanel?"preview":area==="events"?"review":"inspector")} title="拖动调整工作区，双击复原"/>
        {(area!=="events"||reviewDataOpen)&&<div className="workspace-splitter dock-splitter" {...workspaceLayout.bind(dockPart)} title="拖动调整数据区高度，双击复原"/>}
        {/* 左侧竖排导航按钮：概览/素材/分析/事件/任务/导出/助手/设置 */}
        <ActivityRail active={area} onSelect={selectArea} mediaCount={media.length} onSettings={()=>openSettings()} settingsOpen={settingsTab!==null} />
        {/* 左侧素材树：实验组、工况、视频列表、多选和右键菜单 */}
        <MediaSidebar
          groups={groups}
          media={media}
          selectedId={activeMedia?.id ?? null}
          onBatchAssign={setBatchAssignIds} onBatchRemove={openBatchRemoval} selectionReset={selectionReset}
          onMenu={openMenu}
          onSelect={openMedia}
          onNewGroup={() => setPrompt({ kind: "group" })}
          onNewCondition={(groupId) => setPrompt({ kind: "condition", groupId })}
          onDeleteGroup={handleDeleteGroup}
          onDeleteCondition={handleDeleteCondition}
        />

        {/* 中间区域：标签条 + 主画面。任务/导出/助手页没有标签条，整个中间区就是它们的面板 */}
        <div className="center">
          {!["tasks","export","assistant"].includes(area)&&<TabStrip
            tabs={tabs}
            activeId={activeTab}
            onActivate={(id) => {
              setActiveTab(id);
              setArea(id === "overview" ? "overview" : "media");
            }}
            onClose={closeTab}
          />}
          {/* 主画面区，按当前模式显示不同内容：助手/导出/任务面板，或概览页，或视频播放器 */}
          <div className="stage">
            {area === "assistant" ? <AssistantWorkspace media={media} onSettings={()=>openSettings("ai")}/> : area === "export" ? <ExportPanel media={media} groups={groups}/> : area === "tasks" ? <TaskCenter media={media} onOpen={openResult} onConfigure={()=>openSettings("ai")}/> : activeTab === "overview" || !activeMedia ? (
              <OverviewPane
                project={project}
                media={media}
                groups={groups}
                onSelectMedia={openMedia}
                onRelink={setRelinkTarget}
                onMenu={openMenu}
                onWork={(id,mode,runId,passId)=>{openMedia(id);setAnalysisRevision(value=>value+1);if(runId)setResultTarget({mediaId:id,runId,passId:mode==="events"?passId??null:null});setArea(mode);}}
                onImport={runImport}
              />
            ) : (
              // 视频播放器。大量 props 把"当前模式"传进去：
              // overlay/试跑只在分析模式启用；事件复核时传 reviewClip 让播放器播事件前后片段。
              // key 含 dockKey：视频重新关联后整个播放器重建。
              <Player
                key={`${activeMedia.id}:${dockKey}`}
                ref={playerRef}
                focusView={focusView} onFocusView={()=>setFocusView(value=>!value)}
                showDetails={showMediaDetails} onToggleDetails={area==="media"?()=>setShowMediaDetails(value=>!value):undefined}
                media={activeMedia}
                onProgress={setPlayhead}
                reviewClip={area==="events"&&selectedEvent&&analysis.activeRun?.source_matches!==false
                  ? {start:reviewStart,end:selectedEvent.end_s+1,eventStart:selectedEvent.start_s,eventEnd:selectedEvent.end_s}
                  : undefined}
                preferences={playerPreferences}
                onPreferencesChange={updatePlayerPreferences}
                stillImageUrl={area === "analysis" && !playhead.playing &&
                  (analysis.activeRun?.source_matches!==false || previewFrame)
                  ? analysisApi.frameUrl(activeMedia.id, playhead.time) : null}
                analysisMode={area==="analysis"?analysis.mode:null}
                onFinishAnalysisEdit={()=>analysis.setMode(null)}
                trial={area==="analysis"&&analysis.config?{
                  pending:analysis.trialPending,
                  disabled:analysis.busy,
                  status:previewFrame?(previewFrame.flame.point?"试跑预览":"本帧未检出目标"):null,
                  onToggle:()=>{
                    if(previewFrame){analysis.clearPreview();return;}
                    playerRef.current?.pause();
                    void analysis.inspect(playhead.time);
                  },
                }:undefined}
                overlay={area === "analysis" && analysis.config ? <AnalysisOverlay
                  config={analysis.config}
                  frame={previewFrame??analysisFrame}
                  mode={analysis.mode}
                  onChange={analysis.setConfig}
                /> : null}
                onRequestRelink={() => setRelinkTarget(activeMedia)}
                onReveal={() => api.reveal(activeMedia.file_path).catch(() => undefined)}
              />
            )}
          </div>
        </div>

        {/* 右侧栏随模式切换：事件页→复核面板；分析页→分析面板；其余→素材属性栏 */}
        {area === "events" && activeMedia ? <EventPanel key={activeMedia.id} controller={events} runs={analysis.runs} runId={analysis.runId} onRun={analysis.setRunId} onSelect={selectEvent} sourceMatches={analysis.activeRun?.source_matches!==false} dataOpen={reviewDataOpen} onToggleData={()=>setReviewDataOpen(value=>!value)}/> : area === "analysis" && activeMedia ? <AnalysisPanel key={activeMedia.id} analysis={analysis} time={playhead.time} fps={activeMedia.fps||25} frame={analysisFrame} onMode={setAnalysisMode} onLocate={time=>{playerRef.current?.pause();seek(time);}} /> : <Inspector
          key={activeMedia?.id ?? "project"}
          media={activeMedia}
          project={project}
          groups={groups}
          onRename={props.onRename}
          onAssign={props.onAssign}
          onRelink={(asset) => setRelinkTarget(asset)}
          onDelete={asset=>{void removeMedia(asset).catch(()=>undefined);}}
          onReprobe={async (asset) => {
            try {
              await props.onReprobe(asset.id);
              setDockKey((value) => value + 1);
              onToast("success", "元数据已刷新");
            } catch (error) {
              onToast("error", "重新探测失败", (error as Error).message);
            }
          }}
          onReveal={(path) => api.reveal(path).catch(() => undefined)}
          onOpenFolder={() => api.reveal(project.root_path).catch(() => undefined)}
        />}

        {/* 底部数据区：时间轴 + 测量曲线（共享同一个可缩放的时间范围）。
            事件复核页只显示待复核和当前选中的事件，避免列表太长 */}
        <BottomDock
          active={dockTab}
          onTabChange={setDockTab}
          onViewChange={setAnalysisView}
          key={dockKey}
          media={activeMedia}
          time={playhead.time}
          duration={playhead.duration || activeMedia?.duration_s || 0}
          onSeek={seek}
          onImport={runImport}
          analysisFrames={analysis.frames}
          trendFrames={analysis.trendFrames}
          framesLoading={analysis.framesLoading}
          framesError={analysis.framesError}
          onRetryFrames={analysis.retryFrames}
          analysisRun={analysis.activeRun}
          analysisRuns={analysis.runs} onAnalysisRun={analysis.setRunId}
          events={area==="events"?events.events.filter(event=>event.review_status==="pending"||event.id===events.selectedId):events.events}
          selectedEventId={events.selectedId}
          onSelectEvent={selectEvent}
          onEventRange={(event,start,end)=>{selectEvent(event);void events.edit(event,{action:"edit",final_start_s:start,final_end_s:end});}}
          eventsLocked={events.busy||analysis.activeRun?.source_matches===false}
          onResetLayout={workspaceLayout.reset}
          importantOnly={events.importantOnly}
          onImportantOnly={events.setImportantOnly}
        />
      </div>

      {/* 底部状态栏：后端心跳、当前时间码、素材数量 */}
      <StatusBar
        info={info}
        project={project}
        mediaCount={media.length}
        opencv={health?.opencv ?? info?.opencv_version ?? null}
        timecode={activeTimecode}
        message={health ? null : "本地后端未响应"}
      />

      {/* ===== 以下全是各弹窗，条件渲染：状态非 null 才挂载，关掉即卸载 ===== */}
      {settingsTab&&<SystemSettings initialTab={settingsTab} project={project} media={media} activeMediaId={activeMedia?.id??null} info={info} health={health} validation={validation} onValidate={props.onValidate} onRefresh={props.onRefresh} onResetLayout={workspaceLayout.reset} onSegmentationChange={refreshSegmentation} onSavePrompt={analysis.savePrompt} onClose={()=>setSettingsTab(null)}/>}
      {menuTarget&&menuMedia&&<MediaContextMenu key={menuMedia.id} target={menuTarget} media={menuMedia} onClose={closeMenu} onAction={action=>handleMediaAction(menuMedia,action)}/>}
      {batchRemoval&&<BatchRemovalDialog media={batchRemoval} onClose={()=>setBatchRemoval(null)} onRemove={removeBatch}/>}
      {batchAssignIds&&<BatchAssignmentDialog media={batchAssignIds.map(id=>mediaById.get(id)).filter((item):item is MediaAsset=>!!item)} groups={groups} onClose={()=>setBatchAssignIds(null)} onAssign={async(ids,destination)=>{const result=await api.assignMediaBatch(ids,destination);await props.onRefresh();setSelectionReset(value=>value+1);onToast("success",`已移动 ${result.updated} 个视频`);}}/>}
      {mediaDialog&&dialogMedia&&<MediaActionDialog key={`${mediaDialog.id}:${mediaDialog.action}`} media={dialogMedia} groups={groups} action={mediaDialog.action} onClose={()=>setMediaDialog(null)} onAssign={async(id,patch)=>{await props.onAssign(id,patch);onToast("success","素材分组已更新");}} onRename={props.onRename} onRemove={removeMedia} onNewGroup={()=>{setMediaDialog(null);setPrompt({kind:"group"});}}/>}
      {prompt && (
        <PromptModal
          title={prompt.kind === "group" ? "新建实验组" : "新建工况"}
          label={prompt.kind === "group" ? "实验组名称" : "工况名称"}
          placeholder={prompt.kind === "group" ? "例如：1.5 mm² 阻燃电缆" : "例如：30° 倾角 / 20 kW 火源"}
          onClose={() => setPrompt(null)}
          onSubmit={async (value) => {
            try {
              if (prompt.kind === "group") await props.onNewGroup(value);
              else if (prompt.groupId) await props.onNewCondition(prompt.groupId, value);
              onToast("success", prompt.kind === "group" ? "实验组已创建" : "工况已创建");
            } catch (error) {
              onToast("error", "创建失败", (error as Error).message);
              throw error;
            }
          }}
        />
      )}

      {importReport && (
        <ImportReportModal report={importReport} onClose={() => setImportReport(null)} onOpen={openMedia} />
      )}

      {videoPickerOpen && <LocalVideoPicker groups={groups} onClose={() => setVideoPickerOpen(false)} onImport={importSelected} />}

      {relinkTarget && (
        <RelinkModal
          media={relinkTarget}
          onClose={() => setRelinkTarget(null)}
          onSubmit={(path) => handleRelink(relinkTarget.id, path)}
        />
      )}

    </div>
  );
}
