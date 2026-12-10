# 新电脑安装与资源管理

本轮将四个深度学习模型接入独立资源部署。开发用 FlameSeg 目录仍可作为兼容来源，但新电脑不再需要复制它、配置系统 Python 或手动安装 CUDA Toolkit。

## 使用入口

- 新电脑首次启动：自动显示设置，选择资源目录、推理设备，安装所需模型，然后选择默认算法。
- 欢迎页右上角“设置”：未打开项目时也能安装模型、查看存储和恢复项目。
- 工作区左下角“设置”：分割页面管理模型，存储页面迁移资源和备份项目，诊断页面导出日志。
- 有 NVIDIA 显卡时可以自动选择加速；没有可用 CUDA 时使用 CPU。明确强制 CUDA 时，设备不可用会报错。

不必一次安装四个模型。CPU 用户可先验收 FireSegUNet 或 SegFormer-B0；模型适用性和实验分割精度仍需独立验证。SAM 3 CPU 推理有更高内存需求，内存不足时会在加载前停止。

## 文件归属

| 内容 | 新安装的默认位置 | 更新/清理规则 |
|---|---|---|
| 程序 | 安装器选择的目录 | 覆盖更新；不存放项目或模型 |
| 桌面配置和运行记录 | `%LOCALAPPDATA%\FlameSense\desktop` | 随用户保留 |
| 应用设置、日志、资源目录指针 | `%LOCALAPPDATA%\FlameSense\data` | 软件更新保留 |
| 模型、独立 Python、推理环境 | `%LOCALAPPDATA%\FlameSense\resources` | 可在设置中迁移到其他磁盘 |
| 项目和视频 | 用户选择的目录 | 不在模型清理和卸载范围内 |

已有安装的 `%APPDATA%\FlameSense`、`FlameSense Desktop` 设置会继续使用原位置，避免升级时丢失历史配置。开发/测试通过 `FLAMESENSE_HOME`、`FLAMESENSE_DESKTOP_DATA` 或 `FLAMESENSE_RESOURCE_DIR` 显式隔离时，目录按启动参数选择。

桌面发行版可以通过 `resources/flamesense/storage.json` 指定固定位置。两个值均为本机的绝对路径，模型目录可以指向已有的 FlameSense 资源目录。这份配置只决定启动时读取的位置，文件需要提前迁入对应目录。项目和视频继续使用各自的路径。

```json
{
  "stateRoot": "D:/FlameSense",
  "resourceRoot": "D:/FlameSense/resources"
}
```

此例的桌面状态、应用设置、日志和临时文件保存在 `stateRoot` 下的 `desktop`、`data` 和 `tmp`。随电脑变化的 `storage.json` 由使用者保存。

Windows 可以在启动前设置 `FLAMESENSE_CPU_LIMIT_PERCENT`，限制分析后端和子进程的 CPU 配额。设置 `FLAMESENSE_SAM3_GPU_DUTY_PERCENT` 可调节原生 SAM 3 的 CUDA 帧间计算占比。两项都接受 1 至 100 的整数，默认不启用。CUDA 单帧运行时仍可能出现更高的瞬时利用率。

资源目录布局：

```text
resources/
  .flamesense-resources
  models/<算法>/<候选版本>/...
  models/<算法>/current.json
  envs/<运行环境>/...
  python/...
  tools/uv.exe
  cache/...
  downloads/...
```

安装/修复先创建候选版本，固定来源和 SHA256 的文件全部校验且一帧推理通过后，才原子更新 `current.json`。失败或停止不会替换旧模型。修复会优先复用匹配的权重和兼容环境，下载中断保留 `.part`，重试支持 HTTP Range；服务器不支持续传时重新下载。

推理环境共享已验证的固定依赖版本，CPU 和 CUDA 环境分别保存。`runtime-requirements.json` 固定传递依赖；不会在原环境中直接升级覆盖。Python 由软件自己准备，临时文件和下载缓存留在资源目录，不使用其他项目的虚拟环境。

模型安装、测试、迁移与本地视觉分析互斥，可通过“停止操作”中断。关闭软件时只停止本次资源操作的子进程；下次启动显示中断状态，可重试。

## 迁移与清理

在“存储”中选择空目录或本程序拥有的资源目录。迁移会复制固定模型文件，在新目录重建环境并逐一验证，最后切换目录配置；重建环境可能需要联网。原目录保留，失败或停止时仍使用原安装。

清理缓存会移除下载缓存、临时文件及未使用的托管候选模型/环境。当前版本及其环境保留，实验项目、原视频和外部 FlameSeg 文件不参与清理。显式环境变量固定资源目录时，界面不允许迁移。

## 离线资源包

在联网电脑生成资源包，复制到目标电脑，在“模型管理 → 导入离线包”中选择 ZIP。包内包含模型、Python 标准环境和对应依赖 wheel；目标电脑重新创建虚拟环境，不复制带原机绝对路径的 venv。

生成示例：

```powershell
python tools/build_model_pack.py --algorithm firesegunet --python python --assets <模型根目录> --device cpu --out <输出ZIP>
```

若已完成托管安装，可使用 `--wheel-cache <资源目录>/cache/uv/archive-v0` 复用已下载的依赖。工具发布前会离线解析完整依赖，包内逐文件记录哈希；模型权重仍必须匹配软件自带固定清单。导入拒绝目录穿越、链接、重复路径、缺失文件和哈希错误。只导入自己生成或可信发布者提供的资源包。

## 项目备份与恢复

“存储 → 项目备份与恢复”提供两种备份：

- 不包含视频：保存数据库、分析记录、报告和素材元数据，仍引用原视频的位置。
- 包含原视频：同时打包视频，通过项目内相对索引恢复，适合换电脑。

备份使用 SQLite 在线备份得到一致数据库，排除缓存和日志。视频直接写入 ZIP，不重新压缩，也不经过浏览器 Blob。恢复必须使用空文件夹，打包视频的路径及对应分析来源快照会重新定位，已有测量值保持不变。请通过“从备份恢复”导入含视频项目包。

## 诊断与发布

诊断包包含软件、模型版本、硬件信息、最近资源操作状态及有大小上限的日志尾部，不包含视频、项目数据库或 API 设置文件；日志额外遮蔽常见密钥、Authorization、带签名的 URL 查询参数和用户主目录。空间统计与 GPU 探测在后台执行，不阻塞设置窗口。

NSIS 更新保留数据，识别上次中断留下的 `.previous`，并把其他残留保存在 `recovery-*` 或 `retained-previous-*`，避免阻挡后续升级或误删未知文件。卸载默认保留模型和用户数据。

发布脚本支持可选签名：设置 `FLAMESENSE_SIGN_CERT_THUMBPRINT`、`FLAMESENSE_SIGN_TIMESTAMP` 和可选的 `FLAMESENSE_SIGNTOOL`，使用 Windows 证书存储中的证书签署应用及安装器。没有配置证书时仍为未签名包，不宣称已解决 SmartScreen 信誉问题。

## 本机验收

- 独立安装 CPU Python/依赖/FireSegUNet；预览、两帧视频分析、CSV 导出、含视频项目备份恢复及诊断导出通过。
- 使用完整离线包，在代理指向不可用地址、禁用在线索引的环境中完成同一套流程。
- 无头 Edge 验证首次配置、CPU 设置、延后配置、存储布局、非法迁移提示、诊断入口和四模型安装入口；未操作用户浏览器配置或真实项目。
- 验收属于本机隔离环境，不能替代另一台实体电脑、四个模型各自完整安装及签名发布后的验收。

复现：`tools/resource_acceptance.py`、`tools/resource_ui_check.py`、`backend/tests/test_resources.py`。隔离记录在 `.runtime/new-computer-deployment-20261207/acceptance.json`、`.runtime/offline-model-acceptance-20261207/acceptance.json` 和 `.runtime/resource-ui/`。
