# 本地 API

Base：`http://127.0.0.1:<port>/api`
鉴权：`X-Flame-Token: <token>`，媒体元素可用 `?flame_token=<token>`
错误：`{ "detail": "...", "code": "...", "extra": {...} }`

## 系统

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 存活、版本、Python/OpenCV、项目是否打开（无需令牌） |
| GET | `/system/info` | 运行目录、Electron/OpenCV/ffmpeg/对话框可用性 |
| POST | `/system/pick-folder` | 原生选文件夹，返回 `{paths, cancelled}` |
| POST | `/system/pick-files` | 原生选视频（可多选） |
| GET | `/system/browse-videos` | 软件内本地视频选择器；`path? query? offset=0 limit=200`，只读列出一级子文件夹和受支持的视频，附常用位置/磁盘/上级路径；无需外部对话框 |
| POST | `/system/reveal` | 资源管理器定位文件 |
| GET | `/system/logs` | 用户日志与项目日志尾部 |
| POST | `/system/open-log-folder` | 打开日志目录 |

## 项目

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/project` | 当前项目摘要，未打开返回 `null` |
| POST | `/project/create` | `{name, path, description}`，路径须为空/不存在 |
| POST | `/project/open` | `{path}`，可传文件夹或 `.fireproj` |
| POST | `/project/close` | 关闭当前项目 |
| PATCH | `/project` | 改 `name` / `description`，同步清单与最近列表 |
| GET | `/project/recent` | 最近项目（含 `exists`） |
| POST | `/project/recent/remove` | `{path}` |
| GET | `/project/validate` | 缺失素材、清单完整性 |
| GET | `/project/tree` | 未分配数、实验组/工况及素材计数 |
| GET | `/project/suggest-path` | `?name=&base=` 生成合法默认路径 |

## 实验组 / 工况

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/groups` | 实验组（内含 conditions 与计数） |
| POST | `/groups` | `{name, description}` |
| PATCH | `/groups/{id}` | 改名 / 备注 / 排序 |
| DELETE | `/groups/{id}` | 删除组，素材归属置空，素材保留 |
| POST | `/conditions` | `{group_id, name, params_json}` |
| PATCH | `/conditions/{id}` | 同上 |
| DELETE | `/conditions/{id}` | 素材归属置空 |

## 素材

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/media` | 全部素材（含 `file_exists` 与实时 `status`） |
| POST | `/media/import` | `{paths[], group_id?, condition_id?, copy_into_project?}`，逐条返回结果 |
| GET | `/media/{id}` | 单条素材 |
| PATCH | `/media/{id}` | 改名 / 调整组与工况（`clear_group` / `clear_condition`） |
| DELETE | `/media/{id}` | 仅删索引与缩略图缓存，不删源文件 |
| POST | `/media/{id}/relink` | `{path}` 重新关联并重探元数据 |
| POST | `/media/{id}/reprobe` | 重新读取元数据 |
| GET | `/media/{id}/thumbnail` | `?time=&width=`，JPEG，缓存到项目 |
| GET | `/media/{id}/stream` | 原文件字节流，支持 `Range` / 206 |
| GET | `/media/{id}/download` | 原文件下载 |
| GET | `/media/{id}/proxy` | 代理状态、进度、ffmpeg 可用性 |
| POST | `/media/{id}/proxy` | 启动 H.264 代理转码（单任务） |
| DELETE | `/media/{id}/proxy` | 删除代理并终止进行中的转码 |
| GET | `/media/{id}/proxy/stream` | 代理字节流，支持 `Range` |

## 阶段三视觉与测量

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/vision/status` | 当前模型/基线状态，明确无已验证专用权重 |
| GET / PUT | `/media/{id}/analysis/config` | 读取/保存原视频几何、标定和采样配置；含源文件适用性检查 |
| POST | `/media/{id}/analysis/suggest?time_s=` | 原视频帧上的轴线与 ROI 建议，返回是否检测到直线 |
| POST | `/media/{id}/analysis/preview` | `{config,time_s}`，真实单帧分割及候选状态 |
| GET | `/media/{id}/analysis/frame?time_s=` | 原尺寸 JPEG，响应头含实际帧索引和时间；支持媒体令牌 |
| GET / POST | `/media/{id}/analysis/runs` | 列出独立分析记录 / 用完整配置启动本地分析（202） |
| POST | `/media/{id}/analysis/runs/{run}/cancel` | 请求取消，完成停止后状态为 cancelled |
| GET | `/media/{id}/analysis/runs/{run}/frames` | 原始与最终采样数据、轮廓、前锋、距离和速率；空值保留 |
| PATCH | `/media/{id}/analysis/runs/{run}/frames/{frame_index}` | `{target,point?,status,note}`，人工位置或未知/遮挡；不覆盖原始值 |
| GET | `/media/{id}/analysis/runs/{run}/reviews` | 修正前后内容与 UTC 时间留痕 |

坐标、单位与结果定义见 `PHASE3_GUIDE.md`。分析中更换或删除源素材返回 409；源视频已变化时修正旧记录返回 409。

## 阶段四事件与复核

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET / POST | `/media/{id}/analysis/runs/{run}/event-passes` | 检测历史 / 用 EventRules 启动独立候选检测（202），必须基于已完成且原视频匹配的分析 |
| POST | `/media/{id}/analysis/runs/{run}/event-passes/{pass}/cancel` | 请求取消；取消/失败不发布部分候选 |
| GET | `/media/{id}/analysis/runs/{run}/event-passes/{pass}/events` | 原始字段、人工字段、有效区间、重要性、证据查看情况、版本与复核次数 |
| PATCH | `/media/{id}/events/{event}` | `{version,action,final_type?,final_start_s?,final_end_s?,note?}`；action 为 edit/confirm/reject/undo |
| POST | `/media/{id}/events/batch` | `{action,items:[{id,version}],note?}`；仅普通事件，1–100 条，全部成功或全部回滚 |
| GET | `/media/{id}/events/{event}/history` | 追加式 before/after/action/note/UTC 时间记录 |
| GET | `/media/{id}/events/{event}/evidence/{index}` | 原始视频帧 JPEG；只读缩略图，不计为已打开证据 |
| POST | `/media/{id}/events/{event}/evidence/{index}/view` | 解码原始证据并记录查看时间，返回 JPEG |

重要事件含原始重要类别及人工改为重要类别的事件，需单条提交确认或驳回。编辑已确认或已驳回事件会恢复 pending。确认保存人工最终类型和区间。撤销恢复最近一次操作的 before 快照并追加审计记录。过期版本和重要事件批量操作均为 409。AI 原始字段不可由复核接口传入或修改。

## 尚未开放

统一任务中心、检查点恢复、云端调用和 Excel/Word 报告仍在后续阶段实现。


## 阶段五（0.5.0 / schema 4）

- `GET /api/tasks`：统一任务与历史，含父任务、状态、进度、检查点摘要、错误、重试次数、关联记录与云端结果。
- `POST /api/tasks/preflight`、`POST /api/tasks/batch`：`{media_ids, options:{segment_s,adaptive,change_threshold,dense_interval_s,dense_window_s},detect_events}`。逐条核验并冻结配置，异常项跳过，事件任务保存依赖关系。
- `POST /api/tasks/{id}/cancel|resume|retry`：JSON `{}`；云端重试必须 `{approved:true}` 并先读取有效预览。运行中的已发送请求无法撤回。
- `GET /api/cloud/config`、`PUT /api/cloud/config`：配置读取/保存；PUT `{config,api_key?}`，省略密钥保留、空串移除。密钥只进入 Windows Credential Manager，响应仅返回存在状态。
- `GET /api/cloud/candidates?limit=100`：重要事件优先的候选列表。
- `POST /api/cloud/preview`：`{event_ids}`，本地生成包含确切 JPEG 与提示词、事件信息、目标服务的预览，无外部调用。
- `GET /api/cloud/preview/{draft_id}`：重试前展示原发送内容，来源或服务配置变化则拒绝。
- `POST /api/cloud/submit`：`{draft_id,approved:true}`，进入独立云端队列；未配置/预算不足等待，不影响本地分析。
- `GET /api/media/{id}/proxy/preview`：已完成首段代理，支持 HTTP Range，最多前 30 秒；仍需令牌。
- 原 `GET /api/media/{id}/analysis/runs/{run}/frames` 新增可选 `start_s,end_s,limit`（limit 1–5000）。时间窗口首点借助前一真实采样计算速率，不伪造边界导数。兼容旧调用，不传 limit 时保留完整结果。

任务状态包括 queued、blocked（等待依赖）、running、cancelling、cancelled、completed、failed、interrupted、waiting、skipped。事件检测重试创建新的检测记录，原候选与人工复核不覆盖。分析续跑必须匹配文件身份与算法版本。
