"""Project task queue entry points."""

# 对外暴露项目级任务管理器和任务记录创建入口。
from .manager import TaskManager, manager, shutdown_tasks
from .records import record

__all__ = ["TaskManager", "manager", "record", "shutdown_tasks"]
