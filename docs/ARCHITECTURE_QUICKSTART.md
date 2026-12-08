# FlameSense 架构快速导读

按 2026-12-08 的源码更新。先读第1—4部分建立整体认识，再沿第9部分追踪一次分析。本文用于代码阅读，不改变软件行为。

## 1. 整个软件如何组成

当前桌面发行版由 **Electron外壳 + React界面 + Python本地服务 + 独立模型进程 + SQLite项目数据库** 组成。网页开发模式复用同一套前后端。

- React / TypeScript：页面、按钮、播放器、标线、曲线和操作状态。
- FastAPI / Python：处理请求、读写项目、视频解码、图像测量、任务调度和导出。
- SQLite：每个实验项目的素材索引、分组、分析结果、事件和人工复核记录。
- Node / TypeScript / esbuild：构建前端的工具。当前Web模式不需要另外运行一个Node前端服务器。
- OpenCV：读取原视频、亮斑观察、分割基线及图像处理；FFmpeg负责兼容播放代理。
- PyTorch模型进程：执行SAM 3、FireSegUNet、SegFormer-B0、YOLOv8s + TinySAM推理。
- Electron：实际发行的桌面窗口，启动和关闭本地后端，提供文件选择等受限系统操作。发行包已内置Electron、Python和FFmpeg；模型单独安装。

Python服务同时提供`/`页面、`/static`构建文件和`/api`接口，所以当前前后端使用同一地址。

```mermaid
flowchart TD
    E[Electron主进程 main.cjs] -->|启动及退出管理| B[Python / FastAPI本地服务]
    E -->|创建窗口| U[React界面]
    U <-->|本机HTTP：配置、任务、结果| B
    U <-->|preload暴露的受限IPC| E
    B <-->|原图ROI与掩膜：二进制管道| M[独立模型Python进程]
    M --> K[PyTorch / CPU或CUDA]
    B --> D[项目SQLite与结果文件]
    B --> V[OpenCV原视频读取与FFmpeg播放代理]
```

这里的“后端”运行在用户电脑本机；只有用户主动使用云端助手等可选功能时才涉及外部服务。Node构建工具、Electron主进程和Python业务服务是不同角色。

## 2. 目录职责

| 目录 / 文件 | 作用 |
|---|---|
| `frontend/src/main.tsx` | React入口，并按顺序加载CSS |
| `electron/main.cjs`、`preload.cjs` | 桌面主进程与安全桥接；前端只能调用桥接公开的方法 |
| `frontend/src/App.tsx` | 项目、素材、实验组等共享数据；打开/关闭项目及刷新 |
| `frontend/src/components/Workspace.tsx` | 工作区总装配，导航、视频标签、播放头，以及跨组件操作 |
| `frontend/src/components/` | 各个页面和界面部件 |
| `frontend/src/hooks/` | 分析/事件数据加载与轮询，以及画面、时间和布局交互 |
| `frontend/src/api.ts` | 项目、素材和系统请求；其他三个`*Api.ts`分别处理分析、事件、任务 |
| `frontend/src/*Types.ts`、`types.ts` | 前端使用的数据形状 |
| `backend/app/main.py` | 后端入口：接口注册、访问令牌、错误处理、静态页面 |
| `backend/app/api/` | HTTP请求入口，校验参数并调用业务代码 |
| `backend/app/models.py` | 项目和素材等请求/响应定义；其他领域也有自己的模型文件 |
| `backend/app/project_store.py` | 创建、打开、关闭项目和项目校验 |
| `backend/app/media.py` | 素材导入、元数据、分组、移除、缩略图和视频读取相关逻辑 |
| `backend/app/analysis.py` | 分析运行、预取、测量、保存、性能统计及检查点；还保留旧测量修正兼容接口 |
| `backend/app/events.py` | 从已保存观测生成检测批次，管理事件确认/驳回与历史 |
| `backend/app/vision/` | 图像与测量算法本身 |
| `backend/app/video_runtime.py` | 解码线程档位、原视频打开与内存保护 |
| `backend/app/resource_paths.py`、`model_deployment.py` | 资源位置、模型与推理环境安装及验证 |
| `backend/app/tasks.py` | 批量、本地/云端队列、依赖、恢复、取消和重试 |
| `backend/app/db.py` | SQLite表结构、迁移及数据库连接 |
| `backend/app/cloud.py`、`credentials.py` | 可选AI请求、预算和安全凭据 |
| `backend/app/api/exports.py` | XLSX / CSV导出 |
| `scripts/` | 构建、启动、依赖准备和测试脚本 |
| `backend/tests/`、`tools/` | 后端测试、浏览器及显示几何验证工具 |

`frontend/dist`是构建产物。应修改`frontend/src`，再重新构建。`dist-installer`是发行产物，`node_modules`和`vendor/python`是依赖，`.runtime`含日志、测试及构建工作目录；先不逐行阅读这些目录。

## 3. 前端如何组织

从上往下看：

```text
main.tsx
  App.tsx：项目与素材共享数据
    Welcome：未打开项目
    Workspace：已打开项目
      Chrome：标题、导航、标签和状态栏
      MediaSidebar：素材树、多选、实验组
      OverviewPane / Player / TaskCenter / ExportPanel / AssistantWorkspace
      AnalysisPanel / EventPanel / Inspector
      BottomDock：时间轴与测量曲线
      各类弹窗：设置、导入、分组、移除等
```

`Workspace`的`area`表示当前工作模式，`activeTab`表示当前视频/概览标签。这两个状态用途不同。

`useAnalysis`和`useEvents`负责相应数据的加载、轮询及操作状态；组件负责显示和用户交互。界面通过回调向上通知，调用接口后刷新共享数据，React据此重新显示。

CSS的完整加载顺序以`main.tsx`为准。它包括基础、工作区、播放器、曲线、管理、欢迎页、分析和资源设置等样式，后加载且同等优先级的规则会覆盖先加载的规则。`analysis-workspace.css`与`resource-settings.css`位于当前加载列表末尾。若修改样式没生效，检查开发者工具中的最终规则，不能仅凭CSS文件名判断优先级。

几个前端词汇：`tsx`是能描述界面的TypeScript文件；`Props`是父组件传给子组件的数据/回调；`useState`保存组件状态，修改后触发重新显示；`useEffect`处理加载、轮询和清理；自定义`useAnalysis`等hook把相关状态与操作集中起来。hook不是模型算法。

## 4. 用“批量移除”追通一次完整链路

```text
MediaSidebar.tsx：勾选并点击“批量移除”
  → Workspace.tsx：打开确认框，保存本次选择
  → BatchRemovalDialog.tsx：用户确认
  → Workspace.removeBatch()
  → api.ts：removeMediaBatch()
  → POST /api/media/batch-remove
  → api/library.py：remove_media_batch()
  → media.py：MediaService.delete_many()
  → 校验整批素材、任务状态，事务删除数据库记录
  → 返回 removed / warnings
  → Workspace更新标签并调用onRefresh
  → App刷新素材树和项目数据
  → React重新显示
```

在VS Code用Ctrl+Shift+F搜索`removeMediaBatch`、`batch-remove`、`delete_many`，即可逐层找到实现。

前端的`groupId`等字段在API封装中转换为后端使用的`group_id`。修改接口字段时，需要同步检查前端类型、请求封装、后端请求模型及调用处；目前没有自动生成前端接口类型。

## 5. 如何自行构建与运行

在项目根目录打开PowerShell：

```powershell
# 在 FlameSense 项目根目录运行
node scripts/build.mjs
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start.ps1 -WebOnly -Port 8743
```

浏览器打开启动终端打印的地址，预期为`http://127.0.0.1:8743/`；若端口被占用，以终端实际输出为准。开发验证使用独立测试项目，避免对真实实验执行删除或迁移练习。

`build.mjs`先用TypeScript检查类型，再由esbuild生成`frontend/dist/app.js`、`app.css`等文件。它不会制作Windows安装包，也不会编译Python为exe。

`start.ps1`定位Python/Node、设置Python依赖路径、启动本地后端并等待健康检查。后端返回页面时注入当次启动的连接信息和访问令牌。重启服务后需要刷新页面。

`scripts/start.bat`是开发启动入口，会转交`start.ps1`；当前脚本优先使用可用的Electron开发运行时，再回退到Edge/浏览器。已打包的`FlameSense.exe`则由`electron/main.cjs`启动包内Python，不依赖这份bat。`electron/preload.cjs`只向React暴露文件选择、定位文件和菜单事件等操作。

- 修改前端：重新运行`node scripts/build.mjs`，刷新浏览器。
- 修改后端：停止并重新启动服务，再打开项目。
- 停止服务：在启动终端按Ctrl+C。
- 运行后端测试及前端构建检查：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1
```

目前构建没有自动热更新。可以用第二个终端执行构建，保留启动终端运行。

新环境先运行 `scripts/bootstrap.ps1`。它执行 `npm ci` 并将锁定的 Python 依赖安装到项目的 `.venv`。详见 [README](../README.md)。

## 6. 数据在哪里

每个实验项目是一个独立目录：

```text
实验项目/
  project.fireproj    项目清单
  project.db          素材、分组、测量、事件、复核等数据库记录
  media/              素材目录；默认导入仍引用原视频位置
  analysis/           分析运行配置、结果文件等
  cache/              缩略图与兼容代理
  reports/            报告目录
  logs/               项目日志
```

React状态不是全部实验数据；关闭或刷新界面后，持久化结果从项目数据库及文件重新读取。画面旋转、镜像等显示偏好还可能保存在浏览器localStorage。

原视频默认不复制。移动原视频后需要重新关联。播放代理用于兼容显示，测量和证据仍使用原视频。

`.runtime`除了启动信息、日志和浏览器测试文件，还可能包含当前使用的演示/实验项目。清理它之前，先在“设置 → 项目”确认当前项目的实际位置。

## 7. 想改什么，就从哪里入手

| 修改目标 | 优先阅读 |
|---|---|
| 按钮大小、配色、间距 | 对应组件及`management.css`等最终生效样式 |
| 素材树、多选操作 | `MediaSidebar.tsx`、`Workspace.tsx` |
| 导入、分组、移除 | 对应弹窗、`api.ts`、`api/library.py`、`media.py` |
| 设置与AI参数 | `SystemSettings.tsx`、`AISettings.tsx`、`api/tasks.py`、`cloud.py` |
| 视频缩放、旋转、坐标 | `Player.tsx`、`useImageViewport.ts`、`viewGeometry.ts`、`AnalysisOverlay.tsx` |
| 曲线、时间轴 | `BottomDock.tsx`、`MeasurementCurves.tsx`、`chartGeometry.ts`、`EventTrack.tsx` |
| 火焰分割与模型切换 | `vision/segmenter.py`、`sam3.py`、`local_segmenter.py`及两个worker |
| 几何测量、单位和速率 | `vision/baseline.py`、`vision/geometry.py`、`analysis.py` |
| 候选事件规则 | `vision/events.py`；流程/复核在`events.py` |
| 导出 | `ExportPanel.tsx`、`api/exports.py` |

不要把耗时图像计算直接放进页面或HTTP请求处理函数。当前分析采用后台线程和任务队列，前端通过请求/轮询获得进度。

维护时保留三个约定：标注和测量使用原视频坐标；原始算法值与人工最终值分开保存；AI文本回复不直接替换像素测量或人工复核结果。

“原始值/最终值”、热解字段、证据图片接口及人工测量修正表仍有历史兼容代码。当前界面已取消人工测量修正和必须查看证据图片的复核门槛。读到这些旧名称，不等于应把旧入口重新加入界面；事件确认、驳回和区间修订仍然属于当前复核功能。

## 8. 推荐的30分钟阅读顺序

1. 5分钟：先构建并运行，认识窗口与项目目录。
2. 5分钟：读`App.tsx`、`Workspace.tsx`，找到界面组织和共享数据。
3. 10分钟：沿第4部分的批量移除调用链逐层跳转。
4. 5分钟：读`db.py`中的素材、分析、事件和复核表关系。
5. 5分钟：只改一处按钮文案或颜色，构建并刷新，验证修改路径。

完成这条主线后，再按需要阅读算法或任务系统；无需一开始通读全部文件。

## 9. 核心主线：点击“开始分析”之后发生什么

先记住这条跨语言调用链，再进入各函数内部：

```text
AnalysisPanel.tsx：onClick调用a.start()
  → useAnalysis.ts：start()整理界面状态
  → analysisApi.ts：analysisApi.start(media.id, config)
  → api.ts：request()发送带本地令牌的HTTP请求
  → POST /api/media/{media_id}/analysis/runs
  → backend/app/api/analysis.py：start()保存配置并转交
  → backend/app/analysis.py：AnalysisManager.start()
  → 后台线程：AnalysisManager._run()
  → BaselineAnalyzer.process()调用已选择的分割器
  → 分割掩膜 → 几何测量 → 派生速率 → 数据库存储
  → 前端轮询运行状态并按时间窗口读取结果
  → 曲线与画面标注刷新
```

阅读时用Ctrl+Shift+F搜索上述精确名称，跨文件用F12跳转；同名Python类和前端类型不一定能自动跨语言跳转，HTTP路径是两端的连接点。

`api/analysis.py`里的装饰器`@router.post(...)`把URL映射到函数；`Depends(current_project)`取得当前项目上下文。这个入口很短，因为耗时计算在业务管理器的后台线程中执行。

`AnalysisManager.start()`做参数和资源检查，冻结本次配置、源视频身份及算法版本，创建独立`run_id`，再启动线程。HTTP返回202表示已接受任务，不代表分析结束。

`_run()`是最值得认真读的计算主线。建议分四段看：

1. 加载模型与恢复检查点，确定原视频起止帧。
2. `_prepare_frames()`由一个后台读取线程顺序解码；主线程对采样帧执行分割与测量。`ThreadPoolExecutor(max_workers=1)`控制的是读取线程，不代表只有一个GPU计算单元。
3. `BaselineAnalyzer.process()`调用`segmenter.segment()`取得掩膜，再调用`geometry.py`的`flame_metrics()`和单位换算；`derive_rates()`依据前后观测求速率。
4. `_flush()`把采样、亮斑观测和检查点一起提交，结束时生成CSV及`performance.json`，更新运行状态并释放资源。

比如50 fps、0.25秒采样：10秒区间约40帧做模型分割，但亮斑观察仍检查500个原始帧。读取与分割有重叠，不能把它们的计时直接相加。详细计时定义见`ANALYSIS_PERFORMANCE.md`。

`BaselineAnalyzer`是历史类名；现在它接收可替换的分割器，名字里的Baseline不表示每次都在用OpenCV分割。它内部也仍保留表面变化/热解候选兼容计算，当前需求暂不重点使用这部分。

## 10. 分割、测量、事件是三个不同职责

| 层次 | 输入 | 输出 | 关键文件 |
|---|---|---|---|
| 分割 | 原视频帧、ROI、模型参数 | 火焰掩膜、轮廓、面积等 | `vision/segmenter.py`、`sam3.py`、两个worker |
| 测量 | 掩膜前景、轴线、零点、重力、标定 | 顶部/底部位置、高度、宽度、面积及速率 | `vision/baseline.py`、`geometry.py` |
| 事件判定 | 已保存的测量时序、亮斑与轮廓观测 | 熄灭、复燃、跳跃、熔滴候选及区间 | `events.py`、`vision/events.py` |

### 模型接入怎么读

先看`vision/segmenter.py`中的`Segmentation`与`Segmenter`：它们规定各模型给上层返回什么。
再看`sam3.py`的`configured_segmenter()`，它选择OpenCV、SAM 3或`LocalModelSegmenter`。

- SAM 3：`sam3.py`是主服务中的适配器，`sam3_worker.py`是在独立模型环境中运行的推理脚本。
- 另三种专用模型：`local_segmenter.py`选择环境与算法，`local_worker.py`加载对应网络和权重。
- `LocalModelSegmenter`继承`Sam3Segmenter`以复用管道及掩膜处理协议，不表示它实际调用了SAM 3模型。
- `local-models.json`保存模型相关配置；`deployment-models.json`与`runtime-requirements.json`服务于部署来源、文件校验和环境依赖。
- `inference_runtime.py`管理CPU/CUDA选择、精度、线程和推理内存检查。

当前深度模型按ROI通过二进制管道收发图像与掩膜，并不是把图像作为JSON经React传给模型。HTTP接口主要传配置、进度和结果。模型缺失或推理失败应报错，不应偷偷换成另一模型。

### 事件检测怎么读

```text
EventPanel → useEvents → eventApi.start()
  → api/events.py → EventManager.start()
  → EventManager._detect()
  → 读取analysis_frames及droplet_observations
  → vision/events.py：时序规则、亮斑轨迹、候选合并
  → 保存event_passes、events及复核记录
```

`backend/app/events.py`管理一次检测如何运行、保存和复核；`backend/app/vision/events.py`实现判定规则。它们是不同模块。
新版候选检测使用已保存观测，不重新运行SAM或重新遍历视频。用户观看/定位事件和兼容证据读取是另外的显示路径。
当前`_detect()`还专门对`sam3_flame`记录启用已保存轮廓的熔滴跟踪，其他记录使用其适用的亮斑路径；不要误认为所有分割模型都走完全相同的事件分支。

## 11. 数据归属：四个ID与两种配置

| 名称 | 代表什么 | 与其他记录的关系 |
|---|---|---|
| `project_id` | 一个实验项目 | 项目有自己的目录与数据库 |
| `media_id` | 项目中的一条视频素材 | 归属实验组/工况，可有多次分析 |
| `run_id` | 一次分析记录 | 冻结当次配置与算法，关联采样和检查点 |
| `pass_id` | 一次事件检测批次 | 归属某次分析，可有多条事件 |

同一个视频可以有多次分析；同一次分析可以有多次规则检测。“当前设置”是准备下一次分析的配置，“分析记录里的设置”是历史快照。修改表单不会自动重算已有结果。

在`db.py`先看这些表即可：

```text
experiment_groups / conditions → media_assets
media_assets → analysis_runs → analysis_frames / measurements / droplet_observations
analysis_runs → event_passes → events / event_metadata → review_records
analysis_runs → analysis_checkpoints
tasks：关联以上运行，管理排队、依赖、取消和恢复
```

这是业务关系示意，不是所有表的物理外键定义。`tasks.py`负责调度，`analysis.py`负责真正执行分析，不能把“任务记录”和“测量结果”看成同一份数据。

项目数据、用户设置、模型资源和程序文件分开保存。模型环境/权重不在项目数据库里；API密钥通过`credentials.py`访问Windows凭据存储。具体默认目录和旧版兼容位置见`RESOURCE_DEPLOYMENT.md`。

## 12. 后续逐步学习与实际练习

| 次序 | 阅读对象 | 读完后能回答的问题 |
|---|---|---|
| 第一遍：整体 | `main.tsx`、`App.tsx`、`Workspace.tsx` | 欢迎页/工作区怎样切换？当前素材和播放头由谁持有？ |
| 第二遍：请求 | `analysisApi.ts`、`api.ts`、`api/analysis.py` | 点击按钮发了什么请求？Python哪里接收？ |
| 第三遍：执行 | `AnalysisManager.start/_run`、`BaselineAnalyzer.process` | 后台任务怎样从视频得到测量？ |
| 第四遍：算法 | `Segmentation`、模型适配器、`geometry.py`、`vision/events.py` | 分割和测量的边界在哪里？事件依赖什么数据？ |
| 第五遍：持久化 | `db.py`、`project_store.py`、`_flush` | 关闭软件后哪些内容还在？怎样避免覆盖历史？ |
| 第六遍：部署 | `electron/main.cjs`、`model_deployment.py`、打包脚本 | 新电脑如何获得程序和模型？窗口退出如何释放后台？ |

第一遍不用理解每条CSS、每个异常分支或模型内部每一层网络。对一个函数先写下“输入、输出、调用者、持久化影响”四项，再读实现。

可以先做只读练习：找到`AnalysisPanel`的`a.start()`，沿第9部分定位到Python的`start()`；在开发者工具Network里观察一次请求与状态轮询，使用小型合成测试视频，不运行删除练习。第二个练习是找到`geometry.py`里面积和速率的计算；第三个练习是沿`eventApi.start()`找到事件规则。

大文件先用函数列表或Ctrl+F导航。`Workspace.tsx`与`analysis.py`承担的职责较多，不必从第一行开始逐句背诵。当前源码还保留阶段性命名与兼容路径，文档中的历史阶段说明不能替代真实调用链。
