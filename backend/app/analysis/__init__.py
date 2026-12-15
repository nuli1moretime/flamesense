"""Public analysis entry points used by API routes, tasks and tooling."""

# 分析子包的公共门面，集中重导出路由、任务和工具共用的分析操作。
from ..json_utils import dumps
from ..runtime.worker_slot import worker_slot as _worker_slot
from ..video.frame_reader import frame_at_time, read_frame
from ..video.source import source_identity, source_matches
from .config import config_payload, save_config, save_sam3_prompt, validate_config
from .manager import AnalysisManager, analysis_manager, assert_media_idle, shutdown_analysis
from .preview import preview, suggest

__all__ = [
    "AnalysisManager",
    "analysis_manager",
    "assert_media_idle",
    "config_payload",
    "dumps",
    "frame_at_time",
    "preview",
    "read_frame",
    "save_config",
    "save_sam3_prompt",
    "shutdown_analysis",
    "source_identity",
    "source_matches",
    "suggest",
    "validate_config",
]
