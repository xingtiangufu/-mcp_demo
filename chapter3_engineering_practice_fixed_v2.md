# 第三章 系统详细设计与实现

本章从工程形成过程和成品版系统结构两个角度，对本地智能体的实现进行展开。首先按时间线叙述系统从环境搭建到完整交付的演进过程，然后按最终成品的分层结构逐层说明各模块的具体实现。全文遵循“先横后纵”的组织方式，重点说明系统由哪些技术组成、这些技术分别由哪些代码实现，以及这些代码之间如何形成调用关系。

## 3.1 本地服务架构的形成与实现

本系统最终形成的是“桌面宿主 + Flask 本地服务 + 模型调度中心 + 工具执行模块 + 安全与数据层”的本地化架构。其核心特点不是单独接入大模型，而是将用户输入、模型理解、工具调用、风险确认和结果回传组织成一条完整闭环。

在实现上，桌面端首先通过 `_configure_qtwebengine_environment()` 和 `_configure_qtwebengine_profile()` 完成运行环境初始化，随后由 `DesktopController` 创建桌面窗口、托盘和前端桥接对象。用户在界面中的文本、语音和确认操作，最终都会进入本地 HTTP 服务接口，再由 `chat_stream()` 统一调度模型与工具，最后把结果以流式事件返回前端。核心入口代码如代码清单 3-1 所示。

### 代码清单 3-1 对话主入口 `chat_stream_route()` 的实现

```python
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

```

代码清单 3-1 展示了系统对话主入口的实现过程。函数先完成请求数据读取与安全检查，再将合法请求交由 `chat_stream()` 执行流式处理，是本地服务架构中连接前端请求与模型调度层的关键入口。

这段代码说明，系统并不是“前端直接调模型”，而是先经过 `security_check()` 完成输入级过滤，再进入 `chat_stream()` 进行后续的意图识别、工具规划和流式回复，因此本地服务层实际上承担了总调度入口的作用。

### 代码清单 3-2 Flask 本地服务启动入口的实现

```python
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
```

代码清单 3-2 展示了 Flask 本地服务的启动方式。系统通过统一端口监听本地请求，使桌面宿主、前端页面和后端能力能够在同一运行环境中形成闭环。

### 代码清单 3-3 请求体统一解析函数 `_json_body()` 的实现

```python
def _json_body(default: dict | None = None) -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else dict(default or {})
```

代码清单 3-3 展示了请求体统一解析函数的实现。其作用是为多个接口提供一致的数据读取方式，减少接口层重复解析 JSON 请求体的代码。

### 3.1.1 项目架构的演进历程

从工程演进角度看，本项目并非一次性完成，而是在功能扩展与问题修复过程中逐步形成了较完整的本地智能体系统。整体上可概括为以下五个阶段。

第一阶段是环境搭建。该阶段首先形成了 Flask 本地服务的启动入口，并完成了基础配置读取、静态资源访问和本地端口监听机制，使桌面端能够稳定访问后端服务。此时系统的重点不是功能丰富，而是保证本地服务可启动、可访问、可为后续对话与工具链提供统一入口。

第二阶段是单轮对话。该阶段实现了基础对话链路，即前端发送文本，本地接口接收请求，模型生成回复，再通过 SSE 回传结果。此时系统已经具备 `@app.route("/chat_stream")` 和 `chat_stream()` 这组最小可用闭环，但尚未形成完整的多工具调度能力。为兼容不同模型接口在工具调用输出格式上的差异，系统还实现了双通道工具调用解析机制：优先解析标准 `tool_calls` 结构，若未找到有效内容，则继续解析文本中的 `<tool_call>` 标签内容。相关代码如代码清单 3-4 和代码清单 3-5 所示。

### 代码清单 3-4 对话生成函数 `chat_stream()` 的核心逻辑实现

```python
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
            else:
                reply = result_text
```

代码清单 3-4 展示了 `chat_stream()` 的核心生成过程。函数在同一条主链中串联了闲聊识别、本地意图分流、多步工具链规划、高风险确认和结果回传，是整个本地智能体调度流程的核心生成器。

### 代码清单 3-5 双通道工具调用解析逻辑的实现

```python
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


native_tool_calls = getattr(msg, "tool_calls", None) or []
text_tool_calls = [] if native_tool_calls else _parse_text_tool_calls(raw_content)
tool_calls = native_tool_calls or text_tool_calls

if not tool_calls:
    reply = _strip_text_tool_markup(raw_content)
    conversation_history.append({"role": "assistant", "content": reply})
    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
```

代码清单 3-5 展示了双通道工具调用解析逻辑。系统优先读取模型原生 `tool_calls` 结构；若接口未返回该字段，则继续解析文本中的 `<tool_call>` 标签，从而兼容不同模型服务的工具调用输出格式。


第五阶段是安全与桌面集成。该阶段重点补强了高风险确认、安全拦截、桌面语音和本地宿主集成能力。高风险操作在真正执行前会先经过 `_maybe_prepare_high_risk_action()` 生成预览文本，并等待用户确认后继续。桌面端则通过 `QWebChannel`、`TTSBridge` 和 `DesktopController` 实现前端页面、语音播报和本地服务的统一联动。

本节从系统形成过程出发，说明了本地桌面助手如何由基础运行环境逐步演进为具备完整服务能力的本地智能体系统。通过 Flask 本地服务、流式对话入口、工具动态注册机制和多步任务规划机制的逐步引入，系统完成了从“本地可运行”到“本地可调度”的结构转变，为后续用户交互、模型调度和工具执行提供了统一基础。

## 3.2 用户交互层

用户交互层负责将用户在桌面环境中的操作转换为系统可处理的标准请求，是整个本地智能体面向最终使用者的直接入口。从工程结构上看，这一层并不是单一的界面模块，而是由桌面宿主、前端桥接、语音输入和语音播报四部分共同组成：桌面宿主负责窗口承载与常驻运行，前端桥接负责网页界面与本地 Python 对象之间的调用联通，语音输入负责把麦克风音频转换为文本请求，语音播报负责将模型回复转化为本地语音输出。上述模块共同形成了覆盖“输入、控制、反馈”的完整交互闭环。

### 3.2.1 文本与界面交互

文本与界面交互的核心是 `DesktopController`。该对象并不只负责“显示一个聊天窗口”，而是集中管理桌面宿主层中的窗口、托盘、热键、Web 视图、后端探测、角色状态以及语音相关对象，是用户交互层的统筹控制中心。程序启动时，系统首先在模块加载阶段通过 `_configure_qtwebengine_environment()` 设置 Qt WebEngine 所需的环境变量；随后在主流程中调用 `_configure_qtwebengine_profile()` 配置缓存目录、持久化存储路径与 Cookie 策略。在此基础上，`DesktopController` 再依次创建 TTS 引擎、角色视图、Web 视图及其 `QWebChannel` 桥接对象，并进一步构造浮动聊天窗口、系统托盘和全局热键，从而形成完整的桌面交互入口。

### 代码清单 3-10 桌面控制器 `DesktopController` 的初始化实现

```python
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
```

代码清单 3-10 展示了 `DesktopController` 的初始化过程。可以看出，该类不仅负责创建窗口、托盘、热键和 Web 视图，还承担本地后端探测、角色状态恢复、语音播报初始化以及桥接对象组织等职责，因此是用户交互层中承担统筹作用的核心对象。

### 代码清单 3-11 系统托盘与全局热键注册逻辑的实现

```python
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
```

代码清单 3-11 展示了系统托盘与全局热键的注册逻辑。托盘部分基于 `QSystemTrayIcon`、`QMenu` 和 `QAction` 实现，为用户提供显示或隐藏窗口、刷新页面、检测语音后端、查看音频设备、切换角色模式以及退出程序等操作入口；热键部分则通过 `HotkeyManager` 注册全局快捷键与可选唤醒词监听，使系统能够以桌面常驻程序的方式持续运行，并在用户触发快捷键时快速唤醒窗口与输入焦点。

为了实现网页界面与本地能力之间的联动，系统进一步在 `QWebEngineView` 内部通过 `QWebChannel` 建立前后端桥接机制。其中，`TTSBridge` 负责把前端发起的语音播报请求与取消请求转发至本地 TTS 引擎，并向前端暴露当前情绪状态读取能力；`AppStateBridge` 则负责角色状态请求，使前端能够触发角色动作与状态更新。桥接建立后，前端页面无需直接访问底层 Python 模块，而是通过标准化桥接对象调用本地能力，从而实现网页界面与桌面原生功能之间的统一协调。

### 代码清单 3-12 `TTSBridge` 与 `QWebChannel` 前后端桥接机制的实现

```python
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


def _build_webview(self) -> QWebEngineView:
    webview = QWebEngineView()
    webview.setZoomFactor(1.0)
    webview.setMinimumSize(QSize(420, 430))
    webview.setHtml("<html><body style='background:#0E141B;color:#E6EDF3;font-family:sans-serif;'>Starting local server...</body></html>")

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
```

代码清单 3-12 展示了 `TTSBridge` 与 `QWebChannel` 的桥接实现。系统通过注册桥接对象、注入前端脚本和维护页面级通道，将网页层的交互事件平滑转发到本地 Python 对象，使语音播报、角色状态同步等原生能力能够以统一接口方式暴露给前端页面。

### 3.2.2 语音输入

语音输入功能由 `/mic_start`、`/mic_stop` 和 `/mic_result/<job_id>` 三组接口组成。前端发起录音后，后端负责创建录音任务、结束采集并返回识别结果，从而将语音输入纳入与文本输入一致的交互流程。与普通文本输入相比，语音输入还需要额外处理录音设备适配、异步任务调度、识别超时控制以及错误提示等问题，因此系统在接口层和任务层都进行了专门设计。

录音采集采用 `sounddevice` 与 `PyAudio` 双后端兼容策略。系统优先尝试通过 `sounddevice` 完成录音；若当前环境中该组件不可用或调用失败，则自动回退到 `PyAudio` 后端继续执行。这样的双后端设计提高了不同 Windows 环境下的适配性与可用性，避免单一录音组件失效时导致整条语音输入链路不可用。

### 代码清单 3-13 录音任务启动接口 `/mic_start` 的实现

```python
@app.route("/mic_start", methods=["POST"])
def mic_start():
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
```

代码清单 3-13 展示了录音任务启动接口 `/mic_start` 的实现。该接口首先检查当前环境下可用的录音后端，并在检测通过后创建后台采集线程。录音线程在独立执行流中持续读取麦克风输入，并在录音结束后把音频数据与设备信息写入共享结果结构，从而避免录音过程阻塞主交互线程。

### 代码清单 3-14 录音停止与异步识别接口 `/mic_stop` 的实现

```python
@app.route("/mic_stop", methods=["POST"])
def mic_stop():
    _mic_stop_event.set()
    job_id = uuid.uuid4().hex[:12]
    _set_mic_job(job_id, status="processing", text="", message="", started_at=time.time())
    _mic_debug(f"job={job_id} stop requested")

    def _worker() -> None:
        try:
            _mic_debug(f"job={job_id} worker started")
            wav_bytes, device_label = _finalize_mic_recording()
            if not wav_bytes:
                _set_mic_job(job_id, status="error", text="", message="没有采集到有效录音，请再试一次。", finished_at=time.time())
                return
            approx_seconds = _approx_wav_duration_seconds(wav_bytes)
            if approx_seconds < MIC_MIN_DURATION_SECONDS:
                _set_mic_job(job_id, status="error", text="", message="录音时间太短了，请稍微多说一点再试。", finished_at=time.time())
                return
            text = _transcribe_with_timeout(wav_bytes, MIC_TRANSCRIBE_TIMEOUT_SECONDS)
            if text:
                _set_mic_job(job_id, status="ok", text=text, message="", finished_at=time.time())
            else:
                _set_mic_job(job_id, status="error", text="", message="这次没有识别出清晰内容，你可以换一种说法再试。", finished_at=time.time())
        except Exception as e:
            message = str(e or "").strip()
            if _is_torch_runtime_error(message) or "本地语音识别组件初始化失败" in message:
                message = _local_speech_runtime_failure_message()
            elif not message:
                message = "本地语音识别失败，请重试。"
            _set_mic_job(job_id, status="error", text="", message=message, finished_at=time.time())

    threading.Thread(target=_worker, name=f"mic-stop-{job_id}", daemon=True).start()
    return jsonify({"status": "processing", "job_id": job_id})
```

代码清单 3-14 展示了录音停止与异步识别接口 `/mic_stop` 的实现。系统在停止录音后并不会同步等待识别完成，而是立即向前端返回 `job_id`，再由后台线程继续完成音频整理、时长校验与文本转写。这样的处理方式使前端界面能够保持流畅，并通过后续轮询方式获取状态变化。

### 代码清单 3-15 录音结果轮询接口与录音采集后端的实现

```python
@app.route("/mic_result/<job_id>", methods=["GET"])
def mic_result(job_id: str):
    job = _expire_stuck_mic_job(job_id)
    if job is None:
        return jsonify({"status": "error", "message": "没有找到这次录音任务，请重新录音。"}), 404
    return jsonify(job)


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

    raise RuntimeError(f"sounddevice 录音失败: {last_error}")
```

代码清单 3-15 展示了录音结果轮询接口与录音采集后端的实现。前端通过轮询接口获取 `processing`、`ok` 或 `error` 等任务状态，而底层录音函数则分别封装不同后端的驱动差异，使接口层只需关注统一的任务生命周期管理。最终，语音输入链路通过“开始录音 - 停止录音 - 异步识别 - 轮询取回结果”的闭环流程，与文本输入一起构成统一的用户请求入口。

### 3.2.3 语音播报

语音播报链路通过 `TTSBridge` 将前端播报请求转发到本地桌面 TTS 引擎。系统同时集成了 Edge TTS 和 Style-Bert-VITS2 两类播报方案：前者负责本地文本转语音合成与播放，后者则通过本地 HTTP 语音服务提供另一种可切换的播报能力。两类引擎统一由桌面层的 `create_desktop_tts_engine()` 进行选择和调度，从而保证前端调用入口的一致性。

在工程实现上，桌面端并不直接在界面层调用底层语音合成代码，而是先通过 `create_desktop_tts_engine()` 根据配置选择播报提供者。当选择 Edge TTS 时，桌面层通过适配器对象将界面交互层与底层 `EdgeTTSEngine` 对接；当选择 Style-Bert-VITS2 时，则由 `StyleBertVITS2Engine` 负责构造本地 HTTP 请求并获取语音数据。这种分层方式既保证了统一接口，也为后续替换或扩展新的语音后端预留了空间。

### 代码清单 3-16 Edge TTS 本地语音播报引擎的实现

```python
class EdgeTTSEngine:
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
            finally:
                self._emit_state("idle")
                with self._condition:
                    if self._current_stop_event is stop_event:
                        self._current_stop_event = None

    def _synthesize(
        self,
        text: str,
        lang: str,
        rate: float,
        pitch: float,
        voice: str | None,
    ) -> Path:
        import edge_tts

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
```

代码清单 3-16 展示了 Edge TTS 本地语音播报引擎的实现。该引擎围绕“文本清洗 - 异步调度 - 语音合成 - 本地播放 - 状态回调”这一主链组织逻辑，使模型回复能够以非阻塞方式转换为本地语音输出，并在播报过程中同步维护当前状态与口型联动信号。

### 代码清单 3-17 Style-Bert-VITS2 HTTP 语音合成调用逻辑的实现

```python
class StyleBertVITS2Engine(DesktopTTSEngine):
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
```

代码清单 3-17 展示了 Style-Bert-VITS2 的 HTTP 调用逻辑。系统通过构造文本、说话人、语言、风格及辅助信息等参数，并请求本地语音服务端点，形成另一条可切换的语音合成链路。与 Edge TTS 一样，该能力同样被封装在统一的桌面播报接口之下，因此前端无需关心底层实际采用的是哪一种语音后端。

本节围绕用户交互层的实现过程，说明了桌面宿主、前后端桥接、语音输入和语音播报四部分如何协同工作。通过 `DesktopController`、`QWebChannel`、录音识别接口以及本地 TTS 引擎的配合，系统不仅能够完成文本对话，还能够在桌面环境中实现录音、播报和交互控制，从而形成较为完整的人机交互入口。

## 3.3 服务接口层

服务接口层负责将前端请求标准化为后端动作，是用户交互层与内部调度逻辑之间的直接连接层。从工程实践角度看，这一层的重点不在于接口数量多少，而在于职责划分是否清晰、请求结构是否统一、错误处理是否可控。系统在这一层中将对话入口、记忆管理和安全控制等能力拆分为若干本地 HTTP 接口，使前端页面无需直接依赖底层 Python 模块，而是通过稳定的服务边界访问系统能力，从而增强整体结构的可维护性与可扩展性。

### 3.3.1 对话主入口

对话主入口是 `POST /chat_stream`，用于统一处理文本与图像输入。该接口在接收到请求后，首先通过 `_json_body()` 完成请求体解析，再依次执行情绪标签注入和 `security_check()` 输入安全检查，最后进入 `chat_stream()` 生成流式回复。也就是说，前端发起的一次对话请求并不会直接进入模型推理阶段，而是先经过接口层完成标准化、预处理和风控判定，再交由后续调度逻辑继续执行。

### 代码清单 3-18 流式对话接口 `/chat_stream` 的实现

```python
@app.route("/chat_stream", methods=["POST"])
def chat_stream_route():
    data       = _json_body()
    message    = inject_emotion_tag(data.get("message", ""), BASE)
    image_b64  = data.get("image_b64")
    image_mime = data.get("image_mime")

    passed, reason = security_check(message)
    if not passed:
        return _sse_done(f"⚠️ 安全拦截：{reason}")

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
```

代码清单 3-18 展示了流式对话接口 `/chat_stream` 的完整实现。该接口不仅承担输入接收与安全校验职责，还通过 `stream_with_context()` 和 `text/event-stream` 响应头将后端执行过程持续推送给前端，从而构成系统对话能力的统一流式服务入口。

### 3.3.2 记忆管理接口

记忆管理接口组包括 `GET /memory/list`、`POST /memory/delete` 和 `POST /memory/clear`。其中，`/memory/list` 用于返回当前长期记忆条目列表，`/memory/delete` 用于按 ID 删除指定记忆，`/memory/clear` 用于清空全部长期记忆。需要说明的是，记忆“管理”和记忆“检索”在系统中被有意拆分：前者面向前端可视化操作，因此以 HTTP 接口形式暴露；后者属于模型在对话过程中的内部能力，因此未单独开放为外部接口，而是由调度层直接调用 `memory_search()` 完成。

### 代码清单 3-19 长期记忆管理接口组的实现

```python
@app.route("/memory/list", methods=["GET"])
def memory_list():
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
        return jsonify({"status": "ok", "deleted": deleted_count, "message": f"✅ 已删除 {deleted_count} 条记忆"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})


@app.route("/memory/clear", methods=["POST"])
def memory_clear():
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
```

代码清单 3-19 展示了长期记忆管理接口组的实现。系统通过列表、删除和清空等操作，为前端提供对长期记忆数据的可视化管理能力，同时保持记忆检索路径与对话调度链路解耦，体现了接口层在能力边界划分上的清晰性。

### 3.3.3 安全控制接口

安全控制接口组至少包括 `GET /security/status` 和 `POST /security/reload`，分别用于查看当前安全模块状态和热更新安全配置。通过将安全状态查询和配置刷新封装为本地 HTTP 接口，系统将前端控制动作与底层安全模块实现解耦，使安全策略的查看与调整不必直接侵入业务逻辑代码。

### 代码清单 3-20 安全控制接口组的实现

```python
@app.route("/security/status", methods=["GET"])
def security_status():
    return jsonify(get_security_status())


@app.route("/security/reload", methods=["POST"])
def security_reload():
    ok = reload_security_config()
    return jsonify({"status": "ok" if ok else "fail", "message": "配置已热重载" if ok else "重载失败"})
```

代码清单 3-20 展示了安全控制接口组的实现。通过状态读取和配置刷新接口，系统能够在不重启服务的前提下检查并调整安全模块运行状态，这为本地智能体在持续运行场景下的维护和调试提供了便利。

本节说明了系统如何通过本地 HTTP 接口组织前端请求与后端能力之间的通信关系。对话主入口、记忆管理接口和安全控制接口共同构成了服务接口层的主体，使前端页面能够以统一方式访问系统能力，而无需直接依赖底层工具模块或安全实现细节，从而增强整体结构的清晰性、稳定性和可维护性。

## 3.4 模型调度层

模型调度层是整个系统最关键的一层，它决定一条用户输入究竟走“直接回复”“单工具调用”还是“多步任务执行”路径。从工程角度看，本层解决的不是单一函数调用问题，而是用户自然语言如何被解析为可执行动作序列的问题。系统在这一层中同时承担意图识别、任务拆解、链路状态维护和高风险确认等职责，因此它实际上是连接模型生成能力与工具执行能力的核心中枢。

### 3.4.1 意图分流

意图分流由 `_local_intent_resolution()` 函数完成。该函数优先采用本地规则识别高频且边界清晰的用户意图，例如记忆保存、记忆查询、联网搜索、天气或餐饮查询、文件创建以及路线规划等。如果输入能够被明确命中，则系统直接返回标准化的工具调用描述或提示性回复，而不必再进入更高成本的自由生成判断流程。这种“先规则、后生成”的分流策略有助于提高响应稳定性，并降低模型误判带来的执行偏差。

### 代码清单 3-21 本地意图分流函数 `_local_intent_resolution()` 的实现

```python
def _local_intent_resolution(user_input: str) -> dict | None:
    text = _normalize_user_text(user_input)
    if not text:
        return None

    memory_query = _extract_memory_query(text)
    if memory_query:
        return {
            "kind": "tool",
            "name": "memory_search",
            "args": {"query": memory_query, "top_k": 3},
            "route_kind": "memory_query",
        }

    memory_save_request = _extract_memory_save_request(text)
    if memory_save_request:
        return {
            "kind": "tool",
            "name": "memory_save",
            "args": {
                "content": memory_save_request["content"],
                "title": memory_save_request["title"],
                "importance": 5,
                "tags": ["user_info"],
            },
            "route_kind": "memory_save",
        }

    web_query = _extract_web_search_query(text)
    if web_query:
        return {
            "kind": "tool",
            "name": "web_search",
            "args": {"query": web_query},
            "route_kind": "web_search",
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

    destination = _extract_route_destination(text)
    if destination and (_ROUTE_QUERY_RE.search(text) or any(token in text for token in ("我想去", "我要去", "导航到", "导航去"))):
        origin, _ = _extract_route_pair(text)
        mode = _detect_route_mode(text)
        if not origin:
            return {"kind": "reply", "route_kind": "route", "reply": _build_route_followup_reply(destination, mode)}
        return {
            "kind": "tool",
            "name": "amap_route_plan",
            "args": {"origin": origin, "destination": destination, "mode": mode},
            "route_kind": "route",
        }

    return None
```

代码清单 3-21 展示了本地意图分流函数 `_local_intent_resolution()` 的实现。系统优先通过规则识别高频明确意图，并将其直接转换为工具调用请求或提示性回复，从而把一部分常见任务在本地快速收敛到稳定执行路径上。

### 3.4.2 多步任务规划

多步任务规划由 `_final_plan_tool_chain()` 函数完成。该函数负责将用户的自然语言复合指令拆解为多个可执行步骤，每个步骤不仅包含工具名称和参数，还显式记录步骤片段、路由类型以及前后步骤之间的结果传递关系。例如，用户可能在一条指令中同时表达“检索记忆、整理成文档、再发给微信联系人”等多重目标，系统需要先把这类复合表达拆成顺序明确的工具链，再交由执行阶段逐步推进。通过显式赋值方式将最终稳定版本规划器设为默认实现，也体现了调度逻辑在多轮迭代后的固化过程。

### 代码清单 3-22 多步任务规划函数绑定与最终版本固化的实现

```python
def _final_plan_tool_chain(text: str) -> list[dict]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []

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

    steps: list[dict] = []
    memory_query = _extract_memory_query(cleaned)
    contact = _final_extract_wechat_contact(cleaned)
    wants_document = _final_should_format_document(cleaned)

    if memory_query:
        steps.append({
            "kind": "tool",
            "name": "memory_search",
            "args": {"query": memory_query, "top_k": 3},
            "route_kind": "memory_query",
            "segment": cleaned,
        })
        if wants_document:
            steps.append({
                "kind": "tool",
                "name": "write_file",
                "args": {"file_path": os.path.join(r"C:\Users\33059\Desktop", "桌面文档.txt"), "content": ""},
                "route_kind": "file",
                "segment": cleaned,
                "source_step": "memory_search",
            })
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

    if contact and steps:
        if not any(step.get("name") == "wechat_open_contact" for step in steps):
            steps.append({
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": contact},
                "route_kind": "wechat",
                "segment": cleaned,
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
```

代码清单 3-22 展示了多步任务规划函数绑定与最终版本固化的实现。可以看到，系统并不是简单返回一个工具名，而是构造出带有 `segment`、`source_step` 和 `route_kind` 等信息的步骤描述结构，为后续链路执行和结果传递提供了必要基础。

### 代码清单 3-23 复合指令分段函数 `_final_split_chain_segments()` 的实现

```python
def _final_split_chain_segments(text: str) -> list[str]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []
    pieces = re.split(r"\s*(?:，再|,再|然后|接着|随后|之后|并且|同时|顺便|最后|再)\s*", cleaned)
    return [piece.strip(" ，。!?！？；;:：") for piece in pieces if piece.strip(" ，。!?！？；;:：")]
```

代码清单 3-23 展示了复合指令分段函数 `_final_split_chain_segments()` 的实现。该函数通过识别“再、然后、随后、最后”等连接结构，将一条自然语言复合指令拆分为多个子片段，是多步规划得以稳定执行的前置基础。

### 3.4.3 链路执行

当检测到存在多步链路时，`chat_stream()` 不再直接返回普通文本回复，而是进入逐步执行循环：系统依次取出每个步骤，通过 `_run_tool_step()` 调用对应工具，然后将执行结果写入 `chain_state` 供后续步骤消费，并把中间输出持续记录在 `step_outputs` 中。也就是说，链路执行阶段并非简单地“顺序调几个函数”，而是围绕状态上下文、步骤依赖和中间结果复用来组织整条任务链。

### 代码清单 3-24 多步任务执行状态维护机制的实现

```python
tool_chain = _plan_tool_chain(tagged_user_input)
if tool_chain and len(tool_chain) > 1:
    conversation_history.append({"role": "user", "content": tagged_user_input})
    yield json.dumps({"type": "thinking"}, ensure_ascii=False)
    chain_results = []
    chain_state: dict = {"memory": {}, "step_outputs": {}}
    for index, step in enumerate(tool_chain):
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
                "remaining_steps": tool_chain[index:],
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
```

代码清单 3-24 展示了多步任务执行状态维护机制。系统通过 `chain_state` 和 `step_outputs` 保存步骤结果、文档内容和记忆上下文等信息，使后续步骤能够安全消费前序输出，并保证整条任务链具备可恢复、可解释的执行状态。

### 3.4.4 高风险确认

高风险确认由 `_maybe_prepare_high_risk_action()` 函数完成。该函数用于拦截文件写入、微信预填、命令执行等具有外部副作用的操作，在真正执行前先生成预览内容并暂停任务链，待用户确认后再继续向下执行。这样做的目的不是单纯“多加一步确认”，而是在保证可用性的同时把高风险动作从自动执行链中显式隔离出来，以降低误操作风险。

### 代码清单 3-25 高风险操作预览函数 `_maybe_prepare_high_risk_action()` 的实现

```python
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
    if fn_name == "run_command":
        preview_text = f"即将执行系统命令：\n{str(fn_args.get('command', '')).strip()}"
        token = _create_pending_action("run_command", fn_name, fn_args, preview_text)
        return token, preview_text
    return None
```

代码清单 3-25 展示了高风险操作预览函数 `_maybe_prepare_high_risk_action()` 的实现。系统在文件写入、微信消息预填以及命令执行等操作真正落地前先生成预览内容，并将当前链路状态暂存起来，以便后续确认或取消。

### 代码清单 3-26 确认后续执行函数 `_continue_resumable_chain()` 的实现

```python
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

    _clear_resumable_chain()
    reply = "\n".join(chain_results)
    conversation_history.append({"role": "assistant", "content": reply})
    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
```

代码清单 3-26 展示了确认后续执行函数 `_continue_resumable_chain()` 的实现。用户确认后，系统会从中断位置恢复未完成任务链，而不是重新规划整条任务，从而保证高风险确认机制能够自然嵌入多步执行流程之中。

本节重点分析了模型调度层在系统中的核心作用。通过意图分流、多步任务规划、链路状态维护和高风险确认机制，系统能够根据用户输入在“直接回复”“单工具调用”和“多步任务执行”之间完成合理切换，并将自然语言任务稳定转化为有边界、可控制、可恢复的执行链路。这种调度能力也是本地智能体区别于普通聊天程序的关键所在。

## 3.5 工具执行层

工具执行层承担真正的外部动作执行，是整个系统工程实践价值体现最直接的一层。若说模型调度层解决的是“该做什么”，那么工具执行层解决的就是“具体怎么做”。该层并不是单一的大型执行函数，而是由长期记忆、微信自动化、文件处理、联网搜索和地图路线等多个独立工具模块共同组成，每个工具只负责完成边界清晰的动作，复杂任务则通过调度层将这些工具串联起来。

### 3.5.1 长期记忆工具

长期记忆工具以 `memory_save()`、`memory_search()`、`memory_inject_context()` 和 `memory_compact_session()` 为核心，分别对应记忆写入、记忆检索、对话前上下文注入以及长会话压缩回写四类能力。通过这组工具，系统不再局限于单轮问答，而是能够在多轮交互过程中逐步积累并复用与用户相关的长期信息。

### 代码清单 3-27 长期记忆写入函数 `memory_save()` 的实现

```python
def memory_save(
    content: str,
    importance: int = 5,
    tags: list = None,
    title: str = "",
) -> str:
    if not content.strip():
        return "❌ 内容不能为空"

    importance = max(1, min(10, int(importance)))
    tags = tags or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]

    mem_id = str(uuid.uuid4())[:8]
    timestamp = datetime.now().timestamp()
    chunks = _chunk_text(content)

    if not title:
        first_line = content.strip().splitlines()[0]
        title = first_line[:30].strip()

    record = {
        "id": mem_id,
        "title": title,
        "content": content.strip(),
        "chunks": chunks,
        "timestamp": timestamp,
        "importance": importance,
        "tags": tags,
        "time_str": datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M"),
    }

    with _lock:
        with _get_db() as conn:
            conn.execute(
                "INSERT INTO memories(id, content, timestamp, importance, tags, chunks_json) VALUES (?,?,?,?,?,?)",
                (mem_id, content.strip(), timestamp, importance, json.dumps(tags, ensure_ascii=False), json.dumps(chunks, ensure_ascii=False))
            )
        _save_record_to_jsonl(record)

    tag_str = " ".join(f"#{t}" for t in tags) if tags else "无标签"
    return (f"✅ 记忆已保存\n"
            f"   ID: {mem_id}\n"
            f"   标题: {title}\n"
            f"   重要度: {'★' * importance}{'☆' * (10-importance)} ({importance}/10)\n"
            f"   标签: {tag_str}\n"
            f"   分块数: {len(chunks)}")
```

代码清单 3-27 展示了长期记忆写入函数 `memory_save()` 的实现。函数会对输入内容、重要度和标签进行规范化处理，并将结果组织为结构化记录后同步写入 JSONL 与 SQLite 两类存储，是长期记忆生命周期的写入入口。

### 代码清单 3-28 长期记忆混合检索函数 `memory_search()` 的实现

```python
def memory_search(query: str, top_k: int = 3) -> str:
    if not query.strip():
        return "（查询词为空）"

    records = _load_jsonl()
    if not records:
        return "（记忆库为空）"

    now_ts = datetime.now().timestamp()
    query_tokens = _tokenize(query)
    fts_scores: dict[str, float] = {}
    try:
        with _get_db() as conn:
            rows = conn.execute(
                "SELECT id, rank FROM memory_fts WHERE memory_fts MATCH ? ORDER BY rank LIMIT 20",
                (query,)
            ).fetchall()
            if rows:
                max_neg = max(abs(r["rank"]) for r in rows) or 1
                for r in rows:
                    fts_scores[r["id"]] = abs(r["rank"]) / max_neg
    except Exception:
        pass

    all_token_lists = [_tokenize(r["content"]) for r in records]
    df: dict[str, int] = {}
    for toks in all_token_lists:
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    total_docs = len(records)

    query_vec = _tfidf_vector(query_tokens, df, total_docs)
    sem_scores: dict[str, float] = {}
    max_sem = 0.0
    for i, rec in enumerate(records):
        doc_vec = _tfidf_vector(all_token_lists[i], df, total_docs)
        sim = _cosine_sim(query_vec, doc_vec)
        sem_scores[rec["id"]] = sim
        if sim > max_sem:
            max_sem = sim
    if max_sem > 0:
        sem_scores = {k: v / max_sem for k, v in sem_scores.items()}

    time_scores: dict[str, float] = {}
    HALF_LIFE_DAYS = 30.0
    for rec in records:
        age_days = (now_ts - rec.get("timestamp", now_ts)) / 86400
        time_scores[rec["id"]] = math.exp(-age_days / HALF_LIFE_DAYS)

    W_FTS, W_SEM, W_TIME, W_IMP = 0.40, 0.35, 0.15, 0.10
    combined: list[tuple[float, dict]] = []
    for rec in records:
        rid = rec["id"]
        score = (
            W_FTS * fts_scores.get(rid, 0.0) +
            W_SEM * sem_scores.get(rid, 0.0) +
            W_TIME * time_scores.get(rid, 0.0) +
            W_IMP * (rec.get("importance", 5) / 10.0)
        )
        if score > 0.01:
            combined.append((score, rec))

    combined.sort(key=lambda x: x[0], reverse=True)
    top = combined[:top_k]
    if not top:
        return "（未找到相关记忆，可能记忆库为空或与查询无关）"

    lines = [f"🔍 记忆检索：找到 {len(combined)} 条相关，展示前 {len(top)} 条\n"]
    for rank, (score, rec) in enumerate(top, 1):
        tags_str = " ".join(f"#{t}" for t in rec.get("tags", [])) or "无"
        snippet = rec["content"][:180].replace("\n", " ")
        if len(rec["content"]) > 180:
            snippet += "…"
        lines.append(
            f"[{rank}] 📌 {rec.get('title', rec['id'])}\n"
            f"     ID: {rec['id']}  相关度: {score:.3f}  重要度: {rec.get('importance',5)}/10\n"
            f"     时间: {rec.get('time_str','?')}  标签: {tags_str}\n"
            f"     摘要: {snippet}\n"
        )
    return "\n".join(lines)
```

代码清单 3-28 展示了长期记忆混合检索函数 `memory_search()` 的实现。系统在该函数中融合 FTS 全文检索、TF-IDF 语义相似度、时间衰减和重要度加权等多种因素，以提高记忆检索的相关性与稳定性。

### 代码清单 3-29 长期记忆自动注入函数 `memory_inject_context()` 的实现

```python
def memory_inject_context(user_input: str, top_k: int = 3) -> str:
    records = _load_jsonl()
    if not records:
        return ""

    now_ts = datetime.now().timestamp()
    query_tokens = _tokenize(user_input)
    if not query_tokens:
        return ""

    all_token_lists = [_tokenize(r["content"]) for r in records]
    df: dict[str, int] = {}
    for toks in all_token_lists:
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    total_docs = len(records)
    query_vec = _tfidf_vector(query_tokens, df, total_docs)

    HALF_LIFE_DAYS = 30.0
    scored = []
    for i, rec in enumerate(records):
        doc_vec = _tfidf_vector(all_token_lists[i], df, total_docs)
        sem = _cosine_sim(query_vec, doc_vec)
        age_days = (now_ts - rec.get("timestamp", now_ts)) / 86400
        time_dec = math.exp(-age_days / HALF_LIFE_DAYS)
        imp_norm = rec.get("importance", 5) / 10.0
        score = 0.55 * sem + 0.25 * time_dec + 0.20 * imp_norm
        if score > 0.05:
            scored.append((score, rec))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:top_k]
    if not top:
        return ""

    lines = ["【相关历史记忆（自动注入，供参考）】"]
    for _, rec in top:
        snippet = rec["content"][:300].replace("\n", " ")
        if len(rec["content"]) > 300:
            snippet += "…"
        lines.append(f"- [{rec.get('time_str','?')}] {snippet}")
    lines.append("【记忆注入结束】")
    return "\n".join(lines)
```

代码清单 3-29 展示了长期记忆自动注入函数 `memory_inject_context()` 的实现。系统会在每轮对话前自动挑选与当前输入最相关的历史记忆，并将其组织为可注入上下文的文本片段，以增强模型回复的连续性与个性化程度。

### 代码清单 3-30 会话压缩写入函数 `memory_compact_session()` 的实现

```python
def memory_compact_session(history: list[dict], threshold: int = 20) -> bool:
    turns = [m for m in history if m.get("role") in ("user", "assistant")]
    if len(turns) < threshold:
        return False

    old_turns = turns[:-threshold]
    if not old_turns:
        return False

    session_text_parts = []
    for m in old_turns:
        role = "用户" if m["role"] == "user" else "助手"
        content = m.get("content", "")
        if isinstance(content, list):
            content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
        if content.strip():
            session_text_parts.append(f"{role}：{content.strip()}")

    if not session_text_parts:
        return False

    session_text = "\n".join(session_text_parts)
    user_statements = [line for line in session_text.splitlines() if line.startswith("用户：") and len(line) > 5]
    if not user_statements:
        return False

    summary = "\n".join(user_statements[:10])
    memory_save(
        content=f"[Session压缩记录]\n{summary}",
        importance=4,
        tags=["session", "auto_compact"],
        title=f"Session压缩_{datetime.now().strftime('%m%d_%H%M')}",
    )
    return True
```

代码清单 3-30 展示了会话压缩写入函数 `memory_compact_session()` 的实现。该函数在会话过长时提取旧轮次中的关键信息写回长期记忆，从而缓解上下文窗口持续膨胀所带来的成本与性能问题。

### 3.5.2 微信自动化工具

微信自动化工具以 `_get_wechat_win()`、`_open_contact_by_search()`、`_focus_message_box()`、`wechat_open_contact()` 和 `wechat_fill_message()` 为主链。其执行逻辑是：先通过窗口标题和进程信息定位微信窗口，再通过搜索框输入联系人名称并进入会话，最后聚焦消息输入框并粘贴消息文本但不自动发送。需要强调的是，这一能力并非简单模拟点击，而是围绕窗口激活、前台确认、联系人定位、调试目录记录等一整套稳定化措施构建起来的桌面自动化链路。

### 代码清单 3-31 微信窗口定位函数 `_get_wechat_win()` 的实现

```python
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
            attempts.append({"attempt": attempt + 1, "count": len(wins)})
            if wins:
                return max(wins, key=_window_area)
        if attempt == 0:
            try:
                subprocess.Popen("start weixin://", shell=True)
            except Exception:
                pass
        time.sleep(1.0)
    return None
```

代码清单 3-31 展示了微信窗口定位函数 `_get_wechat_win()` 的实现。系统通过枚举窗口、筛选进程和标题信息来查找当前可操作的微信主窗口，并在必要时尝试主动唤起微信，为后续自动化步骤提供可操作的桌面上下文。

### 代码清单 3-32 微信联系人打开函数 `wechat_open_contact()` 的实现

```python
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
    pyautogui.click(rx, ry)
    time.sleep(0.2)
    pyautogui.doubleClick(rx, ry, interval=0.12)
    time.sleep(0.8)
    pyautogui.press("enter")
    time.sleep(0.6)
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
        win = _get_wechat_win()
        if not win:
            return {"ok": False, "raw_text": "FAIL: 找不到微信窗口，请先手动打开微信", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}
        _activate_wechat_window(win)
        if not _ensure_foreground_is_wechat(win):
            return {"ok": False, "raw_text": f"FAIL: 微信窗口没有成功切到前台。诊断目录：{_get_debug_dir()}", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}

        opened = _open_contact_by_search(pyautogui, pyperclip, win, contact)
        if opened:
            return {"ok": True, "raw_text": f"OK: 已打开联系人「{contact}」聊天窗口。", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}
        return {"ok": False, "raw_text": f"FAIL: 搜索到了联系人，但仍未能确认聊天状态。诊断目录：{_get_debug_dir()}", "structured_data": {"contact": contact, "debug_dir": _get_debug_dir()}}
    except Exception as exc:
        return {"ok": False, "raw_text": f"FAIL:{exc}", "structured_data": {"contact": str(contact or ""), "debug_dir": _get_debug_dir()}}
```

代码清单 3-32 展示了微信联系人打开函数 `wechat_open_contact()` 的实现。该函数依次完成窗口激活、前台校验、联系人搜索和会话进入，并在失败时返回诊断目录等调试信息，是整条微信自动化链路的起点。

### 代码清单 3-33 微信消息预填函数 `wechat_fill_message()` 的实现

```python
def _focus_message_box(pyautogui, win) -> None:
    _dismiss_search_mode(pyautogui, win)
    points = _message_box_points(win)
    for mx, my in points:
        pyautogui.click(mx, my)
        time.sleep(0.12)
        pyautogui.doubleClick(mx, my, interval=0.12)
        time.sleep(0.18)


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

        _focus_message_box(pyautogui, win)
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.12)
        pyautogui.press("backspace")
        time.sleep(0.12)
        _copy_and_paste(pyautogui, pyperclip, str(message or ""))
        LAST_FILLED_MESSAGE = str(message or "")
        return {"ok": True, "raw_text": f"OK: 消息已填入微信输入框，未自动发送。诊断目录：{_get_debug_dir()}", "structured_data": {"message": LAST_FILLED_MESSAGE, "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
    except Exception as exc:
        return {"ok": False, "raw_text": f"FAIL:{exc}", "structured_data": {"message": str(message or ""), "contact": LAST_TARGET_CONTACT, "debug_dir": _get_debug_dir()}}
```

代码清单 3-33 展示了微信消息预填函数 `wechat_fill_message()` 的实现。系统在确认已进入聊天会话后聚焦输入框并粘贴消息内容，但不会自动发送，从而把“填写内容”和“最终发出”两类动作明确区分开来。

### 3.5.3 文件工具

文件工具实现了 `read_file()`、`write_file()` 和 `list_files()` 三个基本功能。`read_file()` 负责按 UTF-8 编码读取文本内容；`write_file()` 负责文本写入，并在目标目录不存在时自动创建目录；`list_files()` 负责列出指定目录下的文件与目录项。可以看出，文件工具本身保持轻量实现，而覆盖风险、预览确认与用户授权等控制逻辑则由上层调度器统一处理，这体现了“底层工具简单、上层策略集中”的工程分层思路。

### 代码清单 3-34 文件写入函数 `write_file()` 的实现

```python
def write_file(file_path: str, content: str):
    try:
        dir_name = os.path.dirname(file_path)
        if dir_name:
            os.makedirs(dir_name, exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)
        return {
            "ok": True,
            "raw_text": f"Success: File '{file_path}' written.",
            "structured_data": {"file_path": file_path, "content": content},
        }
    except Exception as e:
        return {
            "ok": False,
            "raw_text": f"Error: {str(e)}",
            "structured_data": {"file_path": file_path, "content": content},
        }
```

代码清单 3-34 展示了文件写入函数 `write_file()` 的实现。函数仅负责创建目标目录并写入文本内容，不直接承担风险判断或二次确认职责，因此职责边界较为清晰。

### 代码清单 3-35 文件读取函数 `read_file()` 的实现

```python
def read_file(file_path: str):
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
        return {
            "ok": True,
            "raw_text": content,
            "structured_data": {"file_path": file_path, "content": content},
        }
    except Exception as e:
        return {
            "ok": False,
            "raw_text": f"Error: {str(e)}",
            "structured_data": {"file_path": file_path, "content": ""},
        }
```

代码清单 3-35 展示了文件读取函数 `read_file()` 的实现。函数按 UTF-8 编码读取文本文件内容，并将结果封装为统一返回结构，使其能够无缝接入调度层的工具调用框架。

### 3.5.4 联网搜索工具

联网搜索工具由 `web_search()`、`_search_results()` 和 `_open_visible_search_page()` 组成。`_search_results()` 负责构造搜索请求与抓取结果，`web_search()` 负责组织搜索结果输出并尝试读取部分网页正文；若自动抓取失败，则系统会调用 `_open_visible_search_page()` 打开浏览器搜索页作为兜底方案。这样的设计既保留了程序自动整理信息的能力，也保留了人工接管通道。

### 代码清单 3-36 联网搜索主函数 `web_search()` 的实现

```python
def web_search(query: str) -> str:
    try:
        results = _search_results(query, max_results=5)
        if not results:
            browser_fallback = _open_visible_search_page(query)
            return f"未能直接抓取到「{query}」的搜索结果。\n{browser_fallback}"

        lines = [f"搜索关键词：{query}", "搜索结果："]
        fetched = 0
        for idx, item in enumerate(results, start=1):
            title = item.get("title") or "无标题"
            url = item.get("url") or ""
            snippet = item.get("snippet") or ""
            lines.append(f"{idx}. {title}")
            if url:
                lines.append(f"   链接：{url}")
            if snippet:
                lines.append(f"   摘要：{snippet}")

            if url and fetched < 2:
                try:
                    page_html, content_type = _fetch_url(url, timeout=10)
                    if "text/html" in content_type or "<html" in page_html[:500].lower():
                        page_text = _html_to_text(page_html, limit=520)
                        if page_text:
                            lines.append(f"   网页正文摘取：{page_text}")
                            fetched += 1
                except (HTTPError, URLError, TimeoutError, ValueError, UnicodeError):
                    lines.append("   网页正文摘取：该页面暂时无法直接读取，可能需要登录或被反爬限制。")
                except Exception as exc:
                    lines.append(f"   网页正文摘取：读取失败：{exc}")
        return "\n".join(lines)
    except Exception as exc:
        browser_fallback = _open_visible_search_page(query)
        return f"搜索出错: {exc}\n{browser_fallback}"
```

代码清单 3-36 展示了联网搜索主函数 `web_search()` 的实现。函数负责组织搜索结果、读取部分网页正文，并将联网信息整理为可直接返回给用户的文本；在正文读取失败时，也会给出相应的原因提示，而不是简单静默失败。

### 代码清单 3-37 可见搜索页兜底函数 `_open_visible_search_page()` 的实现

```python
def _open_visible_search_page(query: str) -> str:
    encoded = urllib.parse.quote_plus(str(query or "").strip())
    url = f"https://www.bing.com/search?q={encoded}"
    try:
        opened = webbrowser.open(url, new=2, autoraise=True)
        if opened:
            return f"已为你打开浏览器搜索结果页：{url}"
        return f"未能自动打开浏览器，但你可以手动访问：{url}"
    except Exception as exc:
        return f"浏览器搜索页打开失败：{exc}。可手动访问：{url}"
```

代码清单 3-37 展示了可见搜索页兜底函数 `_open_visible_search_page()` 的实现。系统在自动抓取失败时调用该函数打开浏览器搜索页，从而在“自动执行失败”的情况下依然保留可继续完成任务的人工接管通道。

### 3.5.5 地图工具

地图工具通过 `_resolve_location()` 和 `amap_route_plan()` 完成位置解析与路线规划。前者负责将地点别名、自然语言描述或经纬度表示统一解析为可用位置参数，后者负责调用地图服务并整理公交、步行和驾车等不同出行方式的路线结果。该模块体现了系统将自然语言位置描述转换为结构化外部服务参数的能力。

### 代码清单 3-38 路线规划函数 `amap_route_plan()` 的实现

```python
def _resolve_location(text: str, city: str = "") -> tuple[str, dict | None]:
    raw = _normalize_location_text(text)
    if _is_lnglat(raw):
        return raw, None
    geocode = _geocode_raw(raw, city)
    return str(geocode.get("location", "")).strip(), geocode


def amap_route_plan(origin: str, destination: str, mode: str = "transit", city: str = "") -> str:
    try:
        normalized_mode = str(mode or "transit").strip().lower()
        origin_label = _normalize_location_text(origin)
        destination_label = _normalize_location_text(destination)
        origin_location, origin_geo = _resolve_location(origin, city)
        destination_location, destination_geo = _resolve_location(destination, city)

        if normalized_mode == "walking":
            data = _amap_get("/v3/direction/walking", {"origin": origin_location, "destination": destination_location})
            route = data.get("route") or {}
            paths = route.get("paths") or []
            if not paths:
                raise RuntimeError("未获取到步行路线")
            path = paths[0]
            return "\n".join([
                "出行方式：步行",
                f"起点：{origin_label}",
                f"终点：{destination_label}",
                f"距离：{_format_distance(path.get('distance', ''))}",
                f"预计耗时：{_format_duration(path.get('duration', ''))}",
            ])

        if normalized_mode == "driving":
            data = _amap_get("/v3/direction/driving", {"origin": origin_location, "destination": destination_location, "extensions": "base"})
            route = data.get("route") or {}
            paths = route.get("paths") or []
            if not paths:
                raise RuntimeError("未获取到驾车路线")
            path = paths[0]
            lines = [
                "出行方式：驾车",
                f"起点：{origin_label}",
                f"终点：{destination_label}",
                f"距离：{_format_distance(path.get('distance', ''))}",
                f"预计耗时：{_format_duration(path.get('duration', ''))}",
            ]
            taxi_cost = route.get("taxi_cost")
            if taxi_cost not in (None, ""):
                lines.append(f"打车预估：约 {taxi_cost} 元")
            return "\n".join(lines)

        resolved_city = str(city or "").strip() or _best_city_value(origin_geo) or _best_city_value(destination_geo)
        if not resolved_city:
            raise RuntimeError("公交规划需要提供 city，或起终点能解析出城市。")

        data = _amap_get("/v3/direction/transit/integrated", {
            "origin": origin_location,
            "destination": destination_location,
            "city": resolved_city,
            "strategy": 0,
            "nightflag": 1,
        })
        route = data.get("route") or {}
        transits = route.get("transits") or []
        if not transits:
            raise RuntimeError("未获取到公交路线")
        transit = transits[0]
        return "\n".join([
            "出行方式：公交 / 地铁",
            f"起点：{origin_label}",
            f"终点：{destination_label}",
            f"城市：{resolved_city}",
            f"距离：{_format_distance(transit.get('distance', ''))}",
            f"预计耗时：{_format_duration(transit.get('duration', ''))}",
            f"预计费用：{transit.get('cost', '')} 元",
        ])
    except Exception as e:
        return f"高德路线规划失败：{str(e or '').strip()}"
```

代码清单 3-38 展示了路线规划函数 `amap_route_plan()` 的实现。系统通过地点解析、参数组装、模式分支处理和结果整理，完成自然语言路线查询到结构化路线输出的转换；在条件不满足或外部服务失败时，也会返回相对友好的错误信息。

本节从长期记忆、微信自动化、文件处理、联网搜索和地图路线五类工具出发，说明了系统如何将抽象任务真正转化为可执行动作。工具执行层的形成，使系统能力从纯文本生成扩展到本地数据管理、桌面自动化和外部信息获取，也使模型输出第一次真正具备了“落地执行”的工程意义，因此这一层构成了本项目工程实践价值最集中的部分。

## 3.6 安全与数据层

安全与数据层解决的是“系统能否安全、稳定、可持续运行”的问题，而不仅仅是补充若干异常处理逻辑。对于一个具备本地工具调用、文件写入、桌面自动化和长期记忆能力的智能体系统而言，如果缺少明确的安全过滤与数据持久化设计，即使功能上能够运行，也难以支撑长期使用。因此，本层一方面负责对输入与执行链路进行必要的安全控制，另一方面负责为长期记忆提供可检索、可追溯、可维护的数据基础。

### 3.6.1 安全过滤

安全部分的统一入口是 `security_check()`。该函数并不直接处理某一种单独风险，而是顺序组织总开关、请求限流、内容过滤和审计记录等多个环节。其内部首先调用 `_check_rate_limit()` 对时间窗口内的请求频率进行限制，以降低高频滥用风险；随后再调用 `_check_content()` 对输入长度、自定义拦截规则以及敏感内容模糊匹配结果进行统一判定。通过这一统一入口，系统将原本分散的安全判断逻辑集中收敛为单一服务边界。

### 代码清单 3-39 统一安全检查入口 `security_check()` 的实现

```python
def security_check(message: str, identifier: str = "default") -> tuple[bool, str]:
    if not _state["enabled"]:
        return True, ""

    if _state["rate_limit"]:
        passed, reason = _check_rate_limit(identifier)
        if not passed:
            _write_audit(identifier, False, "rate_limit", message)
            return False, reason

    if _state["content_filter"]:
        passed, reason = _check_content(message)
        if not passed:
            _write_audit(identifier, False, "content_filter|" + reason, message)
            return False, reason

    _write_audit(identifier, True, "ok", message)
    return True, ""
```

代码清单 3-39 展示了统一安全检查入口 `security_check()` 的实现。函数按顺序组织总开关、频率限制、内容过滤与审计写入，是安全层向上提供服务的统一接口，也是对话主入口和其他执行链路接入安全策略的关键节点。

### 代码清单 3-40 请求频率限制函数 `_check_rate_limit()` 的实现

```python
def _check_rate_limit(identifier: str) -> tuple[bool, str]:
    now = time.time()
    with _lock:
        timestamps = _rate_buckets[identifier]
        _rate_buckets[identifier] = [t for t in timestamps if now - t < _RL_WINDOW]
        if len(_rate_buckets[identifier]) >= _RL_MAX:
            return False, f"请求过于频繁，每 {_RL_WINDOW} 秒最多 {_RL_MAX} 次，请稍后再试。"
        _rate_buckets[identifier].append(now)
    return True, ""
```

代码清单 3-40 展示了请求频率限制函数 `_check_rate_limit()` 的实现。系统基于时间窗口维护请求时间戳桶，并在窗口内请求次数超过阈值时直接返回拦截结果，用于降低高频滥用和异常刷接口风险。

### 代码清单 3-41 输入内容过滤函数 `_check_content()` 的实现

```python
def _check_content(message: str) -> tuple[bool, str]:
    if len(message) > _CF_MAX_LEN:
        return False, f"输入过长（最多 {_CF_MAX_LEN} 字），请精简后重试。"

    msg_lower = message.lower()
    for pattern in _CF_PATTERNS:
        if pattern.lower() in msg_lower:
            return False, "消息包含不允许的内容，请求已拦截。"

    passed, reason = _fuzzy_match(message)
    if not passed:
        return False, reason
    return True, ""
```

代码清单 3-41 展示了输入内容过滤函数 `_check_content()` 的实现。该函数统一处理输入长度限制、自定义拦截规则以及敏感内容匹配结果，是内容级风险控制的直接入口。

### 代码清单 3-42 多层敏感匹配函数 `_fuzzy_match()` 的实现

```python
def _fuzzy_match(message: str) -> tuple[bool, str]:
    msg_lower = message.lower()
    msg_norm = _normalize(message)

    for kw in _CN_KEYWORDS:
        if kw in message:
            return False, f"安全拦截：消息包含敏感词「{kw}」"
    for kw in _EN_KEYWORDS:
        if kw in msg_lower:
            return False, f"安全拦截：消息包含敏感词「{kw}」"

    norm_cn = {normalize_kw(kw): kw for kw in _CN_KEYWORDS}
    for norm_kw, original in norm_cn.items():
        if len(norm_kw) >= 2 and norm_kw in msg_norm:
            if original not in message:
                return False, f"安全拦截：检测到变体敏感词（疑似「{original}」）"

    norm_en = {normalize_kw(kw): kw for kw in _EN_KEYWORDS}
    for norm_kw, original in norm_en.items():
        if len(norm_kw) >= 3 and norm_kw in msg_norm:
            if original not in msg_lower:
                return False, f"安全拦截：检测到变体敏感词（疑似「{original}」）"

    latin_runs = _extract_latin_runs(message)
    for run in latin_runs:
        if run in _PINYIN_KEYWORDS:
            pinyin_to_word = _build_pinyin_word_map()
            word = pinyin_to_word.get(run, run)
            return False, f"安全拦截：检测到拼音敏感词「{run}」（对应「{word}」）"

    return True, ""
```

代码清单 3-42 展示了多层敏感匹配函数 `_fuzzy_match()` 的实现。系统通过原词命中、标准化变体匹配、拼音识别和替代写法检测等多层策略提高敏感输入识别能力，使过滤逻辑不局限于最直接的关键词拦截。

无论请求最终被放行还是拦截，检查结果都会通过审计写入函数追加到本地审计日志文件中，用于后续追踪安全拦截情况、分析访问行为并支持问题排查。

### 3.6.2 数据存储

数据部分的核心是长期记忆的双存储架构。系统同时使用 JSONL 和 SQLite FTS5 两套存储机制：其中，JSONL 负责保留顺序化、可追溯的原始记忆记录，便于后续导出、检查和重建；SQLite FTS5 负责提供高效全文检索能力，以支持对大量历史记忆的快速查询。通过“原始记录 + 检索索引”并存的方式，系统在可读性、可维护性和检索效率之间取得了较好的平衡。

在实现层面，`_get_db()` 与 `_init_db()` 负责数据库连接管理和初始化，`memory_save()` 在写入时会同时更新 JSONL 文件和 SQLite 索引，并通过文本分块策略提升长文本场景下的检索粒度。

### 代码清单 3-43 长期记忆数据库初始化函数 `_init_db()` 的实现

```python
def _init_db():
    with _get_db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS memories (
                id          TEXT PRIMARY KEY,
                content     TEXT NOT NULL,
                timestamp   REAL NOT NULL,
                importance  INTEGER DEFAULT 5,
                tags        TEXT DEFAULT '[]',
                chunks_json TEXT DEFAULT '[]'
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts
            USING fts5(
                id UNINDEXED,
                content,
                tags,
                content='memories',
                content_rowid='rowid',
                tokenize='unicode61'
            );
        """)
```

代码清单 3-43 展示了长期记忆数据库初始化函数 `_init_db()` 的实现。函数负责建立 `memories` 主表与 `memory_fts` 全文索引结构，为后续长期记忆的写入、检索和增量维护提供底层支撑。

### 代码清单 3-44 长期记忆 JSONL 持久化逻辑的实现

```python
record = {
    "id": mem_id,
    "title": title,
    "content": content.strip(),
    "chunks": chunks,
    "timestamp": timestamp,
    "importance": importance,
    "tags": tags,
    "time_str": datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M"),
}

with _lock:
    with _get_db() as conn:
        conn.execute(
            "INSERT INTO memories(id, content, timestamp, importance, tags, chunks_json) VALUES (?,?,?,?,?,?)",
            (mem_id, content.strip(), timestamp, importance, json.dumps(tags, ensure_ascii=False), json.dumps(chunks, ensure_ascii=False))
        )
    _save_record_to_jsonl(record)
```

代码清单 3-44 展示了长期记忆 JSONL 持久化逻辑的实现。系统会将结构化记忆记录顺序写入 JSONL 文件，并保留标题、标签、重要度和时间等元数据，以便形成可追溯的原始数据视图。

### 代码清单 3-45 长期记忆 SQLite 写入与文本分块逻辑的实现

```python
chunks = _chunk_text(content)

with _get_db() as conn:
    conn.execute(
        "INSERT INTO memories(id, content, timestamp, importance, tags, chunks_json) VALUES (?,?,?,?,?,?)",
        (
            mem_id,
            content.strip(),
            timestamp,
            importance,
            json.dumps(tags, ensure_ascii=False),
            json.dumps(chunks, ensure_ascii=False),
        )
    )
```

代码清单 3-45 展示了长期记忆 SQLite 写入与文本分块逻辑的实现。系统先对长文本进行分块，再写入 SQLite 索引，从而提高长期记忆检索的粒度、匹配精度和整体效率。

本节说明了系统在安全控制与数据管理方面的具体实现。通过统一安全检查入口、请求频率限制、多层敏感内容匹配和双存储长期记忆结构，系统不仅提升了本地智能体在运行过程中的安全性，也为长期记忆检索、上下文持续利用以及后续维护分析提供了可靠的数据基础，从而保证系统具备较好的稳定性与可持续运行能力。

## 3.7 本章小结

本章围绕本地桌面助手系统的工程实现过程，对系统从原型能力到成品结构的演进路径进行了系统梳理。首先，章节从工程形成过程出发，说明了系统并非一次性完成，而是在环境搭建、基础对话、工具接入、多步调度、安全控制和桌面集成等多个阶段中逐步扩展和修正，最终形成较为完整的本地智能体架构。

在此基础上，本章按照最终成品版的功能结构，依次分析了用户交互层、服务接口层、模型调度层、工具执行层以及安全与数据层。通过对 `DesktopController`、`chat_stream_route()`、`_local_intent_resolution()`、`_final_plan_tool_chain()`、`memory_search()`、`wechat_open_contact()`、`security_check()` 等核心对象与函数的说明，可以看出系统各层之间并不是简单堆叠关系，而是围绕“用户输入 - 请求标准化 - 调度决策 - 工具执行 - 结果回传”这一主调用链形成了紧密衔接的协同结构。

从工程实现结果来看，系统已经不仅具备基础文本对话能力，还形成了语音输入与播报、长期记忆管理、联网搜索、地图路线规划、文件读写、微信预填和高风险确认等一系列本地能力，并通过多步任务规划机制将这些离散工具组织为可连续执行的任务链路。同时，安全与数据层的引入也使系统在本地执行场景下具备了必要的风险控制、审计记录和数据持久化基础。

综上，本章从代码实现、模块分层和能力协同三个层面说明了本项目的工程技术脉络，为下一章的系统测试、部署验证以及后续问题分析与优化设计提供了实现依据。
