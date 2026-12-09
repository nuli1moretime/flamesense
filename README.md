# FlameSense

阻燃电缆燃烧实验视频分析工作台。当前开发版本为 **0.5.0**，支持 **Windows x64**。

软件在本机管理实验项目，分析火焰轮廓、尺寸及蔓延速率，提供事件复核和 Excel / CSV 导出。实验项目、视频、模型和用户设置分别保存在本机目录。

## 从源码运行

需要 Node.js 22 或更高版本、Python 3.13 x64，以及 Windows PowerShell。在项目根目录执行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/bootstrap.ps1
.\scripts\start.bat
```

初始化会创建项目自己的 `.venv`、安装固定版本的 Python 依赖，并从 npm 锁文件恢复前端依赖。第一次需要联网。只启动本地服务时使用：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/start.ps1 -WebOnly
```

终端会显示本机访问地址。修改前端后运行 `npm run build`，修改 Python 后重启服务。OpenCV 基线可用于确认工程能运行。可选深度模型在软件设置里独立安装，并支持离线包导入。

## 实验流程

1. 新建或打开项目，导入本地视频。默认引用原视频路径。
2. 在分析页设置轴线、区域和标定，选择分析范围与采样间隔。
3. 查看测量曲线，再根据已有分析记录生成事件候选并确认或驳回。
4. 导出所选视频的分析数据。项目备份可以选择是否包含原视频。

同尺寸视频之间可复制并套用分析设置，目标视频的点火与采样时间保留。分析支持暂停并从兼容的检查点继续。原生 SAM 3 可以在分析设置中开启底部蓝焰宽度测量，只有两侧蓝弧有足够证据时才输出宽度。Excel 按视频分别保存，缺测保留为空。

测量曲线包含火焰底部原始移动速率和 2 秒 Theil–Sen 趋势。趋势使用保存的底部位置和至少 5 个连续有效采样；确认实际跳变后可以标记时间和位移，以便分段计算。

模型的分割结果、算法事件候选及其误差需要结合实验录像核对。云端 AI 助手是可选功能，使用自己的服务配置。详见[模型与资源](docs/RESOURCE_DEPLOYMENT.md)及[已知算法问题](docs/KNOWN_ALGORITHM_ISSUES.md)。

## 构建与验证

```powershell
npm run build
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1
```

- `frontend/src` 是 React 工作台，`backend/app` 是 FastAPI、SQLite 和视频分析服务。
- `electron` 管理桌面窗口及本地后端，`scripts` 提供构建、测试与安装包入口。
- `backend/tests` 和 `tools` 包含后端回归、界面自动化与安装验收。

默认后端回归使用合成素材。运行可选真实视频用例时，将 `FLAMESENSE_TEST_VIDEO` 指向待测文件。

Windows 桌面发行包内置 Electron、Python 和 FFmpeg。构建安装包及检查升级兼容的步骤见[桌面版构建说明](docs/WINDOWS_DESKTOP.md)。程序目录和用户项目目录相互独立，升级前建议使用软件自带的项目备份。

阅读源码可以从[架构快速导读](docs/ARCHITECTURE_QUICKSTART.md)开始，参见[接口说明](docs/API.md)及[分析性能记录](docs/ANALYSIS_PERFORMANCE.md)。
