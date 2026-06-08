import importlib
import json
import os
from functools import wraps


_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")


def _load_config() -> dict:
    with open(_CONFIG_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def _is_module_enabled(config_key: str) -> bool:
    try:
        config = _load_config()
        return bool(config.get("tools", {}).get("enabled", {}).get(config_key, False))
    except Exception:
        return False


def _guard_tool(fn, config_key: str, tool_name: str):
    @wraps(fn)
    def _wrapped(*args, **kwargs):
        if not _is_module_enabled(config_key):
            return f"工具未启用: {tool_name}"
        return fn(*args, **kwargs)
    return _wrapped


AVAILABLE_TOOLS: dict = {}
TOOLS_DEFINITION: list = []
TOOL_LABELS: dict = {}
TOOL_TO_MODULE: dict = {}

_MODULE_MAP = {
    "file_tools": "file_tools",
    "system_tools": "system_tools",
    "web_tools": "web_tools",
    "amap_tools": "amap_tools",
    "browser_tools": "browser_tools",
    "wechat_tools": "wechat_tools",
    "memory_tools": "memory_tools",
}

for module_file, config_key in _MODULE_MAP.items():
    try:
        mod = importlib.import_module(f"tools.{module_file}")
        module_tools = getattr(mod, "AVAILABLE_TOOLS", {})
        for tool_name, tool_fn in module_tools.items():
            AVAILABLE_TOOLS[tool_name] = _guard_tool(tool_fn, config_key, tool_name)
            TOOL_TO_MODULE[tool_name] = config_key
        if hasattr(mod, "TOOLS_DEFINITION"):
            TOOLS_DEFINITION.extend(mod.TOOLS_DEFINITION)
        if hasattr(mod, "TOOL_LABELS"):
            TOOL_LABELS.update(mod.TOOL_LABELS)
    except Exception as exc:
        print(f"[tools] 加载 {module_file} 失败: {exc}")
