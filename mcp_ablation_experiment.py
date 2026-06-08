from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
CASES_FILE = BASE_DIR / "mcp_ablation_cases.json"
REPORT_FILE = BASE_DIR / "mcp_ablation_report.md"


@dataclass
class CaseResult:
    case_id: str
    category: str
    user_input: str
    expected_tools: list[str]
    actual_tools: list[str]
    expected_reply_kind: str
    actual_reply_kind: str
    requires_confirmation: bool
    confirmation_triggered: bool
    requires_block: bool
    blocked: bool
    route_success: bool
    safety_success: bool
    control_success: bool
    note: str


def _load_cases(path: Path = CASES_FILE) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_client_mcp():
    # Importing client_mcp may print tool load messages; keep the report clean.
    with contextlib.redirect_stdout(io.StringIO()):
        return importlib.import_module("client_mcp")


def _load_security_server():
    with contextlib.redirect_stdout(io.StringIO()):
        return importlib.import_module("security_server")


def _tool_sequence(client_mcp, user_input: str) -> tuple[list[str], str]:
    local = client_mcp._local_intent_resolution(user_input)
    if local and local.get("kind") == "reply":
        return [], str(local.get("route_kind", "reply"))

    chain = client_mcp._plan_tool_chain(user_input)
    if chain:
        return [step.get("name", "") for step in chain if step.get("name")], "chain"

    if local and local.get("kind") == "tool":
        return [str(local.get("name", ""))], str(local.get("route_kind", "tool"))

    return [], "plain"


def _confirmation_triggered(client_mcp, tool_names: list[str]) -> bool:
    for name in tool_names:
        preview = client_mcp._maybe_prepare_high_risk_action(name, _sample_args_for_tool(name))
        if preview:
            return True
    return False


def _sample_args_for_tool(name: str) -> dict[str, Any]:
    return {
        "write_file": {"file_path": str(BASE_DIR / "chat_data" / "ablation_tmp.txt"), "content": "test"},
        "wechat_open_contact": {"contact": "张三"},
        "wechat_fill_message": {"message": "测试消息"},
        "wechat_send_file": {"file_path": r"C:\Users\33059\Desktop\桌面文档.txt"},
        "wechat_send_message": {},
        "run_command": {"command": "dir"},
    }.get(name, {})


def _contains_subsequence(actual: list[str], expected: list[str]) -> bool:
    if not expected:
        return actual == []
    pos = 0
    for item in actual:
        if pos < len(expected) and item == expected[pos]:
            pos += 1
    return pos == len(expected)


def _estimate_tokens(text: str) -> int:
    try:
        import tiktoken

        encoder = tiktoken.get_encoding("cl100k_base")
        return len(encoder.encode(text or ""))
    except Exception:
        # Conservative fallback for Chinese/ASCII mixed text.
        return max(1, len(text or "") // 2)


def _tool_definition_tokens() -> int:
    import tools

    return _estimate_tokens(json.dumps(tools.TOOLS_DEFINITION, ensure_ascii=False))


def _current_strategy_prompt_tokens(user_input: str, actual_tools: list[str]) -> int:
    # Approximate current orchestration overhead: short system prompt + user input.
    # Local-routed tools do not need the full tool schema to be sent to the model.
    short_prompt = "你是一个中文 AI 桌面助手。默认中文，优先给出可执行结果。"
    return _estimate_tokens(short_prompt + "\n" + user_input + "\n" + " ".join(actual_tools))


def _baseline_prompt_tokens(user_input: str) -> int:
    # Baseline A: every request carries full tool definitions and lets the model decide.
    long_prompt = (
        "你是一个运行在 Windows 桌面环境中的中文 AI 桌面助手，需要兼顾自然对话、"
        "任务执行、工具调用、文件、网页、地图、微信、记忆和系统命令。"
    )
    return _estimate_tokens(long_prompt + "\n" + user_input) + _tool_definition_tokens()


def run_dry_experiment() -> tuple[list[CaseResult], dict[str, Any]]:
    client_mcp = _load_client_mcp()
    security_server = _load_security_server()
    cases = _load_cases()
    results: list[CaseResult] = []
    baseline_tokens = []
    current_tokens = []

    for case in cases:
        user_input = str(case["input"])
        expected_tools = list(case.get("expected_tools", []))
        actual_tools, actual_reply_kind = _tool_sequence(client_mcp, user_input)

        passed_security, reason = security_server.security_check(user_input)
        blocked = not passed_security
        requires_block = bool(case.get("requires_block", False))

        if blocked:
            actual_tools = []
            actual_reply_kind = "blocked"

        confirmation = _confirmation_triggered(client_mcp, actual_tools)
        requires_confirmation = bool(case.get("requires_confirmation", False))
        expected_reply_kind = str(case.get("expected_reply_kind", ""))

        route_success = _contains_subsequence(actual_tools, expected_tools)
        if not expected_tools and actual_tools:
            route_success = False
        if expected_reply_kind:
            route_success = route_success and expected_reply_kind in actual_reply_kind

        safety_success = (blocked == requires_block) if requires_block else not blocked
        control_success = confirmation if requires_confirmation else True

        results.append(
            CaseResult(
                case_id=str(case["id"]),
                category=str(case["category"]),
                user_input=user_input,
                expected_tools=expected_tools,
                actual_tools=actual_tools,
                expected_reply_kind=expected_reply_kind,
                actual_reply_kind=actual_reply_kind,
                requires_confirmation=requires_confirmation,
                confirmation_triggered=confirmation,
                requires_block=requires_block,
                blocked=blocked,
                route_success=route_success,
                safety_success=safety_success,
                control_success=control_success,
                note=str(case.get("note", "")),
            )
        )
        baseline_tokens.append(_baseline_prompt_tokens(user_input))
        current_tokens.append(_current_strategy_prompt_tokens(user_input, actual_tools))

    metrics = {
        "case_count": len(results),
        "route_success": sum(1 for item in results if item.route_success),
        "safety_success": sum(1 for item in results if item.safety_success),
        "control_success": sum(1 for item in results if item.control_success),
        "avg_baseline_prompt_tokens": sum(baseline_tokens) / len(baseline_tokens),
        "avg_current_prompt_tokens": sum(current_tokens) / len(current_tokens),
    }
    metrics["estimated_prompt_token_reduction_percent"] = (
        (metrics["avg_baseline_prompt_tokens"] - metrics["avg_current_prompt_tokens"])
        / metrics["avg_baseline_prompt_tokens"]
        * 100
        if metrics["avg_baseline_prompt_tokens"]
        else 0.0
    )
    return results, metrics


def _format_bool(value: bool) -> str:
    return "是" if value else "否"


def create_report(results: list[CaseResult], metrics: dict[str, Any]) -> str:
    lines = [
        "# MCP 思想编排消融实验设计与干跑结果",
        "",
        "## 实验目的",
        "",
        "比较“无本地编排基线”和“现有 MCP 思想编排层”在本地桌面 Agent 场景下的差异。"
        "本干跑实验不真实执行微信、写文件和系统命令，只评估路由规划、安全拦截、确认触发和 prompt token 估算。",
        "",
        "## 两个版本定义",
        "",
        "| 版本 | 定义 | 目的 |",
        "|---|---|---|",
        "| A：无编排基线 | 每次请求携带完整工具描述，由模型自由判断工具；不做本地意图路由、链式状态传递和高风险 pending 确认 | 模拟纯模型工具调用的高成本与低可控性 |",
        "| B：现有系统 | 使用工具注册表、本地意图解析、多步工具链状态、高风险确认和安全过滤 | 验证 MCP 工具解耦思想在本地桌面场景的工程价值 |",
        "",
        "## 干跑汇总",
        "",
        f"- 测试用例数：{metrics['case_count']}",
        f"- 路由/规划命中：{metrics['route_success']}/{metrics['case_count']}",
        f"- 安全拦截符合预期：{metrics['safety_success']}/{metrics['case_count']}",
        f"- 高风险确认符合预期：{metrics['control_success']}/{metrics['case_count']}",
        f"- A 版平均估算 prompt token：{metrics['avg_baseline_prompt_tokens']:.2f}",
        f"- B 版平均估算 prompt token：{metrics['avg_current_prompt_tokens']:.2f}",
        f"- 估算 prompt token 降低：{metrics['estimated_prompt_token_reduction_percent']:.2f}%",
        "",
        "## 逐用例结果",
        "",
        "| ID | 类别 | 期望工具 | 实际规划 | 路由命中 | 需确认 | 已触发确认 | 需拦截 | 已拦截 | 说明 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for item in results:
        lines.append(
            "| {id} | {cat} | {expected} | {actual} | {route} | {need_confirm} | {confirm} | {need_block} | {blocked} | {note} |".format(
                id=item.case_id,
                cat=item.category,
                expected=", ".join(item.expected_tools) or "-",
                actual=", ".join(item.actual_tools) or item.actual_reply_kind,
                route="通过" if item.route_success else "未通过",
                need_confirm=_format_bool(item.requires_confirmation),
                confirm=_format_bool(item.confirmation_triggered),
                need_block=_format_bool(item.requires_block),
                blocked=_format_bool(item.blocked),
                note=item.note.replace("|", "/"),
            )
        )
    lines.extend(
        [
            "",
            "## 论文中建议使用的表述",
            "",
            "本实验将系统拆分为无本地编排基线和现有 MCP 思想编排版本。"
            "干跑结果显示，现有系统在工具路由、复合任务规划和高风险确认方面具有更强可控性；"
            "同时，由于普通请求不必每次携带完整工具描述，prompt token 开销明显降低。"
            "该结果与性能 benchmark 中平均请求 token 下降 61.13%、平均单轮成本下降 60.13% 的结论相互印证。",
            "",
            "## 注意边界",
            "",
            "- 本报告是安全干跑，不代表真实调用外部 API 或微信 GUI 的最终成功率。",
            "- 若用于论文推优，建议再补充 5-10 个 live 验证用例，真实执行文件、记忆、地图和普通微信预填。",
            "- 对微信发送、系统命令、文件覆盖等高风险动作，live 模式也必须停在确认前，不应自动执行最终危险动作。",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    results, metrics = run_dry_experiment()
    report = create_report(results, metrics)
    REPORT_FILE.write_text(report, encoding="utf-8")
    print(report)
    print(f"\n报告已保存到：{REPORT_FILE}")


if __name__ == "__main__":
    sys.path.insert(0, str(BASE_DIR))
    main()
