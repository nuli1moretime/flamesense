# 文件职责：组织当前项目存储与代理管理器，提供应用关闭时的资源清理入口。
"""进程级单例。集中管理当前项目存储和各项目的代理转码管理器。"""

from __future__ import annotations

from threading import RLock

from .project_store import ProjectContext, ProjectStore
from .proxy import ProxyManager

store = ProjectStore()

# One proxy manager per project root; transcodes survive UI navigation but not
# a backend restart (a finished proxy is rediscovered from disk).
_proxy_managers: dict[str, ProxyManager] = {}
_proxy_lock = RLock()


# 按项目目录获取代理管理器，同一项目的状态查询、启动和移除共用一份任务状态。
def proxy_manager(ctx: ProjectContext) -> ProxyManager:
    key = str(ctx.root)
    # MODIFY: Reopening the same project must not lose its active writer.
    with _proxy_lock:
        manager = _proxy_managers.get(key)
        if manager is None:
            manager = ProxyManager(ctx)
            _proxy_managers[key] = manager
        return manager



def shutdown_proxies():
    with _proxy_lock:
        managers = list(_proxy_managers.values())
        _proxy_managers.clear()
    for manager in managers:
        for job in list(manager.jobs.values()):
            job.cancelled.set()
    for manager in managers:
        for job in list(manager.jobs.values()):
            if job.thread:
                job.thread.join(timeout=7)
