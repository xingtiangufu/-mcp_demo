# ═══════════════════════════════════════════════════════════════════════════════
#  星光咖啡馆 AI 助手 — 主程序
#  启动: python app.py  →  访问 http://localhost:5000
# ═══════════════════════════════════════════════════════════════════════════════

import os
import sys
import json
import logging
import shutil
import subprocess
import tempfile
import threading
import traceback
import ctypes
import uuid
import io
import time
import re
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory, Response, stream_with_context

# ── 初始化 Flask ──────────────────────────────────────────────────────────────
app = Flask(__name__, static_folder="static")
LOG = logging.getLogger(__name__)


def _ensure_standard_streams() -> None:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", buffering=1)
    if sys.stdin is None:
        sys.stdin = io.StringIO("")


_ensure_standard_streams()

# ── 基础路径 & 数据目录 ───────────────────────────────────────────────────────
BASE       = os.path.dirname(os.path.abspath(__file__))
DATA_DIR   = os.path.join(BASE, "chat_data")
UPLOAD_DIR = os.path.join(BASE, "uploads")
for d in (DATA_DIR, UPLOAD_DIR):
    os.makedirs(d, exist_ok=True)

# ── 首次启动：自动从模板创建 .env ────────────────────────────────────────────
_ENV_FILE = os.path.join(BASE, ".env")
_ENV_EXAMPLE = os.path.join(BASE, ".env.example")
if not os.path.exists(_ENV_FILE) and os.path.exists(_ENV_EXAMPLE):
    shutil.copy2(_ENV_EXAMPLE, _ENV_FILE)
    print("💡 检测到首次启动，已自动创建 .env 文件")
    print("   请编辑 .env 填入你的 API Key 后重新启动！\n")
    print("=" * 50)
    with open(_ENV_FILE, "r", encoding="utf-8") as f:
        print(f.read())
    print("=" * 50)
    print("\n⬆️ 请修改上方 API_KEY 后重新运行 python app.py")
    sys.exit(0)

# ── 导入安全模块 ─────────────────────────────────────────────────────────────
from security_server import (
    security_check, get_status as get_security_status,
    get_recent_logs, reload_config as reload_security_config,
    toggle_security, toggle_rate_limit, toggle_content_filter, toggle_audit_log,
)

# ── 导入对话核心 ─────────────────────────────────────────────────────────────
from client_mcp import chat_stream, reset_conversation, cancel_current, inject_emotion_tag, _friendly_fallback_reply


WHISPER_MODEL = None
WHISPER_LOAD_ERROR = None
WHISPER_DEBUG_LOG = os.path.join(DATA_DIR, "whisper_debug.log")
MIC_STOP_WAIT_SECONDS = float(os.getenv("MIC_STOP_WAIT_SECONDS", "4"))
MIC_TRANSCRIBE_TIMEOUT_SECONDS = float(os.getenv("MIC_TRANSCRIBE_TIMEOUT_SECONDS", "35"))
MIC_SAMPLE_RATE = int(os.getenv("MIC_SAMPLE_RATE", "16000"))
MIC_CHANNELS = 1
def _default_whisper_model_name() -> str:
    explicit = os.getenv("WHISPER_MODEL_NAME", "").strip()
    if explicit:
        return explicit

    cache_dir = os.path.join(os.path.expanduser("~"), ".cache", "whisper")
    for model_name in ("base", "small", "medium"):
        if os.path.exists(os.path.join(cache_dir, f"{model_name}.pt")):
            return model_name
    return "base"


WHISPER_MODEL_NAME = _default_whisper_model_name()
WHISPER_INITIAL_PROMPT = (
    os.getenv(
        "WHISPER_INITIAL_PROMPT",
        "\u4ee5\u4e0b\u662f\u7b80\u4f53\u4e2d\u6587\u65e5\u5e38\u53e3\u8bed\u8f6c\u5199\uff0c"
        "\u5e38\u6d89\u53ca\u4e2d\u56fd\u5730\u540d\u3001\u5b66\u6821\u540d\u3001\u5730\u94c1\u7ad9\u540d\u3001"
        "\u516c\u4ea4\u7ebf\u8def\u3001\u6821\u533a\u540d\u79f0\u548c\u5bfc\u822a\u95ee\u8def\uff0c"
        "\u8bf7\u4f18\u5148\u6309\u4e2d\u6587\u539f\u8bdd\u51c6\u786e\u8f6c\u5199\u3002",
    ).strip()
)
MIC_MIN_DURATION_SECONDS = float(os.getenv("MIC_MIN_DURATION_SECONDS", "0.25"))


def _env_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        _whisper_debug(f"invalid integer env {name}={raw!r}")
        return None


WHISPER_BEAM_SIZE = max(1, _env_int("WHISPER_BEAM_SIZE") or 1)
WHISPER_BEST_OF = max(1, _env_int("WHISPER_BEST_OF") or 1)


def _approx_wav_duration_seconds(wav_bytes: bytes | bytearray | None) -> float:
    if not wav_bytes:
        return 0.0
    pcm_bytes = max(0, len(wav_bytes) - 44)
    return pcm_bytes / float(MIC_SAMPLE_RATE * MIC_CHANNELS * 2)


def _whisper_debug(message: str) -> None:
    try:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(WHISPER_DEBUG_LOG, "a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {message}\n")
    except Exception:
        pass


def _mic_debug(message: str) -> None:
    _whisper_debug(f"mic {message}")


_whisper_debug(
    "speech defaults model=%s beam=%s best_of=%s stop_wait=%.1fs transcribe_timeout=%.1fs"
    % (
        WHISPER_MODEL_NAME,
        WHISPER_BEAM_SIZE,
        WHISPER_BEST_OF,
        MIC_STOP_WAIT_SECONDS,
        MIC_TRANSCRIBE_TIMEOUT_SECONDS,
    )
)


def _configure_whisper_runtime() -> None:
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

    dll_dirs = [
        BASE,
        os.path.join(BASE, "torch", "lib"),
        os.path.join(BASE, "numpy.libs"),
        os.path.join(BASE, "PyQt6", "Qt6", "bin"),
        os.path.join(BASE, "pywin32_system32"),
    ]
    for folder in dll_dirs:
        if not os.path.isdir(folder):
            continue
        try:
            os.add_dll_directory(folder)
        except (AttributeError, FileNotFoundError, OSError):
            pass
        current_path = os.environ.get("PATH", "")
        lowered = current_path.lower()
        if folder.lower() not in lowered.split(";"):
            os.environ["PATH"] = folder + os.pathsep + current_path
    _whisper_debug(
        "configure_runtime frozen=%s base=%s dll_dirs=%s"
        % (getattr(sys, "frozen", False), BASE, " | ".join(folder for folder in dll_dirs if os.path.isdir(folder)))
    )


def _preload_whisper_dlls() -> None:
    torch_lib = os.path.join(BASE, "torch", "lib")
    if not os.path.isdir(torch_lib):
        _whisper_debug(f"torch lib folder missing: {torch_lib}")
        return

    for dll_name in (
        "libiomp5md.dll",
        "torch_global_deps.dll",
        "uv.dll",
        "shm.dll",
        "c10.dll",
        "torch_cpu.dll",
        "torch_python.dll",
    ):
        dll_path = os.path.join(torch_lib, dll_name)
        if not os.path.exists(dll_path):
            _whisper_debug(f"dll missing: {dll_path}")
            continue
        try:
            ctypes.WinDLL(dll_path)
            _whisper_debug(f"preloaded dll: {dll_path}")
        except Exception as exc:
            _whisper_debug(f"failed preload dll: {dll_path} -> {exc!r}")


def _wav_bytes_from_pcm_frames(frames, sample_width: int, sample_rate: int) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(MIC_CHANNELS)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(frames)
    buf.seek(0)
    return buf.getvalue()


def _sounddevice_candidates(sd) -> list[int]:
    candidates: list[int] = []
    manual = _env_int("MIC_INPUT_DEVICE_INDEX")
    if manual is not None:
        candidates.append(manual)

    try:
        default_device = sd.default.device
        default_input = None
        if isinstance(default_device, (tuple, list)) and default_device:
            default_input = default_device[0]
        elif isinstance(default_device, int):
            default_input = default_device
        if default_input is not None:
            candidates.append(int(default_input))
    except Exception as exc:
        _whisper_debug(f"sounddevice default device lookup failed: {exc!r}")

    try:
        devices = sd.query_devices()
        if not isinstance(devices, list):
            devices = list(devices)
        for index, info in enumerate(devices):
            try:
                if int(info.get("max_input_channels", 0)) > 0:
                    candidates.append(index)
            except Exception:
                continue
    except Exception as exc:
        _whisper_debug(f"sounddevice device query failed: {exc!r}")

    unique: list[int] = []
    for index in candidates:
        if index not in unique:
            unique.append(index)
    return unique


def _pyaudio_candidates(pa) -> list[int]:
    candidates: list[int] = []
    manual = _env_int("MIC_INPUT_DEVICE_INDEX")
    if manual is not None:
        candidates.append(manual)

    try:
        info = pa.get_default_input_device_info()
        candidates.append(int(info.get("index")))
    except Exception as exc:
        _whisper_debug(f"pyaudio default input lookup failed: {exc!r}")

    try:
        for index in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(index)
            if int(info.get("maxInputChannels", 0)) > 0:
                candidates.append(index)
    except Exception as exc:
        _whisper_debug(f"pyaudio device query failed: {exc!r}")

    unique: list[int] = []
    for index in candidates:
        if index not in unique:
            unique.append(index)
    return unique


def _record_with_sounddevice(stop_event: threading.Event) -> tuple[bytes, str]:
    import numpy as np
    import sounddevice as sd

    candidates = _sounddevice_candidates(sd)
    if not candidates:
        raise RuntimeError("未找到可用的麦克风输入设备")

    last_error: Exception | None = None
    for device_index in candidates:
        frames: list[np.ndarray] = []
        try:
            device_info = sd.query_devices(device_index, "input")
            _whisper_debug(
                f"trying sounddevice input device={device_index} name={device_info.get('name', 'unknown')!r}"
            )

            stream = sd.InputStream(
                device=device_index,
                samplerate=MIC_SAMPLE_RATE,
                channels=MIC_CHANNELS,
                dtype="int16",
                blocksize=max(256, int(MIC_SAMPLE_RATE * 0.08)),
            )
            with stream:
                while not stop_event.is_set():
                    chunk, _overflowed = stream.read(max(256, int(MIC_SAMPLE_RATE * 0.08)))
                    if chunk is not None:
                        frames.append(chunk.copy())

            if not frames:
                raise RuntimeError(f"设备 {device_index} 没有采集到音频")
            pcm = np.concatenate(frames, axis=0).tobytes()
            return _wav_bytes_from_pcm_frames(pcm, 2, MIC_SAMPLE_RATE), f"{device_index}:{device_info.get('name', 'unknown')}"
        except Exception as exc:
            last_error = exc
            _whisper_debug(f"sounddevice record failed device={device_index} -> {exc!r}")

    raise RuntimeError(f"sounddevice 录音失败: {last_error}")


def _record_with_pyaudio(stop_event: threading.Event) -> tuple[bytes, str]:
    import pyaudio

    pa = pyaudio.PyAudio()
    try:
        candidates = _pyaudio_candidates(pa)
        if not candidates:
            raise RuntimeError("未找到可用的麦克风输入设备")

        last_error: Exception | None = None
        for device_index in candidates:
            stream = None
            frames: list[bytes] = []
            try:
                device_info = pa.get_device_info_by_index(device_index)
                _whisper_debug(
                    f"trying pyaudio input device={device_index} name={device_info.get('name', 'unknown')!r}"
                )
                stream = pa.open(
                    format=pyaudio.paInt16,
                    channels=MIC_CHANNELS,
                    rate=MIC_SAMPLE_RATE,
                    input=True,
                    input_device_index=device_index,
                    frames_per_buffer=max(256, int(MIC_SAMPLE_RATE * 0.08)),
                )
                while not stop_event.is_set():
                    frames.append(stream.read(max(256, int(MIC_SAMPLE_RATE * 0.08)), exception_on_overflow=False))

                if not frames:
                    raise RuntimeError(f"设备 {device_index} 没有采集到音频")
                pcm = b"".join(frames)
                return _wav_bytes_from_pcm_frames(pcm, 2, MIC_SAMPLE_RATE), f"{device_index}:{device_info.get('name', 'unknown')}"
            except Exception as exc:
                last_error = exc
                _whisper_debug(f"pyaudio record failed device={device_index} -> {exc!r}")
            finally:
                try:
                    if stream is not None:
                        stream.stop_stream()
                        stream.close()
                except Exception:
                    _whisper_debug("pyaudio stream close failed")

        raise RuntimeError(f"pyaudio 录音失败: {last_error}")
    finally:
        try:
            pa.terminate()
        except Exception:
            _whisper_debug("pyaudio terminate failed")


def _mic_input_backends() -> list[str]:
    backends: list[str] = []
    try:
        import sounddevice  # noqa: F401
        backends.append("sounddevice")
    except Exception as exc:
        _whisper_debug(f"sounddevice unavailable: {exc!r}")
    try:
        import pyaudio  # noqa: F401
        backends.append("pyaudio")
    except Exception as exc:
        _whisper_debug(f"pyaudio unavailable: {exc!r}")
    return backends


# ═══════════════════════════════════════════════════════════════════════════════
#  配置读取
# ═══════════════════════════════════════════════════════════════════════════════

def _load_config() -> dict:
    with open(os.path.join(BASE, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def _save_config(cfg: dict) -> None:
    with open(os.path.join(BASE, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

def _load_ui_config() -> dict:
    return _load_config()["ui"]


def _json_body(default: dict | None = None) -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else dict(default or {})


def _sse_done(reply: str):
    def generate():
        yield f"data: {json.dumps({'type': 'done', 'reply': reply}, ensure_ascii=False)}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _friendly_chat_error(exc: Exception) -> str:
    text = str(exc or "").strip()
    lowered = text.lower()
    if "1309" in text or "coding plan" in lowered or "套餐已到期" in text:
        return "当前智谱 GLM Coding Plan 套餐已到期，现有模型不可用。已建议切换到标准 API 模型，例如 glm-4.7。"
    if "1210" in text:
        return "模型参数不符合当前模型要求。若这次消息带了图片，通常是因为当前模型只支持文本输入，不支持图片识别。"
    if "429" in text or "rate limit" in lowered or "too many requests" in lowered:
        return "模型服务当前请求过多或额度受限，请稍后重试。"
    if "api key" in lowered or "unauthorized" in lowered or "401" in text:
        return "API Key 不可用或已失效，请检查 .env 里的 API_KEY 配置。"
    if "timed out" in lowered or "timeout" in lowered or "connection error" in lowered:
        return "模型服务这次没有稳定返回，我先不让你空等了。你可以换一句更短的话重试，或者让我先按你的大意继续帮你处理。"
    if not text:
        return "模型服务暂时不可用，请稍后重试。"
    return f"模型服务调用失败：{text}"


def _prefer_external_whisper_runtime() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    flag = os.getenv("STARLIGHT_PREFER_EXTERNAL_WHISPER", "0").strip().lower()
    return flag not in {"0", "false", "no", "off"}


def _is_torch_runtime_error(message: str) -> bool:
    text = str(message or "")
    lowered = text.lower()
    return any(
        marker in lowered
        for marker in (
            "winerror 1114",
            "c10.dll",
            "torch_cpu.dll",
            "torch_python.dll",
            "torch\\lib",
        )
    )


def _local_speech_runtime_failure_message() -> str:
    if getattr(sys, "frozen", False):
        return (
            "本地语音识别组件初始化失败：当前打包版内置 Whisper/Torch 运行时未正常加载。"
            "请优先使用 start.bat 或 launch.bat 启动源码版，或基于当前源码重新打包后再试。"
            f" 调试日志：{WHISPER_DEBUG_LOG}"
        )
    return (
        "本地语音识别组件初始化失败：Whisper/Torch 运行时未正常加载。"
        f" 请检查当前 Python 环境与调试日志：{WHISPER_DEBUG_LOG}"
    )


def _get_whisper_model():
    global WHISPER_MODEL, WHISPER_LOAD_ERROR
    if WHISPER_MODEL is None:
        try:
            _configure_whisper_runtime()
            _preload_whisper_dlls()
            _whisper_debug("importing torch")
            import torch  # noqa: F401
            _whisper_debug(f"torch imported version={getattr(torch, '__version__', 'unknown')}")
            _whisper_debug("importing whisper")
            import whisper
            _whisper_debug(f"loading whisper model={WHISPER_MODEL_NAME}")
            WHISPER_MODEL = whisper.load_model(WHISPER_MODEL_NAME)
            WHISPER_LOAD_ERROR = None
            _whisper_debug("whisper model loaded successfully")
        except Exception as exc:
            details = "".join(traceback.format_exception_only(type(exc), exc)).strip()
            WHISPER_LOAD_ERROR = RuntimeError(details)
            _whisper_debug(f"whisper load failed: {details}")
            raise
    return WHISPER_MODEL


def _warmup_whisper_async() -> None:
    if _prefer_external_whisper_runtime():
        _whisper_debug("skip bundled whisper warmup: frozen build prefers external whisper runtime")
        return

    def _target() -> None:
        try:
            _get_whisper_model()
        except Exception:
            pass

    threading.Thread(target=_target, name="whisper-warmup", daemon=True).start()


def _transcribe_wav_bytes(wav_bytes: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav_bytes)
        tmp_path = tmp.name
    started = time.perf_counter()
    try:
        _whisper_debug(
            "transcribing wav temp=%s bytes=%s audio_seconds=%.2f model=%s beam=%s best_of=%s"
            % (
                tmp_path,
                len(wav_bytes),
                _approx_wav_duration_seconds(wav_bytes),
                WHISPER_MODEL_NAME,
                WHISPER_BEAM_SIZE,
                WHISPER_BEST_OF,
            )
        )
        result = _get_whisper_model().transcribe(
            tmp_path,
            language="zh",
            task="transcribe",
            fp16=False,
            temperature=0,
            beam_size=WHISPER_BEAM_SIZE,
            best_of=WHISPER_BEST_OF,
            condition_on_previous_text=False,
            initial_prompt=WHISPER_INITIAL_PROMPT,
        )
        text = str(result.get("text", "")).strip()
        text = _normalize_transcribed_text(text)
        _whisper_debug(
            "transcribe success elapsed=%.2fs text=%r"
            % (time.perf_counter() - started, text[:120])
        )
        return text
    except Exception as exc:
        _whisper_debug(
            "transcribe failed elapsed=%.2fs error=%r"
            % (time.perf_counter() - started, exc)
        )
        raise
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _normalize_transcribed_text(text: str) -> str:
    normalized = str(text or "").strip()
    if not normalized:
        return ""

    replacements = {
        "????????????": "????????????",
        "????????????": "????????????",
        "????????????": "????????????",
        "????????????": "????????????",
        "??????": "??????",
        "??????": "??????",
        "??????": "??????",
        "??????": "??????",
        "????????": "??????",
        "????": "??????",
        "????": "????",
        "???": "???",
        "???": "???",
        "???": "???",
    }
    for wrong, right in replacements.items():
        normalized = normalized.replace(wrong, right)

    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized

def _external_whisper_python_candidates() -> list[str]:
    candidates = []
    for candidate in (
        os.getenv("STARLIGHT_WHISPER_PYTHON", "").strip(),
        r"D:\conda\envs\mcp_demo\python.exe",
        r"D:\anaconda3\envs\starlight\python.exe",
    ):
        if candidate and os.path.exists(candidate) and candidate not in candidates:
            candidates.append(candidate)
    return candidates


def _transcribe_with_external_python(wav_bytes: bytes) -> str | None:
    if not getattr(sys, "frozen", False):
        return None

    candidates = _external_whisper_python_candidates()
    if not candidates:
        _whisper_debug("external whisper fallback unavailable: no python candidates")
        return None

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav_bytes)
        wav_path = tmp.name
    out_path = wav_path + ".json"
    script = (
        "import json, sys; "
        "import whisper; "
        f"model = whisper.load_model('{WHISPER_MODEL_NAME}'); "
        "result = model.transcribe("
        "sys.argv[1], language='zh', task='transcribe', fp16=False, temperature=0, "
        f"beam_size={WHISPER_BEAM_SIZE}, best_of={WHISPER_BEST_OF}, "
        "condition_on_previous_text=False, "
        f"initial_prompt={WHISPER_INITIAL_PROMPT!r}"
        "); "
        "text = str(result.get('text', '')).strip(); "
        "open(sys.argv[2], 'w', encoding='utf-8').write(json.dumps({'text': text}, ensure_ascii=False))"
    )
    try:
        for python_path in candidates:
            try:
                _whisper_debug(f"trying external whisper fallback via {python_path}")
                completed = subprocess.run(
                    [python_path, "-c", script, wav_path, out_path],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=600,
                )
                _whisper_debug(
                    f"external whisper exit={completed.returncode} stdout={completed.stdout[:200]!r} stderr={completed.stderr[:400]!r}"
                )
                if completed.returncode != 0 or not os.path.exists(out_path):
                    continue
                with open(out_path, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                return str(payload.get("text", "")).strip()
            except Exception as exc:
                _whisper_debug(f"external whisper candidate failed: {python_path} -> {exc!r}")
        return None
    finally:
        for path in (wav_path, out_path):
            try:
                os.remove(path)
            except OSError:
                pass


def _retry_transcribe_once(wav_bytes: bytes) -> str:
    global WHISPER_MODEL, WHISPER_LOAD_ERROR
    prefer_external = _prefer_external_whisper_runtime()
    if prefer_external:
        fallback_text = _transcribe_with_external_python(wav_bytes)
        if fallback_text:
            _whisper_debug("external whisper preferred path succeeded")
            return fallback_text
        _whisper_debug("external whisper preferred path unavailable, trying bundled runtime")

    try:
        return _transcribe_wav_bytes(wav_bytes)
    except Exception as exc:
        text = str(exc or "")
        _whisper_debug(f"retry gate got exception: {text}")
        if not _is_torch_runtime_error(text):
            raise
        if prefer_external:
            raise RuntimeError(_local_speech_runtime_failure_message()) from exc
        fallback_text = _transcribe_with_external_python(wav_bytes)
        if fallback_text:
            _whisper_debug("external whisper fallback succeeded")
            return fallback_text
        WHISPER_MODEL = None
        WHISPER_LOAD_ERROR = None
        _whisper_debug("external whisper fallback unavailable, retrying bundled whisper once")
        return _transcribe_wav_bytes(wav_bytes)


def _transcribe_with_timeout(wav_bytes: bytes, timeout_seconds: float) -> str:
    outcome: dict[str, object] = {}
    started = time.perf_counter()
    _whisper_debug(
        "transcribe_with_timeout start bytes=%s audio_seconds=%.2f timeout=%.1fs"
        % (len(wav_bytes), _approx_wav_duration_seconds(wav_bytes), timeout_seconds)
    )

    def _target() -> None:
        try:
            outcome["text"] = _retry_transcribe_once(wav_bytes)
        except Exception as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=_target, name="whisper-transcribe", daemon=True)
    worker.start()
    worker.join(timeout=max(1.0, float(timeout_seconds)))
    if worker.is_alive():
        _whisper_debug(
            "transcribe timeout elapsed=%.2fs timeout=%.1fs thread_alive=%s"
            % (time.perf_counter() - started, timeout_seconds, worker.is_alive())
        )
        raise TimeoutError(
            f"本地语音识别超时（>{timeout_seconds:.0f}s）。建议缩短录音时长，或先用文字输入。"
        )
    if "error" in outcome:
        _whisper_debug(
            "transcribe worker error elapsed=%.2fs error=%r"
            % (time.perf_counter() - started, outcome["error"])
        )
        raise outcome["error"]
    _whisper_debug("transcribe_with_timeout done elapsed=%.2fs" % (time.perf_counter() - started))
    return str(outcome.get("text", "")).strip()


_warmup_whisper_async()


# ═══════════════════════════════════════════════════════════════════════════════
#  页面路由
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/")
def index():
    return send_from_directory("static", "index.html")

@app.route("/config")
def config():
    """前端启动时拉取 UI 配置（仅 ui 字段，兼容旧版）"""
    return jsonify(_load_ui_config())

@app.route("/config_full")
def config_full():
    """前端启动时拉取完整配置（ui + tools + safety + security）"""
    full = _load_config()
    return jsonify({
        "ui":      full.get("ui", {}),
        "tools":   full.get("tools", {}),
        "safety":  full.get("safety", {}),
        "security": get_security_status(),
    })


@app.route("/build_info")
def build_info():
    return jsonify({
        "app": "starlight_assistant",
        "base_dir": str(BASE),
        "client_mcp_mtime": os.path.getmtime(os.path.join(BASE, "client_mcp.py")),
        "desktop_app_mtime": os.path.getmtime(os.path.join(BASE, "desktop_app.py")),
    })


@app.route("/tools/toggle", methods=["POST"])
def tools_toggle():
    data = _json_body()
    name = str(data.get("name") or data.get("module") or "").strip()
    value = data.get("value", data.get("enabled", False))
    if isinstance(value, str):
        value = value.strip().lower() in {"1", "true", "yes", "on", "y", "确认"}
    else:
        value = bool(value)
    full = _load_config()
    enabled = full.setdefault("tools", {}).setdefault("enabled", {})
    if name not in enabled:
        return jsonify({"status": "error", "message": f"未知工具开关: {name}"}), 400
    enabled[name] = value
    _save_config(full)
    return jsonify({"status": "ok", "tools": full.get("tools", {})})


# ═══════════════════════════════════════════════════════════════════════════════
#  对话流（核心路由 —— 集成安全检查）
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/chat_stream", methods=["POST"])
def chat_stream_route():
    data       = _json_body()
    message    = inject_emotion_tag(data.get("message", ""), BASE)
    image_b64  = data.get("image_b64")
    image_mime = data.get("image_mime")

    # ── 安全检查（集成 security_server）───────────────────
    passed, reason = security_check(message)
    if not passed:
        return _sse_done(f"⚠️ 安全拦截：{reason}")

    # ── 正常对话流 ────────────────────────────────────────
    def generate():
        try:
            for event in chat_stream(message, image_b64, image_mime):
                yield f"data: {event}\n\n"
        except GeneratorExit:
            cancel_current()
        except Exception as exc:
            LOG.exception("chat_stream failed")
            reply = _friendly_fallback_reply(message, str(exc or "").strip())
            if not reply:
                reply = _friendly_chat_error(exc)
            yield f"data: {json.dumps({'type': 'done', 'reply': reply}, ensure_ascii=False)}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ═══════════════════════════════════════════════════════════════════════════════
#  基础控制接口
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/cancel", methods=["POST"])
def cancel_route():
    cancel_current()
    return jsonify({"status": "cancelled"})

@app.route("/reset", methods=["POST"])
def reset():
    reset_conversation()
    return jsonify({"status": "ok"})

@app.route("/clear_data", methods=["POST"])
def clear_data():
    try:
        count = 0
        for f in os.listdir(DATA_DIR):
            fp = os.path.join(DATA_DIR, f)
            if os.path.isfile(fp):
                os.remove(fp); count += 1
            elif os.path.isdir(fp):
                shutil.rmtree(fp); count += 1
        return jsonify({"message": f"✅ 已清理 {count} 个文件/文件夹"})
    except Exception as e:
        return jsonify({"message": f"❌ 清理失败：{str(e)}"})


# ═══════════════════════════════════════════════════════════════════════════════
#  安全层管理接口
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/security/status", methods=["GET"])
def security_status():
    return jsonify(get_security_status())

@app.route("/security/reload", methods=["POST"])
def security_reload():
    ok = reload_security_config()
    return jsonify({"status": "ok" if ok else "fail", "message": "配置已热重载" if ok else "重载失败"})

@app.route("/security/logs", methods=["GET"])
def security_logs():
    n = request.args.get("n", 20, type=int)
    return jsonify({"logs": get_recent_logs(n)})

@app.route("/security/toggle", methods=["POST"])
def security_toggle():
    data = _json_body()
    name  = data.get("name", "")
    value = data.get("value", True)
    toggle_map = {
        "security":      toggle_security,
        "rate_limit":    toggle_rate_limit,
        "content_filter": toggle_content_filter,
        "audit_log":     toggle_audit_log,
    }
    fn = toggle_map.get(name)
    if fn:
        fn(value)
        return jsonify({"status": "ok"})
    return jsonify({"status": "error", "message": f"未知开关: {name}"})


# ═══════════════════════════════════════════════════════════════════════════════
#  长期记忆管理接口
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/memory/list", methods=["GET"])
def memory_list():
    """获取所有长期记忆（JSON），供前端弹窗展示"""
    try:
        from tools.memory_tools import _load_jsonl
        records = _load_jsonl()
        records.sort(key=lambda r: r.get("timestamp", 0), reverse=True)
        items = []
        for rec in records:
            content = rec.get("content", "")
            items.append({
                "id":         rec.get("id", ""),
                "title":      rec.get("title", content[:30]),
                "content":    content,
                "time_str":   rec.get("time_str", ""),
                "importance": rec.get("importance", 5),
                "tags":       rec.get("tags", []),
            })
        return jsonify({"status": "ok", "count": len(items), "items": items})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

@app.route("/memory/delete", methods=["POST"])
def memory_delete():
    """删除选中的长期记忆（传入 id 列表）"""
    try:
        from tools.memory_tools import _rewrite_jsonl, _load_jsonl
        import sqlite3
        ids = _json_body().get("ids", [])
        if not ids:
            return jsonify({"status": "error", "message": "未提供要删除的 ID"})
        records = _load_jsonl()
        id_set = set(ids)
        kept = [r for r in records if r.get("id") not in id_set]
        deleted_count = len(records) - len(kept)
        if deleted_count == 0:
            return jsonify({"status": "error", "message": "没有找到匹配的记忆"})
        _rewrite_jsonl(kept)
        db_path = os.path.join(DATA_DIR, "memory.db")
        if os.path.exists(db_path):
            conn = sqlite3.connect(db_path)
            try:
                for mid in ids:
                    conn.execute("DELETE FROM memories WHERE id=?", (mid,))
                conn.commit()
            finally:
                conn.close()
        return jsonify({"status": "ok", "deleted": deleted_count,
                         "message": f"✅ 已删除 {deleted_count} 条记忆"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

@app.route("/memory/clear", methods=["POST"])
def memory_clear():
    """清空全部长期记忆"""
    try:
        from tools.memory_tools import _rewrite_jsonl
        import sqlite3
        _rewrite_jsonl([])
        db_path = os.path.join(DATA_DIR, "memory.db")
        if os.path.exists(db_path):
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("DELETE FROM memory_fts")
                conn.execute("DELETE FROM memories")
                conn.commit()
            finally:
                conn.close()
        return jsonify({"status": "ok", "message": "✅ 长期记忆已全部清空"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})


# ═══════════════════════════════════════════════════════════════════════════════
#  语音识别
# ═══════════════════════════════════════════════════════════════════════════════

_mic_stop_event = threading.Event()
_mic_audio_result = {}
_mic_record_thread: threading.Thread | None = None
_mic_jobs: dict[str, dict[str, object]] = {}
_mic_jobs_lock = threading.Lock()
MIC_JOB_GRACE_SECONDS = 10.0


def _finalize_mic_recording() -> tuple[bytes | None, str | None]:
    import time

    deadline = time.time() + max(0.6, MIC_STOP_WAIT_SECONDS)
    while time.time() < deadline:
        if "wav_bytes" in _mic_audio_result or "error" in _mic_audio_result:
            break
        time.sleep(0.05)

    thread = _mic_record_thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=0.2)
        if thread.is_alive():
            _mic_debug("record thread still alive after finalize join")

    if "error" in _mic_audio_result:
        _mic_debug(f"record finalize saw error={_mic_audio_result['error']!r}")
        raise RuntimeError(str(_mic_audio_result["error"]))

    wav_bytes = _mic_audio_result.get("wav_bytes")
    if not isinstance(wav_bytes, (bytes, bytearray)):
        _mic_debug("record finalize has no wav_bytes result")
        return None, None
    return bytes(wav_bytes), str(_mic_audio_result.get("device", "") or "")


def _set_mic_job(job_id: str, **fields) -> None:
    with _mic_jobs_lock:
        job = _mic_jobs.setdefault(job_id, {})
        job.update(fields)


def _get_mic_job(job_id: str) -> dict[str, object] | None:
    with _mic_jobs_lock:
        job = _mic_jobs.get(job_id)
        return dict(job) if job is not None else None


def _expire_stuck_mic_job(job_id: str) -> dict[str, object] | None:
    job = _get_mic_job(job_id)
    if job is None or job.get("status") != "processing":
        return job

    started_at = float(job.get("started_at") or 0.0)
    timeout_at = started_at + MIC_STOP_WAIT_SECONDS + MIC_TRANSCRIBE_TIMEOUT_SECONDS + MIC_JOB_GRACE_SECONDS
    if started_at and time.time() > timeout_at:
        _mic_debug(
            "job=%s expired as stuck age=%.2fs timeout_at=%.2f"
            % (job_id, time.time() - started_at, timeout_at)
        )
        _set_mic_job(
            job_id,
            status="error",
            text="",
            message=f"本地语音识别超时（>{MIC_TRANSCRIBE_TIMEOUT_SECONDS:.0f}s）。请重新录音后再试。",
            finished_at=time.time(),
        )
        return _get_mic_job(job_id)
    return job

@app.route("/mic_start", methods=["POST"])
def mic_start():
    """开始后台录音"""
    global _mic_record_thread
    _mic_stop_event.clear()
    _mic_audio_result.clear()

    backends = _mic_input_backends()
    if not backends:
        return jsonify({
            "status": "error",
            "message": "语音输入未安装可用录音组件，请安装 sounddevice 或 pyaudio",
        })
    _mic_debug(f"start requested backends={backends!r}")

    def _record():
        try:
            if "sounddevice" in backends:
                wav_bytes, device_label = _record_with_sounddevice(_mic_stop_event)
            else:
                wav_bytes, device_label = _record_with_pyaudio(_mic_stop_event)
            _mic_audio_result["wav_bytes"] = wav_bytes
            _mic_audio_result["device"] = device_label
            _mic_debug(
                "capture finished device=%r bytes=%s audio_seconds=%.2f"
                % (device_label, len(wav_bytes), _approx_wav_duration_seconds(wav_bytes))
            )
        except Exception as e:
            _mic_audio_result["error"] = str(e)
            _mic_debug(f"capture failed error={e!r}")

    _mic_record_thread = threading.Thread(target=_record, name="mic-record", daemon=True)
    _mic_record_thread.start()
    return jsonify({"status": "ok", "backend": backends[0]})

@app.route("/mic_stop", methods=["POST"])
def mic_stop():
    """停止录音并异步返回识别任务 ID。"""
    _mic_stop_event.set()
    job_id = uuid.uuid4().hex[:12]
    _set_mic_job(job_id, status="processing", text="", message="", started_at=time.time())
    _mic_debug(f"job={job_id} stop requested")

    def _worker() -> None:
        try:
            _mic_debug(f"job={job_id} worker started")
            wav_bytes, device_label = _finalize_mic_recording()
            if not wav_bytes:
                _mic_debug(f"job={job_id} no audio captured")
                _set_mic_job(job_id, status="error", text="", message="没有采集到有效录音，请再试一次。", finished_at=time.time())
                return
            approx_seconds = _approx_wav_duration_seconds(wav_bytes)
            _mic_debug(
                "job=%s finalized device=%r bytes=%s audio_seconds=%.2f"
                % (job_id, device_label, len(wav_bytes), approx_seconds)
            )
            if approx_seconds < MIC_MIN_DURATION_SECONDS:
                _mic_debug(f"job={job_id} audio too short seconds={approx_seconds:.2f}")
                _set_mic_job(job_id, status="error", text="", message="录音时间太短了，请稍微多说一点再试。", finished_at=time.time())
                return
            _mic_debug(f"job={job_id} transcription started")
            text = _transcribe_with_timeout(wav_bytes, MIC_TRANSCRIBE_TIMEOUT_SECONDS)
            if text:
                _mic_debug(f"job={job_id} transcription ok text_len={len(text)}")
                _set_mic_job(job_id, status="ok", text=text, message="", finished_at=time.time())
            else:
                _mic_debug(f"job={job_id} transcription empty")
                _set_mic_job(job_id, status="error", text="", message="这次没有识别出清晰内容，你可以换一种说法再试。", finished_at=time.time())
        except Exception as e:
            message = str(e or "").strip()
            _mic_debug(f"job={job_id} transcription failed raw_error={e!r}")
            if _is_torch_runtime_error(message) or "本地语音识别组件初始化失败" in message:
                message = _local_speech_runtime_failure_message()
            elif not message:
                message = "本地语音识别失败，请重试。"
            _mic_debug(f"job={job_id} final error message={message!r}")
            _set_mic_job(job_id, status="error", text="", message=message, finished_at=time.time())

    threading.Thread(target=_worker, name=f"mic-stop-{job_id}", daemon=True).start()
    return jsonify({"status": "processing", "job_id": job_id})


@app.route("/mic_result/<job_id>", methods=["GET"])
def mic_result(job_id: str):
    job = _expire_stuck_mic_job(job_id)
    if job is None:
        return jsonify({"status": "error", "message": "没有找到这次录音任务，请重新录音。"}), 404
    return jsonify(job)

def _stop_mic_capture_now() -> None:
    global _mic_record_thread
    _mic_stop_event.set()
    thread = _mic_record_thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=0.5)
    _mic_record_thread = None


# ═══════════════════════════════════════════════════════════════════════════════
#  图片上传（聊天内发送图片给 AI）
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/upload_image", methods=["POST"])
def upload_image():
    file = request.files.get("image")
    if not file:
        return jsonify({"status": "error", "message": "没有收到图片"})
    import base64
    img_bytes = file.read()
    b64 = base64.b64encode(img_bytes).decode()
    mime = file.mimetype or "image/jpeg"
    return jsonify({"status": "ok", "b64": b64, "mime": mime,
                    "name": file.filename or "image.jpg"})


# ═══════════════════════════════════════════════════════════════════════════════
#  通用文件上传管理（供 AI 助手读取用户上传的文件）
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/upload", methods=["GET", "POST"])
def upload_file():
    if request.method == "GET":
        return send_from_directory("static", "upload.html")
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"status": "error", "message": "没有收到文件"})
    safe_name = os.path.basename(file.filename)
    save_path = os.path.join(UPLOAD_DIR, safe_name)
    counter = 1
    while os.path.exists(save_path):
        name, ext = os.path.splitext(safe_name)
        save_path = os.path.join(UPLOAD_DIR, f"{name}_{counter}{ext}")
        counter += 1
    file.save(save_path)
    meta = {"uploaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    meta_path = save_path + ".meta"
    with open(meta_path, "w", encoding="utf-8") as mf:
        json.dump(meta, mf, ensure_ascii=False)
    saved_name = os.path.basename(save_path)
    return jsonify({"status": "ok", "message": f"✅ 已保存：{saved_name}",
                    "name": saved_name, "path": save_path})

@app.route("/upload/list", methods=["GET"])
def upload_list():
    files = []
    for fname in os.listdir(UPLOAD_DIR):
        if fname.endswith(".meta"):
            continue
        fpath = os.path.join(UPLOAD_DIR, fname)
        if not os.path.isfile(fpath):
            continue
        size = os.path.getsize(fpath)
        mtime = os.path.getmtime(fpath)
        time_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
        meta_path = fpath + ".meta"
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as mf:
                    m = json.load(mf)
                time_str = m.get("uploaded_at", time_str)
            except Exception:
                pass
        files.append({"name": fname, "path": fpath, "size": size,
                      "time_str": time_str, "mtime": mtime})
    files.sort(key=lambda f: f["mtime"], reverse=True)
    return jsonify({"files": files})

@app.route("/upload/download/<filename>")
def upload_download(filename):
    safe = os.path.basename(filename)
    return send_from_directory(UPLOAD_DIR, safe, as_attachment=True)

@app.route("/upload/delete", methods=["POST"])
def upload_delete():
    name = _json_body().get("name", "")
    if not name:
        return jsonify({"status": "error", "message": "未指定文件名"})
    safe = os.path.basename(name)
    fpath = os.path.join(UPLOAD_DIR, safe)
    meta_path = fpath + ".meta"
    try:
        if os.path.exists(fpath):
            os.remove(fpath)
        if os.path.exists(meta_path):
            os.remove(meta_path)
        return jsonify({"status": "ok", "message": f"✅ 已删除：{safe}"})
    except Exception as e:
        return jsonify({"status": "error", "message": f"❌ 删除失败：{e}"})

@app.route("/upload/batch_delete", methods=["POST"])
def upload_batch_delete():
    names = _json_body().get("names", [])
    if not names:
        return jsonify({"status": "error", "message": "未指定文件"})
    deleted = 0
    for name in names:
        safe = os.path.basename(name)
        fpath = os.path.join(UPLOAD_DIR, safe)
        meta_path = fpath + ".meta"
        try:
            if os.path.exists(fpath):
                os.remove(fpath); deleted += 1
            if os.path.exists(meta_path):
                os.remove(meta_path)
        except Exception:
            pass
    return jsonify({"status": "ok", "message": f"✅ 已删除 {deleted} 个文件"})


# ═══════════════════════════════════════════════════════════════════════════════
#  启动
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    cfg = _load_ui_config()
    print()
    print("  ╔══════════════════════════════════════════════╗")
    print('--- started ---')
    print("  ╠══════════════════════════════════════════════╣")
    print('--- started ---')
    print('--- started ---')
    print('--- started ---')
    print('--- started ---')
    print("  ╚══════════════════════════════════════════════╝")
    print()
    port = int(os.getenv("DESKTOP_APP_PORT", os.getenv("APP_PORT", "5000")))
    app.run(debug=False, host="127.0.0.1", port=port, threaded=True)
