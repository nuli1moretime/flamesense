# Windows x64 桌面内测包

免安装目录包含 Electron、Python 3.13.13、OpenCV 和 FFmpeg。将 ZIP 解压到开发工作区以外的普通本地目录，再运行 `FlameSense.exe`。程序通过 Electron 窗口加载随包启动的本地分析服务。

## 当前验收状态

后端 152 项回归通过。独立验收项目验证了桌面原生文件对话框、含中文和空格的项目路径、视频导入、FFmpeg 代理、Electron 播放、测量、事件检测、XLSX 和 CSV ZIP 生成。退出窗口后，后端日志记录了正常停机。验收使用合成视频和隔离的数据目录。

2026-11-06 用同一份 ZIP 对照验收。开发工作区内的可执行文件继承了 Windows 低完整性标签，Electron 启动时以 `0x80000003` 退出。将 ZIP 解压到无该继承标签的临时目录后，应用在默认沙箱下通过桌面端到端验收。请重新解压到工作区外，避免直接移动原工作区下的文件夹。另一台 Windows 机器上的验收仍待执行。

当前内测包未签名，Windows 可能显示 SmartScreen 信誉提示。签名与信誉属于正式发布准备，与上述目录继承问题分别处理。

## 开发者构建

在已可构建前端的 Windows x64 开发环境执行：

```powershell
$env:FLAMESENSE_PYTHON = '.venv\Scripts\python.exe'
npm run package:windows
```

脚本先验证官方运行时归档及 Python wheel 的摘要，再在 `.runtime/desktop-package/build-*` 组装新目录。`BUILD-INFO.json` 记录版本、下载来源和归档哈希。Electron 发布归档从镜像下载，校验值来自 npm 官方发布包。分发时应保留 Electron、Chromium、Python、依赖 wheel 和 FFmpeg 随包附带的许可证与来源说明。

程序将 Chromium 配置与运行日志保存到 `%APPDATA%\FlameSense Desktop`。项目最近记录等应用数据使用 `%APPDATA%\FlameSense`，用户选择的项目和原视频仍使用各自的路径。

运行 `tools/desktop_package_check.py` 可以用隔离项目重新验收可执行文件。验收使用普通沙箱配置，`--diagnostic-no-sandbox` 仅用于区分启动故障和业务故障。

## NSIS 安装版

先生成免安装目录，再执行 `npm run installer:windows`。也可在 `--` 后传入同版本的免安装目录。脚本验证 NSIS 3.12 编译器的 SHA-256，然后生成 `dist-installer/FlameSense-0.5.0-win-x64-Setup.exe`。

安装面向当前 Windows 用户，默认目标为 `%LOCALAPPDATA%\Programs\FlameSense`，提供开始菜单入口和 Windows「已安装的应用」卸载入口。更新前请关闭 FlameSense。选择安装位置时，使用普通目录并避开开发工作区。

安装器只删除打包清单中的应用文件和自身注册信息。实验项目、原始视频及 AppData 下的设置和最近记录保留。覆盖安装中如发现旧程序目录还有不在清单里的文件，会将其保留在 `.previous`。请将项目保存在程序目录之外，避免项目路径随应用更新移动。

安装程序和应用目前未签名。正式分发前还需验证第二台 Windows 电脑及签名后的下载体验。

本机使用含中文和空格的临时目录完成首次安装和应用核心流程验证。已检查开始菜单快捷方式、卸载注册项、文件占用时拦截覆盖、同版本覆盖及卸载清理。独立项目、安装根目录中的附加文件和应用目录中不属于清单的文件均保留。下一版本发布后需验证跨版本升级。
