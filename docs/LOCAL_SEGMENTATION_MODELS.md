# 本地火焰分割模型

当前支持在软件设置中独立安装四个模型，并可配置 CPU/GPU、迁移资源或导入完整离线包。新电脑不必具备 FlameSeg 文件夹。下面保留早期开发环境及算法参数的说明，最新部署流程见 [新电脑安装与资源管理](RESOURCE_DEPLOYMENT.md)。

在 FlameSense 中打开 **设置 → 分割 → 默认算法**，可选择：

- YOLOv8s + TinySAM
- FireSegUNet (FLAME)
- SegFormer-B0 (FLAME)

OpenCV 基线和原有 SAM 3 选项保留。模型切换后用于下一次预览和新建分析；历史分析保留当时的模型，新建批量任务在入队时冻结模型版本。分析页和历史记录会显示实际模型名称。切换不会自动重新计算旧结果，需要创建新的分析记录。

如果软件在更新前已启动，请退出后重新运行 `scripts/start.bat`，使前后端使用新代码。前端已完成构建。

## 本机模型与环境

三种模型复用 `D:/FlameSeg` 中已有权重、源码及 `.venv-benchmark` 环境，没有把 PyTorch 安装进轻量后端，也没有重复下载权重。重型推理在独立进程中执行，自动优先使用可用 CUDA，否则使用 CPU。预览与分析之间可复用已加载模型；切换模型会回收空闲进程，运行结束空闲90秒后自动释放。

如果移动 FlameSeg，启动前设置 `FLAMESENSE_FLAMESEG_DIR` 为新的项目根目录。该目录需保留 `.venv-benchmark`、它共享的 `.venv-sam3`、`models` 与 `vendor`。本次接入未制作包含模型和运行环境的独立安装包。

模型文件不完整时，设置页会显示未就绪并禁止选用。加载时核对固定文件SHA256；文件被修改或推理失败会显示错误，不会悄悄改用另一个算法。无 CUDA 时继续使用所选模型的 CPU 实现。详细日志在用户目录 `logs/local-segmentation.log`；SAM 3 推理日志为 `logs/sam3-segmentation.log`。

## 固定推理配置

| 模型 | 推理方式 |
|---|---|
| YOLOv8s + TinySAM | YOLOv8s长边1280、置信度0.10、NMS IoU0.7；仅保留fire/flame类别。TinySAM按自身预测质量选择每框掩膜，合并全部火焰掩膜。 |
| FireSegUNet (FLAME) | RGB双线性缩放512×512，除以255；单通道logits先恢复原尺寸，再以0为阈值。 |
| SegFormer-B0 (FLAME) | 使用作者保存的PIL图像处理器；两类logits先双线性恢复原尺寸，再取argmax，类别1为fire。 |

三种模型均为FP32，接收所选ROI裁剪，输出恢复到原视频坐标后进入既有轮廓、前锋和速率测量、复核及导出流程。HSV参数仅对OpenCV基线显示；SAM 3的文本提示和阈值仅用于SAM 3。

固定模型清单为 `backend/app/vision/local-models.json`。分析记录保存模型版本、固定参数、权重及源码哈希；断点续跑按原模型版本恢复，而不是读取当前默认选择。

## 验证记录（2026-12-07）

- 后端190项回归通过，涵盖模型选择、缺失文件、强制OpenCV、ROI坐标、模型进程复用、批量模型版本冻结，以及既有分析、事件、复核、导出流程。
- 前端TypeScript检查及构建通过。
- 独立Edge界面21项检查通过，包含三种模型切换、页面刷新后的偏好保持、分析页名称与HSV参数隐藏。
- 三种真实CUDA模型分别对FLAME `image_1813`做原始4K推理，与FlameSeg既有冻结预测逐像素一致（差异0像素）。
- 隔离项目中逐一完成预览、短视频分析、前锋人工修正、CSV导出；切换后历史记录仍保留各自模型。

实验报告和验收产物位于 `D:/FlameSeg/runs/flamesense-model-integration-v2/`，其中 `acceptance.json` 保存真实模型验证，`ui-check/result.json` 保存界面验证。

上述检查验证接入与流程一致性，不代表已完成电缆场景的独立精度验收。FireSegUNet、SegFormer所用公开权重已在FLAME训练，既有评测存在数据重叠风险；电缆暗弱、蓝色火焰仍需人工复核。

开发复现：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1
python tools/local_models_smoke.py --out D:/FlameSeg/runs/NEW_INTEGRATION_RUN
python tools/local_models_ui_check.py
```

## CPU 兼容性与实测（2026-12-07）

四种深度学习模型均已接入 CPU 设备路径，不再因缺少 CUDA 直接拒绝启动。
CPU 使用 FP32；模型权重、原有输入尺寸、阈值、掩膜后处理均不变。
SAM 3 的 CUDA 路径仍沿用原有 BF16（支持时）或 FP32 策略。
SAM 3 自动安装在未探测到 NVIDIA 驱动时使用官方 CPU PyTorch 下载源，不再把 CUDA 可用作为安装成功的前提。
本轮未在另一台无 GPU 电脑上重新下载安装；三个专用模型仍需上文所述的运行环境和文件。

在本机强制 CPU 与强制 CUDA 分别处理相同的四张原始真实视频帧：
熔滴 9.5/10.5 秒（1920×1080）、m4-2 247/250 秒（2160×3840）。

| 模型 | CPU 平均秒/帧 | CPU/CUDA 非空掩膜 IoU |
|---|---:|---:|
| FireSegUNet | 0.281 | 99.9546%–99.9856% |
| SegFormer-B0 | 0.536 | 99.9954%–100% |
| YOLOv8s + TinySAM | 0.458 | 99.9613%（仅一帧检出） |

耗时包含进程通信、推理和掩膜到轮廓的转换，不包含视频读取和首次模型加载。
这只是本机四帧的小样本兼容性测试，不是普通电脑性能承诺，也不是相对于人工真值的分割精度。
YOLO 组合在另三帧上 CPU、CUDA 均为空掩膜，空掩膜一致不能解释为准确识别。
FireSegUNet 的 CPU 单帧预览、两帧视频分析、CSV 导出及实际设备元数据写入已通过隔离项目验收。

SAM 3 的 CPU 计算路径已改为 FP32，但本次未完成其真实 CPU 推理：
测试时可用内存约 4.2 GiB，加载前估算需约 7.0 GiB 空闲余量，保护机制已提前阻止加载。
这个估算包含系统预留和加载暂存，不是准确峰值；不能由此认定任意 8 GB 或 16 GB 电脑都能运行 SAM 3。
CPU 模式在加载及帧间检查内存余量，单帧前向传播的瞬时峰值仍需后续低内存设备实测。

部署与诊断环境变量（启动软件前设置）：

- `FLAMESENSE_INFERENCE_DEVICE=auto`：默认自动优先 CUDA，无 CUDA 则 CPU。
- `FLAMESENSE_INFERENCE_DEVICE=cpu`：强制 CPU；不会查询 CUDA。
- `FLAMESENSE_INFERENCE_DEVICE=cuda`：强制 CUDA，不可用时报错。
- `FLAMESENSE_INFERENCE_THREADS=4`：指定 CPU 线程数，必须为不超过逻辑核心数的正整数；默认逻辑核心的一半，上限 8。

分析记录的 `execution` 字段保存实际设备与精度；模型版本快照仍独立保存。
续跑时 `execution` 更新为本次使用的设备。不同设备可能因浮点计算次序产生少量边缘像素差异。

复现命令：`python tools/cpu_inference_check.py --out .runtime/NEW_CPU_CHECK`。
本次原始对比数据为 `.runtime/cpu-inference-validation-20261207/results.json`，
完整流程验收为 `.runtime/cpu-analysis-e2e-20261207/result.json`，均未修改用户项目及偏好。
