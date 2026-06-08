import json
import os
import statistics
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

import requests

try:
    import tiktoken
except ImportError:  # pragma: no cover
    tiktoken = None


API_KEY = os.getenv("API_KEY") or os.getenv("ZHIPU_API_KEY") or "YOUR_ZHIPU_API_KEY"
BASE_URL = os.getenv("BASE_URL", "https://open.bigmodel.cn/api/paas/v4")
MODEL_NAME = os.getenv("MODEL_NAME", "glm-4.7")
TEMPERATURE = float(os.getenv("TEMPERATURE", "0.8"))
MAX_TEST_ROUNDS = int(os.getenv("MAX_TEST_ROUNDS", "3"))
MAX_TEST_CASES = int(os.getenv("MAX_TEST_CASES", "26"))
REQUEST_TIMEOUT_SECONDS = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "180"))
INTER_REQUEST_SLEEP_SECONDS = float(os.getenv("INTER_REQUEST_SLEEP_SECONDS", "2"))
RATE_LIMIT_RETRIES = int(os.getenv("RATE_LIMIT_RETRIES", "4"))
RATE_LIMIT_BACKOFF_SECONDS = float(os.getenv("RATE_LIMIT_BACKOFF_SECONDS", "15"))
REPORT_FILE = os.getenv("REPORT_FILE", "benchmark_report.md")
TESTER_NAME = "蔡一楠"

INPUT_PRICE_PER_1K_TOKENS = float(os.getenv("INPUT_PRICE_PER_1K_TOKENS", "0.004"))
OUTPUT_PRICE_PER_1K_TOKENS = float(os.getenv("OUTPUT_PRICE_PER_1K_TOKENS", "0.014"))
PRICING_REFERENCE_URL = "https://open.bigmodel.cn/pricing"

ENCODING_NAME = "cl100k_base"
ORIGINAL_HISTORY_LIMIT = 8
OPTIMIZED_HISTORY_LIMIT = 2
CHAT_COMPLETIONS_PATH = "/chat/completions"

TTFT_ANOMALY_THRESHOLD_MS = 8000.0
PEAK_TPS_MIN_WINDOW_TOKENS = 5
PEAK_TPS_WINDOW_SECONDS = 0.200
PEAK_TPS_FALLBACK_WINDOW_SECONDS = 0.050

SYSTEM_PROMPT_LONG = """你是一个运行在 Windows 桌面环境中的中文 AI 桌面助手，需要兼顾自然对话、任务执行、代码生成、文档整理和效率优化。

你的要求如下：
1. 默认用中文回答，并尽量输出可直接使用的结果。
2. 回答时尽量完整，适当补充背景、注意事项和可执行步骤。
3. 当用户提出技术问题时，优先给出可运行代码、命令或排查思路。
4. 当用户要求总结、改写、生成文案时，需要保持结构清晰、表达自然。
5. 保留较多历史上下文，尽量延续用户之前的偏好、语气和项目背景。
6. 对不确定信息需要明确说明，不要把猜测写成事实。
7. 如果用户请求包含多个子任务，尽量逐项拆解并完整完成。
8. 当涉及系统、桌面、文件、网络、模型调用等场景时，需要兼顾正确性、稳定性和实用性。
"""

SYSTEM_PROMPT_SHORT = """你是一个中文 AI 桌面助手。

要求：
1. 默认用中文直接回答。
2. 优先给出可执行结果。
3. 尽量简洁，只保留当前任务所需上下文。
4. 不确定时明确说明。
"""

TEST_CASES = [
    "请用通俗语言解释什么是大语言模型，它和传统搜索引擎的区别是什么？",
    "帮我总结下面这段文字的核心观点，并给出 3 条行动建议：远程团队协作的效率往往并不取决于开会次数，而取决于异步信息是否清晰、任务是否有明确 owner、以及反馈闭环是否及时。",
    "请写一个 Python 函数，输入一个整数列表，返回其中出现频率最高的前 3 个元素，并给出示例。",
    "如果我每天晚上总是拖延不想学习，你会怎么帮我制定一个能坚持 14 天的计划？",
    "请把这段客服回复润色得更专业一些：不好意思啊，这边可能要晚点才能处理。",
    "简要介绍一下 TCP 三次握手和四次挥手。",
    "帮我生成一段 SQL，统计 orders 表中每个月的订单数和总销售额。",
    "假设你是面试官，请针对应届生的后端开发岗位设计 10 个面试题。",
    "我有一段会议纪要，帮我整理成待办清单格式：产品页面需要本周五前完成第一版，测试环境由张三今天下班前部署，UI 设计稿下周一评审。",
    "请用 200 字左右总结《小王子》这本书想表达的主题。",
    "写一段 JavaScript 代码，监听页面滚动并在滚动超过 300px 时显示回到顶部按钮。",
    "我有点焦虑，明天要做毕业答辩，你能陪我梳理一下准备顺序吗？",
    "请比较 Flask 和 FastAPI 的优缺点，适合什么场景。",
    "把下面这段长句改写得更适合口播：本系统通过多模态感知与任务编排能力，实现了桌面环境下更自然的人机协同交互。",
    "如果我要做一个 AI 桌面助手的毕业设计，论文中的系统测试章节一般应该怎么写？",
    "请帮我写一封邮件，向老师申请将答辩时间调整到下周三下午，并说明原因是与实习面试时间冲突。",
    "解释一下 Python 中深拷贝和浅拷贝的区别，并给出代码示例。",
    "帮我把这个需求拆成开发任务：支持上传文件、提取文本、总结内容、保存历史记录、允许导出摘要。",
    "请给出一个简单的 Linux 排查 CPU 飙高的步骤清单。",
    "我想做一个番茄钟学习法的桌面提醒助手，你觉得最小可行版本要包含哪些功能？",
    "请模拟一段用户和 AI 助手之间的自然闲聊，对话主题是下雨天和咖啡。",
    "用 C++ 写一个单例模式，并说明线程安全问题。",
    "请帮我总结一篇 1000 字文章时应该优先抓哪些信息。",
    "如果用户突然情绪低落，AI 助手回复时应该注意什么？",
    "写一段正则表达式，匹配中国大陆手机号，并解释每一部分含义。",
    "请给我一个适合大学生的每周健身安排，目标是减脂和提升精力。",
]

HISTORY_MESSAGES = [
    {"role": "user", "content": "我最近在做一个 AI 桌面助手项目，主要是 Python 和 Flask。"},
    {"role": "assistant", "content": "明白了，我会优先按 Python 后端和桌面助手场景来回答。"},
    {"role": "user", "content": "我比较关注响应速度、成本和上下文长度之间的平衡。"},
    {"role": "assistant", "content": "好的，后续我会重点考虑延迟、Token 消耗和上下文管理策略。"},
    {"role": "user", "content": "如果要给毕业设计写实验章节，我希望有量化指标。"},
    {"role": "assistant", "content": "可以从首 Token 延迟、吞吐、Token 消耗和成本几项来设计实验。"},
    {"role": "user", "content": "另外我希望回答保持中文，而且尽量给出可以直接运行的代码。"},
    {"role": "assistant", "content": "收到，我会优先输出中文、可运行、可直接验证的方案。"},
]


@dataclass
class RequestMetrics:
    version: str
    case_index: int
    round_index: int
    success: bool
    user_message: str
    error: str = ""
    ttft_ms: float = 0.0
    avg_tps: float = 0.0
    peak_tps: float = 0.0
    input_tokens_local: int = 0
    output_tokens_local: int = 0
    total_tokens_local: int = 0
    input_tokens_server: int = 0
    output_tokens_server: int = 0
    total_tokens_server: int = 0
    cost_yuan: float = 0.0
    elapsed_seconds: float = 0.0
    output_text: str = ""
    status_code: int = 0
    retry_count: int = 0
    is_suspected_anomaly: bool = False
    anomaly_note: str = ""
    first_chunk_preview: str = ""
    completed_rounds: int = 0
    planned_rounds: int = 0


@dataclass
class CaseAggregate:
    version: str
    case_index: int
    user_message: str
    rounds: List[RequestMetrics] = field(default_factory=list)

    def successful_rounds(self) -> List[RequestMetrics]:
        return [item for item in self.rounds if item.success]


def load_test_cases(file_path: str) -> List[str]:
    path = Path(file_path)
    with path.open("r", encoding="utf-8") as file:
        payload = json.load(file)
    if not isinstance(payload, list):
        raise ValueError("测试用例文件必须是字符串列表 JSON。")
    cases = [str(item).strip() for item in payload if str(item).strip()]
    if not cases:
        raise ValueError("测试用例文件为空。")
    return cases


def validate_config() -> None:
    if not API_KEY or API_KEY == "YOUR_ZHIPU_API_KEY":
        raise RuntimeError("未配置 API Key。请设置环境变量 `API_KEY` 或 `ZHIPU_API_KEY`，或修改脚本顶部常量。")


def get_encoder():
    if tiktoken is None:
        raise RuntimeError("缺少依赖 tiktoken。请先执行 `pip install -r requirements.benchmark.txt`。")
    return tiktoken.get_encoding(ENCODING_NAME)


def normalize_base_url(base_url: str) -> str:
    normalized = str(base_url or "").strip().rstrip("/")
    if normalized.endswith(CHAT_COMPLETIONS_PATH):
        return normalized
    if normalized.endswith("/api/paas/v4") or normalized.endswith("/v4"):
        return normalized + CHAT_COMPLETIONS_PATH
    return normalized


def count_text_tokens(text: str, encoder) -> int:
    return len(encoder.encode(text or ""))


def count_message_tokens(messages: Iterable[Dict[str, Any]], encoder) -> int:
    total = 0
    for message in messages:
        total += count_text_tokens(message.get("role", ""), encoder)
        content = message.get("content", "")
        if isinstance(content, str):
            total += count_text_tokens(content, encoder)
        else:
            total += count_text_tokens(json.dumps(content, ensure_ascii=False), encoder)
    return total


def average_message_tokens(messages: List[Dict[str, Any]], encoder) -> float:
    if not messages:
        return 0.0
    return safe_mean([count_message_tokens([message], encoder) for message in messages])


def build_input_token_breakdown(encoder) -> Dict[str, float]:
    original_history = HISTORY_MESSAGES[-ORIGINAL_HISTORY_LIMIT:]
    optimized_history = HISTORY_MESSAGES[-OPTIMIZED_HISTORY_LIMIT:]

    long_prompt_tokens = count_text_tokens(SYSTEM_PROMPT_LONG, encoder)
    short_prompt_tokens = count_text_tokens(SYSTEM_PROMPT_SHORT, encoder)
    prompt_delta = long_prompt_tokens - short_prompt_tokens

    original_history_total = count_message_tokens(original_history, encoder)
    optimized_history_total = count_message_tokens(optimized_history, encoder)
    history_total_delta = original_history_total - optimized_history_total

    original_history_avg = average_message_tokens(original_history, encoder)
    optimized_history_avg = average_message_tokens(optimized_history, encoder)
    history_avg_delta = original_history_avg - optimized_history_avg

    return {
        "long_prompt_tokens": long_prompt_tokens,
        "short_prompt_tokens": short_prompt_tokens,
        "prompt_delta": prompt_delta,
        "original_history_total": original_history_total,
        "optimized_history_total": optimized_history_total,
        "history_total_delta": history_total_delta,
        "original_history_avg": original_history_avg,
        "optimized_history_avg": optimized_history_avg,
        "history_avg_delta": history_avg_delta,
        "original_history_count": len(original_history),
        "optimized_history_count": len(optimized_history),
    }


def build_original_payload(user_message: str) -> Dict[str, Any]:
    messages = [{"role": "system", "content": SYSTEM_PROMPT_LONG}]
    messages.extend(HISTORY_MESSAGES[-ORIGINAL_HISTORY_LIMIT:])
    messages.append({"role": "user", "content": user_message})
    return {
        "model": MODEL_NAME,
        "temperature": TEMPERATURE,
        "stream": True,
        "stream_options": {"include_usage": True},
        "messages": messages,
    }


def build_optimized_payload(user_message: str) -> Dict[str, Any]:
    messages = [{"role": "system", "content": SYSTEM_PROMPT_SHORT}]
    messages.extend(HISTORY_MESSAGES[-OPTIMIZED_HISTORY_LIMIT:])
    messages.append({"role": "user", "content": user_message})
    return {
        "model": MODEL_NAME,
        "temperature": TEMPERATURE,
        "stream": True,
        "stream_options": {"include_usage": True},
        "messages": messages,
    }


def extract_usage(usage: Dict[str, Any]) -> Tuple[int, int, int]:
    if not isinstance(usage, dict):
        return 0, 0, 0
    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    return prompt_tokens, completion_tokens, total_tokens


def compute_cost_yuan(input_tokens: int, output_tokens: int) -> float:
    input_cost = (input_tokens / 1000.0) * INPUT_PRICE_PER_1K_TOKENS
    output_cost = (output_tokens / 1000.0) * OUTPUT_PRICE_PER_1K_TOKENS
    return input_cost + output_cost


def safe_mean(values: List[float]) -> float:
    return statistics.mean(values) if values else 0.0


def percentage_reduction(before_value: float, after_value: float) -> float:
    if before_value <= 0:
        return 0.0
    return ((before_value - after_value) / before_value) * 100.0


def percentage_change(before_value: float, after_value: float) -> float:
    if before_value <= 0:
        return 0.0
    return ((after_value - before_value) / before_value) * 100.0


def format_float(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}"


def parse_sse_json(line: str) -> Optional[Dict[str, Any]]:
    if not line.startswith("data:"):
        return None
    content = line[5:].strip()
    if not content or content == "[DONE]":
        return None
    return json.loads(content)


def extract_retry_after_seconds(response: requests.Response) -> float:
    retry_after = response.headers.get("Retry-After", "").strip()
    if not retry_after:
        return 0.0
    try:
        return float(retry_after)
    except ValueError:
        return 0.0


def compute_peak_tps_sliding_window(chunk_events: List[Tuple[float, int]]) -> float:
    if not chunk_events:
        return 0.0

    window: Deque[Tuple[float, int]] = deque()
    token_sum = 0
    peak_tps = 0.0

    for current_time, current_tokens in chunk_events:
        window.append((current_time, current_tokens))
        token_sum += current_tokens

        while window and (current_time - window[0][0]) > PEAK_TPS_WINDOW_SECONDS:
            _, tokens_to_remove = window.popleft()
            token_sum -= tokens_to_remove

        if token_sum >= PEAK_TPS_MIN_WINDOW_TOKENS:
            elapsed = max(current_time - window[0][0], PEAK_TPS_FALLBACK_WINDOW_SECONDS)
            peak_tps = max(peak_tps, token_sum / elapsed)

    return peak_tps


def get_first_non_empty_stream_text(delta: Dict[str, Any]) -> str:
    for key in ("content", "reasoning_content"):
        value = delta.get(key)
        if value is None:
            continue
        text = str(value)
        if text.strip():
            return text
    return ""


def send_stream_request(
    session: requests.Session,
    payload: Dict[str, Any],
    case_index: int,
    round_index: int,
    version: str,
    encoder,
    planned_rounds: int,
    completed_rounds_before_request: int,
) -> RequestMetrics:
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    }
    user_message = payload["messages"][-1]["content"]
    started_at = time.perf_counter()
    first_token_at: Optional[float] = None
    first_chunk_preview = ""
    text_parts: List[str] = []
    chunk_events: List[Tuple[float, int]] = []
    final_usage: Dict[str, Any] = {}
    input_tokens_local = count_message_tokens(payload["messages"], encoder)
    retry_count = 0
    status_code = 0

    try:
        response: Optional[requests.Response] = None
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            response = session.post(
                normalize_base_url(BASE_URL),
                headers=headers,
                json=payload,
                stream=True,
                timeout=(15, REQUEST_TIMEOUT_SECONDS),
            )
            status_code = response.status_code
            if response.status_code != 429:
                break
            retry_count += 1
            if attempt >= RATE_LIMIT_RETRIES:
                response.raise_for_status()
            sleep_seconds = max(RATE_LIMIT_BACKOFF_SECONDS * (attempt + 1), extract_retry_after_seconds(response))
            time.sleep(sleep_seconds)

        if response is None:
            raise RuntimeError("请求未成功发出。")
        response.raise_for_status()

        for raw_line in response.iter_lines(decode_unicode=True, chunk_size=1):
            if not raw_line:
                continue
            event = parse_sse_json(raw_line)
            if event is None:
                continue

            if isinstance(event.get("usage"), dict):
                final_usage = event["usage"]

            choices = event.get("choices") or []
            if not choices:
                continue

            delta = choices[0].get("delta") or {}
            now = time.perf_counter()
            first_stream_text = get_first_non_empty_stream_text(delta)
            chunk_text = delta.get("content") or ""

            if not first_stream_text and not chunk_text:
                continue

            chunk_text_stripped = first_stream_text.strip()
            if first_token_at is None and chunk_text_stripped:
                first_token_at = now
                first_chunk_preview = chunk_text_stripped[:20]

            if chunk_text:
                chunk_tokens = count_text_tokens(chunk_text, encoder)
                if chunk_tokens > 0:
                    chunk_events.append((now, chunk_tokens))
                text_parts.append(chunk_text)

        ended_at = time.perf_counter()
        output_text = "".join(text_parts)
        output_tokens_local = count_text_tokens(output_text, encoder)
        total_tokens_local = input_tokens_local + output_tokens_local

        prompt_tokens_server, completion_tokens_server, total_tokens_server = extract_usage(final_usage)
        if total_tokens_server == 0:
            prompt_tokens_server = input_tokens_local
            completion_tokens_server = output_tokens_local
            total_tokens_server = total_tokens_local

        ttft_ms = ((first_token_at - started_at) * 1000.0) if first_token_at else 0.0
        generation_seconds = max((ended_at - first_token_at), PEAK_TPS_FALLBACK_WINDOW_SECONDS) if first_token_at else 0.0
        avg_tps = (completion_tokens_server or output_tokens_local) / generation_seconds if generation_seconds > 0 else 0.0
        peak_tps = compute_peak_tps_sliding_window(chunk_events)
        if peak_tps < avg_tps:
            peak_tps = avg_tps

        is_suspected_anomaly = ttft_ms > TTFT_ANOMALY_THRESHOLD_MS
        anomaly_note = ""
        if is_suspected_anomaly:
            anomaly_note = (
                f"疑似异常延迟；status_code={status_code}；retry_count={retry_count}；"
                f"first_chunk='{first_chunk_preview}'"
            )

        return RequestMetrics(
            version=version,
            case_index=case_index,
            round_index=round_index,
            success=True,
            user_message=user_message,
            ttft_ms=ttft_ms,
            avg_tps=avg_tps,
            peak_tps=peak_tps,
            input_tokens_local=input_tokens_local,
            output_tokens_local=output_tokens_local,
            total_tokens_local=total_tokens_local,
            input_tokens_server=prompt_tokens_server,
            output_tokens_server=completion_tokens_server,
            total_tokens_server=total_tokens_server,
            cost_yuan=compute_cost_yuan(prompt_tokens_server, completion_tokens_server),
            elapsed_seconds=ended_at - started_at,
            output_text=output_text,
            status_code=status_code,
            retry_count=retry_count,
            is_suspected_anomaly=is_suspected_anomaly,
            anomaly_note=anomaly_note,
            first_chunk_preview=first_chunk_preview,
            completed_rounds=completed_rounds_before_request + 1,
            planned_rounds=planned_rounds,
        )
    except Exception as exc:
        ended_at = time.perf_counter()
        return RequestMetrics(
            version=version,
            case_index=case_index,
            round_index=round_index,
            success=False,
            user_message=user_message,
            error=str(exc),
            input_tokens_local=input_tokens_local,
            elapsed_seconds=ended_at - started_at,
            status_code=status_code,
            retry_count=retry_count,
            completed_rounds=completed_rounds_before_request,
            planned_rounds=planned_rounds,
        )


def aggregate_case(case: CaseAggregate) -> RequestMetrics:
    successful = case.successful_rounds()
    if not successful:
        return RequestMetrics(
            version=case.version,
            case_index=case.case_index,
            round_index=0,
            success=False,
            user_message=case.user_message,
            error="该测试用例所有轮次均失败。",
            planned_rounds=max((item.planned_rounds for item in case.rounds), default=0),
            completed_rounds=max((item.completed_rounds for item in case.rounds), default=0),
        )

    return RequestMetrics(
        version=case.version,
        case_index=case.case_index,
        round_index=0,
        success=True,
        user_message=case.user_message,
        ttft_ms=safe_mean([item.ttft_ms for item in successful]),
        avg_tps=safe_mean([item.avg_tps for item in successful]),
        peak_tps=max(item.peak_tps for item in successful),
        input_tokens_local=round(safe_mean([item.input_tokens_local for item in successful])),
        output_tokens_local=round(safe_mean([item.output_tokens_local for item in successful])),
        total_tokens_local=round(safe_mean([item.total_tokens_local for item in successful])),
        input_tokens_server=round(safe_mean([item.input_tokens_server for item in successful])),
        output_tokens_server=round(safe_mean([item.output_tokens_server for item in successful])),
        total_tokens_server=round(safe_mean([item.total_tokens_server for item in successful])),
        cost_yuan=safe_mean([item.cost_yuan for item in successful]),
        elapsed_seconds=safe_mean([item.elapsed_seconds for item in successful]),
        planned_rounds=max((item.planned_rounds for item in successful), default=0),
        completed_rounds=max((item.completed_rounds for item in successful), default=0),
    )


def summarize_version(results: List[RequestMetrics]) -> Dict[str, float]:
    successful = [item for item in results if item.success]
    return {
        "avg_ttft_ms": safe_mean([item.ttft_ms for item in successful]),
        "avg_tps": safe_mean([item.avg_tps for item in successful]),
        "peak_tps": max([item.peak_tps for item in successful], default=0.0),
        "avg_total_tokens": safe_mean([item.total_tokens_server for item in successful]),
        "avg_input_tokens": safe_mean([item.input_tokens_server for item in successful]),
        "avg_output_tokens": safe_mean([item.output_tokens_server for item in successful]),
        "avg_cost_yuan": safe_mean([item.cost_yuan for item in successful]),
        "success_count": len(successful),
        "failure_count": len(results) - len(successful),
    }


def build_summary_table(original: Dict[str, float], optimized: Dict[str, float]) -> str:
    token_reduction = percentage_reduction(original["avg_total_tokens"], optimized["avg_total_tokens"])
    cost_reduction = percentage_reduction(original["avg_cost_yuan"], optimized["avg_cost_yuan"])

    def lower_is_better(before_value: float, after_value: float) -> str:
        delta = percentage_reduction(before_value, after_value)
        if after_value < before_value:
            return f"下降 {delta:.2f}%"
        if after_value > before_value:
            return f"上升 {abs(delta):.2f}%"
        return "持平"

    def higher_is_better(before_value: float, after_value: float) -> str:
        delta = percentage_change(before_value, after_value)
        if after_value > before_value:
            return f"提升 {delta:.2f}%"
        if after_value < before_value:
            return f"下降 {abs(delta):.2f}%"
        return "持平"

    rows = [
        ("平均首 Token 延迟 (ms)", format_float(original["avg_ttft_ms"]), format_float(optimized["avg_ttft_ms"]), lower_is_better(original["avg_ttft_ms"], optimized["avg_ttft_ms"])),
        ("平均 TPS", format_float(original["avg_tps"]), format_float(optimized["avg_tps"]), higher_is_better(original["avg_tps"], optimized["avg_tps"])),
        ("峰值 TPS", format_float(original["peak_tps"]), format_float(optimized["peak_tps"]), higher_is_better(original["peak_tps"], optimized["peak_tps"])),
        ("平均请求 Token 消耗", format_float(original["avg_total_tokens"]), format_float(optimized["avg_total_tokens"]), lower_is_better(original["avg_total_tokens"], optimized["avg_total_tokens"])),
        ("平均输入 Token 数", format_float(original["avg_input_tokens"]), format_float(optimized["avg_input_tokens"]), lower_is_better(original["avg_input_tokens"], optimized["avg_input_tokens"])),
        ("平均输出 Token 数", format_float(original["avg_output_tokens"]), format_float(optimized["avg_output_tokens"]), lower_is_better(original["avg_output_tokens"], optimized["avg_output_tokens"])),
        ("平均单轮成本 (¥)", format_float(original["avg_cost_yuan"], 4), format_float(optimized["avg_cost_yuan"], 4), lower_is_better(original["avg_cost_yuan"], optimized["avg_cost_yuan"])),
        ("Token 消耗降低百分比", "-", "-", f"下降 {token_reduction:.2f}%"),
        ("成本下降百分比", "-", "-", f"下降 {cost_reduction:.2f}%"),
    ]

    lines = ["| 指标 | 优化前 | 优化后 | 变化 |", "| :--- | :--- | :--- | :--- |"]
    for metric, before, after, change in rows:
        lines.append(f"| {metric} | {before} | {after} | {change} |")
    return "\n".join(lines)


def build_detail_table(results: List[RequestMetrics], title: str) -> str:
    lines = [
        f"### {title}",
        "",
        "| 用例序号 | 版本 | 平均 TTFT(ms) | 平均 TPS | 峰值 TPS | 输入 Token | 输出 Token | 总 Token | 单轮成本(¥) | 状态 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for item in results:
        status = "成功" if item.success else f"失败：{item.error}"
        lines.append(
            "| {case_index} | {version} | {ttft} | {avg_tps} | {peak_tps} | {input_tokens} | {output_tokens} | {total_tokens} | {cost} | {status} |".format(
                case_index=item.case_index + 1,
                version=item.version,
                ttft=format_float(item.ttft_ms),
                avg_tps=format_float(item.avg_tps),
                peak_tps=format_float(item.peak_tps),
                input_tokens=item.input_tokens_server,
                output_tokens=item.output_tokens_server,
                total_tokens=item.total_tokens_server,
                cost=format_float(item.cost_yuan, 4),
                status=status,
            )
        )
    return "\n".join(lines)


def build_round_log_table(results: List[RequestMetrics]) -> str:
    lines = [
        "## 完整轮次日志",
        "",
        "| 用例序号 | 版本 | 轮次 | TTFT(ms) | 平均 TPS | 峰值 TPS | 本地总 Token | 服务端总 Token | 单轮成本(¥) | 状态 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for item in results:
        status = "成功" if item.success else f"失败：{item.error}"
        if item.is_suspected_anomaly and item.anomaly_note:
            status = f"{status}；{item.anomaly_note}"
        lines.append(
            "| {case_index} | {version} | {round_index} | {ttft} | {avg_tps} | {peak_tps} | {total_local} | {total_server} | {cost} | {status} |".format(
                case_index=item.case_index + 1,
                version=item.version,
                round_index=item.round_index,
                ttft=format_float(item.ttft_ms),
                avg_tps=format_float(item.avg_tps),
                peak_tps=format_float(item.peak_tps),
                total_local=item.total_tokens_local,
                total_server=item.total_tokens_server,
                cost=format_float(item.cost_yuan, 4),
                status=status,
            )
        )
    return "\n".join(lines)


def build_failure_section(failures: List[RequestMetrics]) -> str:
    if not failures:
        return "### 失败日志\n\n无失败请求。"
    lines = ["### 失败日志", ""]
    for item in failures:
        lines.append(f"- 用例 {item.case_index + 1}，版本 `{item.version}`，第 {item.round_index} 轮失败：{item.error}")
    return "\n".join(lines)


def build_input_token_breakdown_section(encoder) -> str:
    breakdown = build_input_token_breakdown(encoder)
    lines = [
        "## 输入 Token 下降来源分析",
        "",
        "| 分析项 | 优化前 | 优化后 | 差值 |",
        "| :--- | :--- | :--- | :--- |",
        f"| System Prompt Token 数 | {int(breakdown['long_prompt_tokens'])} | {int(breakdown['short_prompt_tokens'])} | {int(breakdown['prompt_delta'])} |",
        f"| 历史消息窗口总 Token 数 | {int(breakdown['original_history_total'])} | {int(breakdown['optimized_history_total'])} | {int(breakdown['history_total_delta'])} |",
        f"| 历史消息平均 Token 数 | {breakdown['original_history_avg']:.2f} | {breakdown['optimized_history_avg']:.2f} | {breakdown['history_avg_delta']:.2f} |",
        "",
        f"- 优化前历史消息轮数：{int(breakdown['original_history_count'])}",
        f"- 优化后历史消息轮数：{int(breakdown['optimized_history_count'])}",
        f"- System Prompt 精简带来的输入 Token 减少：{int(breakdown['prompt_delta'])}",
        f"- 历史消息窗口缩减带来的输入 Token 减少：{int(breakdown['history_total_delta'])}",
        "- 说明：上述统计基于本地 `tiktoken` 编码结果，用于解释输入侧 Token 下降来源；正式计费仍以服务端 `usage` 为准。",
    ]
    return "\n".join(lines)


def build_data_quality_section(results: List[RequestMetrics], planned_total_rounds: int) -> str:
    anomalies = [item for item in results if item.is_suspected_anomaly]
    lines = [
        "## 数据质量说明",
        "",
        f"- 实际完成轮数：{len(results)}",
        f"- 计划轮数：{planned_total_rounds}",
    ]
    if not anomalies:
        lines.extend(["", "- 未发现“疑似异常延迟”请求。"])
        return "\n".join(lines)

    lines.extend(["", "- 已标记以下“疑似异常延迟”请求："])
    for item in anomalies:
        lines.append(
            f"- 用例 {item.case_index + 1}，版本 `{item.version}`，第 {item.round_index} 轮："
            f"TTFT = {item.ttft_ms:.2f} ms，status_code = {item.status_code}，retry_count = {item.retry_count}，"
            f"first_chunk = `{item.first_chunk_preview}`"
        )
    return "\n".join(lines)


def build_logic_warning_section(original_summary: Dict[str, float], optimized_summary: Dict[str, float]) -> str:
    warnings: List[str] = []
    if original_summary["avg_tps"] > original_summary["peak_tps"]:
        warnings.append("- 代码逻辑错误警告：优化前版本出现 `平均 TPS > 峰值 TPS`。")
    if optimized_summary["avg_tps"] > optimized_summary["peak_tps"]:
        warnings.append("- 代码逻辑错误警告：优化后版本出现 `平均 TPS > 峰值 TPS`。")
    if not warnings:
        return "## 数据有效性检查\n\n- 数据有效性检查通过：所有版本均满足 `峰值 TPS >= 平均 TPS`。"
    return "## 数据有效性检查\n\n" + "\n".join(warnings)


def create_report(
    test_cases: List[str],
    original_case_results: List[RequestMetrics],
    optimized_case_results: List[RequestMetrics],
    all_round_results: List[RequestMetrics],
    encoder,
    planned_total_rounds: int,
) -> str:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    original_summary = summarize_version(original_case_results)
    optimized_summary = summarize_version(optimized_case_results)
    summary_table = build_summary_table(original_summary, optimized_summary)
    failures = [item for item in all_round_results if not item.success]

    token_drift_lines = []
    for version_name, case_results in (("优化前", original_case_results), ("优化后", optimized_case_results)):
        successful = [item for item in case_results if item.success]
        avg_local = safe_mean([item.total_tokens_local for item in successful])
        avg_server = safe_mean([item.total_tokens_server for item in successful])
        drift = avg_server - avg_local
        token_drift_lines.append(f"- {version_name}：平均本地总 Token = {avg_local:.2f}，平均服务端总 Token = {avg_server:.2f}，差值 = {drift:.2f}")

    parts = [
        "# 性能与成本基准测试报告",
        "",
        f"- 测试人姓名：{TESTER_NAME}",
        f"- 测试时间：{timestamp}",
        f"- API 端点：`{normalize_base_url(BASE_URL)}`",
        f"- 使用模型：`{MODEL_NAME}`",
        f"- 测试用例数量：{len(test_cases)}",
        f"- 每条用例计划轮数：{MAX_TEST_ROUNDS}",
        f"- 实际完成轮数：{len(all_round_results)}",
        f"- 计划总轮数：{planned_total_rounds}",
        f"- Token 编码器：`{ENCODING_NAME}`",
        f"- 输入定价：¥{INPUT_PRICE_PER_1K_TOKENS}/千Token",
        f"- 输出定价：¥{OUTPUT_PRICE_PER_1K_TOKENS}/千Token",
        f"- 价格参考页：`{PRICING_REFERENCE_URL}`",
        "",
        "## 总体对比",
        "",
        summary_table,
        "",
        build_input_token_breakdown_section(encoder),
        "",
        "## 本地与服务端 Token 对账",
        "",
        *token_drift_lines,
        "",
        build_detail_table(original_case_results, "优化前逐用例结果"),
        "",
        build_detail_table(optimized_case_results, "优化后逐用例结果"),
        "",
        build_round_log_table(all_round_results),
        "",
        build_failure_section(failures),
        "",
        "## 说明",
        "",
        "- TTFT 为从发送请求开始到收到第一个包含实际文本内容的流式 chunk 的时间。",
        "- 若单次 TTFT 超过 8000ms，则该请求会被标记为“疑似异常延迟”，但仍参与平均统计。",
        "- 日志中会记录首个有效 chunk 的前 20 个字符，便于人工核查首包是否准确。",
        "- 平均 TPS 按首 Token 后到生成结束阶段的服务端输出 Token 数 / 生成时长估算。",
        "- 峰值 TPS 采用 200ms 滑动窗口算法：统计窗口内产生的最大 Token 数并换算为每秒 Token。",
        "- 若滑动窗口跨度过小，则使用 50ms 作为保底窗口，避免不合理放大。",
        "- 成本统计优先使用接口返回的 `usage` 字段；若缺失，则回退到本地 `tiktoken` 估算。",
        "- 如果出现 429 限流，脚本会自动按退避策略重试。",
        "",
        build_logic_warning_section(original_summary, optimized_summary),
        "",
        build_data_quality_section(all_round_results, planned_total_rounds),
    ]
    return "\n".join(parts)


def print_console_summary(report_markdown: str) -> None:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        print(report_markdown)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        safe_text = report_markdown.encode(encoding, errors="replace").decode(encoding, errors="replace")
        print(safe_text)


def run_benchmark(test_cases: List[str]) -> str:
    validate_config()
    encoder = get_encoder()
    session = requests.Session()
    all_round_results: List[RequestMetrics] = []
    original_case_aggregates: List[CaseAggregate] = []
    optimized_case_aggregates: List[CaseAggregate] = []
    selected_cases = test_cases[:MAX_TEST_CASES]
    planned_total_rounds = len(selected_cases) * 2 * MAX_TEST_ROUNDS

    builders = [
        ("original", build_original_payload, original_case_aggregates),
        ("optimized", build_optimized_payload, optimized_case_aggregates),
    ]

    for case_index, user_message in enumerate(selected_cases):
        for version, builder, aggregates in builders:
            case_aggregate = CaseAggregate(version=version, case_index=case_index, user_message=user_message)
            for round_index in range(1, MAX_TEST_ROUNDS + 1):
                result = send_stream_request(
                    session=session,
                    payload=builder(user_message),
                    case_index=case_index,
                    round_index=round_index,
                    version=version,
                    encoder=encoder,
                    planned_rounds=MAX_TEST_ROUNDS,
                    completed_rounds_before_request=len(case_aggregate.rounds),
                )
                case_aggregate.rounds.append(result)
                all_round_results.append(result)

                status = "成功" if result.success else f"失败：{result.error}"
                if result.is_suspected_anomaly:
                    status = f"{status}；疑似异常延迟(status={result.status_code}, retry={result.retry_count})"

                print(
                    f"[用例 {case_index + 1}/{len(selected_cases)}][{version}][第 {round_index} 轮] "
                    f"TTFT={format_float(result.ttft_ms)}ms, TPS={format_float(result.avg_tps)}, "
                    f"PeakTPS={format_float(result.peak_tps)}, FirstChunk='{result.first_chunk_preview}', "
                    f"Tokens={result.total_tokens_server or result.total_tokens_local}, 状态={status}，"
                    f"实际完成轮数={result.completed_rounds}/{result.planned_rounds}"
                )
                time.sleep(INTER_REQUEST_SLEEP_SECONDS)
            aggregates.append(case_aggregate)

    original_case_results = [aggregate_case(item) for item in original_case_aggregates]
    optimized_case_results = [aggregate_case(item) for item in optimized_case_aggregates]
    report_markdown = create_report(
        selected_cases,
        original_case_results,
        optimized_case_results,
        all_round_results,
        encoder,
        planned_total_rounds,
    )

    report_path = Path(REPORT_FILE)
    report_path.write_text(report_markdown, encoding="utf-8")
    print_console_summary(report_markdown)
    print(f"\n报告已保存到：{report_path.resolve()}")
    return report_markdown


if __name__ == "__main__":
    if os.getenv("SMOKE_TEST", "").strip().lower() in {"1", "true", "yes"}:
        MAX_TEST_CASES = 1
        MAX_TEST_ROUNDS = 1
    run_benchmark(TEST_CASES)
