# 前端维护约定

## 职责与阅读入口

- `App.tsx` 管理项目和素材共享数据。
- `components/workspace/Workspace.tsx` 装配布局、主工作区、检查器与弹窗。
- `useMediaSession` 持有活动视频、标签和历史目标，`useWorkspaceNavigation` 持有工作模式，`usePlaybackController` 持有播放头。
- `useWorkspaceDialogs` 持有弹窗状态，`WorkspaceDialogs.tsx` 渲染表单，`useMediaActions` 执行素材操作。
- `useAnalysis.ts` 和 `useEvents.ts` 负责领域操作、历史记录、轮询与人工修改。工作台专属的播放和定位联动在相应的工作流 Hook 中。
- `useLatestList.ts` 负责可取消列表读取、刷新保留、身份隔离、加载和错误状态及重试。

## 异步规则

1. identity 由数据归属决定，不能只使用筛选范围。分析帧包含视频和分析 ID；事件再包含检测批次 ID。
2. 同一 identity 下刷新保留数据，后台返回真正空列表后才显示空状态。首次加载显示加载提示。
3. 身份改变立即隐藏旧数据；组件卸载和请求条件变化会取消旧读取。
4. load 使用模块级稳定函数或 `useCallback`。后者的依赖包含所有查询条件。
5. 读取失败保留已有数据并提供重试；写入失败保留输入。写入取消不能假设服务器回滚。
6. 任务和对话列表采用请求完成后再定时读取的轮询。分析和事件控制器负责运行状态与人工修改等领域操作。
7. AI 预览绑定生成时的问题、关联视频和历史选项。输入变化后必须重新生成并确认。

## 样式归属

`main.tsx` 记录样式加载顺序。`styles.css` 保留基础变量、按钮、字段和启动状态。工作区与素材栏、概览、播放器、检查器、数据区、弹窗和断点规则分别移到同名职责文件，保留原有级联次序。

欢迎页使用 `welcome-base.css` 和 `welcome.css`。主题和工作流文件仍覆盖部分基础样式，调整前先从组件所属文件和 `main.tsx` 检查来源。

## 后端阅读路径

- 项目与素材从 `project_store.py`、`media.py` 和 `db.py` 开始。批量操作的事务边界、引用删除和文件清理都在方法旁说明。
- 测量从 `analysis/manager.py`、`analysis/execution.py` 和 `analysis/checkpoint.py` 开始，再读 `vision/baseline.py`、`vision/geometry.py` 和 `vision/segmenter.py` 的坐标、单位和缺测规则。
- 复核从 `events.py` 的证据和版本校验开始。候选规则位于 `vision/events.py`，任务调度与云端请求分别由 `tasks/scheduler.py` 和 `cloud.py` 承担。

## 注释与界面文案

项目的手写源码、样式、桌面入口、构建启动脚本和测试工具使用中文说明文件职责。在关键函数旁解释输入、输出、单位和失败边界。在事务、状态切换、坐标转换与资源清理旁说明原因。较简单的展示组件保留职责和调用约定即可。

`package.json` 与 `tsconfig.json` 使用严格 JSON，不能加入注释。`package.json` 声明脚本入口、桌面壳依赖和 Windows 打包配置。`tsconfig.json` 约束前端源码的类型检查、模块解析和 JSX 转换，打包由 `scripts/build.mjs` 负责。已有 Markdown 是独立说明材料，示例视频、截图、依赖、运行数据及构建输出保持原格式。

注释解释数据归属、坐标系、为何保留数据、并发与清理边界；不逐句复述代码。
数据库结构、导出字段、队列实现和开发阶段应放进注释或开发文档。
界面保留名称、单位、标定状态、历史结果来源、操作后果、隐私确认、错误和可执行的空状态提示。

## 回归检查

工作台历史跳转和未保存草稿可通过 `tools/workspace_workflow_ui_check.py` 复测。`tools/project_recovery_check.py` 在隔离项目中检查暂停、取消、后端进程退出后的恢复、复核和导出。可使用 `--legacy-db` 传入已有项目的数据库，脚本会在临时目录创建 SQLite 副本后打开。
