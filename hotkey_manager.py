from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable


def _normalize_wake_words(value: str | Iterable[str] | None) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        items = [value]
    else:
        items = list(value)
    return tuple(item.strip().lower() for item in items if item and item.strip())


class HotkeyManager:
    def __init__(
        self,
        hotkey: str = "ctrl+space",
        on_activate: Callable[[str], None] | None = None,
        wake_words: str | Iterable[str] | None = None,
        enable_voice_listener: bool = False,
        recognition_backend: str = "auto",
        logger: logging.Logger | None = None,
    ) -> None:
        self.hotkey = hotkey
        self.on_activate = on_activate
        self.wake_words = _normalize_wake_words(wake_words)
        self.enable_voice_listener = enable_voice_listener and bool(self.wake_words)
        self.recognition_backend = recognition_backend.lower()
        self.logger = logger or logging.getLogger(__name__)

        self._started = False
        self._lock = threading.RLock()
        self._keyboard_module = None
        self._hotkey_handle = None
        self._microphone = None
        self._voice_stop = None

    @property
    def is_running(self) -> bool:
        return self._started

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._start_hotkey_listener()
            if self.enable_voice_listener:
                self._start_voice_listener()
            self._started = True

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                return

            if self._voice_stop is not None:
                try:
                    self._voice_stop(wait_for_stop=False)
                except Exception:
                    self.logger.debug("Voice listener stop failed", exc_info=True)
                self._voice_stop = None
                self._microphone = None

            if self._hotkey_handle is not None and self._keyboard_module is not None:
                try:
                    self._keyboard_module.remove_hotkey(self._hotkey_handle)
                except Exception:
                    self.logger.debug("Hotkey removal failed", exc_info=True)
                self._hotkey_handle = None

            self._started = False

    def _start_hotkey_listener(self) -> None:
        try:
            import keyboard
        except ImportError as exc:
            raise RuntimeError("The 'keyboard' package is required for global hotkeys.") from exc

        self._keyboard_module = keyboard
        self._hotkey_handle = keyboard.add_hotkey(self.hotkey, self._emit_activate, args=("hotkey",))

    def _start_voice_listener(self) -> None:
        try:
            import speech_recognition as sr
        except ImportError as exc:
            raise RuntimeError(
                "SpeechRecognition is required for wake-word listening."
            ) from exc

        recognizer = sr.Recognizer()
        microphone = sr.Microphone()
        with microphone as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.5)

        def callback(local_recognizer, audio) -> None:
            text = self._transcribe(local_recognizer, audio)
            if not text:
                return
            lowered = text.lower()
            if any(wake_word in lowered for wake_word in self.wake_words):
                self._emit_activate("wake_word")

        self._microphone = microphone
        self._voice_stop = recognizer.listen_in_background(
            microphone,
            callback,
            phrase_time_limit=3,
        )

    def _transcribe(self, recognizer, audio) -> str:
        backends = [self.recognition_backend]
        if self.recognition_backend == "auto":
            backends = ["whisper", "google"]

        for backend in backends:
            try:
                if backend == "whisper" and hasattr(recognizer, "recognize_whisper"):
                    return recognizer.recognize_whisper(audio, model="base", language="zh").strip()
                if backend == "google":
                    return recognizer.recognize_google(audio, language="zh-CN").strip()
            except Exception:
                self.logger.debug("Wake-word transcription with %s failed", backend, exc_info=True)
        return ""

    def _emit_activate(self, source: str) -> None:
        if self.on_activate is None:
            return
        try:
            self.on_activate(source)
        except Exception:
            self.logger.exception("Hotkey callback failed")
