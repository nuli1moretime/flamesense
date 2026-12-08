# 文件职责：定义项目、素材、分组和系统接口的校验模型，作为前后端交换数据的契约。
"""Pydantic request/response models shared by the local API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ProjectSummary(BaseModel):
    id: str
    name: str
    description: str
    root_path: str
    created_at: str
    updated_at: str
    schema_version: int
    media_count: int = 0
    group_count: int = 0
    db_path: str = ""
    manifest_path: str = ""
    logo_color: str = "#ff6b35"


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    path: str = Field(min_length=1)
    description: str = ""


class OpenProjectRequest(BaseModel):
    path: str = Field(min_length=1)


class UpdateProjectRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None


class RecentProject(BaseModel):
    id: str
    name: str
    path: str
    opened_at: str
    exists: bool


class ConditionOut(BaseModel):
    id: str
    group_id: str
    name: str
    description: str
    params_json: str = "{}"
    sort_order: int = 0
    media_count: int = 0


class GroupOut(BaseModel):
    id: str
    name: str
    description: str
    sort_order: int = 0
    conditions: list[ConditionOut] = []
    media_count: int = 0


class GroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


class GroupUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    sort_order: int | None = None


class ConditionCreate(BaseModel):
    group_id: str
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    params_json: str = "{}"


class ConditionUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    params_json: str | None = None
    sort_order: int | None = None


class MediaOut(BaseModel):
    id: str
    display_name: str
    file_path: str
    file_name: str
    size_bytes: int
    duration_s: float | None
    fps: float | None
    width: int | None
    height: int | None
    frame_count: int | None
    codec: str | None
    container: str | None
    status: Literal["online", "missing", "unreadable"]
    probe_error: str | None = None
    group_id: str | None = None
    condition_id: str | None = None
    imported_at: str
    updated_at: str
    file_exists: bool = True


class MediaUpdate(BaseModel):
    display_name: str | None = None
    group_id: str | None = None
    condition_id: str | None = None
    clear_group: bool = False
    clear_condition: bool = False


class MediaBatchAssignment(BaseModel):
    media_ids: list[str] = Field(min_length=1, max_length=500)
    group_id: str | None
    condition_id: str | None = None


class MediaBatchRemoval(BaseModel):
    media_ids: list[str] = Field(min_length=1, max_length=500)
    confirmed: Literal[True]


class ImportRequest(BaseModel):
    paths: list[str] = Field(min_length=1)
    group_id: str | None = None
    condition_id: str | None = None
    copy_into_project: bool = False


class ImportItemResult(BaseModel):
    path: str
    ok: bool
    media: MediaOut | None = None
    error: str | None = None
    duplicate: bool = False


class ImportResponse(BaseModel):
    imported: int
    failed: int
    duplicates: int
    items: list[ImportItemResult]


class RelinkRequest(BaseModel):
    path: str


class PickFolderRequest(BaseModel):
    title: str = "选择文件夹"
    initial: str | None = None


class PickFilesRequest(BaseModel):
    title: str = "选择视频文件"
    initial: str | None = None
    multiple: bool = True
    kind: Literal["video", "archive"] = "video"


class PickResult(BaseModel):
    paths: list[str]
    cancelled: bool = False


class HealthResponse(BaseModel):
    status: str
    app: str
    version: str
    project_open: bool
    python: str
    opencv: str | None
    platform: str
    uptime_s: float
    token_required: bool = True


class SystemInfo(BaseModel):
    app_version: str
    repo_root: str
    runtime_dir: str
    user_home: str
    platform: str
    python_version: str
    opencv_version: str | None
    ffmpeg_available: bool
    dialogs_available: bool
    frontend_built: bool
    electron_available: bool
    electron_note: str


class ValidationIssue(BaseModel):
    level: Literal["info", "warning", "error"]
    code: str
    message: str
    media_id: str | None = None
    path: str | None = None


class ValidationReport(BaseModel):
    ok: bool
    project_id: str | None
    media_total: int
    media_missing: int
    issues: list[ValidationIssue]
    checked_at: str


class TaskOut(BaseModel):
    id: str
    task_type: str
    status: str
    progress: float
    current_stage: str
    error_message: str | None = None
    created_at: str


class ApiError(BaseModel):
    detail: str
    code: str | None = None
    extra: dict[str, Any] | None = None
