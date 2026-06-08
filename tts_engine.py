from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Callable


LOGGER = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"


def _load_tts_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        with CONFIG_PATH.open(encoding="utf-8") as handle:
            return json.load(handle).get("tts", {})
    except Exception:
        LOGGER.debug("Failed to read TTS config", exc_info=True)
        return {}


def _clean_text(text: str) -> str:
    cleaned = re.sub(r"[\U00010000-\U0010FFFF]", "", text or "")
    cleaned = re.sub(r"[*_`#>~|]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _pick_voice(lang: str, explicit_voice: str | None = None) -> str:
    if explicit_voice:
        return explicit_voice
    lowered = (lang or "").lower()
    if lowered.startswith("en"):
        return "en-US-AriaNeural"
    return "zh-CN-XiaoxiaoNeural"


def _format_rate(rate: float) -> str:
    delta = int(round((float(rate) - 1.0) * 100))
    return f"{delta:+d}%"


def _format_pitch(pitch: float) -> str:
    delta = int(round((float(pitch) - 1.0) * 50))
    return f"{delta:+d}Hz"


class _WindowsMCIPlayer:
    def __init__(self) -> None:
        if os.name != "nt":
            raise RuntimeError("Local playback in tts_engine.py currently targets Windows only.")
        self._winmm = ctypes.windll.winmm
        self._lock = threading.RLock()
        self._alias: str | None = None
        self._path: Path | None = None

    def play(self, audio_path: Path, stop_event: threading.Event) -> None:
        alias = f"codex_tts_{uuid.uuid4().hex}"
        with self._lock:
            self.stop()
            self._alias = alias
            self._path = audio_path
            self._send(f'open "{audio_path}" type mpegvideo alias {alias}')
            self._send(f"play {alias}")

        try:
            while not stop_event.wait(0.2):
                mode = self._query(f"status {alias} mode")
                if not mode or mode == "stopped":
                    break
        finally:
            with self._lock:
                if self._alias == alias:
                    self._close_alias(alias)
                    self._safe_unlink(self._path)
                    self._alias = None
                    self._path = None

    def stop(self) -> None:
        with self._lock:
            alias = self._alias
            path = self._path
            self._alias = None
            self._path = None

        if alias:
            self._close_alias(alias)
        self._safe_unlink(path)

    def _close_alias(self, alias: str) -> None:
        try:
            self._send(f"stop {alias}")
        except Exception:
            pass
        try:
            self._send(f"close {alias}")
        except Exception:
            pass

    def _send(self, command: str) -> None:
        buffer = ctypes.create_unicode_buffer(512)
        error_code = self._winmm.mciSendStringW(command, buffer, 512, 0)
        if error_code:
            error_buffer = ctypes.create_unicode_buffer(512)
            self._winmm.mciGetErrorStringW(error_code, error_buffer, 512)
            raise RuntimeError(error_buffer.value or f"MCI error {error_code}")

    def _query(self, command: str) -> str:
        buffer = ctypes.create_unicode_buffer(512)
        error_code = self._winmm.mciSendStringW(command, buffer, 512, 0)
        if error_code:
            return ""
        return buffer.value.strip().lower()

    @staticmethod
    def _safe_unlink(path: Path | None) -> None:
        if not path:
            return
        try:
            path.unlink(missing_ok=True)
        except Exception:
            LOGGER.debug("Failed to remove temp audio file %s", path, exc_info=True)


class EdgeTTSEngine:
    def __init__(
        self,
        voice: str | None = None,
        state_callback: Callable[[str], None] | None = None,
    ) -> None:
        cfg = _load_tts_config()
        self.default_lang = str(cfg.get("lang", "zh-CN"))
        self.default_rate = float(cfg.get("rate", 1.05))
        self.default_pitch = float(cfg.get("pitch", 1.1))
        self.default_voice = voice or os.getenv("EDGE_TTS_VOICE") or _pick_voice(self.default_lang)
        self.output_dir = Path(tempfile.gettempdir()) / "mcp_demo_tts"
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self._player = _WindowsMCIPlayer()
        self._condition = threading.Condition()
        self._pending_job: tuple[int, str, str, float, float, str | None] | None = None
        self._current_stop_event: threading.Event | None = None
        self._sequence = 0
        self._closed = False
        self._state_callback = state_callback
        self._worker = threading.Thread(target=self._worker_loop, name="edge-tts-worker", daemon=True)
        self._worker.start()

    def speak_async(
        self,
        text: str,
        lang: str | None = None,
        rate: float | None = None,
        pitch: float | None = None,
        voice: str | None = None,
    ) -> None:
        cleaned = _clean_text(text)
        if not cleaned:
            return

        stop_event = None
        with self._condition:
            if self._closed:
                return
            self._sequence += 1
            seq = self._sequence
            stop_event = self._current_stop_event
            self._pending_job = (
                seq,
                cleaned,
                lang or self.default_lang,
                float(rate if rate is not None else self.default_rate),
                float(pitch if pitch is not None else self.default_pitch),
                voice,
            )
            self._condition.notify_all()

        if stop_event is not None:
            stop_event.set()
        self._player.stop()

    def cancel(self) -> None:
        stop_event = None
        with self._condition:
            if self._closed:
                return
            self._sequence += 1
            stop_event = self._current_stop_event
            self._pending_job = None
            self._condition.notify_all()

        if stop_event is not None:
            stop_event.set()
        self._player.stop()
        self._emit_state("idle")

    def close(self) -> None:
        stop_event = None
        with self._condition:
            if self._closed:
                return
            self._closed = True
            stop_event = self._current_stop_event
            self._pending_job = None
            self._condition.notify_all()

        if stop_event is not None:
            stop_event.set()
        self._player.stop()
        self._emit_state("idle")
        self._worker.join(timeout=2)

    def _worker_loop(self) -> None:
        while True:
            with self._condition:
                while not self._closed and self._pending_job is None:
                    self._condition.wait(timeout=0.5)
                if self._closed:
                    return
                job = self._pending_job
                self._pending_job = None

            if job is None:
                continue

            seq, text, lang, rate, pitch, voice = job
            stop_event = threading.Event()

            with self._condition:
                if self._closed or seq != self._sequence:
                    continue
                self._current_stop_event = stop_event

            audio_path: Path | None = None
            try:
                audio_path = self._synthesize(text, lang, rate, pitch, voice)
                with self._condition:
                    if self._closed or seq != self._sequence:
                        if audio_path is not None:
                            audio_path.unlink(missing_ok=True)
                        continue
                self._emit_state("speaking")
                self._player.play(audio_path, stop_event)
            except Exception:
                LOGGER.exception("Edge TTS synthesis/playback failed")
                if audio_path is not None:
                    try:
                        audio_path.unlink(missing_ok=True)
                    except Exception:
                        LOGGER.debug("Temp audio cleanup failed", exc_info=True)
            finally:
                self._emit_state("idle")
                with self._condition:
                    if self._current_stop_event is stop_event:
                        self._current_stop_event = None

    def _emit_state(self, state: str) -> None:
        if self._state_callback is None:
            return
        try:
            self._state_callback(state)
        except Exception:
            LOGGER.debug("TTS state callback failed", exc_info=True)

    def _synthesize(
        self,
        text: str,
        lang: str,
        rate: float,
        pitch: float,
        voice: str | None,
    ) -> Path:
        try:
            import edge_tts
        except ImportError as exc:
            raise RuntimeError("The 'edge-tts' package is required for local voice playback.") from exc

        voice_name = _pick_voice(lang, explicit_voice=voice or self.default_voice)
        output_path = self.output_dir / f"{uuid.uuid4().hex}.mp3"

        async def synthesize() -> None:
            communicate = edge_tts.Communicate(
                text=text,
                voice=voice_name,
                rate=_format_rate(rate),
                pitch=_format_pitch(pitch),
            )
            await communicate.save(str(output_path))

        asyncio.run(synthesize())
        return output_path
