# 文件职责：管理外部服务配置、发送草稿、额度和请求执行。凭据由 credentials 单独保存。
"""Opt-in, previewed image semantics via an OpenAI-compatible HTTPS endpoint.

Cloud descriptions are separate evidence annotations, never measurements or
review decisions. Request errors never include provider bodies or secrets.
"""
from __future__ import annotations
import base64
from decimal import Decimal
import hashlib
import json
import uuid
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
import cv2
from . import credentials
from .json_utils import dumps
from .video.frame_reader import read_frame
from .video.source import source_matches
from .db import now_iso
from .errors import bad_request, conflict, not_found
from .media import MediaService
from .tasks.models import CloudSettings, CloudConfigRequest

PROMPT = "请用中文描述这些燃烧实验候选事件证据。每张图含事件编号与原视频时间。区分观察与推断，说明遮挡和不确定性。不得推算像素或物理测量，不得替代人工确认。"


def validate_endpoint(value):
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise bad_request("云端服务地址无法解析") from exc
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise bad_request("服务地址须为不含凭据、查询串的完整 HTTPS chat/completions 地址")
    return value.rstrip("/")


def settings(ctx):
    row = ctx.db.query_one("SELECT config_json FROM cloud_settings WHERE id=1")
    return CloudSettings.model_validate_json(row["config_json"]) if row else CloudSettings()


def public_settings(ctx):
    config = settings(ctx)
    configured = bool(config.endpoint and config.model)
    has_key = bool(credentials.read_key(credentials.target(ctx, config.endpoint, config.mode))) if configured else False
    attempts = ctx.db.scalar("SELECT COALESCE(SUM(json_extract(payload_json,'$.attempts')),0) FROM tasks WHERE task_type='cloud'") or 0
    # Retries reserve again, including uncertain network failures.
    reservations = ctx.db.scalar("SELECT COALESCE(SUM(json_extract(payload_json,'$.reserved')),0) FROM tasks WHERE task_type='cloud'") or 0
    return {"config": config.model_dump(), "has_key": has_key, "calls_used": attempts,
            "reserved": reservations, "protocol": "OpenAI-compatible chat/completions，发送预览中的 JPEG 证据帧"}


# 保存项目的服务配置，API 密钥单独交给 Windows 凭据接口，公开配置只返回是否有密钥。
def configure(ctx, request: CloudConfigRequest):
    config = request.config
    if config.endpoint:
        config.endpoint = validate_endpoint(config.endpoint)
    if request.api_key is not None:
        if not config.endpoint:
            raise bad_request("请先填写服务地址")
        credentials.save_key(credentials.target(ctx, config.endpoint, config.mode), request.api_key.strip())
    ctx.db.execute("INSERT INTO cloud_settings(id,config_json) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET config_json=excluded.config_json", (config.model_dump_json(),))
    return public_settings(ctx)


# 固定待发送的模型、提示和证据帧，供用户确认。
# 此步骤构建草稿，不执行网络请求。
def make_preview(ctx, event_ids):
    config = settings(ctx)
    if not config.endpoint or not config.model:
        raise conflict("请先配置云端服务；本地分析不受影响")
    validate_endpoint(config.endpoint)
    images, events = [], []
    rows = []
    for event_id in dict.fromkeys(event_ids):
        row = ctx.db.query_one("SELECT e.*,m.important FROM events e JOIN event_metadata m ON m.event_id=e.id WHERE e.id=?", (event_id,))
        if not row:
            raise not_found("候选事件不存在")
        rows.append(row)
    # Importance first; explicit IDs remain the only upload candidates.
    rows.sort(key=lambda row: (-row["important"], row["ai_start_s"]))
    if len(rows) > config.max_images:
        raise bad_request("所选事件数超过最大图片数，请减少选择或调整上限")
    evidence = [json.loads(row["evidence_json"]) for row in rows]
    indexes = [0] * len(rows)
    # Round robin gives every selected event one frame before adding context.
    while len(images) < config.max_images and any(indexes[i] < len(items) for i, items in enumerate(evidence)):
        for i, items in enumerate(evidence):
            if indexes[i] >= len(items) or len(images) >= config.max_images:
                continue
            item = items[indexes[i]]; indexes[i] += 1
            media = MediaService(ctx).get_row(rows[i]["media_id"])
            if not source_matches(media, item["source"]):
                raise conflict("原视频已变化，请重新分析后再发送")
            image = read_frame(media, item["frame_index"])
            height, width = image.shape[:2]
            if max(width, height) > 768:
                scale = 768/max(width, height)
                image = cv2.resize(image, (max(1, round(width*scale)), max(1, round(height*scale))))
            ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not ok:
                raise bad_request("证据图片编码失败")
            images.append({"event_id": rows[i]["id"], "media_id": media["id"], "frame_index": item["frame_index"], "time_s": item["time_s"],
                           "source": item["source"], "data_url": "data:image/jpeg;base64,"+base64.b64encode(encoded).decode(),
                           "sha256": hashlib.sha256(encoded).hexdigest(), "bytes": len(encoded)})
    if not images:
        raise bad_request("所选事件没有可发送证据")
    for row in rows:
        events.append({"event_id": row["id"], "type": row["ai_type"], "start_s": row["ai_start_s"], "end_s": row["ai_end_s"], "description": row["ai_description"], "important": bool(row["important"])})
    draft_id = str(uuid.uuid4())
    payload = {"endpoint": config.endpoint, "model": config.model, "mode": config.mode,
               "images": images, "events": events, "prompt": PROMPT, "max_output_tokens": config.max_output_tokens}
    ctx.db.execute("INSERT INTO cloud_drafts(id,payload_json,created_at) VALUES(?,?,?)", (draft_id, dumps(payload), now_iso()))
    return preview_public(draft_id, payload)


def preview_public(draft_id, payload):
    # Source filesystem paths are only used locally for provenance, never sent.
    return {"draft_id": draft_id, "endpoint": payload["endpoint"], "model": payload["model"], "mode": payload["mode"],
            "prompt": payload["prompt"], "events": payload["events"], "max_output_tokens": payload["max_output_tokens"],
            "images": [{k: v for k, v in item.items() if k != "source"} for item in payload["images"]]}


# 检查草稿是否仍匹配当前服务与项目数据，避免发送已过时的预览。
def validate_draft(ctx, draft_id):
    row = ctx.db.query_one("SELECT * FROM cloud_drafts WHERE id=?", (draft_id,))
    if not row:
        raise not_found("发送预览不存在")
    payload = json.loads(row["payload_json"])
    config = settings(ctx)
    if any(payload[key] != getattr(config, key) for key in ("endpoint", "model", "mode", "max_output_tokens")) or len(payload["images"]) > config.max_images:
        raise conflict("服务配置已变化，请重新生成发送预览")
    for item in payload["images"]:
        if not source_matches(MediaService(ctx).get_row(item["media_id"]), item["source"]):
            raise conflict("原视频已变化，旧发送预览不可使用")
    return row, payload


# 使用已确认的草稿入队，实际请求由云端任务执行。
def submit(ctx, draft_id):
    from .tasks import manager, record
    queue = manager(ctx)
    with queue.lock:
        row, payload = validate_draft(ctx, draft_id)
        if row["task_id"]:
            raise conflict("该预览已经提交，请在任务中心查看")
        task_id = record(ctx, "cloud", {"draft_id": draft_id, "reserved": 0, "attempts": 0})
        ctx.db.execute("UPDATE cloud_drafts SET task_id=? WHERE id=?", (task_id, draft_id))
    queue.wake("cloud")
    return {"task_id": task_id}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # Never forward a credential to a different destination.


# 向草稿中的目标发送请求。
# 禁止跟随重定向，避免凭据转发到另一接收方。
def send_request(payload, key):
    content = [{"type": "text", "text": payload["prompt"]+"\n"+dumps(payload["events"])}]
    for item in payload["images"]:
        content.extend([{"type": "text", "text": f"event_id={item['event_id']} time_s={item['time_s']} frame_index={item['frame_index']}"},
                        {"type": "image_url", "image_url": {"url": item["data_url"]}}])
    request = Request(payload["endpoint"], data=dumps({"model": payload["model"], "messages": [{"role": "user", "content": content}],
                      "max_tokens": payload["max_output_tokens"]}).encode(), method="POST",
                      headers={"Content-Type": "application/json", **({"Authorization": "Bearer "+key} if key else {})})
    with build_opener(NoRedirect()).open(request, timeout=45) as response:
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("response too large")
        result = json.loads(data)
        text = result["choices"][0]["message"]["content"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError("empty response")
        usage = result.get("usage", {})
        return text[:100000], {k: v for k, v in usage.items() if k in ("prompt_tokens", "completion_tokens", "total_tokens") and isinstance(v, int)}


# 检查调用额度、凭据和任务状态，持久化响应或等待原因。
# 云端结果与本地测量分开保存。
def execute_cloud(queue, task, payload):
    ctx = queue.ctx
    try:
        with queue.lock:
            if queue.get(task["id"])["status"] != "queued" or queue.stop.is_set():
                return
            _, draft = validate_draft(ctx, payload["draft_id"])
            config = settings(ctx)
            key = credentials.read_key(credentials.target(ctx, config.endpoint, config.mode))
            if config.mode == "personal" and not key:
                queue.update(task["id"], "waiting", "等待配置安全凭据")
                return
            info = public_settings(ctx)
            attempts = ctx.db.scalar("SELECT COALESCE(SUM(json_extract(payload_json,'$.attempts')),0) FROM tasks WHERE task_type='cloud'") or 0
            if attempts >= config.max_calls or config.reserve_per_call <= 0 or Decimal(str(info["reserved"]))+Decimal(str(config.reserve_per_call)) > Decimal(str(config.budget)):
                queue.update(task["id"], "waiting", "调用次数或预算不足，等待调整")
                return
            payload["reserved"] += config.reserve_per_call
            payload["attempts"] += 1
            ctx.db.execute("UPDATE tasks SET status='running',current_stage='已确认发送，等待服务返回',started_at=?,payload_json=? WHERE id=?", (now_iso(), dumps(payload), task["id"]))
        text, usage = send_request(draft, key)
        if key:
            text = text.replace(key, "[凭据已隐藏]")
        with ctx.db.connect() as conn:
            conn.execute("INSERT INTO cloud_results(task_id,draft_id,response_text,usage_json,created_at) VALUES(?,?,?,?,?)", (task["id"], payload["draft_id"], text, dumps(usage), now_iso()))
            conn.execute("UPDATE tasks SET status='completed',progress=1,current_stage='语义描述完成，待人工核对',finished_at=? WHERE id=?", (now_iso(), task["id"]))
    except Exception:
        queue.update(task["id"], "failed", "云端请求失败", "配置、网络或服务响应不可用；预算预留不退回，重试前请重新确认发送")
