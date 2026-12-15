// =====================================================================
// App.tsx —— 整个软件的"总入口"。
// 它只管三件事：
//   1. 保存全局数据：当前项目、素材列表、实验组、校验结果等；
//   2. 决定显示哪个大页面：还没打开项目 → 欢迎页；已打开 → 工作区；
//   3. 统一弹出通知条（toast）。
// 具体界面细节和业务逻辑都不在这里，分别在 Welcome / Workspace 组件里。
// =====================================================================
import { useCallback, useEffect, useRef, useState } from "react";
import { api, boot, request } from "./api";
import type {
  ExperimentGroup,
  Health,
  ImportResponse,
  MediaAsset,
  ProjectSummary,
  RecentProject,
  SystemInfo,
  ToastMessage,
  ValidationReport,
} from "./types";
import { Welcome } from "./components/Welcome";
import { Workspace } from "./components/workspace/Workspace";
import { Toasts } from "./components/Toasts";
import { BrandMark } from "./components/BrandMark";
import { ResourceDialog } from "./components/ResourceSettings";
import { AlertIcon, RefreshIcon } from "./components/Icons";

let toastCounter = 0; // 给每条通知发一个自增编号，用作列表 key

// 应用根组件。所有数据刷新都遵循一个原则：先请求后端，拿回结果再更新状态——前端不自己"造"数据。
export default function App() {
  // ---- 全局状态（整个软件共用）----
  const [health, setHealth] = useState<Health | null>(null);            // 本地后端是否在线（心跳）
  const [info, setInfo] = useState<SystemInfo | null>(null);            // 软件环境信息（版本、ffmpeg 等）
  const [project, setProject] = useState<ProjectSummary | null>(null);  // 当前打开的项目；null = 显示欢迎页
  const [media, setMedia] = useState<MediaAsset[]>([]);                 // 项目里的全部视频素材
  const [groups, setGroups] = useState<ExperimentGroup[]>([]);          // 实验组（素材的分类树）
  const [validation, setValidation] = useState<ValidationReport | null>(null); // 项目"体检"报告（如视频文件丢失）
  const [recent, setRecent] = useState<RecentProject[]>([]);            // 最近打开过的项目列表
  const [toasts, setToasts] = useState<ToastMessage[]>([]);             // 通知条队列
  const [booting, setBooting] = useState(true);                         // 正在启动（显示启动画面）
  const [bootError, setBootError] = useState<string | null>(null);      // 启动失败的错误信息
  const [busy, setBusy] = useState(false);                              // 正在创建/打开项目（防止重复点击）
  const [resourcesOpen, setResourcesOpen] = useState(false);            // "资源设置"弹窗是否打开（管理分割模型）
  const [resourceTab,setResourceTab]=useState("models");                // 资源设置弹窗当前显示的标签页
  const bootedRef = useRef(false);                                      // 保证"启动逻辑只跑一次"，防止 React 重复执行
  const projectRead = useRef(0);                                        // 读取数据时的编号，用来丢弃过期的旧响应（防竞态）
  // 首次启动检查：如果用户从没配置过模型资源，就自动弹出"资源设置"窗口。
  // 只在电脑上一个分割模型都没有时才弹；装好模型的电脑直接进主界面。
  // cancelled 标记：如果请求还没返回组件就销毁了，就不再弹窗（避免对已卸载组件更新状态）。
  useEffect(() => {
    let cancelled = false;
    void request<{setup_seen:boolean;models:{available:boolean}[]}>("/system/resources").then(data => {
      if (!cancelled && !data.setup_seen && !data.models.some(model => model.available)) setResourcesOpen(true);
    }).catch(() => { /* 资源配置异常不阻挡项目打开，可从设置中重试。 */ });
    return () => { cancelled = true; };
  }, []);
  // 监听桌面外壳（Electron 菜单）发来的动作：点菜单"打开诊断"且还没打开项目时，直接弹资源设置的"诊断"页。
  // flameShell 是 Electron 预加载脚本暴露的桥接对象；网页模式下它是 undefined，所以用 ?. 安全跳过。
  useEffect(() => window.flameShell?.onAction(action => {
    if (action === "open-diagnostics"&&!project) {setResourceTab("diagnostics");setResourcesOpen(true);}
  }), [project?.id]);

  // 弹一条通知（成功/警告/错误），6 秒后自动消失。全软件的通知都走这一个函数。
  const pushToast = useCallback(
    (kind: ToastMessage["kind"], text: string, detail?: string) => {
      const id = ++toastCounter;
      setToasts((prev) => [...prev, { id, kind, text, detail }]);
      window.setTimeout(() => setToasts((prev) => prev.filter((item) => item.id !== id)), 6000);
    },
    [],
  );

  const loadRecent = useCallback(async () => {
    try {
      setRecent(await api.recentProjects());
    } catch {
      setRecent([]);
    }
  }, []);

  // 一次性拉取当前项目的全部数据（分组树、素材列表、校验报告、项目摘要）。
  // 防竞态：每次调用先把编号 +1；响应回来时如果编号已经变了，
  // 说明期间又发起了新的读取，这份旧数据就整体丢弃、不更新界面。
  // 场景：快速连续点开两个项目，第一个项目的慢响应不会覆盖第二个项目的数据。
  const loadProjectData = useCallback(async () => {
    const revision = ++projectRead.current;
    const [tree, mediaList, report, summary] = await Promise.all([
      api.tree(),
      api.media(),
      api.validate(),
      api.currentProject(),
    ]);
    if (revision !== projectRead.current) return;
    setGroups(tree.groups);
    setMedia(mediaList);
    setValidation(report);
    setProject(summary);
  }, []);

  // 刷新入口：先问后端"现在打开的项目是谁"，有就重拉全部数据，没有就清空界面。
  // 工作区里任何增删改操作完成后都会调它，保证界面和数据库一致。
  const refresh = useCallback(async () => {
    const current = await api.currentProject();
    setProject(current);
    if (current) await loadProjectData();
    else {
      setMedia([]);
      setGroups([]);
      setValidation(null);
    }
    await loadRecent();
  }, [loadProjectData, loadRecent]);

  // 启动流程（页面加载后只执行一次）：
  //   1. 并发问后端要：健康状态、环境信息、当前项目；
  //   2. 如果有已打开的项目 → 再拉素材/分组/校验/最近列表（所以关掉软件再开，项目还在）；
  //   3. 如果"体检"发现坏文件 → 弹警告通知；
  //   4. 无论成功失败，最后都关掉"启动中"画面。
  useEffect(() => {
    if (bootedRef.current) return;
    bootedRef.current = true;
    (async () => {
      try {
        const [h, i, p] = await Promise.all([api.health(), api.systemInfo(), api.currentProject()]);
        setHealth(h);
        setInfo(i);
        setProject(p);
        if (p) {
          const [tree, mediaList, report, recents] = await Promise.all([
            api.tree(),
            api.media(),
            api.validate(),
            api.recentProjects(),
          ]);
          setGroups(tree.groups);
          setMedia(mediaList);
          setValidation(report);
          setRecent(recents);
          if (reportHasErrors(report)) {
            pushToast("warning", "项目存在需要处理的问题", `${report.media_missing} 条视频文件不可访问`);
          }
        } else {
          setRecent(await api.recentProjects());
        }
      } catch (error) {
        setBootError((error as Error).message);
      } finally {
        setBooting(false);
      }
    })();
  }, [pushToast]);

  // 每 15 秒 ping 一次后端。挂了就把 health 置空，界面各处会显示"本地后端未响应"。
  useEffect(() => {
    const timer = window.setInterval(async () => {
      try {
        setHealth(await api.health());
      } catch {
        setHealth(null);
      }
    }, 15000);
    return () => window.clearInterval(timer);
  }, []);

  // 创建新项目：请求后端建目录和数据库 → 存进全局状态 → 拉取数据 → 弹成功通知。
  const createProject = async (name: string, path: string, description: string) => {
    setBusy(true);
    try {
      const created = await api.createProject(name, path, description);
      setProject(created);
      await loadProjectData();
      await loadRecent();
      pushToast("success", "项目已创建", created.root_path);
    } finally {
      setBusy(false);
    }
  };

  // 打开已有项目：流程和创建一样，只是第一步换成"请求后端打开指定路径"。
  const openProject = async (path: string) => {
    setBusy(true);
    try {
      const opened = await api.openProject(path);
      setProject(opened);
      await loadProjectData();
      await loadRecent();
      pushToast("success", `已打开「${opened.name}」`);
    } finally {
      setBusy(false);
    }
  };

  // 关闭项目：先弹确认框；后端同意后清空所有全局状态，回到欢迎页。
  // 如果后端拒绝（比如还有任务在跑），保留当前项目并把原因弹成错误通知。
  const closeProject = async () => {
    if (!window.confirm("关闭当前项目？未保存的界面状态会丢失，项目数据已实时写入磁盘。")) return;
    try {
      await api.closeProject();
      ++projectRead.current;
      setProject(null);
      setMedia([]);
      setGroups([]);
      setValidation(null);
      await loadRecent();
    } catch (error) {
      // 后端拒绝关闭时保留当前项目，用户仍可处理失败原因。
      pushToast("error", "关闭项目失败", (error as Error).message);
    }
  };

  // 导入视频：把文件路径列表交给后端，完成后刷新素材列表，并把导入报告（成功几条/失败几条）返回给调用方。
  const importMedia = async (paths: string[], options?: { groupId?: string; conditionId?: string }) => {
    const response: ImportResponse = await api.importMedia(paths, options);
    await loadProjectData();
    await loadRecent();
    return response;
  };

  // 重新做一次项目"体检"（检查视频文件是否还在、能否访问等）。
  const runValidation = async () => {
    try {
      setValidation(await api.validate());
    } catch (error) {
      pushToast("error", "校验失败", (error as Error).message);
    }
  };

  // 万能操作包装器："先干活 → 成功后重拉最新数据 → 弹成功通知"。
  // 干活失败：弹错误通知，并把异常往上抛——子组件可以接住异常，保留用户已填的表单内容以便重试。
  const withRefresh = async (action: () => Promise<unknown>, success?: string) => {
    try {
      await action();
      await loadProjectData();
      if (success) pushToast("success", success);
    } catch (error) {
      pushToast("error", "操作失败", (error as Error).message);
      throw error;
    }
  };

  // ---- 以下三段是"大页面"的切换 ----
  // 启动中：显示 Logo + "正在连接本地分析服务"。
  if (booting) {
    return (
      <div className="boot-screen">
        <BrandMark size={60} />
        <h1>FlameSense</h1>
        <p>正在连接本地分析服务…</p>
        <span className="boot-version">v{boot.appVersion}</span>
      </div>
    );
  }

  // 启动失败：本地后端没起来。给用户"重新连接"按钮和启动指引。
  if (bootError) {
    return (
      <div className="boot-screen error">
        <div className="boot-mark error">
          <AlertIcon size={30} />
        </div>
        <h1>本地后端未响应</h1>
        <p>{bootError}</p>
        <div className="boot-actions">
          <button
            className="btn primary"
            onClick={() => {
              setBootError(null);
              setBooting(true);
              window.location.reload();
            }}
          >
            <RefreshIcon size={15} /> 重新连接
          </button>
        </div>
        <pre className="boot-help">
          请在项目根目录运行 scripts\start.ps1，或双击 scripts\start.bat 重新启动桌面外壳。
        </pre>
      </div>
    );
  }

  // 正常界面：打开了项目 → 工作区；没打开 → 欢迎页。
  // key 的作用：项目一换，整个 Workspace 连同播放器、表单全部销毁重建，绝不残留上一个项目的状态。
  return (
    <>
      {project ? (
        <Workspace
          key={`${project.id}:${project.root_path}`}
          health={health}
          project={project}
          media={media}
          groups={groups}
          validation={validation}
          info={info}
          onImport={importMedia}
          onRefresh={refresh}
          onCloseProject={closeProject}
          onValidate={runValidation}
          onToast={pushToast}
          onNewGroup={(name) => withRefresh(() => api.createGroup(name))}
          onNewCondition={(groupId, name) => withRefresh(() => api.createCondition(groupId, name))}
          onDeleteGroup={(group) => withRefresh(() => api.deleteGroup(group.id))}
          onDeleteCondition={(conditionId) => withRefresh(() => api.deleteCondition(conditionId))}
          onRename={(mediaId, name) => withRefresh(() => api.updateMedia(mediaId, { displayName: name }))}
          onAssign={(mediaId, patch) => withRefresh(() => api.updateMedia(mediaId, patch))}
          onDeleteMedia={(mediaId) => withRefresh(() => api.deleteMedia(mediaId))}
          onRelink={(mediaId, path) => withRefresh(() => api.relinkMedia(mediaId, path))}
          onReprobe={(mediaId) => withRefresh(() => api.reprobeMedia(mediaId))}
        />
      ) : (
        <Welcome
          info={info}
          recent={recent}
          busy={busy}
          onCreate={createProject}
          onOpen={openProject}
          onSettings={() => {setResourceTab("models");setResourcesOpen(true);}}
          onRemoveRecent={async (path) => {
            try {
              await api.removeRecent(path);
              await loadRecent();
            } catch (error) {
              pushToast("error", "无法移除记录", (error as Error).message);
            }
          }}
        />
      )}
      {/* 全局通知条（所有 toast 在这里统一渲染） */}
      <Toasts toasts={toasts} onDismiss={(id) => setToasts((prev) => prev.filter((t) => t.id !== id))} />
      {/* 资源设置弹窗（安装/管理分割模型）。关闭时广播一个事件，让工作区重新读取算法信息 */}
      {resourcesOpen && <ResourceDialog initialTab={resourceTab} projectOpen={!!project} onImported={refresh} onClose={() => {setResourcesOpen(false);window.dispatchEvent(new Event("flame:resources-changed"));}}/>}
    </>
  );
}

// 小工具函数：体检报告里有没有"错误"级别的问题（"警告"不算）
function reportHasErrors(report: ValidationReport): boolean {
  return report.issues.some((issue) => issue.level === "error");
}
