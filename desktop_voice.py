from __future__ import annotations

import io
import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Callable

from tts_engine import EdgeTTSEngine


LOG = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"


def _load_tts_config() -> dict:
    try:
        with CONFIG_PATH.open(encoding="utf-8") as handle:
            return json.load(handle).get("tts", {})
    except Exception:
        LOG.warning("Failed to load TTS config, falling back to defaults.", exc_info=True)
        return {}


def list_audio_output_devices() -> list[str]:
    try:
        import pyaudio
    except ImportError:
        return []

    devices: list[str] = []
    pa = pyaudio.PyAudio()
    try:
        for index in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(index)
            if int(info.get("maxOutputChannels", 0)) > 0:
                devices.append(str(info.get("name", f"device-{index}")))
    finally:
        pa.terminate()
    return devices


def check_tts_backend() -> dict:
    cfg = _load_tts_config()
    provider = str(cfg.get("provider", "edge")).strip().lower()
    if provider != "style_bert_vits2":
        return {
            "ok": True,
            "provider": provider,
            "message": "Current desktop TTS provider does not require a local HTTP backend.",
        }

    sbv2_cfg = dict(cfg.get("style_bert_vits2", {}))
    base_url = str(sbv2_cfg.get("base_url", "http://127.0.0.1:5001")).rstrip("/")
    candidates = [
        f"{base_url}/openapi.json",
        f"{base_url}/docs",
        f"{base_url}/redoc",
        base_url,
    ]

    for url in candidates:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                status = getattr(response, "status", 200)
                if 200 <= int(status) < 400:
                    return {
                        "ok": True,
                        "provider": provider,
                        "base_url": base_url,
                        "checked_url": url,
                        "message": f"Style-Bert-VITS2 backend reachable at {url}",
                    }
        except Exception:
            continue

    return {
        "ok": False,
        "provider": provider,
        "base_url": base_url,
        "message": (
            "Style-Bert-VITS2 backend is not reachable. "
            "Start server_fastapi.py and confirm config.json tts.style_bert_vits2.base_url."
        ),
    }


class DesktopTTSEngine:
    def speak_async(
        self,
        text: str,
        lang: str | None = None,
        rate: float | None = None,
        pitch: float | None = None,
        voice: str | None = None,
    ) -> None:
        raise NotImplementedError

    def cancel(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class EdgeTTSEngineAdapter(DesktopTTSEngine):
    def __init__(
        self,
        lip_sync_callback: Callable[[float], None] | None = None,
        state_callback: Callable[[str], None] | None = None,
    ) -> None:
        self._engine = EdgeTTSEngine(state_callback=state_callback)
        self._lip_sync_callback = lip_sync_callback

    def speak_async(
        self,
        text: str,
        lang: str | None = None,
        rate: float | None = None,
        pitch: float | None = None,
        voice: str | None = None,
    ) -> None:
        if self._lip_sync_callback is not None:
            self._lip_sync_callback(0.0)
        self._engine.speak_async(text=text, lang=lang, rate=rate, pitch=pitch, voice=voice)

    def cancel(self) -> None:
        if self._lip_sync_callback is not None:
            self._lip_sync_callback(0.0)
        self._engine.cancel()

    def close(self) -> None:
        if self._lip_sync_callback is not None:
            self._lip_sync_callback(0.0)
        self._engine.close()


class StyleBertVITS2Engine(DesktopTTSEngine):
    def __init__(
        self,
        lip_sync_callback: Callable[[float], None] | None = None,
        state_callback: Callable[[str], None] | None = None,
    ) -> None:
        tts_cfg = _load_tts_config()
        sbv2_cfg = dict(tts_cfg.get("style_bert_vits2", {}))
        lipsync_cfg = dict(tts_cfg.get("lipsync", {}))

        self.default_lang = str(tts_cfg.get("lang", "zh-CN"))
        self.base_url = str(sbv2_cfg.get("base_url", "http://127.0.0.1:5001")).rstrip("/")
        self.request_timeout = float(sbv2_cfg.get("request_timeout_seconds", 60))
        self.model_name = str(sbv2_cfg.get("model_name", "")).strip()
        self.speaker_name = str(sbv2_cfg.get("speaker_name", "")).strip()
        self.speaker_id = int(sbv2_cfg.get("speaker_id", 0))
        self.style = str(sbv2_cfg.get("style", "Neutral")).strip() or "Neutral"
        self.style_weight = float(sbv2_cfg.get("style_weight", 1.0))
        self.sdp_ratio = float(sbv2_cfg.get("sdp_ratio", 0.2))
        self.noise = float(sbv2_cfg.get("noise", 0.6))
        self.noisew = float(sbv2_cfg.get("noisew", 0.8))
        self.length = float(sbv2_cfg.get("length", 1.0))
        self.language = str(sbv2_cfg.get("language", "ZH")).strip() or "ZH"
        self.auto_split = bool(sbv2_cfg.get("auto_split", True))
        self.split_interval = float(sbv2_cfg.get("split_interval", 0.35))
        self.assist_text = str(sbv2_cfg.get("assist_text", "")).strip()
        self.assist_text_weight = float(sbv2_cfg.get("assist_text_weight", 1.0))
        self.reference_audio_path = str(sbv2_cfg.get("reference_audio_path", "")).strip()
        self.output_device_name = str(sbv2_cfg.get("audio_output_device_name", "")).strip()
        self.chunk_ms = max(20, int(lipsync_cfg.get("frame_ms", 40)))
        self.smoothing = min(0.95, max(0.0, float(lipsync_cfg.get("smoothing", 0.65))))
        self.gain = max(0.5, float(lipsync_cfg.get("gain", 2.4)))
        self._lip_sync_callback = lip_sync_callback
        self._state_callback = state_callback
        self._fallback = EdgeTTSEngineAdapter(
            lip_sync_callback=lip_sync_callback,
            state_callback=state_callback,
        )

        self._condition = threading.Condition()
        self._pending_job: tuple[int, str, str | None, float | None, float | None, str | None] | None = None
        self._current_stop_event: threading.Event | None = None
        self._sequence = 0
        self._closed = False
        self._worker = threading.Thread(target=self._worker_loop, name="style-bert-vits2-worker", daemon=True)
        self._worker.start()

    def speak_async(
        self,
        text: str,
        lang: str | None = None,
        rate: float | None = None,
        pitch: float | None = None,
        voice: str | None = None,
    ) -> None:
        cleaned = " ".join((text or "").split())
        if not cleaned:
            return

        stop_event = None
        with self._condition:
            if self._closed:
                return
            self._sequence += 1
            seq = self._sequence
            stop_event = self._current_stop_event
            self._pending_job = (seq, cleaned, lang, rate, pitch, voice)
            self._condition.notify_all()

        if stop_event is not None:
            stop_event.set()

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
        self._stop_system_playback()
        self._emit_mouth(0.0)
        self._fallback.cancel()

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
        self._stop_system_playback()
        self._emit_mouth(0.0)
        self._worker.join(timeout=2)
        self._fallback.close()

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

            try:
                wav_bytes = self._request_wav(
                    text=text,
                    lang=lang,
                    rate=rate,
                    pitch=pitch,
                    voice=voice,
                )
                self._emit_state("speaking")
                self._play_wav(wav_bytes, stop_event)
            except Exception:
                LOG.exception("Style-Bert-VITS2 playback failed; falling back to Edge TTS.")
                self._emit_mouth(0.0)
                self._fallback.speak_async(text=text, lang=lang, rate=rate, pitch=pitch, voice=voice)
            finally:
                self._emit_state("idle")
                with self._condition:
                    if self._current_stop_event is stop_event:
                        self._current_stop_event = None

    def _request_wav(
        self,
        text: str,
        lang: str | None,
        rate: float | None,
        pitch: float | None,
        voice: str | None,
    ) -> bytes:
        del rate, pitch, voice

        params: dict[str, object] = {
            "text": text,
            "speaker_id": self.speaker_id,
            "sdp_ratio": self.sdp_ratio,
            "noise": self.noise,
            "noisew": self.noisew,
            "length": self.length,
            "language": self._normalize_language(lang),
            "auto_split": str(self.auto_split).lower(),
            "split_interval": self.split_interval,
            "style": self.style,
            "style_weight": self.style_weight,
            "assist_text_weight": self.assist_text_weight,
        }
        if self.model_name:
            params["model_name"] = self.model_name
        if self.speaker_name:
            params["speaker_name"] = self.speaker_name
            params.pop("speaker_id", None)
        if self.assist_text:
            params["assist_text"] = self.assist_text
        if self.reference_audio_path:
            params["reference_audio_path"] = self.reference_audio_path

        query = urllib.parse.urlencode(params)
        url = f"{self.base_url}/voice?{query}"
        request = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(request, timeout=self.request_timeout) as response:
            wav_bytes = response.read()
        if not wav_bytes:
            raise RuntimeError("Style-Bert-VITS2 returned empty audio.")
        return wav_bytes

    def _play_wav(self, wav_bytes: bytes, stop_event: threading.Event) -> None:
        try:
            self._play_with_pyaudio(wav_bytes, stop_event)
            return
        except ImportError:
            LOG.info("PyAudio not installed; using winsound fallback.")
        except Exception:
            LOG.warning("PyAudio playback failed; using winsound fallback.", exc_info=True)

        self._play_with_winsound(wav_bytes, stop_event)

    def _play_with_pyaudio(self, wav_bytes: bytes, stop_event: threading.Event) -> None:
        import pyaudio

        with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
            channels = wav_file.getnchannels()
            sample_width = wav_file.getsampwidth()
            sample_rate = wav_file.getframerate()
            chunk_frames = max(1, int(sample_rate * self.chunk_ms / 1000))

            pa = pyaudio.PyAudio()
            stream = None
            try:
                device_index = self._resolve_output_device_index(pa)
                stream = pa.open(
                    format=pa.get_format_from_width(sample_width),
                    channels=channels,
                    rate=sample_rate,
                    output=True,
                    output_device_index=device_index,
                )

                mouth = 0.0
                while not stop_event.is_set():
                    data = wav_file.readframes(chunk_frames)
                    if not data:
                        break
                    stream.write(data)
                    mouth = self._smooth_mouth(mouth, self._compute_chunk_level(data, sample_width))
                    self._emit_mouth(mouth)
            finally:
                self._emit_mouth(0.0)
                if stream is not None:
                    stream.stop_stream()
                    stream.close()
                pa.terminate()

    def _play_with_winsound(self, wav_bytes: bytes, stop_event: threading.Event) -> None:
        if os.name != "nt":
            raise RuntimeError("winsound playback fallback is only available on Windows.")

        import winsound

        levels, step_duration = self._extract_levels(wav_bytes)
        winsound.PlaySound(wav_bytes, winsound.SND_MEMORY | winsound.SND_ASYNC)
        try:
            mouth = 0.0
            for level in levels:
                if stop_event.wait(step_duration):
                    break
                mouth = self._smooth_mouth(mouth, level)
                self._emit_mouth(mouth)
        finally:
            self._emit_mouth(0.0)
            winsound.PlaySound(None, winsound.SND_ASYNC)

    def _resolve_output_device_index(self, pa) -> int | None:
        if not self.output_device_name:
            return None

        wanted = self.output_device_name.lower()
        for index in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(index)
            if int(info.get("maxOutputChannels", 0)) <= 0:
                continue
            name = str(info.get("name", ""))
            if wanted in name.lower():
                return index

        available = ", ".join(list_audio_output_devices()) or "none"
        raise RuntimeError(
            f"Configured output device '{self.output_device_name}' not found. Available outputs: {available}"
        )

    def _extract_levels(self, wav_bytes: bytes) -> tuple[list[float], float]:
        levels: list[float] = []
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
            sample_width = wav_file.getsampwidth()
            sample_rate = wav_file.getframerate()
            chunk_frames = max(1, int(sample_rate * self.chunk_ms / 1000))
            while True:
                data = wav_file.readframes(chunk_frames)
                if not data:
                    break
                levels.append(self._compute_chunk_level(data, sample_width))
        return levels, self.chunk_ms / 1000.0

    def _compute_chunk_level(self, data: bytes, sample_width: int) -> float:
        if not data:
            return 0.0

        bytes_per_sample = max(1, sample_width)
        frame_count = len(data) // bytes_per_sample
        if frame_count <= 0:
            return 0.0

        square_sum = 0.0
        max_amplitude = float(1 << (bytes_per_sample * 8 - 1))

        for offset in range(0, frame_count * bytes_per_sample, bytes_per_sample):
            chunk = data[offset : offset + bytes_per_sample]
            if bytes_per_sample == 1:
                sample = (chunk[0] - 128) / 128.0
            else:
                sample = int.from_bytes(chunk, byteorder="little", signed=True) / max_amplitude
            square_sum += sample * sample

        rms = (square_sum / frame_count) ** 0.5
        level = min(1.0, rms * self.gain)
        return level

    def _smooth_mouth(self, previous: float, current: float) -> float:
        return previous * self.smoothing + current * (1.0 - self.smoothing)

    def _emit_mouth(self, value: float) -> None:
        if self._lip_sync_callback is None:
            return
        try:
            self._lip_sync_callback(max(0.0, min(1.0, value)))
        except Exception:
            LOG.debug("Lip sync callback failed", exc_info=True)

    def _emit_state(self, state: str) -> None:
        if self._state_callback is None:
            return
        try:
            self._state_callback(state)
        except Exception:
            LOG.debug("TTS state callback failed", exc_info=True)

    def _normalize_language(self, lang: str | None) -> str:
        candidate = (lang or self.language or "ZH").strip().upper()
        mapping = {
            "ZH-CN": "ZH",
            "ZH": "ZH",
            "JA": "JP",
            "JP": "JP",
            "EN": "EN",
        }
        return mapping.get(candidate, self.language)

    @staticmethod
    def _stop_system_playback() -> None:
        if os.name != "nt":
            return
        try:
            import winsound
        except ImportError:
            return
        winsound.PlaySound(None, winsound.SND_ASYNC)


def create_desktop_tts_engine(
    lip_sync_callback: Callable[[float], None] | None = None,
    state_callback: Callable[[str], None] | None = None,
) -> DesktopTTSEngine:
    cfg = _load_tts_config()
    provider = str(cfg.get("provider", "edge")).strip().lower()
    if provider == "style_bert_vits2":
        return StyleBertVITS2Engine(
            lip_sync_callback=lip_sync_callback,
            state_callback=state_callback,
        )
    return EdgeTTSEngineAdapter(
        lip_sync_callback=lip_sync_callback,
        state_callback=state_callback,
    )
