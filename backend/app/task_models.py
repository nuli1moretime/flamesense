"""Compatibility imports for task request models."""

# 兼容旧导入路径；任务模型的定义集中维护在 tasks.models。
from .tasks.models import BatchRequest, CloudConfigRequest, CloudPreviewRequest, CloudSettings, CloudSubmitRequest, ProcessingOptions

__all__ = ["BatchRequest", "CloudConfigRequest", "CloudPreviewRequest", "CloudSettings", "CloudSubmitRequest", "ProcessingOptions"]
