# 文件职责：从当前项目状态构建路由依赖，确保素材操作绑定正确的数据库。
"""Shared FastAPI dependencies."""

from __future__ import annotations

from ..media import MediaService
from ..project_store import ProjectContext
from ..state import store


def current_project() -> ProjectContext:
    return store.current()


def media_service() -> MediaService:
    return MediaService(store.current())
