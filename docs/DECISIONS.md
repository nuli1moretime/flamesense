# 架构与实现取舍（DECISIONS）

按 handoff 要求记录关键假设与默认值。每条都说明「为什么」，便于后续阶段不推翻。

## D1. 在当前离线环境里用 npm cacache 还原前端依赖

**现状**：机器无外网；npm 缓存里没有 Electron，但有 React 19.2.6、TypeScript 5.9.3、esbuild 0.28.0、
`@types/react`、`@esbuild/win32-x64`。

**决定**：`scripts/vendor.mjs` 直接读取 cacache（index-v5 → content-v2）解包到 `node_modules`，
不依赖 npm CLI（本机只有 pnpm，且 pnpm store 为空）。

**代价**：版本被缓存钉死；`node_modules` 不可用 `npm ci` 重建。`scripts/bootstrap.ps1` 已封装流程。

## D2. 用 esbuild 取代 Vite

**原因**：Vite 8 需要的 rollup/postcss 依赖链在缓存中不完整；esbuild 单个二进制即可完成
TSX 转换、打包、CSS 抽取与压缩。`tsc --noEmit` 负责类型检查，二者组合等价于「Vite + React 插件」的
构建质量（除 HMR）。

**影响**：`scripts/build.mjs` 是唯一构建入口；开发期改代码需重新构建（<1 s）。

## D3. 不用 ORM，直接 sqlite3

**原因**：表结构小、查询明确；避免 SQLAlchemy 依赖与打包体积。schema 版本记录在 `PRAGMA user_version`，
迁移函数集中在 `db.py`。

**约定**：所有写入走短连接事务；时间统一存 UTC ISO 字符串（毫秒精度）。

## D4. 本地 API 的鉴权方式

- 后端只绑定 `127.0.0.1`，并校验 `Host` 头（拒绝 DNS rebinding）。
- 每次启动生成随机令牌，由后端注入 `index.html` 的 `window.__FLAME_BOOT__`。
- API 请求带 `X-Flame-Token`；`<video>` / `<img>` 无法加 header，因此同一令牌也接受 `?flame_token=`。
- `/api/health` 不需要令牌，便于启动器探活；不返回敏感信息。
- 不启用 CORS，没有跨源入口。

**已知取舍**：令牌会出现在媒体 URL 中；仅回环、进程内有效，可接受。

## D5. 桌面外壳：Electron 优先，Edge app 模式兜底

handoff 要求 Electron。本机无法安装 Electron（无网络、缓存无二进制），因此：

1. `electron/` 下提供完整主进程/preload/打包配置；
2. `scripts/start.ps1` 检测到 `node_modules/electron/dist/electron.exe` 就用 Electron；
3. 否则用 `msedge.exe --app=<url> --user-data-dir=.runtime/edge-profile` 打开无地址栏独立窗口。

两者加载完全相同的页面与后端，功能无差异。装上 Electron 后**无需改代码**即可切换。

**不采用**的方案：复制 DSH Desktop 的 Electron 运行时（体量大、可能被 fuses 限制、污染宿主安装）。

## D6. 项目文件夹与数据库

- 一个项目 = 一个文件夹；`project.fireproj` 是权威清单（id/name/version），`project.db` 是工作数据。
- 清单缺失 → 明确报错（404 `manifest_missing`），不自动新建，避免用户误开错目录。
- 数据库缺失但清单存在 → 自动重建空库并在日志中告警（拷贝项目时常见）。
- 非空文件夹拒绝创建（409），防止覆盖实验数据。
- 项目被移动后，打开时自动更新 `root_path`。

## D7. 视频引用策略

默认**引用原文件**，不复制大视频；导入记录 `size_bytes`、`mtime_ns` 与探测元数据。
文件消失时标记 `missing` 并保留记录，支持 relink；relink 会重新探测元数据。

**理由**：四小时素材动辄数十 GB，复制不可接受；实验室通常有固定素材盘。

## D8. 帧率与时间码

- 帧率以 OpenCV `CAP_PROP_FPS` 为准，异常值（0 或 >1000）视为未知。
- 时间码格式 `HH:MM:SS.FF`，`FF` 由 `fraction * fps` 计算；逐帧步进按 `round(t*fps) ± 1` 对齐。
- 前端显示用元数据 fps；`<video>` 实际时长与探测值不一致时以实际为准，并在尺寸不一致时给出提示。

## D9. HEVC 与兼容代理

**问题**：本机四段实验视频均为 HEVC；Chromium/Edge 在未安装 HEVC 扩展时 `canPlayType('hvc1')` 为空，
`<video>` 有元数据但 `videoWidth = 0`。

**决定**：
1. 播放器检测 `videoWidth === 0` 时显示明确说明，而不是黑屏；
2. 提供「生成 H.264 兼容代理」，后端用 ffmpeg `h264_mf`（Windows Media Foundation）转 1280 宽 H.264，
   写入项目 `cache/proxy/<media_id>.mp4`，原文件不动；
3. 代理生成中可继续操作时间轴，完成后自动切换并保留播放位置；
4. 找不到 ffmpeg 时按钮禁用并给出安装/环境变量指引，不静默失败。

**为什么不自己转码**：OpenCV 的 H.264 编码需要 openh264 DLL，本机版本不匹配；Media Foundation 编码器随 Windows 提供，零额外依赖。

**已知限制**：整片转码，长视频耗时长；阶段五改为分片 + 检查点 + 任务中心。

## D10. 缩略图与时间轴

缩略图由 OpenCV 按时间点抽帧（`CAP_PROP_POS_MSEC`），缩到 160/320/480 宽，缓存到项目 `cache/thumbnails/<media_id>/`，
文件名含时间与宽度。时间轴胶片取 10 个等距时间点，滚动加载；缓存命中直接返回。

**理由**：不引入前端 canvas 抽帧（受 codec 限制），后端解码对 HEVC 同样有效。

## D11. 原生选择框的实现

后端通过 Windows PowerShell + WinForms 弹出 FolderBrowserDialog / OpenFileDialog，
参数与结果都经临时文件传递（`stdout` 仍指向 DEVNULL），避免沙箱/服务环境下管道不可用；
调用超时 300 s，失败返回可读错误，前端同时保留手动输入路径的兜底。

## D12. 错误契约

所有错误返回 `{detail, code, extra?}`；`AppError` 统一映射状态码。
前端 `ApiError` 保留 `status` 与 `code`，提示文案直接展示 `detail`（中文、可操作）。

## D13. 单项目单进程

后端进程只服务一个打开的项目，符合桌面单文档习惯，避免多项目锁与连接池复杂度。
最近项目存 `%APPDATA%\FlameSense\recent.json`（不写进项目）。

## D14. 阶段边界

界面中所有未实现能力（分析、事件、导出、任务中心）都显示明确的阶段标签与说明弹窗，
不生成示例曲线、不伪造事件。`analysis_runs` / `events` / `measurements` 表已建好，供阶段三、四直接使用。

## D15. 测试用视频

自动化测试用 OpenCV 现场生成的 3 秒合成 MP4（真实编码，非桩数据），并额外用本机
`桌面\燃烧视频\稳定燃烧.mp4` 验证真实素材（存在时执行，不存在时 skip）。
