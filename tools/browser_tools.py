from __future__ import annotations

import json
import os
import time
import urllib.parse
import webbrowser


CFG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")
DEFAULT_BROWSER_KEYWORDS = [
    "chrome",
    "edge",
    "firefox",
    "browser",
    "bilibili",
    "youtube",
]


def _load_browser_config() -> dict:
    if not os.path.exists(CFG_PATH):
        return {}
    try:
        with open(CFG_PATH, encoding="utf-8") as handle:
            tools_cfg = json.load(handle).get("tools", {})
        return tools_cfg.get("browser", {})
    except Exception:
        return {}


_CFG = _load_browser_config()
WINDOW_KEYWORDS = _CFG.get("window_keywords", DEFAULT_BROWSER_KEYWORDS)
BILIBILI_KEYWORDS = _CFG.get("bilibili_keywords", ["bilibili", "哔哩哔哩"])


def _find_browser_window(title_keyword: str = ""):
    import pygetwindow as gw

    if title_keyword:
        target_words = [title_keyword.lower()]
    else:
        target_words = [word.lower() for word in WINDOW_KEYWORDS if word]

    active = gw.getActiveWindow()
    if active and active.title:
        title = active.title.lower()
        if any(word in title for word in target_words):
            return active

    for window in gw.getAllWindows():
        title = (window.title or "").lower()
        if not window.visible or not title:
            continue
        if any(word in title for word in target_words):
            return window
    return None


def _focus_window(window) -> None:
    window.restore()
    window.activate()
    time.sleep(0.5)
    window.activate()
    time.sleep(0.4)


def browser_bilibili_play_pause() -> str:
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.2

        window = None
        for keyword in BILIBILI_KEYWORDS:
            window = _find_browser_window(keyword)
            if window is not None:
                break
        if window is None:
            return "FAIL: could not find a visible Bilibili browser window"

        _focus_window(window)
        pyautogui.click(window.left + window.width // 2, window.top + window.height // 2)
        time.sleep(0.1)
        pyautogui.press("space")
        return "OK: toggled Bilibili play or pause"
    except ImportError as exc:
        return f"FAIL: missing dependency: {exc}"
    except Exception as exc:
        return f"FAIL:{exc}"


def browser_open_url(url: str) -> str:
    """Open a URL in the user's default browser for visible demo/search flows."""
    normalized = str(url or "").strip()
    if not normalized:
        return "FAIL: URL is empty"
    if not normalized.startswith(("http://", "https://")):
        normalized = "https://" + normalized
    try:
        ok = webbrowser.open(normalized, new=2, autoraise=True)
        return f"OK: opened {normalized}" if ok else f"FAIL: browser refused to open {normalized}"
    except Exception as exc:
        return f"FAIL:{exc}"


def browser_search_web(query: str, engine: str = "bing") -> str:
    """Open a visible browser search page. Use web_search/web_read_page for extraction."""
    text = str(query or "").strip()
    if not text:
        return "FAIL: search query is empty"

    engine_key = str(engine or "bing").strip().lower()
    encoded = urllib.parse.quote_plus(text)
    if engine_key in {"baidu", "百度"}:
        url = f"https://www.baidu.com/s?wd={encoded}"
    elif engine_key in {"google", "谷歌"}:
        url = f"https://www.google.com/search?q={encoded}"
    else:
        url = f"https://www.bing.com/search?q={encoded}"
    return browser_open_url(url)


def browser_click_position(x: int, y: int, clicks: int = 1, button: str = "left") -> str:
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.1
        pyautogui.click(x=x, y=y, clicks=max(1, int(clicks)), button=button)
        return f"OK: clicked screen position ({x}, {y})"
    except ImportError as exc:
        return f"FAIL: missing dependency: {exc}"
    except Exception as exc:
        return f"FAIL:{exc}"


def browser_click_ratio(
    x_ratio: float,
    y_ratio: float,
    title_keyword: str = "",
    clicks: int = 1,
    button: str = "left",
) -> str:
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.1

        window = _find_browser_window(title_keyword)
        if window is None:
            return "FAIL: could not find a matching browser window"

        _focus_window(window)
        x = window.left + int(window.width * float(x_ratio))
        y = window.top + int(window.height * float(y_ratio))
        pyautogui.click(x=x, y=y, clicks=max(1, int(clicks)), button=button)
        return f"OK: clicked browser position ({x}, {y})"
    except ImportError as exc:
        return f"FAIL: missing dependency: {exc}"
    except Exception as exc:
        return f"FAIL:{exc}"


AVAILABLE_TOOLS = {
    "browser_open_url": browser_open_url,
    "browser_search_web": browser_search_web,
    "browser_bilibili_play_pause": browser_bilibili_play_pause,
    "browser_click_position": browser_click_position,
    "browser_click_ratio": browser_click_ratio,
}

TOOL_LABELS = {
    "browser_open_url": ("[BR]", "正在打开网页"),
    "browser_search_web": ("[BR]", "正在打开浏览器搜索"),
    "browser_bilibili_play_pause": ("[BR]", "Controlling the Bilibili player"),
    "browser_click_position": ("[BR]", "Clicking a browser screen position"),
    "browser_click_ratio": ("[BR]", "Clicking inside the browser window"),
}

TOOLS_DEFINITION = [
    {
        "type": "function",
        "function": {
            "name": "browser_open_url",
            "description": "Open a URL in the user's default browser. This is for visible browser operation; use web_read_page if you need to extract page text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "The URL to open, with or without https://."},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_search_web",
            "description": "Open a visible search results page in the default browser. This does not extract text by itself; use web_search for extracted summaries.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query to open in the browser."},
                    "engine": {"type": "string", "description": "Search engine: bing, baidu, or google.", "default": "bing"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_bilibili_play_pause",
            "description": "Toggle play or pause on a visible Bilibili browser tab.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_click_position",
            "description": "Click an exact screen position in the browser or anywhere on screen.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "description": "Screen x coordinate in pixels."},
                    "y": {"type": "integer", "description": "Screen y coordinate in pixels."},
                    "clicks": {"type": "integer", "description": "Number of clicks to send.", "default": 1},
                    "button": {"type": "string", "description": "Mouse button: left, right, or middle.", "default": "left"},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_click_ratio",
            "description": "Click a relative position inside a matching browser window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x_ratio": {"type": "number", "description": "Horizontal ratio inside the window, from 0 to 1."},
                    "y_ratio": {"type": "number", "description": "Vertical ratio inside the window, from 0 to 1."},
                    "title_keyword": {"type": "string", "description": "Optional browser title keyword filter."},
                    "clicks": {"type": "integer", "description": "Number of clicks to send.", "default": 1},
                    "button": {"type": "string", "description": "Mouse button: left, right, or middle.", "default": "left"},
                },
                "required": ["x_ratio", "y_ratio"],
            },
        },
    },
]
