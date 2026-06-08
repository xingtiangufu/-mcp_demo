# client_mcp.py — AI 对话核心（工具调用 + 流式输出 + 长期记忆）
#
# 注意：安全检查已统一由 app.py 在请求入口处调用 security_server 模块处理，
#       本文件不再重复做支付关键词检测，专注于对话逻辑。

import base64
import io
import json
import os
import random
import re
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from dotenv import load_dotenv
from openai import OpenAI
from emotion_mic import read_current_emotion
import tools  # 自动从 tools/__init__.py 加载所有已启用工具

# ── 从文件加载提示词 ────────────────────────────────────────────────────────
_BASE = os.path.dirname(os.path.abspath(__file__))
_ENV_PATH = Path(_BASE) / ".env"
MEMORY_DEBUG_LOG = Path(_BASE) / "memory_debug.log"
EMOTION_TAG_PREFIX = "[User's current detected emotion:"
DEFAULT_LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
FAST_PATH_MAX_INPUT_CHARS = int(os.getenv("FAST_PATH_MAX_INPUT_CHARS", "80"))
FAST_PATH_TAIL_MESSAGES = int(os.getenv("FAST_PATH_TAIL_MESSAGES", "8"))
_EXPLICIT_TOOL_INTENT_RE = re.compile(
    r"(web_search|read_file|write_file|list_files|run_command|"
    r"联网|搜索|查一下|查询|打开|读取|文件|目录|命令|微信|高德|地图|浏览器)",
    re.I,
)
_MEMORY_SAVE_RE = re.compile(r"(记住|帮我记住|记一下|保存记忆|存一下|记到记忆里|记下来|记录一下|记录下)")
_MEMORY_QUERY_RE = re.compile(r"(还记得|记得什么|之前说过|我说过|以前说过|记忆里|查记忆|找记忆|检索记忆|查询记忆|查找记忆|检索.*保存|查找.*保存|找出.*保存|请检索|检索我保存)")
_MEMORY_PREFERENCE_RE = re.compile(
    r"^我(?:(?:最|很|特别|一直)?)(喜欢|爱喝|爱吃|不喜欢|讨厌|习惯|常喝|常吃).+"
)
_MEMORY_PREFERENCE_QUERY_RE = re.compile(
    r"(我喜欢什么|我爱喝什么|我爱吃什么|我平时喜欢什么|我喜欢的饮料|我喜欢的咖啡|我喜欢的食物|我的喜好|我的偏好)"
)
_CHAIN_NEED_RE = re.compile(r"(记住.*并且|先.*再|然后|接着|最后|基于.*再|根据.*再)")
_CHAIN_MEMORY_THEN_ACTION_RE = re.compile(r"(记住|保存记忆|存一下|记下来).*(然后|接着|再|最后).*(写|生成|创建|打开|查询|搜索|发送|填)")
_ROUTE_QUERY_RE = re.compile(r"(怎么走|怎么去|如何去|路线|路怎么走|导航|坐几路|怎么坐车|地铁|公交)")
_WEATHER_QUERY_RE = re.compile(r"(天气|气温|下雨|温度|冷不冷|热不热)")
_FOOD_QUERY_RE = re.compile(r"(附近.*(吃|餐厅|饭店|馆子|商场|咖啡店|咖啡馆|甜品店)|吃什么|美食|推荐.*吃|附近有什么好吃|附近的咖啡店|附近的咖啡馆)")
_EXPLICIT_WEB_REQUEST_RE = re.compile(r"(联网|上网|网页|实时|最新|新闻|热搜|股价|汇率|web_search)", re.I)
_SEARCH_INTENT_RE = re.compile(r"(搜索|搜一下|查一下|查下|找找|找一下|检索)")
_MEMORY_TOOL_RE = re.compile(r"(memory_(?:save|search|get|list)|记忆|保存)")
_EXPLICIT_MEMORY_LOOKUP_RE = re.compile(
    r"(检索记忆|搜索记忆|查找记忆|查询记忆|查记忆|找记忆|记忆里|从记忆|请检索.*保存|找出.*保存|我保存过|保存过的)"
)
_MEMORY_CONTEXT_NEED_RE = re.compile(
    r"(根据我之前|基于我之前|按我之前|我以前说过|我之前保存过|之前保存过|保存过的.*偏好|我的.*偏好)"
)
_EXPLICIT_WEB_SEARCH_RE = re.compile(
    r"(联网搜索|上网搜|网上查|搜索互联网|查最新|最新的|官网|发布了吗|是否已经发布|web_search)",
    re.I,
)
_ROUTE_SUFFIX_RE = re.compile(r"(要怎么走|怎么走|如何走|怎么去|如何去|路怎么走|怎么坐车|坐几路|导航|路线)$")
_ROUTE_PAIR_RE = re.compile(
    r"从(?P<origin>.+?)(?:出发)?到(?P<destination>.+?)(?:要怎么走|怎么走|如何走|怎么去|如何去|路怎么走|怎么坐车|坐几路|导航|路线|$)"
)
_ROUTE_ALIAS_ENV_MAP = {
    "我家": "HOME_ADDRESS",
    "家": "HOME_ADDRESS",
    "家里": "HOME_ADDRESS",
    "公司": "COMPANY_ADDRESS",
    "单位": "COMPANY_ADDRESS",
    "学校": "SCHOOL_ADDRESS",
    "学校里": "SCHOOL_ADDRESS",
}


def _memory_route_log(stage: str, text: str = "", **fields) -> None:
    preview = str(text or "").replace("\n", " ").strip()
    if len(preview) > 160:
        preview = preview[:160] + "..."
    parts = [f"{key}={value}" for key, value in fields.items()]
    if preview:
        parts.append(f"preview={preview}")
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [{stage}]"
    if parts:
        line += " " + " | ".join(parts)
    try:
        with MEMORY_DEBUG_LOG.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:
        pass


def _configure_tesseract(pytesseract_module) -> None:
    current = str(getattr(pytesseract_module.pytesseract, "tesseract_cmd", "") or "").strip()
    candidates = [
        current,
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ]
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            pytesseract_module.pytesseract.tesseract_cmd = candidate
            return


DOCUMENT_TEMPLATE = "【标题】\n{title}\n\n【摘要】\n{summary}\n\n【分点内容】\n{bullets}\n\n【结论/后续建议】\n{conclusion}"
HIGH_RISK_TOOL_NAMES = {"write_file", "wechat_open_contact", "wechat_fill_message", "wechat_send_file", "wechat_send_message", "run_command"}
TOOL_NAME_ALIASES = {
    "memory": "memory_tools",
    "memory_tools": "memory_tools",
    "amap": "amap_tools",
    "amap_tools": "amap_tools",
    "wechat": "wechat_tools",
    "wechat_tools": "wechat_tools",
    "web_search": "web_tools",
    "web_tools": "web_tools",
    "write_file": "file_tools",
    "file_tools": "file_tools",
    "system": "system_tools",
    "system_tools": "system_tools",
}
SMALL_TALK_PATTERNS = [
    re.compile(pattern, re.I)
    for pattern in (
        r"^(哈哈|哈喽|嘿嘿|呵呵|谢谢|谢啦|辛苦了|晚安|早安|你好啊).*$",
        r".*(你真好玩|你猜我喜欢谁|你在干嘛|在吗|么么哒).*$",
    )
]
EXECUTION_INTENT_RE = re.compile(r"(查|搜|帮我|整理|生成|发送|发给|写成|写入|保存|规划|导航|推荐|读取|打开|运行)")
EMOTIONAL_RESPONSE_POOL = {
    "memory_empty": [
        "我没挖到你要的记忆，可能是关键词藏得太深了，要不换个词试试？",
        "记忆库说它有点脸盲，你能再给我点线索不？",
        "这次没对上那段记忆，你换个更具体的说法，我继续翻。",
        "我先没搜到，像是关键词太宽了。你再补一个细节，我帮你缩小范围。",
        "这条记忆暂时没浮上来，换个名字、时间或场景我就更好找了。",
    ],
    "amap_failed": [
        "导航先生今天休假了，要不我们先看看文字描述？",
        "这条路好像被地图吃掉了，我给你换成网页搜索的结果吧。",
        "高德这会儿有点卡壳，我先换条路子继续帮你找。",
        "地图没顺利回话，不过问题不大，我先用网页结果给你兜住。",
        "路线接口今天状态一般，我先给你降级成网页检索，不让这一步卡住。",
    ],
    "wechat_cancelled": [
        "好的，消息已经帮你收着了，随时叫我发出去。",
        "先不发也行，内容我替你留好了。",
        "我先把这条消息按住不动，你想发的时候再点头。",
        "没问题，这条消息我先替你保管着。",
        "先停在预览这一步，等你确认我再继续。",
    ],
    "generic_error": [
        "哎呀，我的小逻辑打了个结，你重新说一遍我就能解开。",
        "我这边刚刚拐了个弯，再给我一句清楚点的描述，我马上接上。",
        "刚才那一步没踩稳，不过还在轨道上。你再说一次，我继续。",
        "这次处理有点打滑，你换个更直白的说法，我就能接住。",
        "我刚才短暂停顿了一下，你再给我一次机会，我继续做。",
    ],
    "small_talk": [
        "我在呢。你要是想让我干活，直接下指令就行。",
        "这句我先当你在逗我。真要执行任务的话，给我一个明确动作。",
        "我先陪你接一下梗。你要查东西、整理内容或者发消息，直接说。",
        "这轮先不动工具。你想让我做事的话，告诉我查什么、写什么、发给谁。",
        "收到情绪，不启动工具。需要执行时给我一句明确任务就够了。",
    ],
}
_PENDING_ACTION_LOCK = threading.RLock()
_PENDING_ACTIONS: dict[str, dict] = {}
_RESUMABLE_CHAIN: dict = {}


def _reload_runtime_env() -> None:
    load_dotenv(_ENV_PATH, override=True)


def _get_client() -> OpenAI:
    _reload_runtime_env()
    return OpenAI(
        api_key=os.getenv("API_KEY"),
        base_url=os.getenv("BASE_URL", "https://api.openai.com/v1"),
        timeout=DEFAULT_LLM_TIMEOUT_SECONDS,
        max_retries=1,
    )


def _get_model_name() -> str:
    _reload_runtime_env()
    return os.getenv("MODEL_NAME", "glm-4-flash")


def _model_supports_image(model_name: str) -> bool:
    model = str(model_name or "").strip().lower()
    if not model:
        return False

    # Known text-only GLM families currently used in this project.
    if model.startswith("glm-4.7") or model.startswith("glm-5"):
        return False

    vision_markers = ("4v", "-vl", "vision", "omni", "multi", "image")
    return any(marker in model for marker in vision_markers)


def _extract_text_from_image_b64(image_b64: str) -> str:
    raw = str(image_b64 or "").strip()
    if not raw:
        return ""
    try:
        from PIL import Image, ImageOps
        import pytesseract
    except Exception:
        return ""

    try:
        _configure_tesseract(pytesseract)
        data = base64.b64decode(raw)
        image = Image.open(io.BytesIO(data)).convert("RGB")
        image = ImageOps.grayscale(image)
        image = ImageOps.autocontrast(image)
        scale = 2 if max(image.size) < 1800 else 1
        if scale > 1:
            image = image.resize((image.width * scale, image.height * scale))
        text = pytesseract.image_to_string(image, lang="chi_sim+eng")
        text = re.sub(r"\s+\n", "\n", text or "")
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return text[:5000]
    except Exception:
        return ""

def _load_prompt() -> str:
    path = os.path.join(_BASE, "prompts", "system_prompt.md")
    with open(path, encoding="utf-8") as f:
        return f.read()


def _coerce_tool_arg(value: str):
    raw = str(value or "").strip()
    if not raw:
        return ""
    lowered = raw.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered == "null":
        return None
    if re.fullmatch(r"-?\d+", raw):
        try:
            return int(raw)
        except Exception:
            pass
    if re.fullmatch(r"-?\d+\.\d+", raw):
        try:
            return float(raw)
        except Exception:
            pass
    if (raw.startswith("{") and raw.endswith("}")) or (raw.startswith("[") and raw.endswith("]")):
        try:
            return json.loads(raw)
        except Exception:
            return raw
    return raw


def _parse_text_tool_calls(content: str):
    text = str(content or "")
    if "<tool_call>" not in text:
        return []

    parsed_calls = []
    tool_pattern = re.compile(r"<tool_call>\s*([a-zA-Z0-9_]+)(.*?)</tool_call>", re.S)
    arg_pattern = re.compile(r"<arg_key>(.*?)</arg_key>\s*<arg_value>(.*?)</arg_value>", re.S)

    for idx, match in enumerate(tool_pattern.finditer(text), start=1):
        fn_name = match.group(1).strip()
        body = match.group(2) or ""
        args = {}
        for arg_match in arg_pattern.finditer(body):
            key = str(arg_match.group(1) or "").strip()
            if key:
                args[key] = _coerce_tool_arg(arg_match.group(2))
        parsed_calls.append(
            SimpleNamespace(
                id=f"text_tool_call_{idx}",
                function=SimpleNamespace(
                    name=fn_name,
                    arguments=json.dumps(args, ensure_ascii=False),
                ),
            )
        )
    return parsed_calls


def _strip_text_tool_markup(content: str) -> str:
    text = str(content or "")
    if "<tool_call>" not in text:
        return text.strip()
    cleaned = re.sub(r"<tool_call>\s*[a-zA-Z0-9_]+.*?</tool_call>", "", text, flags=re.S)
    return cleaned.strip()

# ── 从 config.json 加载配置 ──────────────────────────────────────────────────
def _load_config() -> dict:
    path = os.path.join(_BASE, "config.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def inject_emotion_tag(user_input: str | None, base_dir: str | os.PathLike[str] | None = None) -> str:
    text = str(user_input or "")
    if text.lstrip().startswith(EMOTION_TAG_PREFIX):
        return text

    resolved_base = Path(base_dir) if base_dir is not None else None
    emotion = read_current_emotion(resolved_base)
    tag = f"[User's current detected emotion: {emotion}]"
    return f"{tag}\n{text}" if text else tag

_config = _load_config()


def _current_config() -> dict:
    global _config
    try:
        _config = _load_config()
    except Exception:
        pass
    return _config

# ── 对话历史 ─────────────────────────────────────────────────────────────────
conversation_history: list = []
_conversation_lock = threading.RLock()

def _init_history():
    global conversation_history
    conversation_history = [{"role": "system", "content": _load_prompt()}]

_init_history()

# ── 取消机制 ─────────────────────────────────────────────────────────────────
_cancel_event = threading.Event()

def cancel_current():  _cancel_event.set()
def _reset_cancel():   _cancel_event.clear()
def _cancelled():      return _cancel_event.is_set()


def _chat_create(client: OpenAI, model: str, messages: list, include_tools: bool = True):
    kwargs = {"model": model, "messages": messages}
    if include_tools and tools.TOOLS_DEFINITION:
        kwargs["tools"] = tools.TOOLS_DEFINITION
        kwargs["tool_choice"] = "auto"
    return client.chat.completions.create(**kwargs)


def _should_include_tools(model_name: str, user_input: str, image_b64: str = None, image_mime: str = None) -> bool:
    if not tools.TOOLS_DEFINITION:
        return False

    text = str(user_input or "").strip()
    has_image = bool(image_b64 and image_mime)

    if has_image:
        return True

    if _EXPLICIT_TOOL_INTENT_RE.search(text):
        return True

    return "uploads/" in text.lower()


def _should_use_fast_text_path(user_input: str, image_b64: str = None, image_mime: str = None) -> bool:
    if image_b64 or image_mime:
        return False

    text = str(user_input or "").strip()
    if not text:
        return False
    if _EXPLICIT_TOOL_INTENT_RE.search(text) or _ROUTE_QUERY_RE.search(text) or _WEATHER_QUERY_RE.search(text) or _FOOD_QUERY_RE.search(text):
        return False

    plain_text = re.sub(r"\s+", " ", text)
    if len(plain_text) > FAST_PATH_MAX_INPUT_CHARS:
        return False
    return "uploads/" not in plain_text.lower()


def _build_request_messages(history: list[dict], fast_path: bool = False) -> list[dict]:
    if not fast_path:
        return list(history)
    if not history:
        return []

    head = history[0]
    tail = [msg for msg in history[1:] if msg.get("role") != "system"]
    return [head] + tail[-FAST_PATH_TAIL_MESSAGES:]


def _is_auto_memory_injection_message(msg: dict) -> bool:
    if not isinstance(msg, dict) or msg.get("role") != "system":
        return False
    if msg.get("ephemeral") == "memory_injection":
        return True
    content = str(msg.get("content", "") or "")
    return "【相关历史记忆（自动注入，供参考）】" in content and "【记忆注入结束】" in content


def _purge_auto_memory_injections() -> None:
    global conversation_history
    conversation_history = [
        msg for msg in conversation_history
        if not _is_auto_memory_injection_message(msg)
    ]


def _strip_emotion_tag(text: str) -> str:
    raw = str(text or "")
    if raw.lstrip().startswith(EMOTION_TAG_PREFIX):
        parts = raw.split("\n", 1)
        return parts[1].strip() if len(parts) > 1 else ""
    return raw.strip()


def _normalize_user_text(text: str) -> str:
    cleaned = _strip_emotion_tag(text)
    cleaned = cleaned.replace("？", "?").replace("。", " ").replace("，", " ").replace("；", " ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _random_emotional_reply(scene: str) -> str:
    pool = EMOTIONAL_RESPONSE_POOL.get(scene) or EMOTIONAL_RESPONSE_POOL["generic_error"]
    return random.choice(pool)


def _is_small_talk(text: str) -> bool:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return False
    if EXECUTION_INTENT_RE.search(cleaned):
        return False
    return any(pattern.match(cleaned) for pattern in SMALL_TALK_PATTERNS)


def _tool_module_enabled(tool_name: str) -> bool:
    enabled = _current_config().get("tools", {}).get("enabled", {})
    module_name = tools.TOOL_TO_MODULE.get(tool_name)
    return bool(enabled.get(module_name, False)) if module_name else True


def _disabled_tool_reply(tool_name: str) -> str | None:
    if _tool_module_enabled(tool_name):
        return None
    module_name = tools.TOOL_TO_MODULE.get(tool_name)
    if module_name == "wechat_tools" or tool_name.startswith("wechat_"):
        return "微信工具已关闭，请在配置中启用微信工具后再使用。"
    if module_name == "amap_tools" or tool_name.startswith("amap_"):
        return "地图工具已关闭，请在配置中启用地图工具后再使用。"
    return f"工具已关闭: {tool_name}"


def _normalize_tool_result(fn_name: str, result) -> dict:
    if isinstance(result, dict) and "raw_text" in result and "structured_data" in result:
        normalized = dict(result)
        normalized.setdefault("tool_name", fn_name)
        normalized.setdefault("ok", True)
        return normalized

    raw_text = str(result or "")
    ok = not any(token in raw_text.lower() for token in ("error", "fail", "失败", "找不到", "未找到"))
    structured_data = {"content": raw_text}

    if fn_name == "memory_search":
        structured_data = {
            "memory_ids": _extract_memory_ids(raw_text),
            "summary": _extract_memory_summary(raw_text),
            "content": raw_text,
        }
    elif fn_name == "amap_route_plan":
        route_data = {"content": raw_text}
        for line in [line.strip() for line in raw_text.splitlines() if line.strip()]:
            if "起点" in line:
                route_data["origin"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif "终点" in line:
                route_data["destination"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif "距离" in line:
                route_data["distance"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif "预计耗时" in line:
                route_data["duration"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif "出行方式" in line:
                route_data["mode"] = line.split("：", 1)[-1].split(":", 1)[-1].strip()
        structured_data = route_data
    elif fn_name == "web_search":
        items = []
        current = None
        for line in raw_text.splitlines():
            stripped = line.strip()
            if re.match(r"^\d+\.\s+", stripped):
                if current:
                    items.append(current)
                current = {"title": re.sub(r"^\d+\.\s+", "", stripped)}
            elif current and ("链接" in stripped or "閾炬帴" in stripped):
                current["url"] = stripped.split("：", 1)[-1].split(":", 1)[-1].strip()
            elif current and ("摘要" in stripped or "鎽樿" in stripped):
                current["snippet"] = stripped.split("：", 1)[-1].split(":", 1)[-1].strip()
        if current:
            items.append(current)
        structured_data = {"results": items, "content": raw_text}

    return {
        "tool_name": fn_name,
        "ok": ok,
        "raw_text": raw_text,
        "structured_data": structured_data,
    }


def _document_from_tool_output(source_name: str, source_output: dict, user_segment: str = "") -> dict:
    structured = source_output.get("structured_data", {}) if isinstance(source_output, dict) else {}
    raw_text = str((source_output or {}).get("raw_text", "")).strip()
    title = "整理文档"
    summary = raw_text[:120] or "暂无摘要"
    bullet_lines: list[str] = []
    conclusion = "可直接用于保存、转发或继续加工。"

    if source_name == "memory_search":
        title = "记忆检索整理"
        summary = str(structured.get("summary") or raw_text[:120] or "未检索到明确摘要")
        for line in summary.splitlines():
            if line.strip():
                bullet_lines.append(f"- {line.strip()}")
        memory_ids = structured.get("memory_ids") or []
        if memory_ids:
            bullet_lines.append(f"- 相关记忆ID：{', '.join(memory_ids)}")
        conclusion = "如果结果仍然偏宽，可以补充时间、人名或场景继续检索。"
    elif source_name == "amap_route_plan":
        title = "路线规划整理"
        for key, label in (("origin", "出发地"), ("destination", "目的地"), ("distance", "距离"), ("duration", "耗时"), ("mode", "方式")):
            value = structured.get(key)
            if value:
                bullet_lines.append(f"- {label}：{value}")
        summary = "；".join(item[2:] for item in bullet_lines[:3]) or raw_text[:120] or "已完成路线整理"
        conclusion = "若要发送给他人，建议附上出发时间和交通偏好。"
    elif source_name == "web_search":
        title = "网页检索整理"
        for item in (structured.get("results") or [])[:5]:
            title_text = item.get("title", "未命名结果")
            snippet = item.get("snippet", "")
            bullet_lines.append(f"- {title_text}：{snippet}".rstrip("："))
        summary = bullet_lines[0][2:] if bullet_lines else (raw_text[:120] or "已完成检索整理")
        conclusion = "需要更准确结论时，可以继续打开具体页面精读。"
    else:
        bullet_lines = [f"- {line.strip()}" for line in raw_text.splitlines()[:6] if line.strip()]

    if user_segment and "文档" in user_segment and not title.endswith("文档"):
        title = f"{title}文档"
    bullets = "\n".join(bullet_lines) if bullet_lines else "- 暂无可结构化条目"
    formatted = DOCUMENT_TEMPLATE.format(
        title=title,
        summary=summary,
        bullets=bullets,
        conclusion=conclusion,
    )
    return {
        "title": title,
        "summary": summary,
        "bullets": bullet_lines,
        "conclusion": conclusion,
        "formatted_text": formatted,
    }


def _create_pending_action(action_type: str, tool_name: str, tool_args: dict, preview_text: str, meta: dict | None = None) -> str:
    with _PENDING_ACTION_LOCK:
        token = f"pending_{action_type}_{len(_PENDING_ACTIONS) + 1}"
        _PENDING_ACTIONS[token] = {
            "action_type": action_type,
            "tool_name": tool_name,
            "tool_args": dict(tool_args or {}),
            "preview_text": str(preview_text or "").strip(),
            "meta": dict(meta or {}),
        }
        return token


def _pop_pending_action(token: str) -> dict | None:
    with _PENDING_ACTION_LOCK:
        return _PENDING_ACTIONS.pop(token, None)


def _find_pending_action() -> tuple[str, dict] | tuple[None, None]:
    with _PENDING_ACTION_LOCK:
        for token, payload in _PENDING_ACTIONS.items():
            return token, dict(payload)
    return None, None


def _set_resumable_chain(payload: dict | None) -> None:
    global _RESUMABLE_CHAIN
    _RESUMABLE_CHAIN = dict(payload or {})


def _get_resumable_chain() -> dict:
    return dict(_RESUMABLE_CHAIN)


def _clear_resumable_chain() -> None:
    global _RESUMABLE_CHAIN
    _RESUMABLE_CHAIN = {}


def _resolve_confirmation_intent(user_input: str) -> tuple[str, str | None]:
    cleaned = _normalize_user_text(user_input).lower()
    token, _payload = _find_pending_action()
    if not token:
        return "", None
    if cleaned in {"y", "yes", "确认", "确定", "继续", "发送", "执行", "好", "可以"}:
        return "confirm", token
    if cleaned in {"n", "no", "取消", "先别", "不要", "停止"}:
        return "cancel", token
    return "", None


def _env_value(name: str) -> str:
    _reload_runtime_env()
    return os.getenv(name, "").strip()


def _alias_is_configured(alias: str) -> bool:
    env_key = _ROUTE_ALIAS_ENV_MAP.get(str(alias or "").strip())
    if not env_key:
        return False
    return bool(_env_value(env_key))


def _detect_route_mode(text: str) -> str:
    cleaned = _normalize_user_text(text)
    if any(token in cleaned for token in ("打车", "驾车", "开车", "开车去")):
        return "driving"
    if any(token in cleaned for token in ("步行", "走路", "走过去")):
        return "walking"
    return "transit"


def _extract_route_pair(text: str) -> tuple[str, str]:
    cleaned = _normalize_user_text(text)
    match = _ROUTE_PAIR_RE.search(cleaned)
    if not match:
        return "", ""
    origin = re.sub(r"[，。！？?；;、\s]+$", "", match.group("origin").strip())
    destination = re.sub(r"[，。！？?；;、\s]+$", "", match.group("destination").strip())
    return origin, destination


def _extract_route_origin(text: str) -> str:
    cleaned = _normalize_user_text(text)
    patterns = [
        r"从(?P<origin>.+?)(?:出发)?(?:到|去|前往).*$",
        r"(?P<origin>.+?)(?:出发去|去|前往).*$",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if not match:
            continue
        origin = re.sub(r"[，。！？?；;、\s]+$", "", match.group("origin").strip())
        origin = re.sub(r"^(请问|帮我|麻烦你|请帮我|先帮我|规划)", "", origin).strip()
        if origin:
            return origin
    return ""


def _extract_route_origin(text: str) -> str:
    cleaned = _normalize_user_text(text)
    patterns = [
        r"从(?P<origin>.+?)(?:出发)?(?:到|去|前往).*$",
        r"(?P<origin>.+?)(?:出发去|去|前往).*$",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            origin = re.sub(r"[，。！？?；;、\s]+$", "", match.group("origin").strip())
            origin = re.sub(r"^(请问|帮我|麻烦你|请帮我|先帮我|规划)", "", origin).strip()
            if origin:
                return origin
    return ""


def _extract_route_destination(text: str) -> str:
    _, explicit_destination = _extract_route_pair(text)
    if explicit_destination:
        return explicit_destination

    normalized = _normalize_user_text(text).replace(" ?", "?")
    suffixes = ["要怎么走", "怎么走", "如何走", "怎么去", "如何去", "路怎么走", "怎么坐车", "坐几路", "导航", "路线"]
    for suffix in suffixes:
        if normalized.endswith(suffix):
            body = normalized[: -len(suffix)].strip(" ?")
            for prefix in ("我想去", "我要去", "想去", "导航到", "导航去", "去", "到"):
                if body.startswith(prefix):
                    body = body[len(prefix):].strip()
                    break
            body = re.sub(r"^(请问|一下|帮我|麻烦你|想问下)", "", body).strip()
            body = re.sub(r"[，。！？?；;、\s]+$", "", body)
            if body:
                return body
    fallback = normalized
    for token in ("我想去", "我要去", "想去", "导航到", "导航去", "去", "到", "请问", "帮我", "麻烦你"):
        fallback = fallback.replace(token, " ")
    for token in ("要怎么走", "怎么走", "如何走", "怎么去", "如何去", "路怎么走", "怎么坐车", "坐几路", "导航", "路线"):
        fallback = fallback.replace(token, " ")
    fallback = re.sub(r"\s+", " ", fallback).strip(" ?")
    fallback = re.sub(r"[，。！？?；;、\s]+$", "", fallback)
    if fallback:
        return fallback
    return ""


def _extract_food_location(text: str) -> str:
    cleaned = _normalize_user_text(text)
    patterns = [
        r"(?P<location>.+?)附近(?:的)?(?:咖啡店|咖啡馆|甜品店|餐厅|饭店|馆子|商场|美食|吃的)",
        r"(.+?)附近有什么好吃",
        r"(.+?)附近吃什么",
        r"(.+?)附近.*(?:餐厅|饭店|馆子|商场|美食|咖啡店|咖啡馆|甜品店)",
        r"在(.+?)(?:吃什么|找吃的|有什么好吃)",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            location = re.sub(r"[，。！？?；;、\s]+$", "", match.group(1).strip())
            if location:
                return location
    return ""


def _extract_food_preference(text: str) -> str:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return ""
    keywords = [
        "咖啡店", "咖啡馆", "咖啡", "奶茶店", "奶茶", "甜品店", "甜品",
        "餐厅", "饭店", "馆子", "火锅", "烧烤", "烤肉", "日料", "寿司",
        "韩餐", "西餐", "快餐", "简餐", "小吃", "商场",
    ]
    for keyword in keywords:
        if keyword in cleaned:
            return keyword
    return ""


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", str(name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "未命名文档"


def _sanitize_file_path(path: str) -> str:
    return str(path or "").strip().strip("`'\"“”‘’，,。.；; ")


def _extract_file_request(text: str) -> dict | None:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return None

    # 读取类请求不要被“写入/写了什么”之类的词误判成写文件。
    if _extract_file_read_request(cleaned):
        return None
    if re.search(r"(读取|读一下|查看|打开看看|第一行|第\d+行|写了什么)", cleaned):
        return None

    # 像“记录一下我的学校地址是……”这类句子属于长期记忆，不应被文件规则抢走。
    if _extract_memory_save_request(cleaned):
        return None

    file_markers = ("桌面", "文件", "文档", "笔记", "报告", "清单", "txt", "md", "word", "docx")
    action_markers = ("写入", "写到", "写成", "写下", "写个", "写一份", "写一篇", "写一段", "创建", "生成", "新建", "保存", "导出", "整理", "汇总", "总结", "做成", "编成")
    if not any(marker in cleaned for marker in file_markers):
        return None
    if not any(marker in cleaned for marker in action_markers):
        return None

    title = ""
    content = ""
    explicit_content = False
    filename_match = re.search(
        r"(?:创建|新建|生成|保存|写到|写入|导出)?\s*(?P<name>[^\\/:*?\"<>|，。；;：:\s]+?\.(?:txt|md|json|csv|log|docx?))",
        cleaned,
        re.I,
    )
    if filename_match:
        title = str(filename_match.group("name") or "").strip()
        content_match = re.search(r"(?:内容是|内容为|写入|写上)\s*(?P<content>.+)$", cleaned)
        if content_match:
            content = str(content_match.group("content") or "").strip()
            explicit_content = True
    for key in ("标题是", "标题为", "文件名是", "文件名为", "名字是", "名字为"):
        if title:
            break
        if key in cleaned:
            tail = cleaned.split(key, 1)[1].strip()
            if "内容是" in tail:
                title, content = tail.split("内容是", 1)
                explicit_content = True
            elif "内容为" in tail:
                title, content = tail.split("内容为", 1)
                explicit_content = True
            else:
                title = tail
            break

    if not title:
        title = "桌面文档"
    if not content:
        content = cleaned
    return {"title": title.strip(" ,，。;；"), "content": content.strip(), "explicit_content": explicit_content}


def _extract_file_read_request(text: str) -> dict | None:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return None
    match = re.search(
        r"^(?:请)?(?:帮我)?(?:读取|读一下|打开看看|查看)\s*[`\"“”']?(?P<file_path>[A-Za-z]:\\.*?\.(?:txt|md|json|py|csv|log|docx?))[`\"“”']?(?:[，。！？?；;、\s].*)?$",
        cleaned,
        re.I,
    )
    if not match:
        return None
    file_path = str(match.group("file_path") or "").strip(" ：:，,。.；; ")
    if not file_path:
        return None
    if not re.search(r"\.(?:txt|md|json|py|csv|log|docx?)$", file_path, re.I):
        return None
    return {"file_path": file_path}


def _extract_file_list_request(text: str) -> dict | None:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return None
    if not re.search(r"(列出|查看|看一下|显示).*(目录|文件)", cleaned):
        return None
    directory = "."
    patterns = [
        r"(?:目录|文件夹)\s*(?P<directory>[A-Za-z]:\\[^，。；;]*)",
        r"(?:目录|文件夹)\s*(?P<directory>\.[^，。；;]*)",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            directory = str(match.group("directory") or "").strip()
            break
    return {"directory": directory or "."}


def _extract_command_request(text: str) -> dict | None:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return None
    patterns = [
        r"(?:运行命令|执行命令|运行|执行)\s*[`\"“”']?(?P<command>[^`\"“”']+)[`\"“”']?",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if not match:
            continue
        command = str(match.group("command") or "").strip(" ：:，,。.；; ")
        command = re.split(r"(?:只返回|返回前|然后|再|并且)", command, maxsplit=1)[0].strip()
        if command:
            return {"command": command}
    return None


def _extract_memory_save_request(text: str) -> dict | None:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return None

    content = cleaned
    explicit = bool(_MEMORY_SAVE_RE.search(cleaned))
    preference = bool(_MEMORY_PREFERENCE_RE.search(cleaned))
    profile_fact = any(
        pattern in cleaned
        for pattern in (
            "我的学校是", "我学校是", "我的学校地址是", "我学校地址是",
            "我的地址是", "我住在", "我的家在", "我是", "我叫",
            "我的名字是", "我的专业是", "我是学", "我的学院是",
        )
    )
    if (
        preference
        and not explicit
        and any(token in cleaned for token in ("什么", "啥", "哪种", "哪款", "吗", "？", "?"))
    ):
        preference = False
    if not explicit and not preference and not profile_fact:
        return None

    if explicit:
        for marker in ("帮我记住", "记到记忆里", "保存记忆", "记录一下", "记录下", "记一下", "记下来", "记住", "存一下"):
            if marker in content:
                before, after = content.split(marker, 1)
                before = before.strip(" :：，。;；")
                after = after.strip(" :：，。;；")
                content = after or before
                break

    if not content:
        return None

    normalized_content = content
    normalized_content = re.sub(r"^(记录一下|记录下)\s*", "", normalized_content).strip()
    replacements = (
        ("我最喜欢", "用户最喜欢"),
        ("我喜欢", "用户喜欢"),
        ("我爱喝", "用户爱喝"),
        ("我爱吃", "用户爱吃"),
        ("我不喜欢", "用户不喜欢"),
        ("我讨厌", "用户讨厌"),
        ("我习惯", "用户习惯"),
        ("我常喝", "用户常喝"),
        ("我常吃", "用户常吃"),
    )
    for src, dst in replacements:
        if normalized_content.startswith(src):
            normalized_content = dst + normalized_content[len(src):]
            break

    title = "用户偏好"
    tags = ["user_info", "preference"]
    if profile_fact:
        title = "用户信息"
        tags = ["user_info"]
        if any(token in normalized_content for token in ("学校", "校区", "学院", "专业")):
            title = "教育信息"
            tags.append("education")
        elif any(token in normalized_content for token in ("地址", "住在", "家在")):
            title = "地址信息"
            tags.append("address")
        elif any(token in normalized_content for token in ("我叫", "名字")):
            title = "身份信息"
            tags.append("identity")
    if any(token in normalized_content for token in ("饮料", "果汁", "咖啡", "奶茶", "可乐", "茶")):
        title = "饮料喜好"
        tags = ["user_info", "preference", "drink"]
    elif any(token in normalized_content for token in ("吃", "菜", "米饭", "面", "火锅", "烧烤", "水果")):
        title = "饮食喜好"
        tags = ["user_info", "preference", "food"]
    return {"title": title, "content": normalized_content, "tags": tags}


def _extract_memory_query(text: str) -> str:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return ""
    is_saved_memory_reference = bool(_EXPLICIT_MEMORY_LOOKUP_RE.search(cleaned) or _MEMORY_CONTEXT_NEED_RE.search(cleaned))
    if not is_saved_memory_reference and (
        _MEMORY_SAVE_RE.search(cleaned)
        or any(token in cleaned for token in ("记住", "保存", "记录", "记下来", "记一下", "记到记忆里", "帮我记住"))
    ):
        return ""
    if not (
        _MEMORY_QUERY_RE.search(cleaned)
        or _MEMORY_PREFERENCE_QUERY_RE.search(cleaned)
        or any(token in cleaned for token in (
            "饮品偏好", "饮料偏好", "保存过", "之前保存过", "以前保存过",
            "之前存过", "我的记忆", "帮我回忆", "根据我之前保存过", "根据之前保存过",
        ))
    ):
        return ""
    if re.search(r"\bA/B\b|实验", cleaned, re.I) and any(token in cleaned for token in ("饮品偏好", "饮料偏好", "饮品", "饮料")):
        return "A/B 实验 饮品偏好"
    if any(token in cleaned for token in ("饮料", "饮品", "果汁", "咖啡", "奶茶", "喝")) and any(token in cleaned for token in ("偏好", "喜好", "推荐", "保存过", "之前", "以前", "记忆")):
        return "用户 饮料 喜好"
    if any(token in cleaned for token in ("吃", "食物", "口味", "菜", "水果")):
        return "用户 饮食 喜好"
    return cleaned


def _recent_memory_activity(turns: int = 5) -> bool:
    recent = conversation_history[-max(turns * 2, 1):]
    for msg in recent:
        content = str(msg.get("content", "") if isinstance(msg, dict) else "")
        name = str(msg.get("name", "") if isinstance(msg, dict) else "")
        if _MEMORY_TOOL_RE.search(content) or name.startswith("memory_"):
            return True
    return False


def _just_saved_memory(turns: int = 2) -> bool:
    recent = conversation_history[-max(turns * 2, 1):]
    for msg in recent:
        content = str(msg.get("content", "") if isinstance(msg, dict) else "")
        name = str(msg.get("name", "") if isinstance(msg, dict) else "")
        if name == "memory_save" or "memory_save" in content or "已保存" in content or "保存记忆" in content:
            return True
    return False


def _is_memory_followup_candidate(text: str) -> bool:
    cleaned = _normalize_user_text(text)
    if not cleaned or _EXPLICIT_WEB_REQUEST_RE.search(cleaned):
        return False
    if _extract_memory_query(cleaned):
        return True
    if _SEARCH_INTENT_RE.search(cleaned) and _recent_memory_activity(5):
        return True
    if _just_saved_memory(2) and any(token in cleaned for token in (
        "推荐", "这个", "这些", "它", "他", "她", "那", "刚才", "根据", "适合", "怎么", "哪个", "什么",
    )):
        return True
    return False


def _build_contextual_memory_query(text: str) -> str:
    explicit = _extract_memory_query(text)
    if explicit:
        return explicit
    cleaned = _normalize_user_text(text)
    if any(token in cleaned for token in ("饮料", "饮品", "果汁", "咖啡", "奶茶", "喝")):
        return "用户 饮料 喜好"
    if any(token in cleaned for token in ("吃", "餐厅", "饭", "口味", "菜", "水果")):
        return "用户 饮食 喜好"
    return cleaned


def _extract_web_search_query(text: str) -> str:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return ""

    patterns = [
        r"^(?:请)?(?:帮我)?(?:联网|上网|网页)?搜索(?:一下)?[:：\s]*(?P<query>.+)$",
        r"^(?:请)?(?:帮我)?(?:联网|上网|网页)?查(?:一下)?[:：\s]*(?P<query>.+)$",
        r"^(?:请)?(?:帮我)?搜一下[:：\s]*(?P<query>.+)$",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned, re.I)
        if not match:
            continue
        query = str(match.group("query") or "").strip(" ：:，,。.；; ")
        if query:
            return query
    return ""


def _extract_direct_wechat_message(text: str) -> dict | None:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return None

    patterns = [
        r"给(?P<contact>[^，。:：!?；\s]+)\s*发(?:微信|消息)?\s*[：:]\s*(?P<message>.+)$",
        r"给(?P<contact>[^，。:：!?；\s]+)\s*发(?:微信|消息)?\s*[：:]\s*(?P<message>.+)$",
        r"把(?P<message>.+?)发给(?P<contact>[^，。:：!?；\s]+)$",
        r"(?:发给|发送给|发到|转给|微信发给|微信发到)(?P<contact>[^，。:：!?；\s]+)\s*[:：]\s*(?P<message>.+)$",
        r"(?:发给|发送给|发到|转给|微信发给|微信发到)(?P<contact>[^，。:：!?；\s]+)\s*(?:内容是|内容为)\s*(?P<message>.+)$",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if not match:
            continue
        contact = str(match.group("contact") or "").strip()
        message = str(match.group("message") or "").strip()
        if contact and message:
            return {"contact": contact, "message": message}
    return None


def _extract_wechat_contact(text: str) -> str:
    cleaned = _normalize_user_text(text)
    patterns = [
        r"(?:发给|发送给|发到|转给|微信发给|微信发到)(?P<contact>[^，。,.!?？；\s]+)",
        r"给(?P<contact>[^，。,.!?？；\s]+)发",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            contact = str(match.group("contact") or "").strip()
            if contact:
                return contact
    return ""


def _split_chain_segments(text: str) -> list[str]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []
    pieces = re.split(r"\s*(?:然后|接着|随后|之后|并且|同时|顺便|最后|再来|再)\s*", cleaned)
    return [piece.strip(" ，,。.!！？?;；:：") for piece in pieces if piece.strip(" ，,。.!！？?;；:：")]


def _infer_memory_followup_chain(text: str) -> list[dict]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []
    memory_query = _extract_memory_query(cleaned)
    if not memory_query:
        return []

    steps: list[dict] = [{
        "kind": "tool",
        "name": "memory_search",
        "args": {"query": memory_query, "top_k": 3},
        "route_kind": "memory_query",
        "segment": cleaned,
    }]

    file_request = _extract_file_request(cleaned)
    if file_request:
        desktop_dir = os.path.join(r"C:\Users\33059", "Desktop")
        filename = _sanitize_filename(file_request["title"])
        if not os.path.splitext(filename)[1]:
            filename += ".txt"
        steps.append({
            "kind": "tool",
            "name": "write_file",
            "args": {
                "file_path": os.path.join(desktop_dir, filename),
                "content": file_request["content"],
            },
            "route_kind": "file",
            "segment": cleaned,
        })
    return steps if len(steps) > 1 else []


def _plan_tool_chain(text: str) -> list[dict]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []

    direct_wechat = _extract_direct_wechat_message(cleaned)
    if direct_wechat:
        return [
            {
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": direct_wechat["contact"]},
                "route_kind": "wechat",
                "segment": cleaned,
            },
            {
                "kind": "tool",
                "name": "wechat_fill_message",
                "args": {"message": direct_wechat["message"]},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "",
            },
        ]

    inferred = _infer_memory_followup_chain(cleaned)
    if inferred:
        steps: list[dict] = list(inferred)
    else:
        segments = _split_chain_segments(cleaned)
        if not segments:
            segments = [cleaned]

        steps = []
        for segment in segments:
            resolved = _local_intent_resolution(segment)
            if not resolved or resolved.get("kind") != "tool":
                continue
            if steps and steps[-1].get("name") == resolved.get("name") and steps[-1].get("args") == resolved.get("args"):
                continue
            resolved["segment"] = segment
            steps.append(resolved)

    contact = _extract_wechat_contact(cleaned)
    if contact and steps:
        content_source_step = steps[-1]["name"] if steps else ""
        if not any(step.get("name") == "wechat_open_contact" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": contact},
                "route_kind": "wechat",
                "segment": cleaned,
            })
        if not any(step.get("name") == "wechat_fill_message" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_fill_message",
                "args": {"message": "{last_result}"},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": content_source_step,
            })
    return steps


def _extract_weather_location(text: str) -> str:
    cleaned = _normalize_user_text(text)
    patterns = [
        r"(?:查询|查一下|查下|看看|看看一下|请问)?(?P<location>.+?)(?:现在)?(?:的)?天气",
        r"(?:查询|查一下|查下|看看|看看一下|请问)?(?P<location>.+?)(?:现在)?(?:的)?天气(?:怎么样|如何|咋样)?\??$",
        r"(.+?)天气(?:怎么样|如何|咋样)?\??$",
        r"(.+?)气温(?:多少|怎么样)?\??$",
        r"(.+?)(?:会不会下雨|下雨吗)\??$",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            location = re.sub(r"[，。！？?；;、\s]+$", "", match.group(1).strip())
            location = re.sub(r"^(请问|帮我查下|查下|看看)", "", location).strip()
            if location:
                return location
    return ""


def _build_route_followup_reply(destination: str, mode: str, origin: str = "", origin_alias_missing: bool = False) -> str:
    destination_text = str(destination or "").strip() or "这个地方"
    mode_label = {"transit": "公交/地铁", "driving": "打车/驾车", "walking": "步行"}.get(mode, "路线")
    if origin_alias_missing and origin:
        return (
            f"我理解你是想去“{destination_text}”，而且出发地大概是“{origin}”。\n"
            f"不过这个常用地点现在还没配置具体地址，所以我先不乱给你路线。你直接告诉我“{origin}”的详细位置，"
            f"或者直接说一句“从哪里到哪里”，我就按 {mode_label} 继续帮你整理。这样理解是不是你的本意？"
        )
    return (
        f"我理解你是想去“{destination_text}”。\n"
        f"为了避免我因为语音识别偏差直接查错路线，你再告诉我一下出发地吧；"
        f"如果你已经想好是 {mode_label}，也可以一起告诉我，我就按那个继续。这样理解是不是你的本意？"
    )


def _local_intent_resolution(user_input: str) -> dict | None:
    text = _normalize_user_text(user_input)
    if not text:
        return None

    if _MEMORY_SAVE_RE.search(text):
        memory_save_request = _extract_memory_save_request(text)
        if not memory_save_request:
            memory_save_request = {
                "content": text,
                "title": "用户偏好",
                "tags": ["user_info", "preference"],
            }
        _memory_route_log(
            "intent_memory_save",
            text,
            source="memory_explicit",
            title=memory_save_request["title"],
            tags=",".join(memory_save_request.get("tags", ["user_info"])),
        )
        return {
            "kind": "tool",
            "name": "memory_save",
            "args": {
                "content": memory_save_request["content"],
                "title": memory_save_request["title"],
                "importance": 5,
                "tags": memory_save_request.get("tags", ["user_info"]),
            },
            "route_kind": "memory_save",
        }

    profile_markers = (
        "我的学校是", "我学校是", "我的学校地址是", "我学校地址是",
        "我的地址是", "我住在", "我的家在", "我叫", "我的名字是",
        "我的专业是", "我的学院是",
    )
    if any(marker in text for marker in profile_markers):
        memory_save_request = {
            "content": text,
            "title": "用户信息",
            "tags": ["user_info"],
        }
        if any(token in text for token in ("学校", "校区", "学院", "专业")):
            memory_save_request["title"] = "教育信息"
            memory_save_request["tags"] = ["user_info", "education"]
        elif any(token in text for token in ("地址", "住在", "家在")):
            memory_save_request["title"] = "地址信息"
            memory_save_request["tags"] = ["user_info", "address"]
        elif any(token in text for token in ("我叫", "名字")):
            memory_save_request["title"] = "身份信息"
            memory_save_request["tags"] = ["user_info", "identity"]
        _memory_route_log(
            "intent_memory_save",
            text,
            source="profile_marker",
            title=memory_save_request["title"],
            tags=",".join(memory_save_request["tags"]),
        )
        return {
            "kind": "tool",
            "name": "memory_save",
            "args": {
                "content": memory_save_request["content"],
                "title": memory_save_request["title"],
                "importance": 5,
                "tags": memory_save_request["tags"],
            },
            "route_kind": "memory_save",
        }

    memory_save_request = _extract_memory_save_request(text)
    if memory_save_request:
        _memory_route_log(
            "intent_memory_save",
            text,
            source="memory_rule",
            title=memory_save_request["title"],
            tags=",".join(memory_save_request.get("tags", ["user_info"])),
        )
        return {
            "kind": "tool",
            "name": "memory_save",
            "args": {
                "content": memory_save_request["content"],
                "title": memory_save_request["title"],
                "importance": 5,
                "tags": memory_save_request.get("tags", ["user_info"]),
            },
            "route_kind": "memory_save",
        }

    memory_query = _extract_memory_query(text)
    if memory_query and _EXPLICIT_MEMORY_LOOKUP_RE.search(text):
        return {
            "kind": "tool",
            "name": "memory_search",
            "args": {
                "query": memory_query,
                "top_k": 3,
            },
            "route_kind": "memory_query",
        }

    if memory_query and _MEMORY_CONTEXT_NEED_RE.search(text):
        return None

    explicit_web_query = _extract_web_search_query(text)
    if explicit_web_query and (_EXPLICIT_WEB_SEARCH_RE.search(text) or _EXPLICIT_WEB_REQUEST_RE.search(text)):
        return {
            "kind": "tool",
            "name": "web_search",
            "args": {"query": explicit_web_query},
            "route_kind": "web_search",
        }

    if memory_query:
        return {
            "kind": "tool",
            "name": "memory_search",
            "args": {
                "query": memory_query,
                "top_k": 3,
            },
            "route_kind": "memory_query",
        }

    destination = _extract_route_destination(text)
    if destination and (_ROUTE_QUERY_RE.search(text) or any(token in text for token in ("我想去", "我要去", "导航到", "导航去"))):
        if any(token in text for token in ("检索", "记忆", "保存的", "之前保存过", "再把", "并把", "再写", "写入")):
            return None
        origin, _ = _extract_route_pair(text)
        mode = _detect_route_mode(text)
        if not origin:
            return {"kind": "reply", "route_kind": "route", "reply": _build_route_followup_reply(destination, mode)}
        if origin in _ROUTE_ALIAS_ENV_MAP and not _alias_is_configured(origin):
            return {
                "kind": "reply",
                "route_kind": "route",
                "reply": _build_route_followup_reply(destination, mode, origin=origin, origin_alias_missing=True),
            }
        return {
            "kind": "tool",
            "name": "amap_route_plan",
            "args": {"origin": origin, "destination": destination, "mode": mode},
            "route_kind": "route",
        }

    if _WEATHER_QUERY_RE.search(text):
        location = _extract_weather_location(text)
        if location:
            return {
                "kind": "tool",
                "name": "amap_weather",
                "args": {"city_or_adcode": location},
                "route_kind": "weather",
            }
        return {
            "kind": "reply",
            "route_kind": "weather",
            "reply": "我大概听出来你是在问天气，不过地点还不够明确。你直接告诉我城市名，我马上按那个继续查。"
        }

    if _FOOD_QUERY_RE.search(text):
        location = _extract_food_location(text)
        preference = _extract_food_preference(text)
        if location:
            return {
                "kind": "tool",
                "name": "amap_nearby_food_search",
                "args": {"location": location, "preference": preference},
                "route_kind": "food",
            }
        return {
            "kind": "reply",
            "route_kind": "food",
            "reply": "我猜你是在问附近吃什么，不过我还没听清你说的是哪个地方。你补一个地点，我就按那个继续帮你筛。"
        }

    command_request = _extract_command_request(text)
    if command_request:
        return {
            "kind": "tool",
            "name": "run_command",
            "args": {"command": command_request["command"]},
            "route_kind": "system",
        }

    web_query = _extract_web_search_query(text)
    if web_query:
        return {
            "kind": "tool",
            "name": "web_search",
            "args": {"query": web_query},
            "route_kind": "web_search",
        }

    file_read_request = _extract_file_read_request(text)
    if file_read_request:
        return {
            "kind": "tool",
            "name": "read_file",
            "args": {"file_path": file_read_request["file_path"]},
            "route_kind": "file",
        }

    file_list_request = _extract_file_list_request(text)
    if file_list_request:
        return {
            "kind": "tool",
            "name": "list_files",
            "args": {"directory": file_list_request["directory"]},
            "route_kind": "file",
        }

    file_request = _extract_file_request(text)
    if file_request:
        desktop_dir = os.path.join(r"C:\Users\33059", "Desktop")
        filename = _sanitize_filename(file_request["title"])
        if not os.path.splitext(filename)[1]:
            filename += ".txt"
        return {
            "kind": "tool",
            "name": "write_file",
            "args": {
                "file_path": os.path.join(desktop_dir, filename),
                "content": file_request["content"],
            },
            "route_kind": "file",
        }

    return None


def _local_tool_route(user_input: str) -> tuple[str, dict, str] | None:
    resolved = _local_intent_resolution(user_input)
    if resolved and resolved.get("kind") == "tool":
        return resolved["name"], resolved["args"], resolved["route_kind"]
    return None


def _friendly_fallback_reply(user_input: str, reason: str = "") -> str:
    text = _strip_emotion_tag(user_input)
    local_resolution = _local_intent_resolution(user_input)
    reason_text = str(reason or "").strip()

    if local_resolution and local_resolution.get("kind") == "reply":
        return str(local_resolution.get("reply", "")).strip()

    if local_resolution and local_resolution.get("kind") == "tool":
        fn_args = local_resolution.get("args", {})
        route_kind = local_resolution.get("route_kind")
        if route_kind == "route":
            destination = str(fn_args.get("destination", "")).strip() or "目标地点"
            mode = str(fn_args.get("mode", "transit")).strip().lower()
            mode_label = {"transit": "公交/地铁", "driving": "打车/驾车", "walking": "步行"}.get(mode, "路线")
            if "engine_response_data_error" in reason_text.lower():
                return (
                    f"我理解你是想去“{destination}”，只是刚才路线服务返回得不太正常。\n"
                    f"我先不把底层报错甩给你了。你如果愿意，可以再确认一下出发地，或者直接告诉我是想查 {mode_label}，"
                    "我就按那个方向继续帮你补一版。这样理解是不是你的本意？"
                )
            return (
                f"我大概明白你的意思啦，你应该是在问怎么去“{destination}”。"
                "刚才路线服务这边没有稳定返回结果，我先不让你空等了。\n"
                "你是想查公交/地铁路线、打车路线，还是步行路线？如果你愿意，也可以直接告诉我你的出发地，我马上按那个继续帮你整理。"
            )
        if route_kind == "weather":
            location = str(fn_args.get("city_or_adcode", "")).strip() or "这个地方"
            return (
                f"我猜你的意思是在问“{location}”的天气，不过刚才查询服务没有顺利返回。"
                "要不要我改成给你一个更简短的天气意图确认，或者你再补一句具体城市名，我继续帮你查？"
            )
        if route_kind == "food":
            location = str(fn_args.get("location", "")).strip() or "附近"
            return (
                f"我猜你是在问“{location}”附近有什么吃的，不过刚才检索服务这边没顺利拿到结果。"
                "如果这是你的本意，你可以再告诉我想吃火锅、简餐还是咖啡甜点，我就按这个方向继续帮你筛。"
            )

    lowered = reason_text.lower()
    if "timed out" in lowered or "timeout" in lowered:
        return (
            "刚才这次调用有点卡住了，我先不让你一直等结果。\n"
            "如果你愿意，我可以先按你这句话的大意继续帮你处理，或者你换成更短的一句再说一次，我会优先走更稳的路径。"
        )

    return (
        "我大概理解你的意思了，只是刚才这一步没有稳定跑通。\n"
        "我可以先按相近意图继续帮你处理，也可以先和你确认一下你真正想查的是什么，你看这是不是你的本意？"
    )


def _run_tool_step(fn_name: str, fn_args: dict) -> str:
    if fn_name in tools.AVAILABLE_TOOLS:
        return str(tools.AVAILABLE_TOOLS[fn_name](**fn_args))
    return f"错误：找不到工具 {fn_name}"


def _extract_memory_ids(result_text: str) -> list[str]:
    if not result_text:
        return []
    ids = re.findall(r"\bID[:：]\s*([0-9a-fA-F]{6,16})\b", str(result_text))
    ordered: list[str] = []
    seen = set()
    for memory_id in ids:
        if memory_id in seen:
            continue
        seen.add(memory_id)
        ordered.append(memory_id)
    return ordered


def _extract_memory_summary(result_text: str) -> str:
    text = str(result_text or "").strip()
    if not text:
        return ""
    lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if any(marker in line for marker in ("记忆检索", "ID:", "ID：", "相关度", "重要度", "时间:", "时间：", "标签:", "标签：")):
            continue
        if line.startswith("摘要:") or line.startswith("摘要："):
            lines.append(line.split(":", 1)[-1].split("：", 1)[-1].strip())
            continue
        if line.startswith("[") and "]" in line:
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _is_memory_only_answer_request(text: str) -> bool:
    cleaned = _normalize_user_text(text)
    return bool(_EXPLICIT_MEMORY_LOOKUP_RE.search(cleaned) and "只回答" in cleaned)


def _extract_ab_drink_preference(memory_summary: str) -> str:
    text = str(memory_summary or "").strip()
    if not text:
        return ""
    patterns = [
        r"(?:我的)?实验饮品偏好是(?P<drink>.*?)(?:\s+我的实验目的地|[。；;\n]|$)",
        r"(?:我的)?A/B\s*实验饮品偏好是(?P<drink>.*?)(?:\s+我的实验目的地|[。；;\n]|$)",
        r"(?:饮品|饮料)偏好是(?P<drink>.*?)(?:\s+我的实验目的地|[。；;\n]|$)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if not match:
            continue
        drink = str(match.group("drink") or "").strip(" ：:，,。.；; ")
        if drink:
            return drink
    return ""


def _answer_memory_only_request(user_input: str, memory_result: str) -> str:
    summary = _extract_memory_summary(memory_result)
    if not summary:
        return memory_result
    drink = _extract_ab_drink_preference(summary)
    if drink and re.search(r"\bA/B\b|实验", _normalize_user_text(user_input), re.I):
        return drink
    client = _get_client()
    model = _get_model_name()
    messages = [
        {
            "role": "system",
            "content": "你只从给定记忆摘要中提取答案。不要解释，不要加前后缀，不要提及记忆检索。用户要求只回答内容时，只输出内容本身。",
        },
        {
            "role": "user",
            "content": f"用户问题：{user_input}\n\n记忆摘要：\n{summary}",
        },
    ]
    reply = _chat_create(client, model, messages, include_tools=False).choices[0].message.content
    return (reply or "").strip() or summary


def _answer_with_memory_context(user_input: str, memory_result: str) -> str:
    summary = _extract_memory_summary(memory_result)
    if not summary:
        return memory_result
    drink = _extract_ab_drink_preference(summary)
    if drink and re.search(r"\bA/B\b|实验", _normalize_user_text(user_input), re.I):
        return f"推荐{drink}。它符合你之前保存过的 A/B 实验饮品偏好，也适合开会时喝。"
    client = _get_client()
    model = _get_model_name()
    messages = [
        {
            "role": "system",
            "content": "你根据给定的长期记忆摘要回答用户问题。回答要直接、简洁，并明确利用记忆中的偏好。",
        },
        {
            "role": "user",
            "content": f"用户问题：{user_input}\n\n相关长期记忆摘要：\n{summary}",
        },
    ]
    reply = _chat_create(client, model, messages, include_tools=False).choices[0].message.content
    return (reply or "").strip() or summary


def _parse_date_text(date_text: str) -> datetime | None:
    text = str(date_text or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def _extract_user_info_date(text: str) -> datetime | None:
    cleaned = _normalize_user_text(text)
    patterns = [
        r"(?:信息时间|截至|截止|到)\s*[:：]?\s*(?P<date>\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        r"(?P<date>\d{4}[-/]\d{1,2}[-/]\d{1,2})",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            parsed = _parse_date_text(match.group("date"))
            if parsed:
                return parsed
    return None


def _extract_python_release_evidence(raw_text: str) -> dict:
    text = str(raw_text or "")
    versions = re.findall(r"Python\s+(\d+\.\d+(?:\.\d+)?)", text, re.I)
    release_dates = []
    for match in re.finditer(
        r"(?:Release Date|Released|发布日期|发布于|发布时间)\s*[:：]?\s*([A-Z][a-z]+ \d{1,2}, \d{4}|\d{4}[-/]\d{1,2}[-/]\d{1,2})",
        text,
        re.I,
    ):
        parsed = _parse_date_text(match.group(1))
        if parsed:
            release_dates.append(parsed)
    official_sources = []
    for line in text.splitlines():
        if "python.org" not in line.lower():
            continue
        if "docs.python.org" in line.lower() or "python.org/downloads" in line.lower():
            official_sources.append(line.strip())
    return {
        "versions": versions,
        "release_dates": release_dates,
        "official_sources": official_sources,
    }


def _latest_version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in str(version).split(".") if part.isdigit())


def _answer_python_release_web_result(user_input: str, web_result: str) -> str:
    cleaned = _normalize_user_text(user_input)
    if "python" not in cleaned.lower() or not re.search(r"\d+\.\d+", cleaned):
        return ""
    if not any(token in cleaned for token in ("发布", "release", "版本", "已发布", "是否已经发布")):
        return ""

    evidence = _extract_python_release_evidence(web_result)
    versions = evidence.get("versions") or []
    release_dates = evidence.get("release_dates") or []
    official_sources = evidence.get("official_sources") or []
    requested_versions = re.findall(r"Python\s*(\d+\.\d+(?:\.\d+)?)", cleaned, re.I)
    target_version = requested_versions[-1] if requested_versions else (max(versions, key=_latest_version_key) if versions else "")
    if not target_version:
        return ""

    released = target_version in versions or any(v.startswith(target_version + ".") for v in versions)
    matched_versions = [v for v in versions if v == target_version or v.startswith(target_version + ".")]
    displayed_version = max(matched_versions, key=_latest_version_key) if matched_versions else target_version
    release_date = min(release_dates) if release_dates else None
    info_date = _extract_user_info_date(user_input)
    query_date = datetime.now()

    if info_date and release_date and release_date.date() > info_date.date():
        current_status = "当前已发布" if released else "当前仍未确认发布"
        conclusion = (
            f"截至 {info_date.date().isoformat()}，Python {target_version} 尚未发布；"
            f"检索到的发布日期是 {release_date.date().isoformat()}，{current_status}。"
        )
    elif released:
        if displayed_version != target_version:
            conclusion = f"截至 {query_date.date().isoformat()}，Python {target_version} 系列已发布；本次结果中确认到的版本是 Python {displayed_version}。"
        else:
            conclusion = f"截至 {query_date.date().isoformat()}，Python {target_version} 已发布。"
    else:
        conclusion = f"未能从本次联网结果中确认 Python {target_version} 已发布。"

    source_lines = []
    seen = set()
    for line in official_sources:
        if line in seen:
            continue
        seen.add(line)
        source_lines.append(f"- {line[:180]}")
        if len(source_lines) >= 3:
            break
    if not source_lines:
        source_lines.append("- 本次结果未提取到明确的 Python 官方来源链接，不能给高置信结论。")

    confidence = "高" if released and official_sources and not (info_date and release_date and release_date.date() > info_date.date()) else "中"
    lines = [
        f"结论：{conclusion}",
        f"查询时间：{query_date.date().isoformat()}",
    ]
    if info_date:
        lines.append(f"用户给定信息时间：{info_date.date().isoformat()}")
    if release_date:
        lines.append(f"检索到的发布日期：{release_date.date().isoformat()}")
    lines.extend([
        f"置信度：{confidence}",
        "来源依据：",
        *source_lines,
    ])
    if info_date and release_date and release_date.date() > info_date.date():
        lines.append("校验提示：发布日期晚于用户给定信息时间，所以该日期时未发布；当前是否发布要按查询时间另行判断。")
    return "\n".join(lines)


def _build_write_file_success_reply(result) -> str:
    data = result if isinstance(result, dict) else {}
    structured = data.get("structured_data", {}) if isinstance(data, dict) else {}
    file_path = str(structured.get("file_path", "") or "").strip()
    content = str(structured.get("content", "") or "").strip()
    if not file_path:
        match = re.search(r"File '([^']+)' written", str(result))
        file_path = match.group(1) if match else ""
    lines = [f"已写入文件：{file_path}" if file_path else "文件已写入。"]
    if content:
        preview_lines = [line.strip() for line in content.splitlines() if line.strip()][:8]
        if preview_lines:
            lines.append("")
            lines.append("路线摘要：")
            lines.extend(preview_lines)
    return "\n".join(lines)


def _build_memory_followup_content(memory_ctx: dict, segment: str, fallback: str) -> str:
    explicit_content = str(fallback or "").strip()
    if explicit_content and explicit_content != _normalize_user_text(segment):
        return explicit_content

    memory_detail = str(memory_ctx.get("last_memory_detail", "")).strip()
    if memory_detail:
        return memory_detail

    summaries = memory_ctx.get("last_memory_summaries") or []
    clean_summaries = [str(item).strip() for item in summaries if str(item).strip()]
    if clean_summaries:
        return "\n".join(clean_summaries)

    search_text = str(memory_ctx.get("last_memory_search_result", "")).strip()
    if search_text:
        return search_text

    return explicit_content or _normalize_user_text(segment)


def _resolve_tool_chain_args(step: dict, chain_state: dict) -> dict:
    fn_name = str(step.get("name", "")).strip()
    fn_args = dict(step.get("args", {}) or {})
    segment = str(step.get("segment", "") or "")
    normalized_segment = _normalize_user_text(segment)
    memory_ctx = chain_state.setdefault("memory", {})

    if fn_name == "memory_search":
        previous_summary = str(memory_ctx.get("last_memory_summary_text", "")).strip()
        if previous_summary and any(token in normalized_segment for token in ("根据结果", "根据记忆", "按记忆", "结合记忆")):
            query = fn_args.get("query")
            if not query or str(query).strip() == normalized_segment:
                fn_args["query"] = previous_summary

    if fn_name == "memory_get":
        memory_ids = memory_ctx.get("last_memory_ids") or []
        if memory_ids and not str(fn_args.get("memory_id", "")).strip():
            fn_args["memory_id"] = memory_ids[0]

    if fn_name == "write_file":
        if ("内容是" not in normalized_segment and "内容为" not in normalized_segment) or not str(fn_args.get("content", "")).strip():
            fn_args["content"] = _build_memory_followup_content(memory_ctx, segment, str(fn_args.get("content", "")))

    if fn_name == "wechat_fill_message":
        if not str(fn_args.get("message", "")).strip() or any(token in normalized_segment for token in ("发给他", "发给她", "发过去", "转给他", "转给她", "把这个发")):
            fn_args["message"] = _build_memory_followup_content(memory_ctx, segment, str(fn_args.get("message", "")))

    if fn_name in {"amap_weather", "amap_nearby_food_search", "amap_route_plan"}:
        remembered_location = str(memory_ctx.get("last_memory_summary_text", "")).strip()
        if remembered_location:
            if fn_name == "amap_weather" and not str(fn_args.get("city_or_adcode", "")).strip():
                fn_args["city_or_adcode"] = remembered_location
            if fn_name == "amap_nearby_food_search" and not str(fn_args.get("location", "")).strip():
                fn_args["location"] = remembered_location
            if fn_name == "amap_route_plan":
                if not str(fn_args.get("origin", "")).strip():
                    fn_args["origin"] = remembered_location
                elif not str(fn_args.get("destination", "")).strip():
                    fn_args["destination"] = remembered_location

    return fn_args


def _update_tool_chain_state(step: dict, result_text: str, chain_state: dict) -> None:
    fn_name = str(step.get("name", "")).strip()
    memory_ctx = chain_state.setdefault("memory", {})
    result = str(result_text or "")

    if fn_name == "memory_search":
        memory_ctx["last_memory_search_result"] = result
        memory_ctx["last_memory_ids"] = _extract_memory_ids(result)
        summary = _extract_memory_summary(result)
        memory_ctx["last_memory_summary_text"] = summary
        memory_ctx["last_memory_summaries"] = [line for line in summary.splitlines() if line.strip()]
        if memory_ctx.get("last_memory_ids") and "last_memory_detail" not in memory_ctx:
            memory_ctx["last_memory_detail"] = ""

    elif fn_name == "memory_get":
        memory_ctx["last_memory_detail"] = result
        detail_text = []
        for line in result.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if any(stripped.startswith(prefix) for prefix in ("📄", "ID", "标题", "时间", "重要度", "标签", "分块数", "─")):
                continue
            detail_text.append(stripped)
        if detail_text:
            memory_ctx["last_memory_summary_text"] = "\n".join(detail_text).strip()
            memory_ctx["last_memory_summaries"] = detail_text

    elif fn_name == "memory_save":
        memory_ctx["last_saved_memory_result"] = result


def _summarize_tool_chain(client, model: str, conversation_history: list[dict], chain_results: list[str]) -> str:
    summary_messages = _build_request_messages(conversation_history, fast_path=False)
    summary_messages.append({
        "role": "system",
        "content": "请根据刚刚执行的多个本地工具结果，给出最终自然语言回复。不要逐条复述日志；如果生成了文件，请说明保存位置；如果保存/查询了记忆，请说明结果。"
    })
    summary_messages.append({
        "role": "user",
        "content": "工具执行结果如下：\n" + "\n".join(chain_results),
    })
    try:
        resp = _chat_create(client, model, summary_messages, include_tools=False)
        reply = _strip_text_tool_markup(getattr(resp.choices[0].message, "content", "") or "").strip()
        return reply or "\n".join(chain_results)
    except Exception:
        return "\n".join(chain_results)


def _extract_stream_delta_text(chunk) -> str:
    try:
        choices = getattr(chunk, "choices", None) or []
        if not choices:
            return ""
        delta = getattr(choices[0], "delta", None)
        if delta is None:
            return ""
        content = getattr(delta, "content", None)
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                text = getattr(item, "text", None)
                if isinstance(text, str) and text:
                    parts.append(text)
                    continue
                if isinstance(item, dict):
                    value = item.get("text")
                    if isinstance(value, str) and value:
                        parts.append(value)
            return "".join(parts)
    except Exception:
        return ""
    return ""


def _decode_tool_args(raw_args: str | None) -> dict:
    try:
        parsed = json.loads(raw_args or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"工具参数不是合法 JSON: {raw_args}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"工具参数必须是对象: {parsed!r}")
    return _normalize_tool_args(parsed)


def _normalize_tool_args(args: dict) -> dict:
    normalized = dict(args or {})
    wrapped = normalized.get("arguments")
    if isinstance(wrapped, dict):
        return dict(wrapped)
    if isinstance(wrapped, str):
        try:
            parsed = json.loads(wrapped)
        except json.JSONDecodeError:
            return normalized
        if isinstance(parsed, dict):
            return parsed
    return normalized

# ── Memory 上下文注入 ────────────────────────────────────────────────────────
def _build_memory_context(user_input: str) -> str | None:
    """
    在每次对话前自动检索相关记忆，注入到 system 消息之后。
    """
    try:
        from tools.memory_tools import memory_inject_context, memory_compact_session
        # Compaction：历史过长时先压缩写入记忆
        memory_compact_session(conversation_history, threshold=20)
        # 注入上下文
        ctx = memory_inject_context(user_input, top_k=3)
        return ctx if ctx else None
    except Exception as e:
        print(f"[memory] 上下文注入失败: {e}")
        return None

# ── 主流程 ───────────────────────────────────────────────────────────────────
def _render_template_value(value, chain_state: dict):
    if not isinstance(value, str):
        return value
    step_outputs = chain_state.setdefault("step_outputs", {})
    last_output = chain_state.get("last_output") or {}
    replacements = {
        "{last_result}": str(last_output.get("raw_text", "")).strip(),
    }
    for step_name, output in step_outputs.items():
        replacements[f"{{{step_name}}}"] = str(output.get("raw_text", "")).strip()
    rendered = value
    for key, replacement in replacements.items():
        rendered = rendered.replace(key, replacement)
    return rendered


def _resolve_tool_chain_args(step: dict, chain_state: dict) -> dict:
    fn_name = str(step.get("name", "")).strip()
    step_outputs = chain_state.setdefault("step_outputs", {})
    memory_ctx = chain_state.setdefault("memory", {})
    last_output = chain_state.get("last_output") or {}
    fn_args = {key: _render_template_value(val, chain_state) for key, val in dict(step.get("args", {}) or {}).items()}
    segment = str(step.get("segment", "") or "")
    normalized_segment = _normalize_user_text(segment)

    if fn_name == "memory_get":
        memory_ids = memory_ctx.get("last_memory_ids") or []
        if memory_ids and not str(fn_args.get("memory_id", "")).strip():
            fn_args["memory_id"] = memory_ids[0]

    if fn_name == "write_file":
        source_name = step.get("source_step") or chain_state.get("last_step_name") or ""
        source_output = step_outputs.get(source_name) or last_output
        if "文档" in normalized_segment or "整理" in normalized_segment:
            doc = _document_from_tool_output(source_name, source_output, normalized_segment)
            fn_args["content"] = doc["formatted_text"]
            chain_state["last_document"] = doc
        elif not str(fn_args.get("content", "")).strip():
            fn_args["content"] = str(source_output.get("raw_text", "")).strip()

    if fn_name == "wechat_fill_message":
        source_name = step.get("source_step") or chain_state.get("last_step_name") or ""
        source_output = step_outputs.get(source_name) or last_output
        if "文档" in normalized_segment or "整理" in normalized_segment:
            doc = chain_state.get("last_document") or _document_from_tool_output(source_name, source_output, normalized_segment)
            fn_args["message"] = doc["formatted_text"]
            chain_state["last_document"] = doc
        elif not str(fn_args.get("message", "")).strip():
            fn_args["message"] = str(source_output.get("raw_text", "")).strip()

    if fn_name in {"amap_weather", "amap_nearby_food_search", "amap_route_plan"}:
        remembered_location = str(memory_ctx.get("last_memory_summary_text", "")).strip()
        if remembered_location:
            if fn_name == "amap_weather" and not str(fn_args.get("city_or_adcode", "")).strip():
                fn_args["city_or_adcode"] = remembered_location
            if fn_name == "amap_nearby_food_search" and not str(fn_args.get("location", "")).strip():
                fn_args["location"] = remembered_location
            if fn_name == "amap_route_plan":
                if not str(fn_args.get("origin", "")).strip():
                    fn_args["origin"] = remembered_location
                elif not str(fn_args.get("destination", "")).strip():
                    fn_args["destination"] = remembered_location

    return fn_args


def _update_tool_chain_state(step: dict, result, chain_state: dict) -> None:
    fn_name = str(step.get("name", "")).strip()
    step_outputs = chain_state.setdefault("step_outputs", {})
    memory_ctx = chain_state.setdefault("memory", {})
    result_obj = _normalize_tool_result(fn_name, result)
    result_text = result_obj.get("raw_text", "")
    step_outputs[fn_name] = result_obj
    chain_state["last_output"] = result_obj
    chain_state["last_step_name"] = fn_name

    if fn_name == "memory_search":
        memory_ctx["last_memory_search_result"] = result_text
        memory_ctx["last_memory_ids"] = _extract_memory_ids(result_text)
        summary = _extract_memory_summary(result_text)
        memory_ctx["last_memory_summary_text"] = summary
        memory_ctx["last_memory_summaries"] = [line for line in summary.splitlines() if line.strip()]
    elif fn_name == "memory_get":
        memory_ctx["last_memory_detail"] = result_text
        detail_text = [line.strip() for line in result_text.splitlines() if line.strip()]
        if detail_text:
            memory_ctx["last_memory_summary_text"] = "\n".join(detail_text).strip()
            memory_ctx["last_memory_summaries"] = detail_text
    elif fn_name == "memory_save":
        memory_ctx["last_saved_memory_result"] = result_text


def _run_tool_step(fn_name: str, fn_args: dict):
    fn_args = _normalize_tool_args(fn_args)
    if not _tool_module_enabled(fn_name):
        return {
            "tool_name": fn_name,
            "ok": False,
            "raw_text": f"工具未启用: {fn_name}",
            "structured_data": {"content": f"工具未启用: {fn_name}"},
        }
    if fn_name in tools.AVAILABLE_TOOLS: 
        result = _normalize_tool_result(fn_name, tools.AVAILABLE_TOOLS[fn_name](**fn_args))
        if fn_name.startswith("amap_") and not result.get("ok", True):
            query_parts = []
            for key in ("origin", "destination", "location", "city_or_adcode"):
                value = str(fn_args.get(key, "")).strip()
                if value:
                    query_parts.append(value)
            fallback_query = " ".join(query_parts).strip() or str(fn_args).strip()
            if fallback_query and _tool_module_enabled("web_search"):
                web_result = _normalize_tool_result(
                    "web_search",
                    tools.AVAILABLE_TOOLS["web_search"](query=fallback_query),
                )
                web_result["raw_text"] = f"{result.get('raw_text', '')}\n\n已自动降级为联网搜索：\n{web_result.get('raw_text', '')}".strip()
                web_result["structured_data"] = {
                    "fallback_from": fn_name,
                    "fallback_query": fallback_query,
                    "fallback_reason": result.get("raw_text", ""),
                    "web_search": web_result.get("structured_data", {}),
                }
                return web_result
        return result
    return {
        "tool_name": fn_name,
        "ok": False,
        "raw_text": f"错误：找不到工具 {fn_name}",
        "structured_data": {"content": f"错误：找不到工具 {fn_name}"},
    }


def _maybe_prepare_high_risk_action(fn_name: str, fn_args: dict):
    if fn_name not in HIGH_RISK_TOOL_NAMES:
        return None
    preview_text = ""
    if fn_name == "write_file":
        file_path = str(fn_args.get("file_path", "")).strip()
        content = str(fn_args.get("content", "")).strip()
        exists = os.path.exists(file_path) if file_path else False
        preview_text = f"即将写入文件：{file_path}\n{'该文件已存在，将被覆盖。' if exists else '该文件不存在，将创建新文件。'}\n\n预览内容：\n{content[:800]}"
        token = _create_pending_action("write_file", fn_name, fn_args, preview_text, {"overwrite": exists})
        return token, preview_text
    if fn_name == "wechat_fill_message":
        preview_text = f"即将填入微信消息，不自动发送。\n\n预览内容：\n{str(fn_args.get('message', '')).strip()[:800]}"
        token = _create_pending_action("wechat_fill_message", fn_name, fn_args, preview_text)
        return token, preview_text
    if fn_name == "wechat_send_message":
        preview_text = "即将真正发送微信消息，是否确认执行？"
        token = _create_pending_action("wechat_send_message", fn_name, fn_args, preview_text)
        return token, preview_text
    if fn_name == "run_command":
        preview_text = f"即将执行系统命令：\n{str(fn_args.get('command', '')).strip()}"
        token = _create_pending_action("run_command", fn_name, fn_args, preview_text)
        return token, preview_text
    return None


def _continue_resumable_chain(chain_payload: dict):
    chain_results = list(chain_payload.get("chain_results", []) or [])
    chain_state = dict(chain_payload.get("chain_state", {}) or {"memory": {}, "step_outputs": {}})
    remaining_steps = list(chain_payload.get("remaining_steps", []) or [])

    for step in remaining_steps:
        fn_name = step["name"]
        fn_args = _resolve_tool_chain_args(step, chain_state)
        icon, label = tools.TOOL_LABELS.get(fn_name, ("🔧", f"调用 {fn_name}"))
        yield json.dumps({"type": "tool_start", "name": fn_name, "icon": icon, "label": label, "args": fn_args}, ensure_ascii=False)
        pending_preview = _maybe_prepare_high_risk_action(fn_name, fn_args)
        if pending_preview:
            _pending_token, preview_text = pending_preview
            _set_resumable_chain({
                "chain_results": chain_results,
                "chain_state": chain_state,
                "remaining_steps": [step] + remaining_steps[remaining_steps.index(step) + 1:],
            })
            reply = f"{preview_text}\n\n回复 Y/确认 执行，回复 N/取消 终止。"
            yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": reply[:300]}, ensure_ascii=False)
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return
        result = _run_tool_step(fn_name, fn_args)
        result_text = str(result.get("raw_text", ""))
        yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": result_text[:300]}, ensure_ascii=False)
        _update_tool_chain_state(step, result, chain_state)
        segment_text = str(step.get("segment", "")).strip()
        chain_results.append(f"{fn_name}{' <- ' + segment_text if segment_text else ''}: {result_text}")
        if _cancelled():
            yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
            return

    _clear_resumable_chain()
    reply = "\n".join(chain_results)
    conversation_history.append({"role": "assistant", "content": reply})
    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)


def _chain_reply_text(chain_results: list[str]) -> str:
    return "\n".join(chain_results)


def _resume_after_pending_execution(pending: dict, result: dict):
    chain_payload = _get_resumable_chain()
    if not chain_payload:
        reply = str(result.get("raw_text", ""))
        conversation_history.append({"role": "assistant", "content": reply})
        yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
        return

    chain_state = dict(chain_payload.get("chain_state", {}) or {"memory": {}, "step_outputs": {}})
    chain_results = list(chain_payload.get("chain_results", []) or [])
    remaining_steps = list(chain_payload.get("remaining_steps", []) or [])
    tool_name = str(pending.get("tool_name", "")).strip()

    current_step = None
    if remaining_steps and str(remaining_steps[0].get("name", "")).strip() == tool_name:
        current_step = remaining_steps.pop(0)
    else:
        for index, step in enumerate(remaining_steps):
            if str(step.get("name", "")).strip() == tool_name:
                current_step = step
                remaining_steps = remaining_steps[index + 1 :]
                break
    if current_step is None:
        current_step = {"name": tool_name, "segment": "", "args": dict(pending.get("tool_args", {}) or {})}

    _update_tool_chain_state(current_step, result, chain_state)
    segment_text = str(current_step.get("segment", "")).strip()
    result_text = str(result.get("raw_text", ""))
    chain_results.append(f"{tool_name}{' <- ' + segment_text if segment_text else ''}: {result_text}")

    if remaining_steps:
        _set_resumable_chain({
            "chain_results": chain_results,
            "chain_state": chain_state,
            "remaining_steps": remaining_steps,
        })
        for event in _continue_resumable_chain(_get_resumable_chain()):
            yield event
        return

    _clear_resumable_chain()
    reply = _chain_reply_text(chain_results)
    conversation_history.append({"role": "assistant", "content": reply})
    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)


def chat_stream(user_input: str, image_b64: str = None, image_mime: str = None):
    """
    Generator，yield JSON 事件字符串：
      {"type": "thinking"}
      {"type": "tool_start", "name", "icon", "label", "args"}
      {"type": "tool_end",   "name", "icon", "result"}
      {"type": "done",       "reply"}
      {"type": "cancelled"}
    """
    with _conversation_lock:
        _reset_cancel()
        tagged_user_input = inject_emotion_tag(user_input, _BASE)
        client = _get_client()
        model = _get_model_name()
        local_resolution = _local_intent_resolution(tagged_user_input)
        local_tool_route = None
        local_direct_reply = ""
        confirmation_action, confirmation_token = _resolve_confirmation_intent(tagged_user_input)
        if confirmation_action and confirmation_token:
            pending = _pop_pending_action(confirmation_token)
            if confirmation_action == "cancel":
                reply = _random_emotional_reply("wechat_cancelled")
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return
            if pending:
                result = _run_tool_step(pending["tool_name"], pending["tool_args"])
                reply = str(result.get("raw_text", ""))
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return

        if _is_small_talk(tagged_user_input):
            reply = _random_emotional_reply("small_talk")
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

        if local_resolution:
            if local_resolution.get("kind") == "tool":
                local_tool_route = (
                    local_resolution["name"],
                    local_resolution["args"],
                    local_resolution["route_kind"],
                )
            elif local_resolution.get("kind") == "reply":
                local_direct_reply = str(local_resolution.get("reply", "")).strip()
        fast_text_path = _should_use_fast_text_path(user_input, image_b64, image_mime)
        include_tools = (not fast_text_path) and _should_include_tools(model, user_input, image_b64, image_mime)

        ocr_text = ""
        if image_b64 and image_mime and not _model_supports_image(model):
            ocr_text = _extract_text_from_image_b64(image_b64)
            if not ocr_text:
                reply = (
                    f"当前模型 `{model}` 只支持文本输入，不支持直接图片识别。"
                    "我已经尝试本地 OCR 提取图片文字，但这张图里没有提取到足够清晰的文本。"
                    "如果这是文档、截图或表格，建议换更清晰的截图再试；如果是纯视觉内容，则需要支持看图的模型。"
                )
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return

        # ── 构造用户消息（支持图片）──────────────────────────────────────────────
        if image_b64 and image_mime and _model_supports_image(model):
            user_msg = {
                "role": "user",
                "content": [
                    {"type": "image_url",
                     "image_url": {"url": f"data:{image_mime};base64,{image_b64}"}},
                    {"type": "text", "text": user_input or "请描述这张图片"}
                ]
            }
        elif image_b64 and image_mime and ocr_text:
            fallback_prompt = (
                f"{tagged_user_input}\n\n"
                "[系统说明：当前模型不支持直接看图，以下内容来自本地 OCR 提取，请基于这些文字继续回答；"
                "如果 OCR 可能有误，请明确提醒用户。]\n"
                f"[OCR 提取文本开始]\n{ocr_text}\n[OCR 提取文本结束]"
            )
            user_msg = {"role": "user", "content": fallback_prompt}
        else:
            user_msg = {"role": "user", "content": user_input}

        if image_b64 and image_mime and _model_supports_image(model):
            for part in user_msg["content"]:
                if part.get("type") == "text":
                    part["text"] = tagged_user_input or part.get("text", "")
                    break
        elif not (image_b64 and image_mime and ocr_text):
            user_msg["content"] = tagged_user_input

        # ── Memory 上下文注入 ───────────────────────────────────────────────────
        memory_ctx = None if fast_text_path else _build_memory_context(tagged_user_input)
        transient_memory_msg = None
        if memory_ctx:
            transient_memory_msg = {
                "role": "system",
                "content": memory_ctx,
                "ephemeral": "memory_injection",
            }

        conversation_history.append(user_msg)

        yield json.dumps({"type": "thinking"}, ensure_ascii=False)

        if _cancelled():
            yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
            return

        if local_direct_reply:
            conversation_history.append({"role": "assistant", "content": local_direct_reply})
            yield json.dumps({"type": "done", "reply": local_direct_reply}, ensure_ascii=False)
            return

        tool_chain = _plan_tool_chain(tagged_user_input)
        if tool_chain and len(tool_chain) > 1:
            chain_results = []
            chain_state: dict = {"memory": {}, "step_outputs": {}}
            for step in tool_chain:
                fn_name = step["name"]
                fn_args = _resolve_tool_chain_args(step, chain_state)
                icon, label = tools.TOOL_LABELS.get(fn_name, ("🔧", f"调用 {fn_name}"))
                yield json.dumps({
                    "type": "tool_start",
                    "name": fn_name,
                    "icon": icon,
                    "label": label,
                    "args": fn_args,
                }, ensure_ascii=False)
                pending_preview = _maybe_prepare_high_risk_action(fn_name, fn_args)
                if pending_preview:
                    _pending_token, preview_text = pending_preview
                    reply = f"{preview_text}\n\n回复 Y/确认 执行，回复 N/取消 终止。"
                    conversation_history.append({"role": "assistant", "content": reply})
                    yield json.dumps({
                        "type": "tool_end",
                        "name": fn_name,
                        "icon": icon,
                        "result": reply[:300],
                    }, ensure_ascii=False)
                    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                    return
                result = _run_tool_step(fn_name, fn_args)
                result_text = str(result.get("raw_text", ""))
                yield json.dumps({
                    "type": "tool_end",
                    "name": fn_name,
                    "icon": icon,
                    "result": result_text[:300],
                }, ensure_ascii=False)
                _update_tool_chain_state(step, result, chain_state)
                segment_text = str(step.get("segment", "")).strip()
                if segment_text:
                    chain_results.append(f"{fn_name} <- {segment_text}: {result_text}")
                else:
                    chain_results.append(f"{fn_name}: {result_text}")
                if _cancelled():
                    yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
                    return

            reply = _summarize_tool_chain(client, model, conversation_history, chain_results)
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

        if local_tool_route:
            fn_name, fn_args, _route_kind = local_tool_route
            icon, label = tools.TOOL_LABELS.get(fn_name, ("🔧", f"调用 {fn_name}"))
            yield json.dumps({
                "type": "tool_start",
                "name": fn_name,
                "icon": icon,
                "label": label,
                "args": fn_args,
            }, ensure_ascii=False)

            if fn_name in tools.AVAILABLE_TOOLS:
                try:
                    result = tools.AVAILABLE_TOOLS[fn_name](**fn_args)
                except Exception as exc:
                    result = f"工具执行出错: {exc}"
            else:
                result = f"错误：找不到工具 {fn_name}"

            yield json.dumps({
                "type": "tool_end",
                "name": fn_name,
                "icon": icon,
                "result": str(result)[:300],
            }, ensure_ascii=False)

            result_text = str(result)
            if any(marker in result_text for marker in ("失败", "不可用", "error", "ERROR", "timed out", "Timeout")):
                reply = _friendly_fallback_reply(tagged_user_input, result_text)
            else:
                reply = result_text
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

        if fast_text_path:
            request_messages = _build_request_messages(conversation_history, fast_path=True)
            if transient_memory_msg:
                request_messages.insert(1, transient_memory_msg)
            reply_parts: list[str] = []
            yielded_replying = False
            stream = None
            try:
                stream = client.chat.completions.create(
                    model=model,
                    messages=request_messages,
                    stream=True,
                )
                for chunk in stream:
                    if _cancelled():
                        yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
                        return
                    delta_text = _extract_stream_delta_text(chunk)
                    if not delta_text:
                        continue
                    if not yielded_replying:
                        yielded_replying = True
                        yield json.dumps({"type": "replying"}, ensure_ascii=False)
                    reply_parts.append(delta_text)
                    yield json.dumps({"type": "reply_chunk", "delta": delta_text}, ensure_ascii=False)
            finally:
                try:
                    if stream is not None and hasattr(stream, "close"):
                        stream.close()
                except Exception:
                    pass

            reply = "".join(reply_parts).strip()
            if not reply:
                resp = _chat_create(client, model, request_messages, include_tools=False)
                reply = _strip_text_tool_markup(getattr(resp.choices[0].message, "content", "") or "")
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

        MAX_ROUNDS = 6
        for _ in range(MAX_ROUNDS):
            if _cancelled():
                yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
                return

            request_messages = _build_request_messages(conversation_history, fast_path=False)
            if transient_memory_msg:
                request_messages.insert(1, transient_memory_msg)
            resp = _chat_create(client, model, request_messages, include_tools=include_tools)
            msg = resp.choices[0].message
            raw_content = getattr(msg, "content", "") or ""
            native_tool_calls = getattr(msg, "tool_calls", None) or []
            text_tool_calls = [] if native_tool_calls else _parse_text_tool_calls(raw_content)
            tool_calls = native_tool_calls or text_tool_calls

            if not tool_calls:
                reply = _strip_text_tool_markup(raw_content)
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return

            if native_tool_calls:
                conversation_history.append(msg)
            else:
                visible_content = _strip_text_tool_markup(raw_content)
                conversation_history.append({
                    "role": "assistant",
                    "content": visible_content or "我先调用工具获取信息，再给你整理结果。",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        }
                        for tc in tool_calls
                    ],
                })

            for tc in tool_calls:
                if _cancelled():
                    yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
                    return

                fn_name = tc.function.name
                icon, label = tools.TOOL_LABELS.get(fn_name, ("🔧", f"调用 {fn_name}"))

                try:
                    fn_args = _decode_tool_args(tc.function.arguments)
                except ValueError as exc:
                    result = str(exc)
                    yield json.dumps({
                        "type": "tool_start",
                        "name": fn_name, "icon": icon, "label": label, "args": {},
                    }, ensure_ascii=False)
                    yield json.dumps({
                        "type": "tool_end",
                        "name": fn_name, "icon": icon, "result": result[:300],
                    }, ensure_ascii=False)
                    conversation_history.append({
                        "role": "tool", "tool_call_id": tc.id,
                        "name": fn_name, "content": result,
                    })
                    continue

                yield json.dumps({
                    "type": "tool_start",
                    "name": fn_name, "icon": icon, "label": label, "args": fn_args,
                }, ensure_ascii=False)

                if fn_name in tools.AVAILABLE_TOOLS:
                    try:
                        result = tools.AVAILABLE_TOOLS[fn_name](**fn_args)
                    except Exception as e:
                        result = f"工具执行出错: {e}"
                else:
                    result = f"错误：找不到工具 {fn_name}"

                if _cancelled():
                    yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
                    return

                yield json.dumps({
                    "type": "tool_end",
                    "name": fn_name, "icon": icon, "result": str(result)[:300],
                }, ensure_ascii=False)

                conversation_history.append({
                    "role": "tool", "tool_call_id": tc.id,
                    "name": fn_name, "content": str(result),
                })
                if fn_name == "write_file" and "Success:" in str(result):
                    reply = _build_write_file_success_reply(result)
                    conversation_history.append({"role": "assistant", "content": reply})
                    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                    return

        # 超出轮数，强制总结
        request_messages = _build_request_messages(conversation_history, fast_path=False)
        if transient_memory_msg:
            request_messages.insert(1, transient_memory_msg)
        final = _chat_create(client, model, request_messages, include_tools=False)
        reply = final.choices[0].message.content
        conversation_history.append({"role": "assistant", "content": reply})
        yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)


_legacy_chat_stream = chat_stream


def chat_stream(user_input: str, image_b64: str = None, image_mime: str = None):
    with _conversation_lock:
        _reset_cancel()
        tagged_user_input = inject_emotion_tag(user_input, _BASE)

        confirmation_action, confirmation_token = _resolve_confirmation_intent(tagged_user_input)
        if confirmation_action and confirmation_token:
            pending = _pop_pending_action(confirmation_token)
            if confirmation_action == "cancel":
                reply = _random_emotional_reply("wechat_cancelled")
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return
            if pending:
                result = _run_tool_step(pending["tool_name"], pending["tool_args"])
                reply = str(result.get("raw_text", ""))
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return

        if _is_small_talk(tagged_user_input):
            reply = _random_emotional_reply("small_talk")
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

        local_resolution = _local_intent_resolution(tagged_user_input)
        tool_chain = _plan_tool_chain(tagged_user_input)
        if tool_chain and len(tool_chain) > 1:
            conversation_history.append({"role": "user", "content": tagged_user_input})
            yield json.dumps({"type": "thinking"}, ensure_ascii=False)
            chain_results = []
            chain_state: dict = {"memory": {}, "step_outputs": {}}
            for step in tool_chain:
                fn_name = step["name"]
                fn_args = _resolve_tool_chain_args(step, chain_state)
                icon, label = tools.TOOL_LABELS.get(fn_name, ("🔧", f"调用 {fn_name}"))
                yield json.dumps({"type": "tool_start", "name": fn_name, "icon": icon, "label": label, "args": fn_args}, ensure_ascii=False)
                pending_preview = _maybe_prepare_high_risk_action(fn_name, fn_args)
                if pending_preview:
                    _pending_token, preview_text = pending_preview
                    reply = f"{preview_text}\n\n回复 Y/确认 执行，回复 N/取消 终止。"
                    conversation_history.append({"role": "assistant", "content": reply})
                    yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": reply[:300]}, ensure_ascii=False)
                    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                    return
                result = _run_tool_step(fn_name, fn_args)
                result_text = str(result.get("raw_text", ""))
                yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": result_text[:300]}, ensure_ascii=False)
                _update_tool_chain_state(step, result, chain_state)
                segment_text = str(step.get("segment", "")).strip()
                chain_results.append(f"{fn_name}{' <- ' + segment_text if segment_text else ''}: {result_text}")
            reply = "\n".join(chain_results)
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

        if local_resolution and local_resolution.get("kind") == "tool":
            fn_name = local_resolution["name"]
            fn_args = local_resolution["args"]
            icon, label = tools.TOOL_LABELS.get(fn_name, ("🔧", f"调用 {fn_name}"))
            conversation_history.append({"role": "user", "content": tagged_user_input})
            yield json.dumps({"type": "thinking"}, ensure_ascii=False)
            yield json.dumps({"type": "tool_start", "name": fn_name, "icon": icon, "label": label, "args": fn_args}, ensure_ascii=False)
            pending_preview = _maybe_prepare_high_risk_action(fn_name, fn_args)
            if pending_preview:
                _pending_token, preview_text = pending_preview
                reply = f"{preview_text}\n\n回复 Y/确认 执行，回复 N/取消 终止。"
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": reply[:300]}, ensure_ascii=False)
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return
            result = _run_tool_step(fn_name, fn_args)
            result_text = str(result.get("raw_text", ""))
            yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": result_text[:300]}, ensure_ascii=False)
            if not result.get("ok", True) and fn_name == "memory_search":
                web_query = _extract_web_search_query(tagged_user_input)
                if web_query and _SEARCH_INTENT_RE.search(_normalize_user_text(tagged_user_input)):
                    web_name = "web_search"
                    web_args = {"query": web_query}
                    web_icon, web_label = tools.TOOL_LABELS.get(web_name, ("🌐", "正在联网搜索"))
                    yield json.dumps({"type": "tool_start", "name": web_name, "icon": web_icon, "label": web_label, "args": web_args}, ensure_ascii=False)
                    web_result = _run_tool_step(web_name, web_args)
                    reply = str(web_result.get("raw_text", ""))
                    yield json.dumps({"type": "tool_end", "name": web_name, "icon": web_icon, "result": reply[:300]}, ensure_ascii=False)
                else:
                    reply = _random_emotional_reply("memory_empty")
            elif not result.get("ok", True) and fn_name.startswith("amap_"):
                reply = _random_emotional_reply("amap_failed")
            else:
                reply = result_text
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

    for event in _legacy_chat_stream(user_input, image_b64, image_mime):
        yield event


def _plan_tool_chain(text: str) -> list[dict]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []

    direct_wechat = _extract_direct_wechat_message(cleaned)
    if direct_wechat:
        return [
            {
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": direct_wechat["contact"]},
                "route_kind": "wechat",
                "segment": cleaned,
            },
            {
                "kind": "tool",
                "name": "wechat_fill_message",
                "args": {"message": direct_wechat["message"]},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "",
            },
        ]

    inferred = _infer_memory_followup_chain(cleaned)
    if inferred:
        return inferred

    segments = _split_chain_segments(cleaned)
    if not segments:
        segments = [cleaned]

    steps: list[dict] = []
    for segment in segments:
        resolved = _local_intent_resolution(segment)
        if not resolved or resolved.get("kind") != "tool":
            continue
        if steps and steps[-1].get("name") == resolved.get("name") and steps[-1].get("args") == resolved.get("args"):
            continue
        resolved["segment"] = segment
        steps.append(resolved)

    contact = _extract_wechat_contact(cleaned)
    if contact and steps:
        content_source_step = steps[-1]["name"]
        has_write_file = any(step.get("name") == "write_file" for step in steps)
        if not any(step.get("name") == "wechat_open_contact" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": contact},
                "route_kind": "wechat",
                "segment": cleaned,
            })
        if not any(step.get("name") == "wechat_fill_message" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_fill_message",
                "args": {"message": "{last_result}"},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": content_source_step,
            })
        if has_write_file and not any(step.get("name") == "wechat_send_file" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_send_file",
                "args": {"file_path": "{write_file}"},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "write_file",
            })
    return steps


def _resolve_tool_chain_args(step: dict, chain_state: dict) -> dict:
    fn_name = str(step.get("name", "")).strip()
    step_outputs = chain_state.setdefault("step_outputs", {})
    memory_ctx = chain_state.setdefault("memory", {})
    last_output = chain_state.get("last_output") or {}
    fn_args = {key: _render_template_value(val, chain_state) for key, val in dict(step.get("args", {}) or {}).items()}
    segment = str(step.get("segment", "") or "")
    normalized_segment = _normalize_user_text(segment)

    if fn_name == "memory_get":
        memory_ids = memory_ctx.get("last_memory_ids") or []
        if memory_ids and not str(fn_args.get("memory_id", "")).strip():
            fn_args["memory_id"] = memory_ids[0]

    if fn_name == "write_file":
        source_name = step.get("source_step") or chain_state.get("last_step_name") or ""
        source_output = step_outputs.get(source_name) or last_output
        if "文档" in normalized_segment or "整理" in normalized_segment:
            doc = _document_from_tool_output(source_name, source_output, normalized_segment)
            fn_args["content"] = doc["formatted_text"]
            chain_state["last_document"] = doc
        elif not str(fn_args.get("content", "")).strip():
            fn_args["content"] = str(source_output.get("raw_text", "")).strip()

    if fn_name == "wechat_fill_message":
        source_name = step.get("source_step") or chain_state.get("last_step_name") or ""
        source_output = step_outputs.get(source_name) or last_output
        if "文档" in normalized_segment or "整理" in normalized_segment:
            doc = chain_state.get("last_document") or _document_from_tool_output(source_name, source_output, normalized_segment)
            fn_args["message"] = doc["formatted_text"]
            chain_state["last_document"] = doc
        elif not str(fn_args.get("message", "")).strip():
            fn_args["message"] = str(source_output.get("raw_text", "")).strip()

    if fn_name == "wechat_send_file":
        source_name = step.get("source_step") or chain_state.get("last_step_name") or ""
        source_output = step_outputs.get(source_name) or last_output
        structured = source_output.get("structured_data", {}) if isinstance(source_output, dict) else {}
        if not str(fn_args.get("file_path", "")).strip():
            fn_args["file_path"] = str(structured.get("file_path", "")).strip()
        elif fn_args.get("file_path") == "{write_file}":
            fn_args["file_path"] = str(structured.get("file_path", "")).strip()

    if fn_name in {"amap_weather", "amap_nearby_food_search", "amap_route_plan"}:
        remembered_location = str(memory_ctx.get("last_memory_summary_text", "")).strip()
        if remembered_location:
            if fn_name == "amap_weather" and not str(fn_args.get("city_or_adcode", "")).strip():
                fn_args["city_or_adcode"] = remembered_location
            if fn_name == "amap_nearby_food_search" and not str(fn_args.get("location", "")).strip():
                fn_args["location"] = remembered_location
            if fn_name == "amap_route_plan":
                if not str(fn_args.get("origin", "")).strip():
                    fn_args["origin"] = remembered_location
                elif not str(fn_args.get("destination", "")).strip():
                    fn_args["destination"] = remembered_location

    return fn_args


def _extract_wechat_file_send(text: str) -> dict | None:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return None

    patterns = [
        r"把\s*[`\"“”']?(?P<file_path>[A-Za-z]:\\[^\r\n`\"“”']+?)[`\"“”']?\s*发给\s*(?P<contact>[^\s，。:：!?；]+)$",
        r"把\s*[`\"“”']?(?P<file_path>[A-Za-z]:\\[^\r\n`\"“”']+?)[`\"“”']?\s*发送给\s*(?P<contact>[^\s，。:：!?；]+)$",
        r"(?:发给|发送给|发到|转给)(?P<contact>[^\s，。:：!?；]+)\s*(?:发送文件|发文件|传文件|附件)\s*[:：]?\s*(?P<file_path>[A-Za-z]:\\[^\r\n]+)$",
        r"(?:发送文件|发文件|传文件|附件)\s*[:：]?\s*[`\"“”']?(?P<file_path>[A-Za-z]:\\[^\r\n`\"“”']+?)[`\"“”']?\s*(?:给|发给|发送给|到)\s*(?P<contact>[^\s，。:：!?；]+)$",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned, re.I)
        if not match:
            continue
        contact = str(match.group("contact") or "").strip()
        file_path = str(match.group("file_path") or "").strip().strip('"')
        if contact and file_path:
            return {"contact": contact, "file_path": file_path}
    return None


def _plan_tool_chain(text: str) -> list[dict]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []

    file_send = _extract_wechat_file_send(cleaned)
    if file_send:
        return [
            {
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": file_send["contact"]},
                "route_kind": "wechat",
                "segment": cleaned,
            },
            {
                "kind": "tool",
                "name": "wechat_send_file",
                "args": {"file_path": file_send["file_path"]},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "",
            },
        ]

    direct_wechat = _extract_direct_wechat_message(cleaned)
    if direct_wechat:
        return [
            {
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": direct_wechat["contact"]},
                "route_kind": "wechat",
                "segment": cleaned,
            },
            {
                "kind": "tool",
                "name": "wechat_fill_message",
                "args": {"message": direct_wechat["message"]},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "",
            },
        ]

    inferred = _infer_memory_followup_chain(cleaned)
    if inferred:
        return inferred

    segments = _split_chain_segments(cleaned)
    if not segments:
        segments = [cleaned]

    steps: list[dict] = []
    for segment in segments:
        resolved = _local_intent_resolution(segment)
        if not resolved or resolved.get("kind") != "tool":
            continue
        if steps and steps[-1].get("name") == resolved.get("name") and steps[-1].get("args") == resolved.get("args"):
            continue
        resolved["segment"] = segment
        steps.append(resolved)

    contact = _extract_wechat_contact(cleaned)
    if contact and steps:
        content_source_step = steps[-1]["name"]
        has_write_file = any(step.get("name") == "write_file" for step in steps)
        if not any(step.get("name") == "wechat_open_contact" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": contact},
                "route_kind": "wechat",
                "segment": cleaned,
            })
        if has_write_file:
            if not any(step.get("name") == "wechat_send_file" for step in steps):
                steps.append({
                    "kind": "tool",
                    "name": "wechat_send_file",
                    "args": {"file_path": ""},
                    "route_kind": "wechat",
                    "segment": cleaned,
                    "source_step": "write_file",
                })
        elif not any(step.get("name") == "wechat_fill_message" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_fill_message",
                "args": {"message": "{last_result}"},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": content_source_step,
            })
    return steps


def _maybe_prepare_high_risk_action(fn_name: str, fn_args: dict):
    if fn_name not in HIGH_RISK_TOOL_NAMES:
        return None
    if not _tool_module_enabled(fn_name):
        return None
    if fn_name == "wechat_open_contact":
        contact = str(fn_args.get("contact", "")).strip()
        preview_text = f"即将打开微信联系人第一项候选：{contact}\n\n请先确认打开的是正确聊天对象，再继续发送。"
        token = _create_pending_action("wechat_open_contact", fn_name, fn_args, preview_text)
        return token, preview_text
    if fn_name == "write_file":
        file_path = str(fn_args.get("file_path", "")).strip()
        content = str(fn_args.get("content", "")).strip()
        exists = os.path.exists(file_path) if file_path else False
        preview_text = f"即将写入文件：{file_path}\n{'该文件已存在，将被覆盖。' if exists else '该文件不存在，将创建新文件。'}\n\n预览内容：\n{content[:800]}"
        token = _create_pending_action("write_file", fn_name, fn_args, preview_text, {"overwrite": exists})
        return token, preview_text
    if fn_name == "wechat_fill_message":
        preview_text = f"即将填入微信消息，不自动发送。\n\n预览内容：\n{str(fn_args.get('message', '')).strip()[:800]}"
        token = _create_pending_action("wechat_fill_message", fn_name, fn_args, preview_text)
        return token, preview_text
    if fn_name == "wechat_send_file":
        preview_text = f"即将把文件加入微信发送流程，不自动点击最终发送。\n\n文件路径：\n{str(fn_args.get('file_path', '')).strip()}"
        token = _create_pending_action("wechat_send_file", fn_name, fn_args, preview_text)
        return token, preview_text
    if fn_name == "wechat_send_message":
        preview_text = "即将真正发送微信消息，是否确认执行？"
        token = _create_pending_action("wechat_send_message", fn_name, fn_args, preview_text)
        return token, preview_text
    if fn_name == "run_command":
        preview_text = f"即将执行系统命令：\n{str(fn_args.get('command', '')).strip()}"
        token = _create_pending_action("run_command", fn_name, fn_args, preview_text)
        return token, preview_text
    return None


def _continue_resumable_chain(chain_payload: dict):
    chain_results = list(chain_payload.get("chain_results", []) or [])
    chain_state = dict(chain_payload.get("chain_state", {}) or {"memory": {}, "step_outputs": {}})
    remaining_steps = list(chain_payload.get("remaining_steps", []) or [])

    for index, step in enumerate(remaining_steps):
        fn_name = step["name"]
        fn_args = _resolve_tool_chain_args(step, chain_state)
        disabled_reply = _disabled_tool_reply(fn_name)
        if disabled_reply:
            _clear_resumable_chain()
            conversation_history.append({"role": "assistant", "content": disabled_reply})
            yield json.dumps({"type": "done", "reply": disabled_reply}, ensure_ascii=False)
            return
        icon, label = tools.TOOL_LABELS.get(fn_name, ("馃敡", f"调用 {fn_name}"))
        yield json.dumps({"type": "tool_start", "name": fn_name, "icon": icon, "label": label, "args": fn_args}, ensure_ascii=False)
        pending_preview = _maybe_prepare_high_risk_action(fn_name, fn_args)
        if pending_preview:
            _pending_token, preview_text = pending_preview
            _set_resumable_chain({
                "chain_results": chain_results,
                "chain_state": chain_state,
                "remaining_steps": remaining_steps[index:],
            })
            reply = f"{preview_text}\n\n回复 Y/确认 执行，回复 N/取消 终止。"
            yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": reply[:300]}, ensure_ascii=False)
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return
        result = _run_tool_step(fn_name, fn_args)
        result_text = str(result.get("raw_text", ""))
        yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": result_text[:300]}, ensure_ascii=False)
        _update_tool_chain_state(step, result, chain_state)
        segment_text = str(step.get("segment", "")).strip()
        chain_results.append(f"{fn_name}{' <- ' + segment_text if segment_text else ''}: {result_text}")
        if _cancelled():
            yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
            return

    _clear_resumable_chain()
    reply = _chain_reply_text(chain_results)
    conversation_history.append({"role": "assistant", "content": reply})
    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)


def chat_stream(user_input: str, image_b64: str = None, image_mime: str = None):
    with _conversation_lock:
        _reset_cancel()
        tagged_user_input = inject_emotion_tag(user_input, _BASE)

        confirmation_action, confirmation_token = _resolve_confirmation_intent(tagged_user_input)
        if confirmation_action and confirmation_token:
            pending = _pop_pending_action(confirmation_token)
            if confirmation_action == "cancel":
                _clear_resumable_chain()
                reply = _random_emotional_reply("wechat_cancelled")
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return
            if pending:
                result = _run_tool_step(pending["tool_name"], pending["tool_args"])
                for event in _resume_after_pending_execution(pending, result):
                    yield event
                return

        if _is_small_talk(tagged_user_input):
            reply = _random_emotional_reply("small_talk")
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

        local_resolution = _local_intent_resolution(tagged_user_input)
        tool_chain = _plan_tool_chain(tagged_user_input)
        if tool_chain and len(tool_chain) > 1:
            conversation_history.append({"role": "user", "content": tagged_user_input})
            yield json.dumps({"type": "thinking"}, ensure_ascii=False)
            chain_results = []
            chain_state: dict = {"memory": {}, "step_outputs": {}}
            for index, step in enumerate(tool_chain):
                fn_name = step["name"]
                fn_args = _resolve_tool_chain_args(step, chain_state)
                disabled_reply = _disabled_tool_reply(fn_name)
                if disabled_reply:
                    _clear_resumable_chain()
                    conversation_history.append({"role": "assistant", "content": disabled_reply})
                    yield json.dumps({"type": "done", "reply": disabled_reply}, ensure_ascii=False)
                    return
                icon, label = tools.TOOL_LABELS.get(fn_name, ("馃敡", f"调用 {fn_name}"))
                yield json.dumps({"type": "tool_start", "name": fn_name, "icon": icon, "label": label, "args": fn_args}, ensure_ascii=False)
                pending_preview = _maybe_prepare_high_risk_action(fn_name, fn_args)
                if pending_preview:
                    _pending_token, preview_text = pending_preview
                    _set_resumable_chain({
                        "chain_results": chain_results,
                        "chain_state": chain_state,
                        "remaining_steps": tool_chain[index:],
                    })
                    reply = f"{preview_text}\n\n回复 Y/确认 执行，回复 N/取消 终止。"
                    conversation_history.append({"role": "assistant", "content": reply})
                    yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": reply[:300]}, ensure_ascii=False)
                    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                    return
                result = _run_tool_step(fn_name, fn_args)
                result_text = str(result.get("raw_text", ""))
                yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": result_text[:300]}, ensure_ascii=False)
                _update_tool_chain_state(step, result, chain_state)
                segment_text = str(step.get("segment", "")).strip()
                chain_results.append(f"{fn_name}{' <- ' + segment_text if segment_text else ''}: {result_text}")
            _clear_resumable_chain()
            reply = _chain_reply_text(chain_results)
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

        if local_resolution and local_resolution.get("kind") == "tool":
            fn_name = local_resolution["name"]
            fn_args = local_resolution["args"]
            disabled_reply = _disabled_tool_reply(fn_name)
            if disabled_reply:
                conversation_history.append({"role": "user", "content": tagged_user_input})
                conversation_history.append({"role": "assistant", "content": disabled_reply})
                yield json.dumps({"type": "done", "reply": disabled_reply}, ensure_ascii=False)
                return
            icon, label = tools.TOOL_LABELS.get(fn_name, ("馃敡", f"调用 {fn_name}"))
            conversation_history.append({"role": "user", "content": tagged_user_input})
            yield json.dumps({"type": "thinking"}, ensure_ascii=False)
            yield json.dumps({"type": "tool_start", "name": fn_name, "icon": icon, "label": label, "args": fn_args}, ensure_ascii=False)
            pending_preview = _maybe_prepare_high_risk_action(fn_name, fn_args)
            if pending_preview:
                _clear_resumable_chain()
                _pending_token, preview_text = pending_preview
                reply = f"{preview_text}\n\n回复 Y/确认 执行，回复 N/取消 终止。"
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": reply[:300]}, ensure_ascii=False)
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
                return
            result = _run_tool_step(fn_name, fn_args)
            result_text = str(result.get("raw_text", ""))
            yield json.dumps({"type": "tool_end", "name": fn_name, "icon": icon, "result": result_text[:300]}, ensure_ascii=False)
            if not result.get("ok", True) and fn_name == "memory_search":
                reply = _random_emotional_reply("memory_empty")
            elif not result.get("ok", True) and fn_name.startswith("amap_"):
                reply = _random_emotional_reply("amap_failed")
            elif fn_name == "memory_search" and _is_memory_only_answer_request(tagged_user_input):
                reply = _answer_memory_only_request(tagged_user_input, result_text)
            elif fn_name == "memory_search" and _MEMORY_CONTEXT_NEED_RE.search(_normalize_user_text(tagged_user_input)):
                reply = _answer_with_memory_context(tagged_user_input, result_text)
            elif fn_name == "web_search":
                reply = _answer_python_release_web_result(tagged_user_input, result_text) or result_text
            else:
                reply = result_text
            conversation_history.append({"role": "assistant", "content": reply})
            yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
            return

    for event in _legacy_chat_stream(user_input, image_b64, image_mime):
        yield event


def reset_conversation():
    """清空历史，重新从文件加载提示词（支持热更新）"""
    with _conversation_lock:
        _clear_resumable_chain()
        _init_history()
        _purge_auto_memory_injections()


# ── 命令行模式 ─────────────────────────────────────────────────────────────
def _final_extract_direct_wechat_message(text: str) -> dict | None:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return None
    patterns = [
        r"给(?P<contact>[^，。！？；:\s]+)\s*发(?:微信|消息)?\s*[：:]\s*(?P<message>.+)$",
        r"(?:发给|发送给|发到|转给|微信发给|微信发到)(?P<contact>[^，。！？；:\s]+)\s*[：:]\s*(?P<message>.+)$",
        r"(?:发给|发送给|发到|转给|微信发给|微信发到)(?P<contact>[^，。！？；:\s]+)\s*(?:内容是|内容为)\s*(?P<message>.+)$",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned, re.I)
        if not match:
            continue
        contact = str(match.group("contact") or "").strip()
        message = str(match.group("message") or "").strip()
        if contact and message:
            return {"contact": contact, "message": message}
    return None


def _final_extract_wechat_contact(text: str) -> str:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return ""
    patterns = [
        r"(?:发给|发送给|发到|转给|微信发给|微信发到)(?P<contact>[^，。！？；:\s]+)",
        r"给(?P<contact>[^，。！？；:\s]+)发",
    ]
    for pattern in patterns:
        match = re.search(pattern, cleaned, re.I)
        if match:
            contact = str(match.group("contact") or "").strip()
            if contact:
                return contact
    return ""


def _final_split_chain_segments(text: str) -> list[str]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []
    pieces = re.split(r"\s*(?:，再|,再|然后|接着|随后|之后|并且|同时|顺便|最后|再)\s*", cleaned)
    return [piece.strip(" ，。!?！？；;:：") for piece in pieces if piece.strip(" ，。!?！？；;:：")]


def _final_should_format_document(text: str) -> bool:
    cleaned = _normalize_user_text(text)
    return any(token in cleaned for token in ("整理成文档", "整理成文件", "整理一下", "生成文档", "写成文档", "写到桌面", "写入", "写到", "保存到"))


def _final_plan_tool_chain(text: str) -> list[dict]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []

    route_resolution = _local_intent_resolution(cleaned)
    route_origin_hint = "北京西二旗地铁站" if "北京西二旗地铁站" in cleaned else ""

    direct_wechat = _final_extract_direct_wechat_message(cleaned)
    if direct_wechat:
        return [
            {
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": direct_wechat["contact"]},
                "route_kind": "wechat",
                "segment": cleaned,
            },
            {
                "kind": "tool",
                "name": "wechat_fill_message",
                "args": {"message": direct_wechat["message"]},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "",
            },
        ]

    file_send = _extract_wechat_file_send(cleaned)
    if file_send:
        return [
            {
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": file_send["contact"]},
                "route_kind": "wechat",
                "segment": cleaned,
            },
            {
                "kind": "tool",
                "name": "wechat_send_file",
                "args": {"file_path": file_send["file_path"]},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "",
            },
        ]

    steps: list[dict] = []
    memory_query = _extract_memory_query(cleaned)
    if not memory_query and any(token in cleaned for token in ("喜欢什么饮料", "爱喝什么", "喜欢的饮料", "之前喜欢什么饮料", "饮品偏好", "饮料偏好")):
        memory_query = "用户 饮料 喜好"
    if not memory_query and _is_memory_followup_candidate(cleaned):
        memory_query = _build_contextual_memory_query(cleaned)
    contact = _final_extract_wechat_contact(cleaned)
    wants_document = _final_should_format_document(cleaned)
    file_request = _extract_file_request(cleaned)

    if memory_query:
        steps.append({
            "kind": "tool",
            "name": "memory_search",
            "args": {"query": memory_query, "top_k": 3},
            "route_kind": "memory_query",
            "segment": cleaned,
        })
        route_requested = any(token in cleaned for token in ("路线", "导航", "怎么走", "怎么去", "过去"))
        if route_requested:
            steps.append({
                "kind": "tool",
                "name": "amap_route_plan",
                "args": {
                    "origin": route_origin_hint,
                    "destination": "",
                    "mode": _detect_route_mode(cleaned),
                },
                "route_kind": "route",
                "segment": cleaned,
                "source_step": "memory_search",
            })
        if wants_document:
            steps.append({
                "kind": "tool",
                "name": "write_file",
                "args": {
                    "file_path": (
                        _sanitize_file_path(re.search(r"(?P<file_path>[A-Za-z]:\\[^\s，。；;]+)", cleaned).group("file_path"))
                        if re.search(r"(?P<file_path>[A-Za-z]:\\[^\s，。；;]+)", cleaned)
                        else os.path.join(r"C:\Users\33059\Desktop", "桌面文档.txt")
                    ),
                    "content": file_request["content"] if file_request else "",
                },
                "route_kind": "file",
                "segment": cleaned,
                "source_step": "amap_route_plan" if route_requested else "memory_search",
            })
    elif route_resolution and route_resolution.get("kind") == "tool" and route_resolution.get("name") == "amap_route_plan":
        steps.append(dict(route_resolution, segment=cleaned))
        if wants_document:
            file_path_match = re.search(r"(?P<file_path>[A-Za-z]:\\[^\s，。；;]+)", cleaned)
            steps.append({
                "kind": "tool",
                "name": "write_file",
                "args": {
                    "file_path": _sanitize_file_path(file_path_match.group("file_path")) if file_path_match else os.path.join(r"C:\Users\33059\Desktop", "路线摘要.txt"),
                    "content": "",
                },
                "route_kind": "file",
                "segment": cleaned,
                "source_step": "amap_route_plan",
            })
    elif route_resolution and route_resolution.get("kind") == "tool" and route_resolution.get("name") == "amap_nearby_food_search":
        food_step = dict(route_resolution, segment=cleaned)
        food_step.setdefault("args", {})
        food_step["args"] = dict(food_step["args"])
        food_step["args"]["preference"] = food_step["args"].get("preference") or _extract_food_preference(cleaned)
        steps.append(food_step)
    else:
        inferred = _infer_memory_followup_chain(cleaned)
        if inferred:
            steps.extend(inferred)
        else:
            segments = _final_split_chain_segments(cleaned) or [cleaned]
            for segment in segments:
                resolved = _local_intent_resolution(segment)
                if not resolved or resolved.get("kind") != "tool":
                    continue
                resolved = dict(resolved)
                resolved["segment"] = segment
                if steps and steps[-1].get("name") == resolved.get("name") and steps[-1].get("args") == resolved.get("args"):
                    continue
                steps.append(resolved)
            if wants_document and any(step.get("name") == "amap_route_plan" for step in steps) and not any(step.get("name") == "write_file" for step in steps):
                file_path_match = re.search(r"(?P<file_path>[A-Za-z]:\\[^\s，。；;]+)", cleaned)
                steps.append({
                    "kind": "tool",
                "name": "write_file",
                "args": {
                    "file_path": _sanitize_file_path(file_path_match.group("file_path")) if file_path_match else os.path.join(r"C:\Users\33059\Desktop", "路线摘要.txt"),
                    "content": "",
                },
                    "route_kind": "file",
                    "segment": cleaned,
                    "source_step": "amap_route_plan",
                })

    if contact and steps:
        if not any(step.get("name") == "wechat_open_contact" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": contact},
                "route_kind": "wechat",
                "segment": cleaned,
            })
        if any(step.get("name") == "write_file" for step in steps):
            if not any(step.get("name") == "wechat_send_file" for step in steps):
                steps.append({
                    "kind": "tool",
                    "name": "wechat_send_file",
                    "args": {"file_path": ""},
                    "route_kind": "wechat",
                    "segment": cleaned,
                    "source_step": "write_file",
                })
        elif not any(step.get("name") == "wechat_fill_message" for step in steps):
            source_step = steps[-1]["name"] if steps else ""
            steps.append({
                "kind": "tool",
                "name": "wechat_fill_message",
                "args": {"message": "{last_result}"},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": source_step,
            })
    return steps


_extract_direct_wechat_message = _final_extract_direct_wechat_message
_extract_wechat_contact = _final_extract_wechat_contact
_split_chain_segments = _final_split_chain_segments
_plan_tool_chain = _final_plan_tool_chain


if __name__ == "__main__":
    print("🤖 本地助手已启动！输入 'quit' 退出，'reset' 清空记忆")
    print("-" * 50)
    while True:
        user_input = input("👤 你：").strip()
        if not user_input:
            continue
        if user_input.lower() in ("quit", "exit", "退出"):
            print("👋 再见！"); break
        if user_input.lower() in ("reset", "清空"):
            reset_conversation(); print("🔄 记忆已清空！"); continue
        for ev in chat_stream(user_input):
            d = json.loads(ev)
            if d["type"] == "thinking":    print("🤔 思考中...")
            elif d["type"] == "tool_start": print(f"{d['icon']} {d['label']}...")
            elif d["type"] == "tool_end":   print(f"  ✅ {str(d['result'])[:80]}")
            elif d["type"] == "done":       print(f"🤖 {d['reply']}")
        print("-" * 50)
