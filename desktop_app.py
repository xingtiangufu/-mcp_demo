from __future__ import annotations

import atexit
import csv
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import traceback
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _configure_qtwebengine_environment() -> None:
    runtime_dir = BASE_DIR / ".runtime" / "qtwebengine"
    user_data_dir = runtime_dir / "user-data"
    cache_dir = runtime_dir / "cache"
    gpu_cache_dir = runtime_dir / "gpu-cache"

    for path in (user_data_dir, cache_dir, gpu_cache_dir):
        path.mkdir(parents=True, exist_ok=True)

    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    os.environ.setdefault("QT_OPENGL", "software")

    required_flags = [
        "--no-sandbox",
        "--disable-gpu",
        "--disable-extensions",
        f"--user-data-dir={user_data_dir.as_posix()}",
        f"--disk-cache-dir={cache_dir.as_posix()}",
        f"--gpu-cache-dir={gpu_cache_dir.as_posix()}",
    ]
    existing_flags = os.getenv("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
    merged_flags = existing_flags.split() if existing_flags else []
    for flag in required_flags:
        if flag not in merged_flags:
            merged_flags.append(flag)
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(merged_flags)


_configure_qtwebengine_environment()

from character_overlay import CharacterStateManager
from hotkey_manager import HotkeyManager
from desktop_voice import check_tts_backend, create_desktop_tts_engine, list_audio_output_devices
from emotion_mic import EmotionMicController, read_current_emotion
from qt_compat import (
    QT_ALIGN_CENTER,
    QT_FRAMELESS_HINT,
    QT_LEFT_BUTTON,
    QT_NO_CONTEXT_MENU,
    QT_NO_PEN,
    QT_POINTING_HAND_CURSOR,
    QT_STAYS_ON_TOP_HINT,
    QT_TOOL_HINT,
    QT_TRANSPARENT,
    QT_WA_TRANSLUCENT_BACKGROUND,
    SCRIPT_DOCUMENT_CREATION,
    SCRIPT_MAIN_WORLD,
    TRAY_DOUBLE_CLICK,
    TRAY_INFO,
    TRAY_TRIGGER,
    TRAY_WARNING,
    QAction,
    QApplication,
    QColor,
    QFrame,
    QHBoxLayout,
    QIcon,
    QLabel,
    QLinearGradient,
    QMenu,
    QMessageBox,
    QObject,
    QPainter,
    QPixmap,
    QPoint,
    QProgressBar,
    QPushButton,
    QSize,
    QSizePolicy,
    QSystemTrayIcon,
    QTimer,
    QUrl,
    QVBoxLayout,
    QWebChannel,
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineView,
    QWidget,
    Qt,
    event_global_pos,
    pyqtSignal,
    pyqtSlot,
)
from setup_wizard import needs_setup, run_setup_wizard


LOG = logging.getLogger(__name__)
DESKTOP_BACKEND_PORT = int(os.getenv("DESKTOP_APP_PORT", "8765"))
SERVER_URL = os.getenv("DESKTOP_APP_URL", f"http://127.0.0.1:{DESKTOP_BACKEND_PORT}/")
CONFIG_URL = f"{SERVER_URL.rstrip('/')}/config"
BUILD_INFO_URL = f"{SERVER_URL.rstrip('/')}/build_info"
DEFAULT_HOTKEY = os.getenv("DESKTOP_APP_HOTKEY", "ctrl+space")
WAKE_WORD = os.getenv("DESKTOP_APP_WAKE_WORD", "").strip()
ENABLE_WAKE_WORD = os.getenv("DESKTOP_APP_ENABLE_WAKE_WORD", "").strip().lower() in {"1", "true", "yes", "on"}
RUNTIME_LOG = BASE_DIR / "desktop_runtime.log"


def _runtime_log(message: str) -> None:
    try:
        with RUNTIME_LOG.open("a", encoding="utf-8") as handle:
            handle.write(message.rstrip() + "\n")
    except Exception:
        pass


def _runtime_log_exception(prefix: str, exc_type, exc_value, exc_traceback) -> None:
    details = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback)).strip()
    _runtime_log(f"{prefix}: {details}")


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


ENABLE_CHARACTER_OVERLAY = _env_flag(
    "DESKTOP_APP_ENABLE_CHARACTER",
    default=not bool(getattr(sys, "frozen", False)),
)


def _load_config_data() -> dict:
    config_path = BASE_DIR / "config.json"
    with config_path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _save_config_data(data: dict) -> None:
    config_path = BASE_DIR / "config.json"
    with config_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


def _configure_qtwebengine_profile() -> None:
    runtime_dir = BASE_DIR / ".runtime" / "qtwebengine"
    cache_dir = runtime_dir / "cache"
    storage_dir = runtime_dir / "profile"
    for path in (cache_dir, storage_dir):
        path.mkdir(parents=True, exist_ok=True)

    profile = QWebEngineProfile.defaultProfile()
    profile.setCachePath(str(cache_dir))
    profile.setPersistentStoragePath(str(storage_dir))
    cookies_policy = getattr(
        getattr(QWebEngineProfile, "PersistentCookiesPolicy", QWebEngineProfile),
        "AllowPersistentCookies",
    )
    profile.setPersistentCookiesPolicy(cookies_policy)



def _is_server_reachable() -> bool:
    try:
        with urllib.request.urlopen(BUILD_INFO_URL, timeout=0.8) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        base_dir = str(payload.get("base_dir", "") or "")
        app_name = str(payload.get("app", "") or "")
        if app_name != "starlight_assistant":
            _runtime_log(f"backend probe: unexpected app={app_name!r}")
            return False
        if base_dir and Path(base_dir).resolve() != BASE_DIR.resolve():
            _runtime_log(f"backend probe: app ok, base differs remote={base_dir!r} local={str(BASE_DIR)!r}")
        return True
    except Exception as exc:
        _runtime_log(f"backend probe failed: {exc!r}")
        return False


def _port_is_open(host: str = "127.0.0.1", port: int = DESKTOP_BACKEND_PORT) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        return sock.connect_ex((host, port)) == 0
    finally:
        sock.close()


def _port_is_occupied_by_other_process() -> bool:
    return _port_is_open() and not _is_server_reachable()


def _list_listening_pids(port: int = DESKTOP_BACKEND_PORT) -> list[int]:
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return []

    pids: list[int] = []
    suffix = f":{port}"
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line or "LISTENING" not in line.upper():
            continue
        columns = line.split()
        if len(columns) < 5:
            continue
        local_address = columns[1]
        state = columns[3].upper()
        if not local_address.endswith(suffix) or state != "LISTENING":
            continue
        try:
            pid = int(columns[4])
        except ValueError:
            continue
        if pid not in pids:
            pids.append(pid)
    return pids


def _describe_pid(pid: int) -> str:
    try:
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        return f"pid={pid} lookup_failed={exc!r}"

    rows = list(csv.reader(result.stdout.splitlines()))
    if rows and rows[0] and rows[0][0] != "INFO: No tasks are running which match the specified criteria.":
        return f"pid={pid} image={rows[0][0].strip()}"
    return f"pid={pid}"


def _describe_port_owner(port: int = DESKTOP_BACKEND_PORT) -> str:
    pids = _list_listening_pids(port)
    if not pids:
        return f"port={port} owner=unknown"
    return "; ".join(_describe_pid(pid) for pid in pids[:3])


def _build_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(QT_TRANSPARENT)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QLinearGradient(0, 0, 64, 64)
    gradient.setColorAt(0.0, QColor("#0F8B8D"))
    gradient.setColorAt(1.0, QColor("#143642"))
    painter.setBrush(gradient)
    painter.setPen(QT_NO_PEN)
    painter.drawRoundedRect(4, 4, 56, 56, 16, 16)
    painter.setPen(QColor("#F6F5F5"))
    font = painter.font()
    font.setBold(True)
    font.setPointSize(26)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), QT_ALIGN_CENTER, "AI")
    painter.end()
    return QIcon(pixmap)


def _backend_python_executable() -> str:
    configured = os.getenv("DESKTOP_BACKEND_PYTHON", "").strip()
    if configured:
        return configured
    current = Path(sys.executable).resolve()
    if current.name.lower() == "pythonw.exe":
        candidate = current.with_name("python.exe")
        if candidate.exists():
            return str(candidate)
    return str(current)


def _document_creation_tts_script() -> str:
    return r"""
(() => {
  if (window.__desktopNativeTts) {
    return;
  }
  window.__desktopNativeTts = true;

  const pending = [];
  let bridge = null;
  let appStateBridge = null;
  let bridgeReadyResolve = null;
  const bridgeReady = new Promise((resolve) => {
    bridgeReadyResolve = resolve;
  });

  function flush() {
    if (!bridge) {
      return;
    }
    while (pending.length > 0) {
      const item = pending.shift();
      if (item.kind === "cancel") {
        bridge.cancel();
      } else {
        bridge.speakText(item.text, item.lang, item.rate, item.pitch);
      }
    }
    if (typeof window.speechSynthesis.onvoiceschanged === "function") {
      try {
        window.speechSynthesis.onvoiceschanged();
      } catch (_error) {}
    }
  }

  function resolveBridgeReady(value) {
    if (bridgeReadyResolve) {
      bridgeReadyResolve(value);
      bridgeReadyResolve = null;
    }
  }

  async function waitForBridge(timeoutMs = 500) {
    if (bridge) {
      return bridge;
    }

    let timeoutId = null;
    const timeoutPromise = new Promise((resolve) => {
      timeoutId = window.setTimeout(() => resolve(null), timeoutMs);
    });
    const readyBridge = await Promise.race([bridgeReady, timeoutPromise]);
    if (timeoutId !== null) {
      window.clearTimeout(timeoutId);
    }
    return readyBridge || bridge;
  }

  async function getCurrentEmotion() {
    const activeBridge = await waitForBridge();
    if (!activeBridge || typeof activeBridge.getCurrentEmotion !== "function") {
      return "neutral";
    }

    return await new Promise((resolve) => {
      try {
        activeBridge.getCurrentEmotion((value) => {
          const emotion = typeof value === "string" && value.trim() ? value.trim() : "neutral";
          resolve(emotion);
        });
      } catch (_error) {
        resolve("neutral");
      }
    });
  }

  async function notifyState(state, params = {}) {
    await waitForBridge();
    if (!appStateBridge || typeof appStateBridge.setCharacterState !== "function") {
      return;
    }

    try {
      appStateBridge.setCharacterState(
        String(state || "idle"),
        JSON.stringify(params || {})
      );
    } catch (_error) {}
  }

  function hasEmotionTag(message) {
    return typeof message === "string"
      && message.trimStart().startsWith("[User's current detected emotion:");
  }

  function enqueue(item) {
    pending.push(item);
    flush();
  }

  function DesktopUtterance(text) {
    this.text = text || "";
    this.lang = "zh-CN";
    this.rate = 1.0;
    this.pitch = 1.0;
    this.voice = null;
  }

  const synth = {
    pending: false,
    speaking: false,
    paused: false,
    onvoiceschanged: null,
    getVoices() {
      return [{ name: "Edge TTS", lang: "zh-CN" }];
    },
    speak(utterance) {
      const text = utterance && typeof utterance.text === "string" ? utterance.text : "";
      if (!text) {
        return;
      }
      synth.speaking = true;
      notifyState("speaking");
      enqueue({
        kind: "speak",
        text,
        lang: utterance.lang || "zh-CN",
        rate: Number(utterance.rate || 1.0),
        pitch: Number(utterance.pitch || 1.0)
      });
    },
    cancel() {
      synth.speaking = false;
      notifyState("idle");
      enqueue({ kind: "cancel" });
    },
    pause() {},
    resume() {}
  };

  window.SpeechSynthesisUtterance = DesktopUtterance;
  Object.defineProperty(window, "speechSynthesis", {
    configurable: true,
    enumerable: true,
    get() {
      return synth;
    }
  });

  const nativeFetch = window.fetch.bind(window);
  function looksLikeFailedReply(text) {
    const value = String(text || "");
    return /未找到|没找到|没有找到|无法|失败|出错|不可用|不能完成|没有相关|信息不足|抱歉/.test(value);
  }

  function setTemporaryMood(state, duration = 2600) {
    notifyState(state, { duration });
  }

  function monitorChatStream(response) {
    if (!response || typeof response.clone !== "function") {
      return;
    }
    try {
      const clone = response.clone();
      if (!clone.body || typeof clone.body.getReader !== "function") {
        return;
      }
      const reader = clone.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      const pump = () => reader.read().then(({ done, value }) => {
        if (done) {
          notifyState("idle");
          return;
        }
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";
        for (const line of lines) {
          if (!line.startsWith("data: ")) {
            continue;
          }
          try {
            const payload = JSON.parse(line.slice(6));
            if (payload.type === "thinking") {
              notifyState("thinking", { expression: "thinking" });
            } else if (payload.type === "replying") {
              notifyState("thinking", { expression: "thinking" });
            } else if (payload.type === "done") {
              if (looksLikeFailedReply(payload.reply)) {
                setTemporaryMood("sad", 3200);
              } else {
                setTemporaryMood("happy", 3200);
              }
            } else if (payload.type === "cancelled") {
              setTemporaryMood("sad", 2200);
            }
          } catch (_error) {}
        }
        return pump();
      }).catch(() => {
        setTemporaryMood("sad", 2600);
      });
      pump();
    } catch (_error) {}
  }

  window.fetch = async function(input, init) {
    const url = typeof input === "string" ? input : (input && typeof input.url === "string" ? input.url : "");
    if (url.includes("/mic_start")) {
      await notifyState("listening");
      return nativeFetch(input, init);
    }

    if (url.includes("/mic_stop")) {
      const response = await nativeFetch(input, init);
      notifyState("idle");
      return response;
    }

    if (!url.includes("/chat_stream") || !init || typeof init.body !== "string") {
      return nativeFetch(input, init);
    }

    const nextInit = { ...init };
    try {
      const payload = JSON.parse(nextInit.body);
      if (payload && typeof payload.message === "string" && !hasEmotionTag(payload.message)) {
        const emotion = await getCurrentEmotion();
        payload.message = `[User's current detected emotion: ${emotion}]\n${payload.message}`;
        nextInit.body = JSON.stringify(payload);
      }
    } catch (_error) {}

    await notifyState("thinking", { expression: "thinking" });
    try {
      const response = await nativeFetch(input, nextInit);
      if (!response || !response.ok) {
        setTemporaryMood("sad", 2800);
      }
      monitorChatStream(response);
      return response;
    } catch (error) {
      setTemporaryMood("sad", 2800);
      throw error;
    }
  };

  function connectBridge() {
    if (bridge || typeof qt === "undefined") {
      return;
    }
    function initChannel() {
      if (typeof QWebChannel === "undefined") {
        window.setTimeout(initChannel, 50);
        return;
      }
      new QWebChannel(qt.webChannelTransport, (channel) => {
        bridge = channel.objects.ttsBridge || null;
        appStateBridge = channel.objects.appStateBridge || null;
        resolveBridgeReady(bridge);
        flush();
      });
    }

    const script = document.createElement("script");
    script.src = "qrc:///qtwebchannel/qwebchannel.js";
    script.onload = initChannel;
    script.onerror = initChannel;
    const target = document.head || document.documentElement;
    if (target) {
      target.appendChild(script);
    } else {
      window.setTimeout(connectBridge, 50);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", connectBridge, { once: true });
  } else {
    connectBridge();
  }
})();
"""


class TTSBridge(QObject):
    def __init__(self, tts_engine) -> None:
        super().__init__()
        self.tts_engine = tts_engine

    @pyqtSlot(str, str, float, float)
    def speakText(self, text: str, lang: str, rate: float, pitch: float) -> None:
        self.tts_engine.speak_async(text=text, lang=lang, rate=rate, pitch=pitch)

    @pyqtSlot()
    def cancel(self) -> None:
        self.tts_engine.cancel()

    @pyqtSlot(result=str)
    def getCurrentEmotion(self) -> str:
        return read_current_emotion(BASE_DIR)


class AppStateBridge(QObject):
    def __init__(self, state_callback) -> None:
        super().__init__()
        self._state_callback = state_callback

    @pyqtSlot(str, str)
    def setCharacterState(self, state: str, payload_json: str = "{}") -> None:
        try:
            payload = json.loads(payload_json) if payload_json else {}
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        self._state_callback(state, payload)


class EmbeddedCharacterView(QWidget):
    def __init__(self, base_dir: Path) -> None:
        super().__init__()
        self.base_dir = Path(base_dir)
        self.character_url = QUrl.fromLocalFile(str(self.base_dir / "static" / "character.html"))
        self._last_state = "idle"
        self._last_params: dict[str, object] = {}
        self._last_mouth = 0.0

        self.setObjectName("characterPane")
        self.setFixedHeight(220)
        self.setAttribute(QT_WA_TRANSLUCENT_BACKGROUND)
        self.setStyleSheet("background: rgba(0, 0, 0, 0);")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.webview = QWebEngineView(self)
        self.webview.setContextMenuPolicy(QT_NO_CONTEXT_MENU)
        self.webview.setAttribute(QT_WA_TRANSLUCENT_BACKGROUND)
        self.webview.setStyleSheet("background: rgba(0, 0, 0, 0); border: 0;")
        self.webview.page().setBackgroundColor(QColor(0, 0, 0, 0))
        self.webview.loadFinished.connect(self._sync_view_state)
        self.webview.load(self.character_url)
        layout.addWidget(self.webview, 1)

    def update_state(self, state: str, **kwargs) -> None:
        self._last_state = state
        self._last_params = dict(kwargs)
        self._run_js(
            "window.setCharacterState && window.setCharacterState("
            f"{json.dumps(state)}, {json.dumps(kwargs, ensure_ascii=False)})"
        )

    def update_mouth(self, value: float) -> None:
        self._last_mouth = max(0.0, min(1.0, float(value)))
        self._run_js(f"window.setMouthOpen && window.setMouthOpen({self._last_mouth:.3f})")

    def _sync_view_state(self, ok: bool) -> None:
        if not ok:
            return
        self.update_state(self._last_state, **self._last_params)
        self.update_mouth(self._last_mouth)

    def _run_js(self, script: str) -> None:
        try:
            self.webview.page().runJavaScript(script)
        except RuntimeError:
            pass


class TitleBar(QFrame):
    def __init__(self, owner: "FloatingChatWindow", exit_callback) -> None:
        super().__init__(owner)
        self._owner = owner
        self._drag_offset: QPoint | None = None

        self.setObjectName("titleBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 10, 10)
        layout.setSpacing(8)

        title = QLabel("Desktop Assistant")
        title.setStyleSheet("font-size: 14px; font-weight: 600; color: #ECF0F1;")
        layout.addWidget(title)
        layout.addStretch(1)

        hide_button = QPushButton("Hide")
        hide_button.clicked.connect(owner.hide)
        hide_button.setCursor(QT_POINTING_HAND_CURSOR)

        exit_button = QPushButton("Exit")
        exit_button.clicked.connect(exit_callback)
        exit_button.setCursor(QT_POINTING_HAND_CURSOR)

        for button in (hide_button, exit_button):
            button.setFixedHeight(30)
            button.setStyleSheet(
                """
                QPushButton {
                    background: #1F3A4C;
                    color: #F6F5F5;
                    border: 1px solid #2E546B;
                    border-radius: 8px;
                    padding: 0 12px;
                }
                QPushButton:hover {
                    background: #2A4B61;
                }
                """
            )
            layout.addWidget(button)

    def mousePressEvent(self, event) -> None:
        if event.button() == QT_LEFT_BUTTON:
            self._drag_offset = event_global_pos(event) - self._owner.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & QT_LEFT_BUTTON:
            self._owner.move(event_global_pos(event) - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)


class FloatingChatWindow(QWidget):
    def __init__(self, character_view: EmbeddedCharacterView, webview: QWebEngineView, exit_callback) -> None:
        super().__init__()
        self._allow_close = False

        self.setWindowTitle("Desktop Assistant")
        self.setWindowIcon(_build_icon())
        self.setAttribute(QT_WA_TRANSLUCENT_BACKGROUND)
        self.setWindowFlags(
            QT_FRAMELESS_HINT
            | QT_STAYS_ON_TOP_HINT
            | QT_TOOL_HINT
        )
        self.resize(460, 800)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)

        self.title_bar = TitleBar(self, exit_callback)
        layout.addWidget(self.title_bar)
        layout.addWidget(character_view)
        layout.addWidget(webview, 1)

        self.setStyleSheet(
            """
            QWidget {
                background: rgba(14, 20, 27, 0.88);
                color: #E6EDF3;
                border: 1px solid #253341;
                border-radius: 14px;
            }
            #titleBar {
                border-bottom: 1px solid #253341;
                border-top-left-radius: 14px;
                border-top-right-radius: 14px;
            }
            #characterPane {
                background: rgba(0, 0, 0, 0);
                border-bottom: 1px solid #253341;
            }
            """
        )

    def place_near_right_edge(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geometry = screen.availableGeometry()
        self.move(geometry.right() - self.width() - 24, geometry.top() + 40)

    def show_and_focus(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def allow_close(self) -> None:
        self._allow_close = True

    def closeEvent(self, event) -> None:
        if self._allow_close:
            super().closeEvent(event)
            return
        event.ignore()
        self.hide()


class LipSyncMonitorWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Lip Sync Monitor")
        self.setWindowIcon(_build_icon())
        self.setWindowFlags(
            QT_STAYS_ON_TOP_HINT
            | QT_TOOL_HINT
        )
        self.resize(320, 180)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        title = QLabel("Style-Bert-VITS2 / Inochi2D")
        title.setStyleSheet("font-size: 15px; font-weight: 600; color: #E6EDF3;")
        layout.addWidget(title)

        self.provider_label = QLabel("Provider: -")
        self.backend_label = QLabel("Backend: -")
        self.device_label = QLabel("Output Device: default")
        self.mouth_value_label = QLabel("Mouth Open: 0.00")
        for label in (
            self.provider_label,
            self.backend_label,
            self.device_label,
            self.mouth_value_label,
        ):
            label.setStyleSheet("color: #C9D1D9;")
            layout.addWidget(label)

        self.mouth_bar = QProgressBar()
        self.mouth_bar.setRange(0, 100)
        self.mouth_bar.setValue(0)
        self.mouth_bar.setTextVisible(True)
        self.mouth_bar.setFormat("%p%")
        layout.addWidget(self.mouth_bar)

        tip = QLabel("Tip: route TTS output to VB-CABLE, then let Inochi Session listen to that input.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #8B949E; font-size: 12px;")
        layout.addWidget(tip)

        self.setStyleSheet(
            """
            QWidget {
                background: #0E141B;
                color: #E6EDF3;
                border: 1px solid #253341;
                border-radius: 12px;
            }
            QProgressBar {
                border: 1px solid #2D4356;
                border-radius: 8px;
                background: #111A22;
                color: #E6EDF3;
                text-align: center;
                min-height: 22px;
            }
            QProgressBar::chunk {
                border-radius: 7px;
                background: #0F8B8D;
            }
            """
        )

    def update_state(
        self,
        provider: str,
        backend_text: str,
        output_device: str,
        mouth_open: float,
    ) -> None:
        percent = max(0, min(100, int(round(mouth_open * 100))))
        self.provider_label.setText(f"Provider: {provider}")
        self.backend_label.setText(f"Backend: {backend_text}")
        self.device_label.setText(f"Output Device: {output_device or 'default'}")
        self.mouth_value_label.setText(f"Mouth Open: {mouth_open:.2f}")
        self.mouth_bar.setValue(percent)


class DesktopController(QObject):
    wake_requested = pyqtSignal()
    game_reply_received = pyqtSignal(str)
    mouth_open_changed = pyqtSignal(float)
    tts_state_changed = pyqtSignal(str)
    character_state_requested = pyqtSignal(str, object)

    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.icon = _build_icon()
        self._flask_thread: threading.Thread | None = None
        self._backend_process: subprocess.Popen | None = None
        self._flask_error: str | None = None
        self._backend_restart_attempts = 0
        self.owns_server = False
        self.server_loaded = False
        self.shutting_down = False
        self.game_watcher_active = False

        self._mouth_open = 0.0
        self._tts_backend_text = "unchecked"
        self._tts_output_device = self._load_output_device_name()
        self._tts_provider = self._load_tts_provider()
        self.emotion_controller = EmotionMicController(BASE_DIR)
        self.tts_engine = create_desktop_tts_engine(
            lip_sync_callback=self._on_mouth_open,
            state_callback=self._on_tts_state_change,
        )
        self.character_view = EmbeddedCharacterView(BASE_DIR)
        self.character_manager = CharacterStateManager(self.character_view)
        self.webview = self._build_webview()
        self.window = FloatingChatWindow(self.character_view, self.webview, self.shutdown)
        self.window.place_near_right_edge()
        self.lip_sync_monitor = LipSyncMonitorWindow()

        self.tray = self._build_tray()
        self.hotkeys = self._build_hotkeys()
        self.server_probe = QTimer(self)
        self.server_probe.setInterval(800)
        self.server_probe.timeout.connect(self._poll_backend)
        self.monitor_timer = QTimer(self)
        self.monitor_timer.setInterval(60)
        self.monitor_timer.timeout.connect(self._refresh_lip_sync_monitor)
        self.emotion_timer = QTimer(self)
        self.emotion_timer.setInterval(500)
        self.emotion_timer.timeout.connect(self._refresh_character_emotion)

        self.wake_requested.connect(self.wake_window)
        self.game_reply_received.connect(self._handle_game_reply)
        self.mouth_open_changed.connect(self._handle_mouth_open)
        self.tts_state_changed.connect(self._handle_tts_state_change)
        self.character_state_requested.connect(self._handle_character_state_request)

        atexit.register(self.shutdown)
        self.start_backend()
        self.server_probe.start()
        self.monitor_timer.start()
        self.emotion_timer.start()
        self.tray.show()
        self.window.show()
        QTimer.singleShot(0, self.wake_window)
        QTimer.singleShot(1500, self._load_server_page_if_available)
        QTimer.singleShot(3500, self._load_server_page_if_available)
        QTimer.singleShot(1200, self.wake_window)
        self._refresh_character_emotion()
        self._restore_game_watcher_state()
        self._restore_emotion_controls_state()
        self.check_voice_backend(notify=False)

        if self.hotkeys is not None:
            try:
                self.hotkeys.start()
            except Exception as exc:
                LOG.exception("Hotkey manager failed to start")
                self.tray.showMessage("Desktop Assistant", f"Hotkey unavailable: {exc}")

    def _build_webview(self) -> QWebEngineView:
        webview = QWebEngineView()
        webview.setZoomFactor(1.0)
        webview.setMinimumSize(QSize(420, 430))
        webview.setHtml("<html><body style='background:#0E141B;color:#E6EDF3;font-family:sans-serif;'>Starting local server...</body></html>")
        webview.loadStarted.connect(lambda: _runtime_log(f"webview: load started url={webview.url().toString()}"))
        webview.loadFinished.connect(lambda ok: _runtime_log(f"webview: load finished ok={ok} url={webview.url().toString()}"))

        bridge = TTSBridge(self.tts_engine)
        app_state_bridge = AppStateBridge(self._request_character_state)
        channel = QWebChannel(webview.page())
        channel.registerObject("ttsBridge", bridge)
        channel.registerObject("appStateBridge", app_state_bridge)
        webview.page().setWebChannel(channel)
        webview._tts_bridge = bridge
        webview._app_state_bridge = app_state_bridge
        webview._tts_channel = channel

        script = QWebEngineScript()
        script.setName("desktop-native-tts")
        script.setInjectionPoint(SCRIPT_DOCUMENT_CREATION)
        script.setRunsOnSubFrames(True)
        script.setWorldId(SCRIPT_MAIN_WORLD)
        script.setSourceCode(_document_creation_tts_script())
        webview.page().scripts().insert(script)
        return webview

    def _load_server_page_if_available(self) -> None:
        if not _is_server_reachable():
            _runtime_log("webview: delayed load skipped, server not reachable")
            return
        self._flask_error = None
        if not self.server_loaded:
            self.server_loaded = True
            self._backend_restart_attempts = 0
            self.webview.loadFinished.connect(self._focus_input_after_load)
        _runtime_log(f"webview: delayed load url={SERVER_URL}")
        self.webview.setUrl(QUrl(SERVER_URL))

    def _build_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(self.icon, self.app)
        tray.setToolTip("Desktop Assistant")
        tray.activated.connect(self._on_tray_activated)

        menu = QMenu()
        toggle_action = QAction("Show / Hide", tray)
        toggle_action.triggered.connect(self.toggle_window)
        menu.addAction(toggle_action)

        reload_action = QAction("Reload", tray)
        reload_action.triggered.connect(self.reload_page)
        menu.addAction(reload_action)

        check_voice_action = QAction("Check Voice Backend", tray)
        check_voice_action.triggered.connect(lambda _checked=False: self.check_voice_backend(notify=True))
        menu.addAction(check_voice_action)

        audio_action = QAction("List Audio Devices", tray)
        audio_action.triggered.connect(self.show_audio_devices)
        menu.addAction(audio_action)

        character_action = QAction("Show/Hide Character", tray)
        character_action.triggered.connect(self.toggle_character)
        menu.addAction(character_action)

        self.face_tracking_action = QAction("Face Tracking Mode", tray)
        self.face_tracking_action.setCheckable(True)
        self.face_tracking_action.toggled.connect(self.set_face_tracking_mode)
        menu.addAction(self.face_tracking_action)

        self.emotion_mic_action = QAction("Emotion Mic", tray)
        self.emotion_mic_action.setCheckable(True)
        self.emotion_mic_action.toggled.connect(self.set_emotion_mic_enabled)
        menu.addAction(self.emotion_mic_action)

        lip_sync_action = QAction("Lip Sync Monitor", tray)
        lip_sync_action.triggered.connect(self.toggle_lip_sync_monitor)
        menu.addAction(lip_sync_action)

        self.game_watcher_action = QAction("Game Watcher", tray)
        self.game_watcher_action.setCheckable(True)
        self.game_watcher_action.toggled.connect(self.set_game_watcher_enabled)
        menu.addAction(self.game_watcher_action)

        menu.addSeparator()
        exit_action = QAction("Exit", tray)
        exit_action.triggered.connect(self.shutdown)
        menu.addAction(exit_action)
        tray.setContextMenu(menu)
        return tray

    def _build_hotkeys(self) -> HotkeyManager | None:
        return HotkeyManager(
            hotkey=DEFAULT_HOTKEY,
            on_activate=self._handle_hotkey_activation,
            wake_words=(WAKE_WORD,) if WAKE_WORD else (),
            enable_voice_listener=ENABLE_WAKE_WORD and bool(WAKE_WORD),
        )

    def start_backend(self) -> None:
        _runtime_log("start_backend: begin")
        if self._backend_process is not None and self._backend_process.poll() is None:
            _runtime_log(
                f"start_backend: existing child still running pid={self._backend_process.pid}"
            )
            return
        if _is_server_reachable():
            _runtime_log("start_backend: external server already reachable")
            self._flask_error = None
            self.owns_server = False
            self._backend_restart_attempts = 0
            return
        if _port_is_occupied_by_other_process():
            self._flask_error = f"Port {DESKTOP_BACKEND_PORT} is already in use by another process."
            _runtime_log(
                f"start_backend: port {DESKTOP_BACKEND_PORT} occupied by unrelated process | "
                f"{_describe_port_owner(DESKTOP_BACKEND_PORT)}"
            )
            self.owns_server = False
            return

        self._flask_error = None
        env = os.environ.copy()
        env["DESKTOP_APP_URL"] = SERVER_URL
        env["DESKTOP_APP_PORT"] = str(DESKTOP_BACKEND_PORT)
        backend_python = _backend_python_executable()
        try:
            self._backend_process = subprocess.Popen(
                [backend_python, "app.py"],
                cwd=str(BASE_DIR),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:
            self._backend_process = None
            self.owns_server = False
            self._flask_error = f"Failed to start backend: {exc}"
            _runtime_log(f"start_backend: spawn failed error={exc!r}")
            return
        self.owns_server = True
        self._backend_restart_attempts += 1
        _runtime_log(f"start_backend: process started pid={self._backend_process.pid} exe={backend_python}")

    def _poll_backend(self) -> None:
        if _is_server_reachable():
            self._flask_error = None
            if not self.server_loaded:
                _runtime_log("poll_backend: server reachable")
                self.server_loaded = True
                self._backend_restart_attempts = 0
                self.webview.loadFinished.connect(self._focus_input_after_load)
                self.webview.setUrl(QUrl(SERVER_URL))
            return

        if self.server_loaded:
            _runtime_log("poll_backend: server lost, trying restart")
            self.server_loaded = False
            self.webview.setHtml(
                "<html><body style='background:#0E141B;color:#E6EDF3;font-family:sans-serif;'>"
                "Local backend disconnected. Reconnecting..."
                "</body></html>"
            )

        if self._backend_process is not None:
            exit_code = self._backend_process.poll()
            if exit_code is not None:
                _runtime_log(
                    f"poll_backend: child exited pid={self._backend_process.pid} returncode={exit_code}"
                )
                self._backend_process = None

        process_dead = self._backend_process is None
        if process_dead:
            if _is_server_reachable():
                self._flask_error = None
                return
            if not _port_is_occupied_by_other_process():
                self.start_backend()
            else:
                self._flask_error = f"Port {DESKTOP_BACKEND_PORT} is already in use by another process."
                _runtime_log(
                    f"poll_backend: restart blocked by occupied port | "
                    f"{_describe_port_owner(DESKTOP_BACKEND_PORT)}"
                )

        if process_dead and self._flask_error:
            self.webview.setHtml(
                (
                    "<html><body style='background:#0E141B;color:#E6EDF3;font-family:sans-serif;'>"
                    f"Embedded Flask server failed to start: {self._flask_error}."
                    "</body></html>"
                )
            )

    def _focus_input_after_load(self, ok: bool) -> None:
        if not ok:
            return
        QTimer.singleShot(250, self.focus_input)

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            TRAY_TRIGGER,
            TRAY_DOUBLE_CLICK,
        ):
            self.toggle_window()

    def toggle_window(self) -> None:
        if self.window.isVisible():
            self.window.hide()
        else:
            self.wake_window()

    def toggle_character(self) -> None:
        self.toggle_window()

    def wake_window(self) -> None:
        self.window.show_and_focus()
        self.focus_input()

    def focus_input(self) -> None:
        self.webview.page().runJavaScript(
            """
            (() => {
              const input = document.getElementById("input");
              if (input) {
                input.focus();
              }
            })();
            """
        )

    def reload_page(self) -> None:
        if self.server_loaded:
            self.webview.reload()

    def _handle_hotkey_activation(self, _source: str) -> None:
        self._request_character_state("listening")
        QTimer.singleShot(1200, lambda: self._request_character_state("idle"))
        self.wake_requested.emit()

    def _request_character_state(self, state: str, payload: dict | None = None) -> None:
        self.character_state_requested.emit(state, dict(payload or {}))

    @pyqtSlot(str, object)
    def _handle_character_state_request(self, state: str, payload: object) -> None:
        params = payload if isinstance(payload, dict) else {}
        if self.character_manager is not None:
            self.character_manager.set_state(state, **params)

    def _on_tts_state_change(self, state: str) -> None:
        self.tts_state_changed.emit(str(state))

    @pyqtSlot(str)
    def _handle_tts_state_change(self, state: str) -> None:
        normalized = str(state or "idle").strip().lower()
        if self.character_manager is None:
            return
        if normalized == "speaking":
            self.character_manager.set_state("speaking")
            return
        self.character_manager.set_state("idle")

    @pyqtSlot(float)
    def _handle_mouth_open(self, value: float) -> None:
        self._mouth_open = value
        if self.character_manager is not None:
            self.character_manager.update_mouth(value)

    def _refresh_character_emotion(self) -> None:
        if self.character_manager is None:
            return
        emotion = read_current_emotion(BASE_DIR)
        self.character_manager.set_state("emotion", emotion=emotion)

    def _load_tts_provider(self) -> str:
        try:
            data = _load_config_data()
            return str(data.get("tts", {}).get("provider", "edge"))
        except Exception:
            LOG.debug("Failed to read tts provider", exc_info=True)
            return "edge"

    def _load_output_device_name(self) -> str:
        try:
            data = _load_config_data()
            return str(data.get("tts", {}).get("style_bert_vits2", {}).get("audio_output_device_name", "")).strip()
        except Exception:
            LOG.debug("Failed to read output device", exc_info=True)
            return ""

    def check_voice_backend(self, notify: bool = False) -> None:
        result = check_tts_backend()
        self._tts_provider = str(result.get("provider", self._tts_provider))
        self._tts_backend_text = "ok" if result.get("ok") else "offline"
        message = str(result.get("message", "No backend status available."))
        if notify:
            icon = (
                TRAY_INFO
                if result.get("ok")
                else TRAY_WARNING
            )
            self.tray.showMessage("Voice Backend", message, icon, 5000)
        LOG.info("Voice backend check: %s", message)

    def show_audio_devices(self, _checked: bool = False) -> None:
        devices = list_audio_output_devices()
        if not devices:
            self.tray.showMessage(
                "Desktop Assistant",
                "No PyAudio output devices found. Install PyAudio or check your audio driver.",
            )
            return

        preview = "\n".join(devices[:8])
        more = "" if len(devices) <= 8 else f"\n... and {len(devices) - 8} more"
        LOG.info("Available audio output devices: %s", devices)
        self.tray.showMessage("Audio Devices", f"{preview}{more}", TRAY_INFO, 5000)

    def toggle_lip_sync_monitor(self, _checked: bool = False) -> None:
        if self.lip_sync_monitor.isVisible():
            self.lip_sync_monitor.hide()
            return
        self.lip_sync_monitor.show()
        self.lip_sync_monitor.raise_()
        self.lip_sync_monitor.activateWindow()

    def _refresh_lip_sync_monitor(self) -> None:
        self.lip_sync_monitor.update_state(
            provider=self._tts_provider,
            backend_text=self._tts_backend_text,
            output_device=self._tts_output_device,
            mouth_open=self._mouth_open,
        )

    def _load_game_watcher_enabled_default(self) -> bool:
        try:
            data = _load_config_data()
            return bool(data.get("game_watcher", {}).get("enabled", True))
        except Exception:
            LOG.debug("Failed to read game watcher config", exc_info=True)
            return True

    def _restore_game_watcher_state(self) -> None:
        default_enabled = self._load_game_watcher_enabled_default()
        self.game_watcher_action.blockSignals(True)
        self.game_watcher_action.setChecked(default_enabled)
        self.game_watcher_action.blockSignals(False)
        if default_enabled:
            self._start_game_watcher()

    def _restore_emotion_controls_state(self) -> None:
        try:
            data = _load_config_data()
        except Exception:
            LOG.debug("Failed to restore emotion controls", exc_info=True)
            data = {}

        inochi_cfg = dict(data.get("inochi", {}))
        face_tracking = bool(inochi_cfg.get("face_tracking_mode", False))
        emotion_mic_enabled = bool(inochi_cfg.get("emotion_mic_enabled", True))

        self.face_tracking_action.blockSignals(True)
        self.face_tracking_action.setChecked(face_tracking)
        self.face_tracking_action.blockSignals(False)

        self.emotion_mic_action.blockSignals(True)
        self.emotion_mic_action.setChecked(emotion_mic_enabled)
        self.emotion_mic_action.blockSignals(False)

        self.emotion_controller.apply_runtime_config(data)

    def _update_inochi_config(self, **updates: bool) -> None:
        data = _load_config_data()
        inochi_cfg = dict(data.get("inochi", {}))
        inochi_cfg.update(updates)
        data["inochi"] = inochi_cfg
        _save_config_data(data)

    def set_face_tracking_mode(self, enabled: bool) -> None:
        try:
            self._update_inochi_config(face_tracking_mode=bool(enabled))
            self.emotion_controller.set_face_tracking_mode(enabled)
        except Exception as exc:
            LOG.exception("Failed to toggle face tracking mode")
            self.face_tracking_action.blockSignals(True)
            self.face_tracking_action.setChecked(not enabled)
            self.face_tracking_action.blockSignals(False)
            self.tray.showMessage("Desktop Assistant", f"Face Tracking Mode update failed: {exc}")
            return

        message = (
            "Face tracking passthrough enabled. Send your tracker VMC output to port 39538."
            if enabled
            else "Program-controlled VMC mode enabled."
        )
        self.tray.showMessage("Desktop Assistant", message, TRAY_INFO, 4000)

    def set_emotion_mic_enabled(self, enabled: bool) -> None:
        try:
            self._update_inochi_config(emotion_mic_enabled=bool(enabled))
            self.emotion_controller.set_emotion_mic_enabled(enabled)
        except Exception as exc:
            LOG.exception("Failed to toggle emotion microphone")
            self.emotion_mic_action.blockSignals(True)
            self.emotion_mic_action.setChecked(not enabled)
            self.emotion_mic_action.blockSignals(False)
            self.tray.showMessage("Desktop Assistant", f"Emotion Mic update failed: {exc}")
            return

        message = "Emotion microphone enabled." if enabled else "Emotion microphone disabled."
        self.tray.showMessage("Desktop Assistant", message, TRAY_INFO, 3000)

    def _resolve_game_watcher_api(self):
        try:
            from game_watcher import start_game_watcher, stop_game_watcher
        except Exception as exc:
            LOG.exception("Game watcher import failed")
            self.tray.showMessage("Desktop Assistant", f"Game watcher unavailable: {exc}")
            return None, None
        return start_game_watcher, stop_game_watcher

    def _start_game_watcher(self) -> None:
        start_fn, _ = self._resolve_game_watcher_api()
        if start_fn is None:
            self.game_watcher_active = False
            self.game_watcher_action.blockSignals(True)
            self.game_watcher_action.setChecked(False)
            self.game_watcher_action.blockSignals(False)
            return

        try:
            started = bool(start_fn(lambda text: self.game_reply_received.emit(text), enabled_override=True))
        except Exception as exc:
            LOG.exception("Game watcher failed to start")
            self.tray.showMessage("Desktop Assistant", f"Game watcher start failed: {exc}")
            started = False

        self.game_watcher_active = started
        self.game_watcher_action.blockSignals(True)
        self.game_watcher_action.setChecked(started)
        self.game_watcher_action.blockSignals(False)

    def _stop_game_watcher(self) -> None:
        _, stop_fn = self._resolve_game_watcher_api()
        if stop_fn is None:
            self.game_watcher_active = False
            return

        try:
            stop_fn()
        except Exception:
            LOG.debug("Game watcher failed to stop cleanly", exc_info=True)
        self.game_watcher_active = False

    def set_game_watcher_enabled(self, enabled: bool) -> None:
        if enabled:
            self._start_game_watcher()
            return

        self._stop_game_watcher()

    @pyqtSlot(str)
    def _handle_game_reply(self, text: str) -> None:
        self.tts_engine.speak_async(text=text)

    def _on_mouth_open(self, value: float) -> None:
        self.mouth_open_changed.emit(float(value))

    def shutdown(self) -> None:
        if self.shutting_down:
            return
        self.shutting_down = True

        self._stop_game_watcher()

        try:
            if self.hotkeys is not None:
                self.hotkeys.stop()
        except Exception:
            LOG.debug("Hotkey stop failed", exc_info=True)

        try:
            self.tts_engine.close()
        except Exception:
            LOG.debug("TTS shutdown failed", exc_info=True)

        try:
            self.emotion_controller.close()
        except Exception:
            LOG.debug("Emotion controller shutdown failed", exc_info=True)

        try:
            self.server_probe.stop()
        except Exception:
            pass
        try:
            self.emotion_timer.stop()
        except Exception:
            pass

        self._stop_backend()
        self.lip_sync_monitor.close()
        self.window.allow_close()
        self.window.close()
        self.tray.hide()
        self.app.quit()

    def _stop_backend(self) -> None:
        if self._backend_process is not None:
            try:
                _runtime_log(f"stop_backend: terminating pid={self._backend_process.pid}")
                self._backend_process.terminate()
                self._backend_process.wait(timeout=5)
            except Exception:
                try:
                    _runtime_log(f"stop_backend: killing pid={self._backend_process.pid}")
                    self._backend_process.kill()
                except Exception:
                    pass
            self._backend_process = None
        self._flask_thread = None


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    sys.excepthook = lambda exc_type, exc_value, exc_traceback: _runtime_log_exception(
        "unhandled_exception", exc_type, exc_value, exc_traceback
    )
    if hasattr(threading, "excepthook"):
        threading.excepthook = lambda args: _runtime_log_exception(
            "thread_exception", args.exc_type, args.exc_value, args.exc_traceback
        )
    _runtime_log(f"main: starting frozen={bool(getattr(sys, 'frozen', False))} base={BASE_DIR}")
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(_build_icon())
    _configure_qtwebengine_profile()

    if not QSystemTrayIcon.isSystemTrayAvailable():
        _runtime_log("main: system tray unavailable")
        QMessageBox.critical(None, "Desktop Assistant", "System tray is not available on this machine.")
        return 1

    setup_required = needs_setup(BASE_DIR)
    _runtime_log(f"main: needs_setup={setup_required}")
    if setup_required:
        if not run_setup_wizard(BASE_DIR, app):
            _runtime_log("main: setup cancelled")
            return 0

    _runtime_log("main: creating controller")
    controller = DesktopController(app)
    app.aboutToQuit.connect(controller.shutdown)
    _runtime_log("main: entering app.exec")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
