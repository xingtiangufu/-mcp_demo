import json
import os
import sys
import tempfile
import types
from unittest import mock

sys.modules.setdefault("dotenv", types.SimpleNamespace(load_dotenv=lambda *args, **kwargs: None))
sys.modules.setdefault("openai", types.SimpleNamespace(OpenAI=object))
sys.modules.setdefault("emotion_mic", types.SimpleNamespace(read_current_emotion=lambda *args, **kwargs: "neutral"))

import client_mcp


def _assert(condition, message):
    if not condition:
        raise AssertionError(message)


def test_memory_to_write_file():
    chain_state = {"memory": {}, "step_outputs": {}}
    mem_result = {
        "raw_text": "摘要: 用户喜欢乌龙茶\nID: abc123",
        "structured_data": {"summary": "用户喜欢乌龙茶", "memory_ids": ["abc123"]},
        "ok": True,
    }
    client_mcp._update_tool_chain_state({"name": "memory_search"}, mem_result, chain_state)
    with tempfile.TemporaryDirectory() as tmp:
        step = {
            "name": "write_file",
            "segment": "整理成文档并写入文件",
            "args": {"file_path": os.path.join(tmp, "memory.txt"), "content": ""},
            "source_step": "memory_search",
        }
        args = client_mcp._resolve_tool_chain_args(step, chain_state)
        _assert("【标题】" in args["content"], "memory->write_file should use document template")


def test_memory_to_wechat_fill():
    chain_state = {"memory": {}, "step_outputs": {}}
    mem_result = {
        "raw_text": "摘要: 用户喜欢乌龙茶\nID: abc123",
        "structured_data": {"summary": "用户喜欢乌龙茶", "memory_ids": ["abc123"]},
        "ok": True,
    }
    client_mcp._update_tool_chain_state({"name": "memory_search"}, mem_result, chain_state)
    step = {
        "name": "wechat_fill_message",
        "segment": "整理成文档，再发给张三",
        "args": {"message": ""},
        "source_step": "memory_search",
    }
    args = client_mcp._resolve_tool_chain_args(step, chain_state)
    _assert("【标题】" in args["message"], "memory->wechat_fill_message should use document template")


def test_amap_to_write_file():
    chain_state = {"memory": {}, "step_outputs": {}}
    amap_result = {
        "raw_text": "出行方式：驾车\n起点：天安门\n终点：北邮\n距离：12.3公里\n预计耗时：35分钟",
        "structured_data": {
            "origin": "天安门",
            "destination": "北邮",
            "distance": "12.3公里",
            "duration": "35分钟",
            "mode": "驾车",
        },
        "ok": True,
    }
    client_mcp._update_tool_chain_state({"name": "amap_route_plan"}, amap_result, chain_state)
    with tempfile.TemporaryDirectory() as tmp:
        step = {
            "name": "write_file",
            "segment": "整理成文档",
            "args": {"file_path": os.path.join(tmp, "route.txt"), "content": ""},
            "source_step": "amap_route_plan",
        }
        args = client_mcp._resolve_tool_chain_args(step, chain_state)
        _assert("北邮" in args["content"], "amap->write_file should include destination")


def test_missing_memory_fallback():
    reply = client_mcp._random_emotional_reply("memory_empty")
    _assert(isinstance(reply, str) and len(reply) > 0, "memory empty fallback should return text")


def test_chain_plans_wechat_contact():
    steps = client_mcp._plan_tool_chain("看看我之前喜欢什么饮料，整理成文档，再发给张三")
    names = [step["name"] for step in steps]
    _assert("wechat_open_contact" in names, "chain should include wechat_open_contact")
    _assert("wechat_fill_message" in names or "wechat_send_file" in names, "chain should include a wechat delivery step")


def test_memory_question_prefers_search():
    resolved = client_mcp._local_intent_resolution("我喜欢什么饮料")
    _assert(resolved is not None, "memory question should resolve")
    _assert(resolved["name"] == "memory_search", "memory question should prefer memory_search over memory_save")


def test_memory_save_trailing_marker():
    resolved = client_mcp._local_intent_resolution("我喜欢乌龙茶，帮我记住")
    _assert(resolved is not None, "trailing memory save marker should resolve")
    _assert(resolved["name"] == "memory_save", "trailing memory save marker should call memory_save")
    _assert(resolved["args"]["content"] == "用户喜欢乌龙茶", "trailing memory marker should preserve leading content")


def test_file_list_current_directory():
    resolved = client_mcp._local_intent_resolution("列出当前目录文件")
    _assert(resolved is not None, "list current directory should resolve")
    _assert(resolved["name"] == "list_files", "list current directory should call list_files")
    _assert(resolved["args"]["directory"] == ".", "list current directory should use current directory")


def test_file_read_markdown():
    resolved = client_mcp._local_intent_resolution("读取 README.md")
    _assert(resolved is not None, "read markdown should resolve")
    _assert(resolved["name"] == "read_file", "read markdown should call read_file")
    _assert(resolved["args"]["file_path"] == "README.md", "read markdown should preserve filename")


def test_direct_wechat_prefill_chain():
    steps = client_mcp._plan_tool_chain("发给张三：今晚8点开会")
    names = [step["name"] for step in steps]
    _assert(names == ["wechat_open_contact", "wechat_fill_message"], "direct wechat message should build open+fill chain")
    _assert(steps[1]["args"]["message"] == "今晚8点开会", "direct wechat message should preserve message text")


def test_direct_wechat_file_chain():
    steps = client_mcp._plan_tool_chain(r"发给黑暗的夜 发送文件：C:\Users\33059\Desktop\桌面文档.txt")
    names = [step["name"] for step in steps]
    _assert(names == ["wechat_open_contact", "wechat_send_file"], "direct file send should build open+send-file chain")
    _assert(steps[1]["args"]["file_path"].endswith("桌面文档.txt"), "direct file send should preserve file path")


def test_web_search_browser_fallback():
    from tools import web_tools

    with mock.patch.object(web_tools, "_search_results", return_value=[]), mock.patch.object(web_tools.webbrowser, "open", return_value=True):
        text = web_tools.web_search("Python 最新版本")
    _assert("已为你打开浏览器搜索结果页" in text or "手动访问" in text, "web_search should fall back to browser search page")


if __name__ == "__main__":
    tests = [
        test_memory_to_write_file,
        test_memory_to_wechat_fill,
        test_amap_to_write_file,
        test_missing_memory_fallback,
        test_chain_plans_wechat_contact,
        test_memory_question_prefers_search,
        test_memory_save_trailing_marker,
        test_file_list_current_directory,
        test_file_read_markdown,
        test_direct_wechat_prefill_chain,
        test_direct_wechat_file_chain,
        test_web_search_browser_fallback,
    ]
    results = []
    for test in tests:
        test()
        results.append({"test": test.__name__, "status": "passed"})
    print(json.dumps(results, ensure_ascii=False, indent=2))
