# 文件职责：定义可在 HTTP 边界转换的业务错误。错误代码供调用方区分处理方式。
"""Typed application errors surfaced to the front end as {detail, code}."""

from __future__ import annotations

from typing import Any


# 业务层以状态码、可读消息和稳定错误代码描述失败。HTTP 边界负责序列化。
class AppError(Exception):
    def __init__(
        self,
        status_code: int,
        message: str,
        code: str = "app_error",
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.code = code
        self.extra = extra or {}


def bad_request(message: str, code: str = "bad_request") -> AppError:
    return AppError(400, message, code)


def not_found(message: str, code: str = "not_found") -> AppError:
    return AppError(404, message, code)


def conflict(message: str, code: str = "conflict") -> AppError:
    return AppError(409, message, code)


def no_project() -> AppError:
    return AppError(409, "尚未打开项目", "no_project")
