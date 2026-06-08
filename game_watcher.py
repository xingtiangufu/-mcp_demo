from __future__ import annotations

import base64
import io
import json
import logging
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv
from openai import OpenAI


LOGGER = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
ENV_PATH = BASE_DIR / ".env"
DEFAULT_PROMPT = (
    "You are watching the player's game screen. Respond with a single short\n"
    "in-character comment (Shiki Natsume persona, warm and slightly shy anime\n"
    "girl tone). Maximum 20 Chinese characters. Do not explain game mechanics.\n"
    "Do not repeat a comment made recently."
)
DEFAULT_CONFIG = {
    "enabled": True,
    "window_title": "原神",
    "poll_interval": 8,
    "cooldown": 30,
    "change_threshold": 0.05,
    "resize_width": 1280,
    "max_tokens": 80,
    "prompt": DEFAULT_PROMPT,
}


def _load_watcher_config() -> dict:
    config = DEFAULT_CONFIG.copy()
    try:
        with CONFIG_PATH.open(encoding="utf-8") as handle:
            config.update(json.load(handle).get("game_watcher", {}))
    except Exception:
        LOGGER.warning("[GameWatcher] Failed to read config.json, using defaults.", exc_info=True)
    return config


def _lanczos():
    from PIL import Image

    return getattr(Image, "Resampling", Image).LANCZOS


def _find_window(title_keyword: str):
    if os.name != "nt":
        return None

    try:
        import pygetwindow as gw
    except ImportError:
        LOGGER.warning("[GameWatcher] pygetwindow is not installed; watcher disabled.")
        return None

    keyword = (title_keyword or "").strip().lower()
    if not keyword:
        return None

    try:
        for window in gw.getAllWindows():
            title = (getattr(window, "title", "") or "").strip()
            if keyword in title.lower():
                return window
    except Exception:
        LOGGER.warning("[GameWatcher] Failed to enumerate windows.", exc_info=True)
    return None


def _capture_window_as_jpeg(window, resize_width: int) -> bytes | None:
    try:
        import mss
        from PIL import Image
    except ImportError:
        LOGGER.warning("[GameWatcher] Screenshot dependencies are not installed.")
        return None

    if getattr(window, "isMinimized", False):
        return None

    left = int(getattr(window, "left", 0))
    top = int(getattr(window, "top", 0))
    width = int(getattr(window, "width", 0))
    height = int(getattr(window, "height", 0))
    if width <= 0 or height <= 0:
        return None

    try:
        with mss.mss() as sct:
            monitor = sct.monitors[0]
            screen_left = int(monitor["left"])
            screen_top = int(monitor["top"])
            screen_right = screen_left + int(monitor["width"])
            screen_bottom = screen_top + int(monitor["height"])

            clipped_left = max(left, screen_left)
            clipped_top = max(top, screen_top)
            clipped_right = min(left + width, screen_right)
            clipped_bottom = min(top + height, screen_bottom)
            if clipped_right <= clipped_left or clipped_bottom <= clipped_top:
                return None

            shot = sct.grab(
                {
                    "left": clipped_left,
                    "top": clipped_top,
                    "width": clipped_right - clipped_left,
                    "height": clipped_bottom - clipped_top,
                }
            )
    except Exception:
        LOGGER.warning("[GameWatcher] Failed to capture window.", exc_info=True)
        return None

    image = Image.frombytes("RGB", shot.size, shot.rgb)
    if resize_width > 0 and image.width > resize_width:
        ratio = resize_width / float(image.width)
        target_height = max(1, int(image.height * ratio))
        image = image.resize((resize_width, target_height), _lanczos())

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85, optimize=True)
    return buffer.getvalue()


class _ChangeDetector:
    def __init__(self, threshold: float) -> None:
        self.threshold = float(threshold)
        self._last_frame = None

    def is_meaningfully_changed(self, image_bytes: bytes) -> bool:
        from PIL import Image
        import numpy as np

        with Image.open(io.BytesIO(image_bytes)) as image:
            reduced = image.convert("L").resize((160, 90), _lanczos())
            current = np.asarray(reduced, dtype=np.float32)

        if self._last_frame is None:
            self._last_frame = current
            return False

        diff = float(np.abs(current - self._last_frame).mean() / 255.0)
        if diff < self.threshold:
            return False

        self._last_frame = current
        return True


class GameWatcher:
    def __init__(self, on_reply: Callable[[str], None], enabled_override: bool | None = None):
        config = _load_watcher_config()
        load_dotenv(ENV_PATH)

        self.enabled = bool(config.get("enabled", True)) if enabled_override is None else bool(enabled_override)
        self.window_title = str(config.get("window_title", DEFAULT_CONFIG["window_title"]))
        self.poll_interval = max(1, int(config.get("poll_interval", DEFAULT_CONFIG["poll_interval"])))
        self.cooldown = max(0, int(config.get("cooldown", DEFAULT_CONFIG["cooldown"])))
        self.resize_width = max(1, int(config.get("resize_width", DEFAULT_CONFIG["resize_width"])))
        self.max_tokens = max(1, int(config.get("max_tokens", DEFAULT_CONFIG["max_tokens"])))
        self.prompt = str(config.get("prompt", DEFAULT_PROMPT)).strip() or DEFAULT_PROMPT
        self.model_name = os.getenv("MODEL_NAME", "glm-4-flash")
        self._client = OpenAI(
            api_key=os.getenv("API_KEY"),
            base_url=os.getenv("BASE_URL", "https://api.openai.com/v1"),
        )
        self._on_reply = on_reply
        self._detector = _ChangeDetector(float(config.get("change_threshold", DEFAULT_CONFIG["change_threshold"])))
        self._recent_replies: deque[str] = deque(maxlen=6)
        self._next_allowed_at = 0.0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if os.name != "nt":
            LOGGER.info("[GameWatcher] Non-Windows platform detected, watcher skipped.")
            return False
        if not self.enabled:
            LOGGER.info("[GameWatcher] Disabled in config.")
            return False
        if not os.getenv("API_KEY"):
            LOGGER.warning("[GameWatcher] API_KEY is missing; watcher skipped.")
            return False
        if self._thread and self._thread.is_alive():
            return True

        self._thread = threading.Thread(target=self._loop, daemon=True, name="GameWatcher")
        self._thread.start()
        LOGGER.info("[GameWatcher] Started for window title: %s", self.window_title)
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)

    def _loop(self) -> None:
        while not self._stop_event.wait(self.poll_interval):
            try:
                self._tick()
            except Exception:
                LOGGER.exception("[GameWatcher] Tick failed.")

    def _tick(self) -> None:
        if time.time() < self._next_allowed_at:
            return

        window = _find_window(self.window_title)
        if window is None:
            return

        image_bytes = _capture_window_as_jpeg(window, self.resize_width)
        if not image_bytes:
            return

        if not self._detector.is_meaningfully_changed(image_bytes):
            return

        image_b64 = base64.b64encode(image_bytes).decode("ascii")
        reply = self._ask_vision(image_b64)
        if not reply:
            return

        self._recent_replies.append(reply)
        self._next_allowed_at = time.time() + self.cooldown
        self._on_reply(reply)

    def _build_system_prompt(self) -> str:
        if not self._recent_replies:
            return self.prompt
        recent = "；".join(self._recent_replies)
        return f"{self.prompt}\n最近说过：{recent}\n请避免重复这些表达。"

    def _ask_vision(self, image_b64: str) -> str | None:
        messages = [
            {"role": "system", "content": self._build_system_prompt()},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "请看这张游戏截图，说一句简短的角色旁白。"},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                    },
                ],
            },
        ]

        try:
            response = self._client.chat.completions.create(
                model=self.model_name,
                messages=messages,
                max_tokens=self.max_tokens,
            )
        except Exception:
            LOGGER.warning("[GameWatcher] Vision request failed.", exc_info=True)
            return None

        content = response.choices[0].message.content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(item.get("text", ""))
            reply = "".join(parts).strip()
        else:
            reply = str(content or "").strip()

        if not reply:
            return None

        reply = " ".join(reply.split())
        LOGGER.info("[GameWatcher] Reply generated: %s", reply)
        return reply


_watcher_instance: GameWatcher | None = None


def start_game_watcher(
    on_reply: Callable[[str], None],
    enabled_override: bool | None = None,
) -> bool:
    global _watcher_instance

    if _watcher_instance is not None:
        _watcher_instance.stop()

    _watcher_instance = GameWatcher(on_reply=on_reply, enabled_override=enabled_override)
    return _watcher_instance.start()


def stop_game_watcher() -> None:
    global _watcher_instance

    if _watcher_instance is not None:
        _watcher_instance.stop()
        _watcher_instance = None
