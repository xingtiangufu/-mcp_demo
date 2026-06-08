import ctypes
import json
import os
import subprocess
import time
from ctypes import wintypes
from datetime import datetime
from types import SimpleNamespace


_cfg_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")
with open(_cfg_path, encoding="utf-8") as f:
    _cfg = json.load(f)["tools"]["wechat"]

SEARCH_X_RATIO = _cfg["search_x_ratio"]
SEARCH_Y_RATIO = _cfg["search_y_ratio"]
INPUT_Y_RATIO = _cfg["input_y_ratio"]
DEBUG_ROOT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "chat_data", "wechat_debug")
LAST_DEBUG_DIR = None
WECHAT_PROCESS_NAMES = {"weixin.exe", "wechat.exe", "wechatappex.exe"}
WECHAT_TITLE_MARKERS = ("微信", "WeChat", "Weixin")
LAST_TARGET_CONTACT = ""
LAST_FILLED_MESSAGE = ""
LAST_SENT_FILE = ""


def _user32():
    return ctypes.windll.user32


def _kernel32():
    return ctypes.windll.kernel32


def _native_foreground_hwnd() -> int:
    try:
        return int(_user32().GetForegroundWindow() or 0)
    except Exception:
        return 0


def _native_window_text(hwnd: int) -> str:
    try:
        length = int(_user32().GetWindowTextLengthW(hwnd) or 0)
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32().GetWindowTextW(hwnd, buf, len(buf))
        return str(buf.value or "")
    except Exception:
        return ""


def _native_window_visible(hwnd: int) -> bool:
    try:
        return bool(_user32().IsWindowVisible(hwnd))
    except Exception:
        return False


def _native_window_rect(hwnd: int):
    rect = wintypes.RECT()
    try:
        if _user32().GetWindowRect(hwnd, ctypes.byref(rect)):
            return SimpleNamespace(left=rect.left, top=rect.top, right=rect.right, bottom=rect.bottom)
    except Exception:
        pass
    return SimpleNamespace(left=0, top=0, right=0, bottom=0)


def _native_window_process_id(hwnd: int) -> int:
    try:
        pid = wintypes.DWORD()
        _user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value or 0)
    except Exception:
        return 0


def _force_foreground_window(hwnd: int) -> bool:
    try:
        hwnd = int(hwnd or 0)
        if not hwnd:
            return False
        user32 = _user32()
        current_hwnd = int(user32.GetForegroundWindow() or 0)
        current_thread = int(user32.GetWindowThreadProcessId(current_hwnd, None) or 0) if current_hwnd else 0
        target_thread = int(user32.GetWindowThreadProcessId(hwnd, None) or 0)
        self_thread = int(_kernel32().GetCurrentThreadId() or 0)

        try:
            user32.ShowWindow(hwnd, 9)
        except Exception:
            pass
        try:
            user32.BringWindowToTop(hwnd)
        except Exception:
            pass

        attached_current = False
        attached_target = False
        try:
            if current_thread and current_thread != self_thread:
                attached_current = bool(user32.AttachThreadInput(self_thread, current_thread, True))
            if target_thread and target_thread != self_thread:
                attached_target = bool(user32.AttachThreadInput(self_thread, target_thread, True))
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
            user32.SetActiveWindow(hwnd)
        finally:
            if attached_target:
                user32.AttachThreadInput(self_thread, target_thread, False)
            if attached_current:
                user32.AttachThreadInput(self_thread, current_thread, False)

        time.sleep(0.2)
        return int(user32.GetForegroundWindow() or 0) == hwnd
    except Exception as exc:
        _write_debug_text("force_foreground_error", repr(exc))
        return False


def _start_debug_session(label: str) -> str:
    global LAST_DEBUG_DIR
    safe = "".join(ch if ch.isalnum() else "_" for ch in str(label or "session"))[:40].strip("_") or "session"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    debug_dir = os.path.join(DEBUG_ROOT, f"{stamp}_{safe}")
    os.makedirs(debug_dir, exist_ok=True)
    LAST_DEBUG_DIR = debug_dir
    return debug_dir


def _get_debug_dir() -> str:
    if LAST_DEBUG_DIR and os.path.isdir(LAST_DEBUG_DIR):
        return LAST_DEBUG_DIR
    return _start_debug_session("wechat")


def _write_debug_text(name: str, text: str) -> None:
    try:
        path = os.path.join(_get_debug_dir(), f"{name}.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(str(text or ""))
    except Exception:
        pass


def _save_debug_capture(name: str) -> None:
    try:
        from PIL import ImageGrab

        image = ImageGrab.grab()
        image.save(os.path.join(_get_debug_dir(), f"{name}.png"))
    except Exception:
        pass


def _normalize_contact_text(text: str) -> str:
    return "".join(str(text or "").strip().lower().split())


def _window_title_matches_contact(title: str, contact: str) -> bool:
    norm_title = _normalize_contact_text(title)
    norm_contact = _normalize_contact_text(contact)
    return bool(norm_contact) and norm_contact in norm_title


def _is_generic_wechat_title(title: str) -> bool:
    return str(title or "").strip() in {"", "微信", "WeChat", "Weixin"}


class _NativeWindowAdapter:
    def __init__(self, hwnd: int):
        self._hWnd = hwnd

    @property
    def title(self) -> str:
        return _native_window_text(self._hWnd)

    @property
    def left(self) -> int:
        return self._rect().left

    @property
    def top(self) -> int:
        return self._rect().top

    @property
    def width(self) -> int:
        rect = self._rect()
        return max(0, rect.right - rect.left)

    @property
    def height(self) -> int:
        rect = self._rect()
        return max(0, rect.bottom - rect.top)

    def _rect(self):
        return _native_window_rect(self._hWnd)


def _window_process_name(hwnd: int) -> str:
    try:
        import psutil

        pid = _native_window_process_id(hwnd)
        if not pid:
            return ""
        return str(psutil.Process(pid).name() or "").strip().lower()
    except Exception:
        return ""


def _title_looks_like_wechat(title: str) -> bool:
    text = str(title or "")
    return any(marker in text for marker in WECHAT_TITLE_MARKERS)


def _window_area(win) -> int:
    try:
        return max(0, int(getattr(win, "width", 0) or 0)) * max(0, int(getattr(win, "height", 0) or 0))
    except Exception:
        return 0


def _window_debug_payload(win) -> dict:
    return {
        "title": str(getattr(win, "title", "") or ""),
        "left": int(getattr(win, "left", 0) or 0),
        "top": int(getattr(win, "top", 0) or 0),
        "width": int(getattr(win, "width", 0) or 0),
        "height": int(getattr(win, "height", 0) or 0),
        "hwnd": int(getattr(win, "_hWnd", 0) or getattr(win, "hWnd", 0) or 0),
    }


def _collect_wechat_windows() -> list:
    candidates = []
    try:
        import pygetwindow as gw

        for win in gw.getAllWindows():
            try:
                title = str(getattr(win, "title", "") or "")
                width = int(getattr(win, "width", 0) or 0)
                height = int(getattr(win, "height", 0) or 0)
                hwnd = int(getattr(win, "_hWnd", 0) or getattr(win, "hWnd", 0) or 0)
                if not hwnd or width < 320 or height < 480:
                    continue
                process_name = _window_process_name(hwnd)
                if not _title_looks_like_wechat(title) and process_name not in WECHAT_PROCESS_NAMES:
                    continue
                candidates.append(win)
            except Exception:
                continue
    except Exception as exc:
        _write_debug_text("window_probe_error", f"pygetwindow:{exc!r}")
    return candidates


def _get_wechat_win():
    attempts = []
    for attempt in range(3):
        wins = []
        try:
            enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

            def _callback(hwnd, _lparam):
                try:
                    hwnd = int(hwnd or 0)
                    if not hwnd or not _native_window_visible(hwnd):
                        return True
                    rect = _native_window_rect(hwnd)
                    width = max(0, rect.right - rect.left)
                    height = max(0, rect.bottom - rect.top)
                    if width < 320 or height < 480:
                        return True
                    title = _native_window_text(hwnd)
                    process_name = _window_process_name(hwnd)
                    if not _title_looks_like_wechat(title) and process_name not in WECHAT_PROCESS_NAMES:
                        return True
                    wins.append(_NativeWindowAdapter(hwnd))
                except Exception:
                    return True
                return True

            _user32().EnumWindows(enum_proc(_callback), 0)
        except Exception as exc:
            attempts.append({"attempt": attempt + 1, "error": repr(exc)})
        else:
            attempts.append({
                "attempt": attempt + 1,
                "count": len(wins),
                "candidates": [_window_debug_payload(win) for win in wins[:8]],
            })
            if wins:
                _write_debug_text("window_candidates", json.dumps(attempts, ensure_ascii=False, indent=2))
                return max(wins, key=_window_area)
        if attempt == 0:
            try:
                subprocess.Popen("start weixin://", shell=True)
            except Exception as exc:
                attempts[-1]["launch_error"] = repr(exc)
        time.sleep(1.0)
    _write_debug_text("window_candidates", json.dumps(attempts, ensure_ascii=False, indent=2))
    return None


def _activate_wechat_window(win) -> None:
    hwnd = getattr(win, "_hWnd", None) or getattr(win, "hWnd", None)
    if hwnd:
        _force_foreground_window(int(hwnd))
        time.sleep(0.4)


def _ensure_foreground_is_wechat(win) -> bool:
    hwnd = getattr(win, "_hWnd", None) or getattr(win, "hWnd", None)
    if not hwnd:
        return False
    hwnd = int(hwnd)
    for _ in range(6):
        _force_foreground_window(hwnd)
        time.sleep(0.15)
        if _native_foreground_hwnd() == hwnd:
            return True
    return False


def _current_wechat_title() -> str:
    win = _get_wechat_win()
    if not win:
        return ""
    return str(getattr(win, "title", "") or "")


def _verify_current_chat_contact(contact: str) -> bool:
    title = _current_wechat_title()
    _write_debug_text("chat_title_check", f"title={title!r} contact={contact!r}")
    if _window_title_matches_contact(title, contact):
        return True
    return _is_generic_wechat_title(title)


def _search_box_point(win) -> tuple[int, int]:
    return (
        win.left + int(win.width * SEARCH_X_RATIO),
        win.top + int(win.height * SEARCH_Y_RATIO),
    )


def _search_result_points(win) -> list[tuple[int, int]]:
    base_y = win.top + int(win.height * SEARCH_Y_RATIO) + 72
    x = win.left + int(win.width * 0.105)
    return [
        (x, base_y),
    ]


def _message_box_points(win) -> list[tuple[int, int]]:
    y_main = win.top + int(win.height * INPUT_Y_RATIO)
    y_low = win.top + int(win.height * 0.955)
    return [
        (win.left + int(win.width * 0.58), y_main),
        (win.left + int(win.width * 0.72), y_main),
        (win.left + int(win.width * 0.58), y_low),
    ]


def _main_chat_point(win) -> tuple[int, int]:
    return (
        win.left + int(win.width * 0.58),
        win.top + int(win.height * 0.55),
    )


def _dismiss_search_mode(pyautogui, win) -> None:
    sx, sy = _search_box_point(win)
    _write_debug_text("dismiss_search_point", f"search@({sx},{sy})")
    pyautogui.click(sx, sy)
    time.sleep(0.12)
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.1)
    pyautogui.press("backspace")
    time.sleep(0.1)
    pyautogui.press("esc")
    time.sleep(0.15)
    pyautogui.press("esc")
    time.sleep(0.15)
    cx, cy = _main_chat_point(win)
    _write_debug_text("main_chat_point", f"chat@({cx},{cy})")
    pyautogui.click(cx, cy)
    time.sleep(0.2)


def _focus_message_box(pyautogui, win) -> None:
    _dismiss_search_mode(pyautogui, win)
    points = _message_box_points(win)
    _write_debug_text("message_box_points", "\n".join(f"({mx},{my})" for mx, my in points))
    for mx, my in points:
        pyautogui.click(mx, my)
        time.sleep(0.12)
        pyautogui.doubleClick(mx, my, interval=0.12)
        time.sleep(0.18)


def _copy_and_paste(pyautogui, pyperclip, text: str) -> None:
    pyperclip.copy(text)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.25)


def _open_contact_by_search(pyautogui, pyperclip, win, contact: str) -> bool:
    sx, sy = _search_box_point(win)
    pyautogui.click(sx, sy)
    time.sleep(0.2)
    pyautogui.hotkey("ctrl", "f")
    time.sleep(0.4)
    pyautogui.hotkey("ctrl", "a")
    pyautogui.press("backspace")
    _copy_and_paste(pyautogui, pyperclip, contact)
    time.sleep(0.8)

    rx, ry = _search_result_points(win)[0]
    _write_debug_text("open_contact_click", f"first_result@({rx},{ry})")
    pyautogui.click(rx, ry)
    time.sleep(0.2)
    pyautogui.doubleClick(rx, ry, interval=0.12)
    time.sleep(0.8)
    pyautogui.press("enter")
    time.sleep(0.6)
    _write_debug_text("keyboard_sequence", "first_result_doubleclick_enter")
    return True


def _fill_message(pyautogui, pyperclip, win, message: str) -> bool:
    _focus_message_box(pyautogui, win)
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.12)
    pyautogui.press("backspace")
    time.sleep(0.12)
    _copy_and_paste(pyautogui, pyperclip, str(message or ""))
    return True


def _send_file(pyautogui, pyperclip, win, file_path: str) -> bool:
    _focus_message_box(pyautogui, win)
    pyautogui.hotkey("ctrl", "alt", "f")
    time.sleep(0.8)
    _copy_and_paste(pyautogui, pyperclip, file_path)
    time.sleep(0.2)
    pyautogui.press("enter")
    time.sleep(1.2)
    return True


def wechat_open_contact(contact: str):
    try:
        import pyautogui
        import pyperclip

        global LAST_TARGET_CONTACT
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.2

        contact = str(contact or "").strip()
        if not contact:
            return {"ok": False, "raw_text": "FAIL: 联系人不能为空", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}

        LAST_TARGET_CONTACT = contact
        _start_debug_session(contact)
        _write_debug_text("step", "wechat_open_contact")

        win = _get_wechat_win()
        if not win:
            return {"ok": False, "raw_text": "FAIL: 找不到微信窗口，请先手动打开微信", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}
        _activate_wechat_window(win)
        if not _ensure_foreground_is_wechat(win):
            return {"ok": False, "raw_text": f"FAIL: 微信窗口没有成功切到前台。诊断目录：{_get_debug_dir()}", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}

        _write_debug_text("window_info", f"title={win.title} left={win.left} top={win.top} width={win.width} height={win.height}")
        _save_debug_capture("00_wechat_activated")
        opened = _open_contact_by_search(pyautogui, pyperclip, win, contact)
        _save_debug_capture("01_after_open_contact")
        if opened:
            return {"ok": True, "raw_text": f"OK: 已打开联系人「{contact}」聊天窗口。", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}
        return {"ok": False, "raw_text": f"FAIL: 搜索到了联系人，但仍未能确认聊天状态。诊断目录：{_get_debug_dir()}", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}
    except ImportError as exc:
        return {"ok": False, "raw_text": f"FAIL: 缺少依赖: {exc}", "structured_data": {"contact": str(contact or ""), "debug_dir": _get_debug_dir()}}
    except Exception as exc:
        return {"ok": False, "raw_text": f"FAIL:{exc}", "structured_data": {"contact": str(contact or ""), "debug_dir": _get_debug_dir()}}


def wechat_fill_message(message: str):
    try:
        import pyautogui
        import pyperclip

        global LAST_FILLED_MESSAGE
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.2

        win = _get_wechat_win()
        if not win:
            return {"ok": False, "raw_text": "FAIL: 找不到微信窗口", "structured_data": {"message": str(message or ""), "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
        _activate_wechat_window(win)
        if not _ensure_foreground_is_wechat(win):
            return {"ok": False, "raw_text": f"FAIL: 微信窗口没有成功切到前台。诊断目录：{_get_debug_dir()}", "structured_data": {"message": str(message or ""), "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
        _write_debug_text("step", "wechat_fill_message")
        _save_debug_capture("09_before_fill_message")

        ok = _fill_message(pyautogui, pyperclip, win, message)
        _save_debug_capture("10_after_fill_message")
        if ok:
            LAST_FILLED_MESSAGE = str(message or "")
            return {"ok": True, "raw_text": f"OK: 消息已填入微信输入框，未自动发送。诊断目录：{_get_debug_dir()}", "structured_data": {"message": LAST_FILLED_MESSAGE, "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
        return {"ok": False, "raw_text": f"FAIL: 未能定位微信输入框。诊断目录：{_get_debug_dir()}", "structured_data": {"message": str(message or ""), "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
    except ImportError as exc:
        return {"ok": False, "raw_text": f"FAIL: 缺少依赖: {exc}", "structured_data": {"message": str(message or ""), "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
    except Exception as exc:
        return {"ok": False, "raw_text": f"FAIL:{exc}", "structured_data": {"message": str(message or ""), "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}


def wechat_send_file(file_path: str):
    try:
        import pyautogui
        import pyperclip

        global LAST_SENT_FILE
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.2

        file_path = os.path.abspath(str(file_path or "").strip())
        if not file_path or not os.path.exists(file_path):
            return {"ok": False, "raw_text": f"FAIL: 文件不存在 {file_path}", "structured_data": {"file_path": file_path, "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}

        win = _get_wechat_win()
        if not win:
            return {"ok": False, "raw_text": "FAIL: 找不到微信窗口", "structured_data": {"file_path": file_path, "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
        _activate_wechat_window(win)
        if not _ensure_foreground_is_wechat(win):
            return {"ok": False, "raw_text": f"FAIL: 微信窗口没有成功切到前台。诊断目录：{_get_debug_dir()}", "structured_data": {"file_path": file_path, "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
        if LAST_TARGET_CONTACT and not _verify_current_chat_contact(LAST_TARGET_CONTACT):
            return {"ok": False, "raw_text": f"FAIL: 当前微信聊天窗口不是目标联系人「{LAST_TARGET_CONTACT}」，已暂停发送文件，请先确认聊天对象。", "structured_data": {"file_path": file_path, "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}

        ok = _send_file(pyautogui, pyperclip, win, file_path)
        _save_debug_capture("15_after_send_file")
        if ok:
            LAST_SENT_FILE = file_path
            return {"ok": True, "raw_text": f"OK: 已将文件载入微信发送流程，等待你在微信里确认发送。诊断目录：{_get_debug_dir()}", "structured_data": {"file_path": file_path, "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
        return {"ok": False, "raw_text": f"FAIL: 未能将文件放入微信发送流程。诊断目录：{_get_debug_dir()}", "structured_data": {"file_path": file_path, "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
    except ImportError as exc:
        return {"ok": False, "raw_text": f"FAIL: 缺少依赖: {exc}", "structured_data": {"file_path": str(file_path or ""), "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
    except Exception as exc:
        return {"ok": False, "raw_text": f"FAIL:{exc}", "structured_data": {"file_path": str(file_path or ""), "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}


def wechat_send_message():
    try:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.2

        win = _get_wechat_win()
        if not win:
            return {"ok": False, "raw_text": "FAIL: 找不到微信窗口", "structured_data": {"contact": LAST_TARGET_CONTACT, "message": LAST_FILLED_MESSAGE, "debug_dir": _get_debug_dir()}}
        _activate_wechat_window(win)
        if not _ensure_foreground_is_wechat(win):
            return {"ok": False, "raw_text": f"FAIL: 微信窗口没有成功切到前台。诊断目录：{_get_debug_dir()}", "structured_data": {"contact": LAST_TARGET_CONTACT, "message": LAST_FILLED_MESSAGE, "debug_dir": _get_debug_dir()}}
        pyautogui.press("enter")
        time.sleep(0.2)
        _save_debug_capture("20_after_send")
        return {"ok": True, "raw_text": f"OK: 消息已发送。诊断目录：{_get_debug_dir()}", "structured_data": {"contact": LAST_TARGET_CONTACT, "message": LAST_FILLED_MESSAGE, "debug_dir": _get_debug_dir()}}
    except ImportError as exc:
        return {"ok": False, "raw_text": f"FAIL: 缺少依赖: {exc}", "structured_data": {"contact": LAST_TARGET_CONTACT, "message": LAST_FILLED_MESSAGE, "debug_dir": _get_debug_dir()}}
    except Exception as exc:
        return {"ok": False, "raw_text": f"FAIL:{exc}", "structured_data": {"contact": LAST_TARGET_CONTACT, "message": LAST_FILLED_MESSAGE, "debug_dir": _get_debug_dir()}}


AVAILABLE_TOOLS = {
    "wechat_open_contact": wechat_open_contact,
    "wechat_fill_message": wechat_fill_message,
    "wechat_send_file": wechat_send_file,
    "wechat_send_message": wechat_send_message,
}


TOOL_LABELS = {
    "wechat_open_contact": ("💬", "正在打开微信聊天界面"),
    "wechat_fill_message": ("✏️", "正在填写消息"),
    "wechat_send_file": ("📎", "正在准备发送文件"),
    "wechat_send_message": ("📨", "正在发送消息"),
}


TOOLS_DEFINITION = [
    {
        "type": "function",
        "function": {
            "name": "wechat_open_contact",
            "description": "打开微信并进入指定联系人的聊天界面",
            "parameters": {
                "type": "object",
                "properties": {
                    "contact": {"type": "string", "description": "联系人名称"}
                },
                "required": ["contact"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_fill_message",
            "description": "将消息内容填入微信输入框，但不自动发送",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "消息内容"}
                },
                "required": ["message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_send_file",
            "description": "把文件加入当前微信聊天的发送流程，但不替用户点击最终发送",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "文件绝对路径"}
                },
                "required": ["file_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_send_message",
            "description": "在用户确认后发送当前已经填好的微信消息",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]
