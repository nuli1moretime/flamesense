"""统一模型资源目录与可迁移配置；应用设置和项目数据不随资源清理。

大型资源的根目录由一个小型配置文件指向，读取时才解析，避免迁移后
仍使用模块导入时缓存的路径。测试/独立运行可通过环境变量完全隔离。
"""
import json
import os
from pathlib import Path
import uuid

from .config import USER_HOME
from .errors import AppError

SETTINGS = USER_HOME / "resources.json"
MARKER = ".flamesense-resources"


def read_settings():
    if not SETTINGS.exists():
        return {}
    try:
        value = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (OSError, ValueError) as exc:
        raise AppError(409, "资源目录配置损坏，请在存储设置中检查", "resource_config_invalid") from exc


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def resource_root():
    override = os.environ.get("FLAMESENSE_RESOURCE_DIR")
    if override:
        return Path(override).resolve()
    configured = read_settings().get("root")
    if configured:
        return Path(configured).resolve()
    # 显式 HOME 常用于测试和便携实例，所有大型文件也必须留在这个隔离目录。
    if os.environ.get("FLAMESENSE_HOME") and (os.environ.get("FLAMESENSE_SHELL") != "electron" or os.environ.get("FLAMESENSE_DESKTOP_DATA")):
        return USER_HOME / "resources"
    return Path(os.environ.get("LOCALAPPDATA", USER_HOME)) / "FlameSense/resources"


def owned_root(root):
    return (root / MARKER).is_file()


def initialize_root(root):
    root = root.resolve()
    if root == root.parent or root == Path.home().resolve() or root == USER_HOME.resolve():
        raise AppError(422, "请选择独立的模型资源文件夹", "unsafe_resource_root")
    if (root / "project.fireproj").exists() or (root / "project.db").exists():
        raise AppError(422, "实验项目不能作为模型资源目录", "unsafe_resource_root")
    if root.exists() and not owned_root(root) and any(root.iterdir()):
        raise AppError(409, "目标文件夹非空，请选择空文件夹或已有的 FlameSense 资源目录", "resource_root_not_empty")
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text("FlameSense resources v1\n", encoding="ascii")
    for name in ("models", "envs", "downloads", "cache", "tools", "python"):
        safe_child(root,name).mkdir(exist_ok=True)
    return root


def safe_child(root, relative):
    """所有来自清单的路径都要限定在根目录内，拒绝绝对路径与目录穿越。"""
    if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative:
        raise ValueError("资源文件路径无效")
    p = Path(relative)
    if not p.parts or p.is_absolute() or ".." in p.parts:
        raise ValueError("资源文件路径越界")
    if any(part.endswith((".", " ")) for part in p.parts):
        raise ValueError("资源文件路径无效")
    target = (root / p).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("资源文件路径越界")
    return target


def managed_model(algorithm, root=None):
    """只有已经完成验证并发布的模型记录可以被分析服务使用。"""
    root = root or resource_root()
    pointer = root / "models" / algorithm / "current.json"
    if not pointer.is_file():
        return None
    try:
        record = json.loads(pointer.read_text(encoding="utf-8"))
        directory = safe_child(root, record["directory"])
        python = safe_child(root, record["python"])
        if python.is_file() and directory.is_dir():
            return directory, python
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None
