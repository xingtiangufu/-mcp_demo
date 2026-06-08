from __future__ import annotations

import json
import logging
import socket
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

try:
    from pythonosc.osc_message_builder import OscMessageBuilder
except ImportError:
    OscMessageBuilder = None


LOG = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
EMOTION_STATE_PATH = BASE_DIR / "chat_data" / "emotion_state.json"
EMOTIONS = ("happy", "sad", "angry", "surprised", "neutral")

DEFAULT_CONFIG: dict[str, Any] = {
    "inochi": {
        "enabled": True,
        "host": "127.0.0.1",
        "port": 39540,
        "proxy_listen_port": 39538,
        "face_tracking_mode": False,
        "emotion_mic_enabled": True,
        "send_interval_ms": 33,
        "emotion_map": {
            "happy": {},
            "sad": {},
            "angry": {},
            "surprised": {},
            "neutral": {},
        },
    },
    "emotion_detection": {
        "rms_silence_threshold": 0.02,
        "rms_high_threshold": 0.15,
        "zcr_high_threshold": 0.3,
        "surprise_spike_multiplier": 3.0,
        "smoothing": 0.7,
        "chunk_ms": 80,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_emotion_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    try:
        with config_path.open(encoding="utf-8") as handle:
            loaded = json.load(handle)
    except Exception:
        LOG.warning("Failed to load emotion config. Falling back to defaults.", exc_info=True)
        loaded = {}
    return _deep_merge(DEFAULT_CONFIG, loaded)


def read_current_emotion(base_dir: Path | None = None) -> str:
    state_path = (base_dir or BASE_DIR) / "chat_data" / "emotion_state.json"
    try:
        with state_path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
        emotion = str(payload.get("emotion", "neutral")).strip().lower()
        return emotion if emotion in EMOTIONS else "neutral"
    except Exception:
        return "neutral"


def _build_osc_message(address: str, *args: Any) -> bytes:
    if OscMessageBuilder is None:
        raise RuntimeError("python-osc is required for Inochi Session control.")
    builder = OscMessageBuilder(address=address)
    for arg in args:
        builder.add_arg(arg)
    return builder.build().dgram


def _osc_string(packet: bytes, start: int = 0) -> tuple[str, int]:
    end = packet.find(b"\x00", start)
    if end == -1:
        raise ValueError("Invalid OSC packet")
    raw = packet[start:end]
    next_offset = (end + 4) & ~0x03
    return raw.decode("utf-8", errors="ignore"), next_offset


def _packet_contains_address(packet: bytes, target: str) -> bool:
    try:
        address, offset = _osc_string(packet, 0)
    except Exception:
        return False

    if address == target:
        return True

    if address != "#bundle":
        return False

    cursor = offset + 8
    while cursor + 4 <= len(packet):
        size = int.from_bytes(packet[cursor : cursor + 4], byteorder="big", signed=False)
        cursor += 4
        chunk = packet[cursor : cursor + size]
        if not chunk:
            break
        if _packet_contains_address(chunk, target):
            return True
        cursor += size
    return False


class EmotionState:
    def __init__(self, state_path: Path = EMOTION_STATE_PATH) -> None:
        self._state_path = state_path
        self._lock = threading.Lock()
        self._emotion = "neutral"
        self._scores = {name: 0.0 for name in EMOTIONS}
        self._metrics = {"rms": 0.0, "zcr": 0.0}
        self._updated_at = time.time()
        self._persist_locked()

    def set(
        self,
        emotion: str,
        scores: dict[str, float] | None = None,
        metrics: dict[str, float] | None = None,
    ) -> None:
        normalized = emotion if emotion in EMOTIONS else "neutral"
        with self._lock:
            self._emotion = normalized
            self._scores = {name: float((scores or {}).get(name, 0.0)) for name in EMOTIONS}
            self._metrics = {
                "rms": float((metrics or {}).get("rms", 0.0)),
                "zcr": float((metrics or {}).get("zcr", 0.0)),
            }
            self._updated_at = time.time()
            self._persist_locked()

    def emotion(self) -> str:
        with self._lock:
            return self._emotion

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "emotion": self._emotion,
                "scores": dict(self._scores),
                "metrics": dict(self._metrics),
                "updated_at": self._updated_at,
            }

    def _persist_locked(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "emotion": self._emotion,
            "scores": self._scores,
            "metrics": self._metrics,
            "updated_at": self._updated_at,
        }
        with self._state_path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)


class EmotionHeuristic:
    def __init__(self, config: dict[str, Any]) -> None:
        self.configure(config)

    def configure(self, config: dict[str, Any]) -> None:
        detect_cfg = dict(config.get("emotion_detection", {}))
        self.rms_silence_threshold = float(detect_cfg.get("rms_silence_threshold", 0.02))
        self.rms_high_threshold = float(detect_cfg.get("rms_high_threshold", 0.15))
        self.zcr_high_threshold = float(detect_cfg.get("zcr_high_threshold", 0.3))
        self.surprise_spike_multiplier = float(detect_cfg.get("surprise_spike_multiplier", 3.0))
        self.smoothing = min(0.98, max(0.0, float(detect_cfg.get("smoothing", 0.7))))
        self.chunk_ms = max(20, int(detect_cfg.get("chunk_ms", 80)))
        self.sample_rate = 16000
        self._scores = {name: 0.0 for name in EMOTIONS}
        self._rms_baseline = self.rms_silence_threshold
        self._high_energy_streak = 0
        self._angry_sustain_chunks = max(2, int(round(600 / self.chunk_ms)))

    def analyze(self, pcm_bytes: bytes) -> tuple[str, dict[str, float], dict[str, float]]:
        if not pcm_bytes:
            return "neutral", dict(self._scores), {"rms": 0.0, "zcr": 0.0}

        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
        if samples.size == 0:
            return "neutral", dict(self._scores), {"rms": 0.0, "zcr": 0.0}

        normalized = samples / 32768.0
        rms = float(np.sqrt(np.mean(np.square(normalized))))
        if normalized.size < 2:
            zcr = 0.0
        else:
            signs = np.signbit(normalized)
            zcr = float(np.mean(signs[:-1] != signs[1:]))

        baseline = max(self.rms_silence_threshold, self._rms_baseline)
        spike = rms >= max(self.rms_high_threshold, baseline * self.surprise_spike_multiplier)
        high_energy = rms >= self.rms_high_threshold
        high_zcr = zcr >= self.zcr_high_threshold
        self._high_energy_streak = self._high_energy_streak + 1 if high_energy and high_zcr else 0

        raw = {name: 0.0 for name in EMOTIONS}
        if rms < self.rms_silence_threshold:
            raw["neutral"] = 1.0
        elif spike:
            raw["surprised"] = 1.0
            raw["angry"] = 0.35 if high_zcr else 0.0
        elif high_energy and high_zcr:
            if self._high_energy_streak >= self._angry_sustain_chunks:
                raw["angry"] = 1.0
                raw["surprised"] = 0.25
            else:
                raw["surprised"] = 0.9
                raw["angry"] = 0.45
        elif high_energy and not high_zcr:
            raw["happy"] = 1.0
            raw["neutral"] = 0.15
        elif rms < self.rms_high_threshold and not high_zcr:
            raw["sad"] = 0.9
            raw["neutral"] = 0.2
        else:
            raw["neutral"] = 0.6
            raw["happy"] = 0.25

        alpha = 1.0 - self.smoothing
        for name in EMOTIONS:
            self._scores[name] = self._scores[name] * self.smoothing + raw[name] * alpha

        emotion = max(self._scores, key=self._scores.get)
        self._rms_baseline = self._rms_baseline * 0.92 + rms * 0.08
        return emotion, dict(self._scores), {"rms": rms, "zcr": zcr}


class EmotionMicController:
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir or BASE_DIR)
        self.config_path = self.base_dir / "config.json"
        self.state = EmotionState(self.base_dir / "chat_data" / "emotion_state.json")
        self._config_lock = threading.Lock()
        self._network_lock = threading.Lock()
        self._shutdown = threading.Event()
        self._mic_stop = threading.Event()
        self._proxy_stop = threading.Event()
        self._send_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sender_thread: threading.Thread | None = None
        self._proxy_thread: threading.Thread | None = None
        self._mic_thread: threading.Thread | None = None
        self._proxy_socket: socket.socket | None = None
        self._config = load_emotion_config(self.config_path)
        self._heuristic = EmotionHeuristic(self._config)
        self._sender_thread = threading.Thread(target=self._sender_loop, name="emotion-vmc-sender", daemon=True)
        self._sender_thread.start()
        self.apply_runtime_config(self._config)

    def close(self) -> None:
        self._shutdown.set()
        self._mic_stop.set()
        self._proxy_stop.set()
        try:
            if self._proxy_socket is not None:
                self._proxy_socket.close()
        except Exception:
            LOG.debug("Proxy socket close failed", exc_info=True)

        for thread in (self._mic_thread, self._proxy_thread, self._sender_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=1.5)

        try:
            self._send_socket.close()
        except Exception:
            LOG.debug("Send socket close failed", exc_info=True)

    def get_current_emotion(self) -> str:
        return self.state.emotion()

    def apply_runtime_config(self, config: dict[str, Any] | None = None) -> None:
        with self._config_lock:
            self._config = load_emotion_config(self.config_path) if config is None else _deep_merge(DEFAULT_CONFIG, config)
            self._heuristic.configure(self._config)
            face_tracking = bool(self._config.get("inochi", {}).get("face_tracking_mode", False))
            mic_enabled = bool(self._config.get("inochi", {}).get("emotion_mic_enabled", True))

        self._sync_mic_thread(mic_enabled)
        self._sync_proxy_thread(face_tracking)
        if not mic_enabled:
            self.state.set("neutral")

    def set_face_tracking_mode(self, enabled: bool) -> None:
        with self._config_lock:
            self._config.setdefault("inochi", {})["face_tracking_mode"] = bool(enabled)
        self._sync_proxy_thread(bool(enabled))

    def set_emotion_mic_enabled(self, enabled: bool) -> None:
        with self._config_lock:
            self._config.setdefault("inochi", {})["emotion_mic_enabled"] = bool(enabled)
        self._sync_mic_thread(bool(enabled))
        if not enabled:
            self.state.set("neutral")

    def _sync_mic_thread(self, enabled: bool) -> None:
        if enabled and (self._mic_thread is None or not self._mic_thread.is_alive()):
            self._mic_stop.clear()
            self._mic_thread = threading.Thread(target=self._mic_loop, name="emotion-mic-capture", daemon=True)
            self._mic_thread.start()
            return

        if not enabled:
            self._mic_stop.set()

    def _sync_proxy_thread(self, enabled: bool) -> None:
        if enabled and (self._proxy_thread is None or not self._proxy_thread.is_alive()):
            self._proxy_stop.clear()
            self._proxy_thread = threading.Thread(target=self._proxy_loop, name="emotion-vmc-proxy", daemon=True)
            self._proxy_thread.start()
            return

        if not enabled:
            self._proxy_stop.set()
            try:
                if self._proxy_socket is not None:
                    self._proxy_socket.close()
            except Exception:
                LOG.debug("Proxy socket shutdown failed", exc_info=True)

    def _current_inochi(self) -> dict[str, Any]:
        with self._config_lock:
            return dict(self._config.get("inochi", {}))

    def _current_detection(self) -> dict[str, Any]:
        with self._config_lock:
            return dict(self._config.get("emotion_detection", {}))

    def _mic_loop(self) -> None:
        try:
            import pyaudio
        except ImportError:
            LOG.warning("PyAudio is not installed. Emotion microphone detection is unavailable.")
            self.state.set("neutral")
            return

        pa = None
        stream = None
        while not self._shutdown.is_set() and not self._mic_stop.is_set():
            try:
                detect_cfg = self._current_detection()
                chunk_ms = max(20, int(detect_cfg.get("chunk_ms", 80)))
                sample_rate = 16000
                frames_per_buffer = max(256, int(sample_rate * chunk_ms / 1000))

                pa = pyaudio.PyAudio()
                stream = pa.open(
                    format=pyaudio.paInt16,
                    channels=1,
                    rate=sample_rate,
                    input=True,
                    frames_per_buffer=frames_per_buffer,
                )

                while not self._shutdown.is_set() and not self._mic_stop.is_set():
                    data = stream.read(frames_per_buffer, exception_on_overflow=False)
                    emotion, scores, metrics = self._heuristic.analyze(data)
                    self.state.set(emotion, scores=scores, metrics=metrics)
                break
            except Exception:
                LOG.warning("Emotion microphone loop failed. Retrying shortly.", exc_info=True)
                self.state.set("neutral")
                time.sleep(1.0)
            finally:
                try:
                    if stream is not None:
                        stream.stop_stream()
                        stream.close()
                except Exception:
                    LOG.debug("Emotion mic stream close failed", exc_info=True)
                try:
                    if pa is not None:
                        pa.terminate()
                except Exception:
                    LOG.debug("Emotion mic PyAudio terminate failed", exc_info=True)
                stream = None
                pa = None

    def _proxy_loop(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        self._proxy_socket = sock
        try:
            cfg = self._current_inochi()
            listen_host = str(cfg.get("host", "127.0.0.1"))
            listen_port = int(cfg.get("proxy_listen_port", 39538))
            sock.bind((listen_host, listen_port))
            LOG.info("Emotion proxy listening on %s:%s", listen_host, listen_port)

            while not self._shutdown.is_set() and not self._proxy_stop.is_set():
                try:
                    packet, _addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                except OSError:
                    break

                target = self._target_address()
                with self._network_lock:
                    self._send_socket.sendto(packet, target)
                    if self._should_apply_overrides() and _packet_contains_address(packet, "/VMC/Ext/Blend/Apply"):
                        self._send_emotion_blendshapes_locked()
        except Exception:
            if not self._proxy_stop.is_set() and not self._shutdown.is_set():
                LOG.warning("Emotion proxy loop exited unexpectedly.", exc_info=True)
        finally:
            try:
                sock.close()
            except Exception:
                LOG.debug("Proxy socket close failed", exc_info=True)
            self._proxy_socket = None

    def _sender_loop(self) -> None:
        while not self._shutdown.is_set():
            cfg = self._current_inochi()
            if bool(cfg.get("enabled", True)):
                try:
                    with self._network_lock:
                        self._send_heartbeat_locked()
                        if not bool(cfg.get("face_tracking_mode", False)):
                            self._send_emotion_blendshapes_locked()
                except Exception:
                    LOG.debug("Emotion sender loop iteration failed", exc_info=True)

            interval_ms = max(16, int(cfg.get("send_interval_ms", 33)))
            if self._shutdown.wait(interval_ms / 1000.0):
                break

    def _send_heartbeat_locked(self) -> None:
        self._send_socket.sendto(_build_osc_message("/VMC/Ext/OK", 1), self._target_address())

    def _send_emotion_blendshapes_locked(self) -> None:
        mapping = self._current_emotion_mapping()
        target = self._target_address()
        for name, value in mapping.items():
            self._send_socket.sendto(
                _build_osc_message("/VMC/Ext/Blend/Val", str(name), float(value)),
                target,
            )
        self._send_socket.sendto(_build_osc_message("/VMC/Ext/Blend/Apply"), target)

    def _current_emotion_mapping(self) -> dict[str, float]:
        cfg = self._current_inochi()
        emotion_map = dict(cfg.get("emotion_map", {}))
        emotion = self.state.emotion()
        if not bool(cfg.get("emotion_mic_enabled", True)):
            emotion = "neutral"
        raw_mapping = emotion_map.get(emotion) or emotion_map.get("neutral") or {}
        result: dict[str, float] = {}
        for name, value in raw_mapping.items():
            try:
                result[str(name)] = float(value)
            except Exception:
                LOG.debug("Invalid blendshape value for %s=%r", name, value, exc_info=True)
        return result

    def _should_apply_overrides(self) -> bool:
        cfg = self._current_inochi()
        return bool(cfg.get("enabled", True)) and bool(cfg.get("emotion_mic_enabled", True))

    def _target_address(self) -> tuple[str, int]:
        cfg = self._current_inochi()
        return str(cfg.get("host", "127.0.0.1")), int(cfg.get("port", 39540))
