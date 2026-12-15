"""Shared execution lock for local vision workloads."""

# 本地视觉任务共用一个工作槽，避免分析、预览和事件检测同时占用重型资源。
from threading import Lock

worker_slot = Lock()
