# 批量任务启动前逐项检查素材、来源快照、已保存配置和模型状态。
from ..errors import AppError, conflict
from ..project_store import ProjectContext
from .models import BatchRequest


def preflight(ctx: ProjectContext, request: BatchRequest) -> list[dict]:
    from ..analysis.config import config_payload, validate_config
    from ..video.source import source_identity
    from ..media import MediaService
    from ..vision.config import AnalysisConfig
    output = []
    for media_id in dict.fromkeys(request.media_ids):
        item = {"media_id": media_id, "ready": False, "warnings": []}
        try:
            row = MediaService(ctx).get_row(media_id)
            item["name"] = row["display_name"]
            payload = config_payload(ctx, media_id)
            if not payload["saved"] or not payload["source_matches"]:
                raise conflict("请先在分析页检查并保存当前视频的轴线、ROI 和标定")
            config = AnalysisConfig.model_validate(payload["config"])
            validate_config(row, config)
            item["source"] = source_identity(row)
            item["config"] = config.model_dump()
            model = payload["model"]
            item["algorithm_version"] = model["version"]
            label = model.get("label") or ("SAM 3" if model["mode"] == "sam3_flame" else "OpenCV 基线")
            if model["mode"] == "sam3_flame" and not model.get("fixed_parameters") and model.get("device") in ("cpu", "cuda"):
                label += " " + model["device"].upper()
            item["algorithm_label"] = label
            if config.calibration is None:
                item["warnings"].append("未标定，将保留 px 单位")
            item["warnings"].append("识别结果需人工复核")
            item["ready"] = True
        except (AppError, OSError, ValueError) as exc:
            item["error"] = exc.message if isinstance(exc, AppError) else "文件或配置不可用"
        output.append(item)
    return output
