# 文件职责：定义批处理、长视频参数、云端设置与确认请求的约束。
"""Frozen task settings, separate from pixel geometry and algorithm revisions."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class ProcessingOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    segment_s: float = Field(default=30, ge=.1, le=600)
    adaptive: bool = False
    change_threshold: float = Field(default=12, ge=1, le=255)
    dense_interval_s: float = Field(default=.04, ge=.04, le=1)
    dense_window_s: float = Field(default=1, ge=.1, le=10)


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    media_ids: list[str] = Field(min_length=1, max_length=500)
    options: ProcessingOptions = Field(default_factory=ProcessingOptions)
    detect_events: bool = True


class CloudSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["personal", "laboratory"] = "personal"
    endpoint: str = Field(default="", max_length=2000)
    model: str = Field(default="", max_length=200)
    max_calls: int = Field(default=10, ge=0, le=10000)
    max_images: int = Field(default=6, ge=1, le=30)
    max_output_tokens: int = Field(default=800, ge=64, le=4000)
    # Budget is an explicit user-set upper bound per request, not a billing estimate.
    budget: float = Field(default=0, ge=0, le=100000)
    reserve_per_call: float = Field(default=0, ge=0, le=10000)


class CloudConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config: CloudSettings
    api_key: str | None = Field(default=None, max_length=4096)


class CloudPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_ids: list[str] = Field(min_length=1, max_length=30)


class CloudSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_id: str
    approved: Literal[True]
