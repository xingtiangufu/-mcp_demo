# ??? ?????????

????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

## 3.1 ????????????

?????????????? + Flask ???? + ?????? + ?????? + ??????????????????????????????????????????????????????????????????

???????????? `_configure_qtwebengine_environment()` ? `_configure_qtwebengine_profile()` ????????????? `DesktopController` ??????????????????????????????????????????? HTTP ??????? `chat_stream()` ???????????????????????????????????? 3-1 ???

### ???? 3-1 ????? `chat_stream_route()` ???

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

???? 3-1 ????????????????????????????????????????? `chat_stream()` ?????????????????????????????????

??????????????????????????? `security_check()` ??????????? `chat_stream()` ??????????????????????????????????????????

### ???? 3-2 Flask ???????????

```python
    print("  ╔══════════════════════════════════════════════╗")
    print("  ╠══════════════════════════════════════════════╣")
    print("  ╚══════════════════════════════════════════════╝")
    print()
    port = int(os.getenv("DESKTOP_APP_PORT", os.getenv("APP_PORT", "5000")))
    app.run(debug=False, host="127.0.0.1", port=port, threaded=True)
```

???? 3-2 ??? Flask ???????????????????????????????????????????????????????

### ???? 3-3 ????????? `_json_body()` ???

```python
def _json_body(default: dict | None = None) -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else dict(default or {})

```

???? 3-3 ?????????????????????????????????????????????? JSON ???????

### 3.1.1 ?????????

??????????????????????????????????????????????????????????????????

?????????????????? Flask ???????????????????????????????????????????????????????????????????????????????????????????????????

?????????????????????????????????????????????????? SSE ????????????? `@app.route("/chat_stream")` ? `chat_stream()` ???????????????????????????????????????????????????????????????????????? `tool_calls` ????????????????????? `<tool_call>` ?????????????? 3-4 ????? 3-5 ???

### ???? 3-4 ?????? `chat_stream()` ???????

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

???? 3-4 ????????? `chat_stream()` ???????????????????????????????????????????????????

### ???? 3-5 ??????????????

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
```

```python
            native_tool_calls = getattr(msg, "tool_calls", None) or []
            text_tool_calls = [] if native_tool_calls else _parse_text_tool_calls(raw_content)
            tool_calls = native_tool_calls or text_tool_calls

            if not tool_calls:
                reply = _strip_text_tool_markup(raw_content)
                conversation_history.append({"role": "assistant", "content": reply})
                yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)
```

???? 3-5 ???????????????????????? `tool_calls` ????????????? `<tool_call>` ????????????????????????

??????????????????????????????????????????????????????????????? `_local_intent_resolution()` ?????????????????? `_run_tool_step()` ?????????????????????????????????????????????????????????????????????????? 3-6 ????? 3-7 ???

### ???? 3-6 ??????????????????

```python
import importlib
import json
import os
from functools import wraps


_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")


def _load_config() -> dict:
    with open(_CONFIG_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def _is_module_enabled(config_key: str) -> bool:
    try:
        config = _load_config()
        return bool(config.get("tools", {}).get("enabled", {}).get(config_key, False))
    except Exception:
        return False


def _guard_tool(fn, config_key: str, tool_name: str):
    @wraps(fn)
    def _wrapped(*args, **kwargs):
        if not _is_module_enabled(config_key):
            return f"工具未启用: {tool_name}"
        return fn(*args, **kwargs)
    return _wrapped


AVAILABLE_TOOLS: dict = {}
TOOLS_DEFINITION: list = []
TOOL_LABELS: dict = {}
TOOL_TO_MODULE: dict = {}

_MODULE_MAP = {
    "file_tools": "file_tools",
    "system_tools": "system_tools",
    "web_tools": "web_tools",
    "amap_tools": "amap_tools",
    "browser_tools": "browser_tools",
    "wechat_tools": "wechat_tools",
    "memory_tools": "memory_tools",
}

for module_file, config_key in _MODULE_MAP.items():
    try:
        mod = importlib.import_module(f"tools.{module_file}")
        module_tools = getattr(mod, "AVAILABLE_TOOLS", {})
        for tool_name, tool_fn in module_tools.items():
            AVAILABLE_TOOLS[tool_name] = _guard_tool(tool_fn, config_key, tool_name)
            TOOL_TO_MODULE[tool_name] = config_key
```

???? 3-6 ????????????????????????????????????????????????????????????????

### ???? 3-7 ???????? `_run_tool_step()` ???

```python
def _run_tool_step(fn_name: str, fn_args: dict):
    if not _tool_module_enabled(fn_name):
        return {
            "tool_name": fn_name,
            "ok": False,
            "raw_text": f"工具未启用: {fn_name}",
            "structured_data": {"content": f"工具未启用: {fn_name}"},
        }
    if fn_name in tools.AVAILABLE_TOOLS:
        result = _normalize_tool_result(fn_name, tools.AVAILABLE_TOOLS[fn_name](**fn_args))
        if fn_name.startswith("amap_") and not result.get("ok", True):
            query_parts = []
            for key in ("origin", "destination", "location", "city_or_adcode"):
                value = str(fn_args.get(key, "")).strip()
                if value:
                    query_parts.append(value)
            fallback_query = " ".join(query_parts).strip() or str(fn_args).strip()
            if fallback_query and _tool_module_enabled("web_search"):
                web_result = _normalize_tool_result(
                    "web_search",
                    tools.AVAILABLE_TOOLS["web_search"](query=fallback_query),
                )
                web_result["raw_text"] = f"{result.get('raw_text', '')}\n\n已自动降级为联网搜索：\n{web_result.get('raw_text', '')}".strip()
                web_result["structured_data"] = {
                    "fallback_from": fn_name,
                    "fallback_query": fallback_query,
                    "fallback_reason": result.get("raw_text", ""),
                    "web_search": web_result.get("structured_data", {}),
                }
                return web_result
        return result
    return {
        "tool_name": fn_name,
        "ok": False,
        "raw_text": f"错误：找不到工具 {fn_name}",
        "structured_data": {"content": f"错误：找不到工具 {fn_name}"},
```

???? 3-7 ??????????? `_run_tool_step()` ????????????????????????????????????????????????????????

????????????????????????????????? `_final_plan_tool_chain()` ???????????????????? `chat_stream()` ??? `chain_state` ? `step_outputs` ???????????????????????????????????????????????????? 3-8 ????? 3-9 ???

### ???? 3-8 ???????? `_final_plan_tool_chain()` ???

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

    file_send = _extract_wechat_file_send(cleaned)
    if file_send:
        return [
            {
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": file_send["contact"]},
                "route_kind": "wechat",
                "segment": cleaned,
            },
            {
                "kind": "tool",
                "name": "wechat_send_file",
                "args": {"file_path": file_send["file_path"]},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "",
            },
        ]

    steps: list[dict] = []
    memory_query = _extract_memory_query(cleaned)
    if not memory_query and any(token in cleaned for token in ("喜欢什么饮料", "爱喝什么", "喜欢的饮料", "之前喜欢什么饮料")):
        memory_query = "用户 饮料 喜好"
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
                "args": {
                    "file_path": os.path.join(r"C:\Users\33059\Desktop", "桌面文档.txt"),
                    "content": "",
                },
                "route_kind": "file",
                "segment": cleaned,
                "source_step": "memory_search",
            })
    else:
        inferred = _infer_memory_followup_chain(cleaned)
        if inferred:
            steps.extend(inferred)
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
        if any(step.get("name") == "write_file" for step in steps):
            if not any(step.get("name") == "wechat_send_file" for step in steps):
                steps.append({
                    "kind": "tool",
                    "name": "wechat_send_file",
                    "args": {"file_path": ""},
                    "route_kind": "wechat",
                    "segment": cleaned,
                    "source_step": "write_file",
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

???? 3-8 ??????????? `_final_plan_tool_chain()` ??????????????????????????????????????????

### ???? 3-9 ?????????????

```python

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
```

???? 3-9 ???????????????????????????????????????????????????????

????????????????????????????????????????????????????????????? `_maybe_prepare_high_risk_action()` ???????????????????????? `QWebChannel`?`TTSBridge` ? `DesktopController` ??????????????????????

?????????????????????????????????????????????????????? Flask ???????????????????????????????????????????????????????????????????????????????????????

## 3.2 ?????

????????????????????????????????????????????????????

### 3.2.1 ???????

??????????? `DesktopController`??????????????? Web ?????? `QWebChannel` ???????? Python ????????????????? `_configure_qtwebengine_environment()` ?? Qt WebEngine ?????????? `_configure_qtwebengine_profile()` ????????????????????????????Web ????????

### ???? 3-10 ????? `DesktopController` ??????

```python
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
```

???? 3-10 ???????? `DesktopController` ??????????????????????Web ??????????????????????

### ???? 3-11 ????????????????

```python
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
```

???? 3-11 ????????????????????????????????????????????????????????

`TTSBridge` ?????????????????????????????????????????????????????????????????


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
```

```python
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
```

???? 3-12 ??? `TTSBridge` ? `QWebChannel` ????????????????????? Python ?????????????????????????


??????? `/mic_start`?`/mic_stop` ? `/mic_result/<job_id>` ???????????????????????????????????????????????????????????

?????? `sounddevice` ? `PyAudio` ?????????????? `sounddevice` ?????????????????????? `PyAudio` ?????????????? Windows ????????????`/mic_start` ??????????????????`/mic_stop` ????????????????`/mic_result/<job_id>` ??????????????


```python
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
```

???? 3-13 ??????????? `/mic_start` ??????????????????????????????????????


```python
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
```

???? 3-14 ?????????????? `/mic_stop` ??????????????????????????????????????


```python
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
```

```python
def mic_result(job_id: str):
    job = _expire_stuck_mic_job(job_id)
    if job is None:
        return jsonify({"status": "error", "message": "没有找到这次录音任务，请重新录音。"}), 404
    return jsonify(job)

```

???? 3-15 ???????????????????????????????????????????????????????????


???????? `TTSBridge` ???????????? TTS ?????????? Edge TTS ? Style-Bert-VITS2 ???????????????????????????? HTTP ??????????????????


```python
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
```

???? 3-16 ??? Edge TTS ???????????????????????????????????????????????????


```python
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
```

???? 3-17 ??? Style-Bert-VITS2 ? HTTP ?????????????????????????????????????????

?????????????????????????????????????????????????? `DesktopController`?`QWebChannel` ?????????????????????????????????????????????????????????????


??????????????????????????????????????????


?????? `POST /chat_stream`??????????????????????????? `_json_body()` ???????????????????? `security_check()` ????????????? `chat_stream()` ???????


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

???? 3-18 ????????? `/chat_stream` ????????????????????????? SSE ??????????????


????????? `GET /memory/list`?`POST /memory/delete` ? `POST /memory/clear`????`/memory/list` ???????????????`/memory/delete` ??? ID ???????`/memory/clear` ????????????????????????????? HTTP ??????? `memory_search()` ?????????????????????


```python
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
```

???? 3-19 ?????????????????????????????????????????????????????


????????? `GET /security/status` ? `POST /security/reload`??????????????????????????????? HTTP ????????????????????


```python
@app.route("/security/status", methods=["GET"])
def security_status():
    return jsonify(get_security_status())

@app.route("/security/reload", methods=["POST"])
def security_reload():
    ok = reload_security_config()
    return jsonify({"status": "ok" if ok else "fail", "message": "配置已热重载" if ok else "重载失败"})

```

???? 3-20 ????????????????????????????????????????????????????????

????????????? HTTP ??????????????????????????????????????????????????????????????????????????????????????????????????????????


????????????????????????????????????????????????????????


????? `_local_intent_resolution()` ???????????????????????????????????????????????????????????????????????????????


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
            "args": {
                "query": memory_query,
                "top_k": 3,
            },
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
        if origin in _ROUTE_ALIAS_ENV_MAP and not _alias_is_configured(origin):
            return {
                "kind": "reply",
                "route_kind": "route",
                "reply": _build_route_followup_reply(destination, mode, origin=origin, origin_alias_missing=True),
            }
        return {
            "kind": "tool",
            "name": "amap_route_plan",
            "args": {"origin": origin, "destination": destination, "mode": mode},
            "route_kind": "route",
        }

    if _WEATHER_QUERY_RE.search(text):
        location = _extract_weather_location(text)
        if location:
            return {
                "kind": "tool",
                "name": "amap_weather",
                "args": {"city_or_adcode": location},
                "route_kind": "weather",
            }
        return {
            "kind": "reply",
            "route_kind": "weather",
            "reply": "我大概听出来你是在问天气，不过地点还不够明确。你直接告诉我城市名，我马上按那个继续查。"
        }

    if _FOOD_QUERY_RE.search(text):
        location = _extract_food_location(text)
        if location:
            return {
                "kind": "tool",
                "name": "amap_nearby_food_search",
                "args": {"location": location, "preference": ""},
                "route_kind": "food",
            }
        return {
            "kind": "reply",
            "route_kind": "food",
            "reply": "我猜你是在问附近吃什么，不过我还没听清你说的是哪个地方。你补一个地点，我就按那个继续帮你筛。"
        }

    return None


def _local_tool_route(user_input: str) -> tuple[str, dict, str] | None:
    resolved = _local_intent_resolution(user_input)
    if resolved and resolved.get("kind") == "tool":
        return resolved["name"], resolved["args"], resolved["route_kind"]
    return None


def _friendly_fallback_reply(user_input: str, reason: str = "") -> str:
    text = _strip_emotion_tag(user_input)
    local_resolution = _local_intent_resolution(user_input)
    reason_text = str(reason or "").strip()

    if local_resolution and local_resolution.get("kind") == "reply":
        return str(local_resolution.get("reply", "")).strip()
```

???? 3-21 ??????????? `_local_intent_resolution()` ??????????????????????????????????????????


??????? `_final_plan_tool_chain()` ??????????????????????????????????????????????????????????????????????????????????????????????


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

    file_send = _extract_wechat_file_send(cleaned)
    if file_send:
        return [
            {
                "kind": "tool",
                "name": "wechat_open_contact",
                "args": {"contact": file_send["contact"]},
                "route_kind": "wechat",
                "segment": cleaned,
            },
            {
                "kind": "tool",
                "name": "wechat_send_file",
                "args": {"file_path": file_send["file_path"]},
                "route_kind": "wechat",
                "segment": cleaned,
                "source_step": "",
            },
        ]

    steps: list[dict] = []
    memory_query = _extract_memory_query(cleaned)
    if not memory_query and any(token in cleaned for token in ("喜欢什么饮料", "爱喝什么", "喜欢的饮料", "之前喜欢什么饮料")):
        memory_query = "用户 饮料 喜好"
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
                "args": {
                    "file_path": os.path.join(r"C:\Users\33059\Desktop", "桌面文档.txt"),
                    "content": "",
                },
                "route_kind": "file",
                "segment": cleaned,
                "source_step": "memory_search",
            })
    else:
        inferred = _infer_memory_followup_chain(cleaned)
        if inferred:
            steps.extend(inferred)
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
        if any(step.get("name") == "write_file" for step in steps):
            if not any(step.get("name") == "wechat_send_file" for step in steps):
                steps.append({
                    "kind": "tool",
                    "name": "wechat_send_file",
                    "args": {"file_path": ""},
                    "route_kind": "wechat",
                    "segment": cleaned,
                    "source_step": "write_file",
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

???? 3-22 ??????????????????????????????????????????????????????????????????


```python
def _final_split_chain_segments(text: str) -> list[str]:
    cleaned = _normalize_user_text(text)
    if not cleaned:
        return []
    pieces = re.split(r"\s*(?:，再|,再|然后|接着|随后|之后|并且|同时|顺便|最后|再)\s*", cleaned)
    return [piece.strip(" ，。!?！？；;:：") for piece in pieces if piece.strip(" ，。!?！？；;:：")]


```

???? 3-23 ??????????? `_final_split_chain_segments()` ?????????????????????????????????????????


????????????`chat_stream()` ?????????????????????????????????? `_run_tool_step()` ???????????????? `chain_state` ????????????????? `step_outputs` ??????????????????


```python
            chain_state["last_document"] = doc
        elif not str(fn_args.get("message", "")).strip():
            fn_args["message"] = str(source_output.get("raw_text", "")).strip()

    if fn_name in {"amap_weather", "amap_nearby_food_search", "amap_route_plan"}:
        remembered_location = str(memory_ctx.get("last_memory_summary_text", "")).strip()
        if remembered_location:
            if fn_name == "amap_weather" and not str(fn_args.get("city_or_adcode", "")).strip():
                fn_args["city_or_adcode"] = remembered_location
            if fn_name == "amap_nearby_food_search" and not str(fn_args.get("location", "")).strip():
                fn_args["location"] = remembered_location
            if fn_name == "amap_route_plan":
                if not str(fn_args.get("origin", "")).strip():
                    fn_args["origin"] = remembered_location
                elif not str(fn_args.get("destination", "")).strip():
                    fn_args["destination"] = remembered_location

    return fn_args


def _update_tool_chain_state(step: dict, result, chain_state: dict) -> None:
    fn_name = str(step.get("name", "")).strip()
    step_outputs = chain_state.setdefault("step_outputs", {})
    memory_ctx = chain_state.setdefault("memory", {})
    result_obj = _normalize_tool_result(fn_name, result)
    result_text = result_obj.get("raw_text", "")
    step_outputs[fn_name] = result_obj
    chain_state["last_output"] = result_obj
    chain_state["last_step_name"] = fn_name

    if fn_name == "memory_search":
        memory_ctx["last_memory_search_result"] = result_text
        memory_ctx["last_memory_ids"] = _extract_memory_ids(result_text)
        summary = _extract_memory_summary(result_text)
        memory_ctx["last_memory_summary_text"] = summary
        memory_ctx["last_memory_summaries"] = [line for line in summary.splitlines() if line.strip()]
    elif fn_name == "memory_get":
        memory_ctx["last_memory_detail"] = result_text
        detail_text = [line.strip() for line in result_text.splitlines() if line.strip()]
        if detail_text:
            memory_ctx["last_memory_summary_text"] = "\n".join(detail_text).strip()
            memory_ctx["last_memory_summaries"] = detail_text
    elif fn_name == "memory_save":
        memory_ctx["last_saved_memory_result"] = result_text

```

???? 3-24 ???????????????????? `chain_state` ? `step_outputs` ?????????????????????????????????


?????? `_maybe_prepare_high_risk_action()` ?????????? `write_file`?`wechat_open_contact`?`wechat_fill_message`?`run_command` ???????????????????????????????????


```python
def _maybe_prepare_high_risk_action(fn_name: str, fn_args: dict):
    if fn_name not in HIGH_RISK_TOOL_NAMES:
        return None
    if fn_name == "wechat_open_contact":
        contact = str(fn_args.get("contact", "")).strip()
        preview_text = f"即将打开微信联系人第一项候选：{contact}\n\n请先确认打开的是正确聊天对象，再继续发送。"
        token = _create_pending_action("wechat_open_contact", fn_name, fn_args, preview_text)
        return token, preview_text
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
    if fn_name == "wechat_send_file":
        preview_text = f"即将把文件加入微信发送流程，不自动点击最终发送。\n\n文件路径：\n{str(fn_args.get('file_path', '')).strip()}"
        token = _create_pending_action("wechat_send_file", fn_name, fn_args, preview_text)
        return token, preview_text
    if fn_name == "wechat_send_message":
        preview_text = "即将真正发送微信消息，是否确认执行？"
        token = _create_pending_action("wechat_send_message", fn_name, fn_args, preview_text)
        return token, preview_text
    if fn_name == "run_command":
        preview_text = f"即将执行系统命令：\n{str(fn_args.get('command', '')).strip()}"
        token = _create_pending_action("run_command", fn_name, fn_args, preview_text)
        return token, preview_text
    return None

```

???? 3-25 ???????????? `_maybe_prepare_high_risk_action()` ???????????????????????????????????????


```python
def _continue_resumable_chain(chain_payload: dict):
    chain_results = list(chain_payload.get("chain_results", []) or [])
    chain_state = dict(chain_payload.get("chain_state", {}) or {"memory": {}, "step_outputs": {}})
    remaining_steps = list(chain_payload.get("remaining_steps", []) or [])

    for index, step in enumerate(remaining_steps):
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
                "remaining_steps": remaining_steps[index:],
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
        if _cancelled():
            yield json.dumps({"type": "cancelled"}, ensure_ascii=False)
            return

    _clear_resumable_chain()
    reply = _chain_reply_text(chain_results)
    conversation_history.append({"role": "assistant", "content": reply})
    yield json.dumps({"type": "done", "reply": reply}, ensure_ascii=False)

```

???? 3-26 ??????????? `_continue_resumable_chain()` ?????????????????????????????????????????????????

????????????????????????????????????????????????????????????????????????????????????????????????????????????????????


?????????????????????????????????????????????????????????????


??????? `memory_save()`?`memory_search()`?`memory_inject_context()` ? `memory_compact_session()` ????


```python
def memory_save(
    content: str,
    importance: int = 5,
    tags: list = None,
    title: str = "",
) -> str:
    """
    将重要信息写入长期记忆。
    content    : 要记住的内容（自然语言描述）
    importance : 重要程度 1-10，默认 5
    tags       : 标签列表，如 ["用户信息", "偏好"]
    title      : 可选标题，为空时自动截取
    """
    if not content.strip():
        return "❌ 内容不能为空"

    importance = max(1, min(10, int(importance)))
    tags = tags or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]

    mem_id    = str(uuid.uuid4())[:8]
    timestamp = datetime.now().timestamp()
    chunks    = _chunk_text(content)

    if not title:
        first_line = content.strip().splitlines()[0]
        title = first_line[:30].strip()

    record = {
        "id":         mem_id,
        "title":      title,
        "content":    content.strip(),
        "chunks":     chunks,
        "timestamp":  timestamp,
        "importance": importance,
        "tags":       tags,
        "time_str":   datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M"),
    }

    with _lock:
        # 写 FTS5
        with _get_db() as conn:
            conn.execute(
                "INSERT INTO memories(id, content, timestamp, importance, tags, chunks_json) "
                "VALUES (?,?,?,?,?,?)",
                (mem_id, content.strip(), timestamp, importance,
                 json.dumps(tags, ensure_ascii=False),
                 json.dumps(chunks, ensure_ascii=False))
            )
        # 写 JSONL
        _save_record_to_jsonl(record)

    tag_str = " ".join(f"#{t}" for t in tags) if tags else "无标签"
    return (f"✅ 记忆已保存\n"
            f"   ID: {mem_id}\n"
            f"   标题: {title}\n"
            f"   重要度: {'★' * importance}{'☆' * (10-importance)} ({importance}/10)\n"
            f"   标签: {tag_str}\n"
            f"   分块数: {len(chunks)}")
```

???? 3-27 ??????????? `memory_save()` ????????????????????????? JSONL ? SQLite ?????


```python
def memory_search(query: str, top_k: int = 3) -> str:
    """
    混合检索记忆（BM25全文 + TF-IDF语义 + 时间衰减）。
    返回 top-k 条匹配记忆的摘要，含 ID 供后续 memory_get 使用。
    """
    if not query.strip():
        return "（查询词为空）"

    records = _load_jsonl()
    if not records:
        return "（记忆库为空）"

    now_ts = datetime.now().timestamp()
    query_tokens = _tokenize(query)

    # ── BM25 全文检索 ────────────────────────────────────
    fts_scores: dict[str, float] = {}
    try:
        with _get_db() as conn:
            # FTS5 rank() 返回负数，取反
            rows = conn.execute(
                "SELECT id, rank FROM memory_fts WHERE memory_fts MATCH ? ORDER BY rank LIMIT 20",
                (query,)
            ).fetchall()
            if rows:
                max_neg = max(abs(r["rank"]) for r in rows) or 1
                for r in rows:
                    fts_scores[r["id"]] = abs(r["rank"]) / max_neg
    except Exception:
        pass  # FTS5 查询失败时降级为纯语义

    # ── TF-IDF 语义相似度 ────────────────────────────────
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

    # ── 时间衰减（越新优先级越高）────────────────────────
    time_scores: dict[str, float] = {}
    HALF_LIFE_DAYS = 30.0
    for rec in records:
        age_days = (now_ts - rec.get("timestamp", now_ts)) / 86400
        time_scores[rec["id"]] = math.exp(-age_days / HALF_LIFE_DAYS)

    # ── 融合 Rerank（加权求和）──────────────────────────
    W_FTS, W_SEM, W_TIME, W_IMP = 0.40, 0.35, 0.15, 0.10
    all_ids = {r["id"] for r in records}
    combined: list[tuple[float, dict]] = []
    for rec in records:
        rid = rec["id"]
        score = (
            W_FTS  * fts_scores.get(rid, 0.0) +
            W_SEM  * sem_scores.get(rid, 0.0) +
            W_TIME * time_scores.get(rid, 0.0) +
            W_IMP  * (rec.get("importance", 5) / 10.0)
        )
        if score > 0.01:
            combined.append((score, rec))

    combined.sort(key=lambda x: x[0], reverse=True)
    top = combined[:top_k]

    if not top:
        return "（未找到相关记忆，可能记忆库为空或与查询无关）"

    lines = [f"🔍 记忆检索：找到 {len(combined)} 条相关，展示前 {len(top)} 条\n"]
    for rank, (score, rec) in enumerate(top, 1):
        tags_str  = " ".join(f"#{t}" for t in rec.get("tags", [])) or "无"
        snippet   = rec["content"][:180].replace("\n", " ")
        if len(rec["content"]) > 180:
            snippet += "…"
        lines.append(
```

???? 3-28 ????????????? `memory_search()` ??????????????????????????????????????????????


```python
def memory_inject_context(user_input: str, top_k: int = 3) -> str:
    """
    根据用户输入检索相关记忆，返回可注入系统上下文的字符串。
    此函数由 client_mcp.py 在每次对话前自动调用，无需 Agent 主动触发。
    返回空字符串时表示无相关记忆，不注入。
    """
    records = _load_jsonl()
    if not records:
        return ""

    now_ts       = datetime.now().timestamp()
    query_tokens = _tokenize(user_input)
    if not query_tokens:
        return ""

    all_token_lists = [_tokenize(r["content"]) for r in records]
    df: dict[str, int] = {}
    for toks in all_token_lists:
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    total_docs  = len(records)
    query_vec   = _tfidf_vector(query_tokens, df, total_docs)

    HALF_LIFE_DAYS = 30.0
    scored = []
    for i, rec in enumerate(records):
        doc_vec  = _tfidf_vector(all_token_lists[i], df, total_docs)
        sem      = _cosine_sim(query_vec, doc_vec)
        age_days = (now_ts - rec.get("timestamp", now_ts)) / 86400
        time_dec = math.exp(-age_days / HALF_LIFE_DAYS)
        imp_norm = rec.get("importance", 5) / 10.0
        score    = 0.55 * sem + 0.25 * time_dec + 0.20 * imp_norm
        if score > 0.05:
            scored.append((score, rec))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:top_k]
    if not top:
        return ""

    lines = ["【相关历史记忆（自动注入，供参考）】"]
    for _, rec in top:
```

???? 3-29 ????????????? `memory_inject_context()` ?????????????????????????????????????????


```python
def memory_compact_session(history: list[dict], threshold: int = 20) -> bool:
    """
    当对话历史轮次超过 threshold 时触发 Compaction：
    提取对话中的重要信息写入记忆，返回 True 表示触发了压缩。
    history: conversation_history 列表
    """
    # 只统计 user/assistant 轮次
    turns = [m for m in history if m.get("role") in ("user", "assistant")]
    if len(turns) < threshold:
        return False

    # 取最近 threshold 条轮次以外的旧内容做压缩
    old_turns = turns[:-threshold]
    if not old_turns:
        return False

    # 拼合旧对话文本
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
    # 从中提取关键信息（简单启发式：找用户陈述的事实）
    user_statements = [
        line for line in session_text.splitlines()
        if line.startswith("用户：") and len(line) > 5
    ]
    if not user_statements:
        return False

    summary = "\n".join(user_statements[:10])
    memory_save(
        content=f"[Session压缩记录]\n{summary}",
        importance=4,
```

???? 3-30 ??????????? `memory_compact_session()` ??????????????????????????????????????????


???????? `_get_wechat_win()`?`_open_contact_by_search()`?`_focus_message_box()`?`wechat_open_contact()` ? `wechat_fill_message()` ????????????????????????????????? `Ctrl+F` ?????????????????????????????????????????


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
```

???? 3-31 ??????????? `_get_wechat_win()` ?????????????????????????????????????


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
    _write_debug_text("open_contact_click", f"first_result@({rx},{ry})")
    pyautogui.click(rx, ry)
    time.sleep(0.2)
    pyautogui.doubleClick(rx, ry, interval=0.12)
    time.sleep(0.8)
    pyautogui.press("enter")
    time.sleep(0.6)
    _write_debug_text("keyboard_sequence", "first_result_doubleclick_enter")
```

```python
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
```

???? 3-32 ???????????? `wechat_open_contact()` ???????????????????????????????????????


```python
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

```

```python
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
```

???? 3-33 ??????????? `wechat_fill_message()` ??????????????????????????????????????


??????? `read_file()`?`write_file()` ? `list_files()` ???????`read_file()` ??? UTF-8 ???????????`write_file()` ????????????????????????????????????????????`list_files()` ?????????????????????????????????????????????????????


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
            "structured_data": {
                "file_path": file_path,
                "content": content,
            },
        }
    except Exception as e:
        return {
            "ok": False,
            "raw_text": f"Error: {str(e)}",
            "structured_data": {
                "file_path": file_path,
                "content": content,
            },
        }

```

???? 3-34 ????????? `write_file()` ?????????????????????????????????????


```python
def read_file(file_path: str):
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
        return {
            "ok": True,
            "raw_text": content,
            "structured_data": {
                "file_path": file_path,
                "content": content,
            },
        }
    except Exception as e:
        return {
            "ok": False,
            "raw_text": f"Error: {str(e)}",
            "structured_data": {
                "file_path": file_path,
                "content": "",
            },
        }

```

???? 3-35 ????????? `read_file()` ??????? UTF-8 ?????????????????????????


??????? `web_search()`?`_search_results()` ? `_open_visible_search_page()` ???`_search_results()` ??????????????`web_search()` ???????????????????????????????


```python
def web_search(query: str) -> str:
    """Search the web and return result titles, links, snippets, plus extractable page text."""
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
```

???? 3-36 ?????????? `web_search()` ?????????????????????????????????????????????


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

???? 3-37 ???????????? `_open_visible_search_page()` ???????????????????????????????????????


?????? `_resolve_location()` ? `amap_route_plan()` ?????????????????????????????????????????????????????????????????


```python
def _resolve_location(text: str, city: str = "") -> tuple[str, dict | None]:
    raw = _normalize_location_text(text)
    if _is_lnglat(raw):
        return raw, None
    geocode = _geocode_raw(raw, city)
    return str(geocode.get("location", "")).strip(), geocode


def _format_distance(value: str) -> str:
    try:
        meters = int(float(value or 0))
    except Exception:
        return str(value or "")
    if meters >= 1000:
        return f"{meters / 1000:.1f} 公里"
    return f"{meters} 米"


def _format_duration(value: str) -> str:
    try:
        seconds = int(float(value or 0))
    except Exception:
        return str(value or "")
    if seconds < 60:
        return f"{seconds} 秒"
    minutes = seconds // 60
    hours = minutes // 60
    minutes = minutes % 60
    if hours:
        return f"{hours} 小时 {minutes} 分钟"
    return f"{minutes} 分钟"


```

```python
def amap_route_plan(origin: str, destination: str, mode: str = "transit", city: str = "") -> str:
    try:
        normalized_mode = str(mode or "transit").strip().lower()
        origin_label = _normalize_location_text(origin)
        destination_label = _normalize_location_text(destination)
        origin_location, origin_geo = _resolve_location(origin, city)
        destination_location, destination_geo = _resolve_location(destination, city)

        if normalized_mode == "walking":
            data = _amap_get(
                "/v3/direction/walking",
                {"origin": origin_location, "destination": destination_location},
            )
            route = data.get("route") or {}
            paths = route.get("paths") or []
            if not paths:
                raise RuntimeError("未获取到步行路线")
            path = paths[0]
            steps = path.get("steps") or []
            lines = [
                "出行方式：步行",
                f"起点：{origin_label}",
                f"终点：{destination_label}",
                f"距离：{_format_distance(path.get('distance', ''))}",
                f"预计耗时：{_format_duration(path.get('duration', ''))}",
                "路线步骤：",
            ]
            for idx, step in enumerate(steps[:10], start=1):
                lines.append(f"{idx}. {step.get('instruction', '')}")
            return "\n".join(lines)

        if normalized_mode == "driving":
            data = _amap_get(
                "/v3/direction/driving",
                {"origin": origin_location, "destination": destination_location, "extensions": "base"},
            )
            route = data.get("route") or {}
            paths = route.get("paths") or []
            if not paths:
                raise RuntimeError("未获取到驾车路线")
            path = paths[0]
            steps = path.get("steps") or []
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
            lines.append("路线步骤：")
            for idx, step in enumerate(steps[:10], start=1):
                lines.append(f"{idx}. {step.get('instruction', '')}")
            return "\n".join(lines)

        resolved_city = str(city or "").strip()
        if not resolved_city:
            resolved_city = _best_city_value(origin_geo) or _best_city_value(destination_geo)
        if not resolved_city:
            raise RuntimeError("公交规划需要提供 city，或起终点能解析出城市。")

```

???? 3-38 ????????? `amap_route_plan()` ???????????????????????????????????????????????

????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????


?????????????????????????????????????????????


?????????? `security_check()`??????? `_check_rate_limit()` ????????????????????????????????????????????? `_check_content()`?????????????????????????????


```python
def security_check(message: str, identifier: str = "default") -> tuple[bool, str]:
    """
    主检查入口，app.py 在每次 /chat_stream 前调用。
    返回 (True, "") 表示放行，(False, 错误提示) 表示拦截。
    检查顺序：总开关 → 速率限制 → 内容过滤(含模糊匹配)
    """
    # 1. 总开关
    if not _state["enabled"]:
        return True, ""

    # 2. 速率限制
    if _state["rate_limit"]:
        passed, reason = _check_rate_limit(identifier)
        if not passed:
            _write_audit(identifier, False, "rate_limit", message)
            return False, reason

    # 3. 内容过滤（含关键词硬拦截 + 模糊匹配）
    if _state["content_filter"]:
        passed, reason = _check_content(message)
        if not passed:
            _write_audit(identifier, False, "content_filter|" + reason, message)
            return False, reason

    # 全部通过
    _write_audit(identifier, True, "ok", message)
    return True, ""

```

???? 3-39 ??????????? `security_check()` ?????????????????????????????????????????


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


# ══════════════════════════════════════════════════════════
#  内容过滤（集成模糊匹配）
```

???? 3-40 ??????????? `_check_rate_limit()` ???????????????????????????????????


```python
def _check_content(message: str) -> tuple[bool, str]:
    # 1. 长度限制
    if len(message) > _CF_MAX_LEN:
        return False, f"输入过长（最多 {_CF_MAX_LEN} 字），请精简后重试。"

    # 2. 自定义正则模式（blocked_patterns）
    msg_lower = message.lower()
    for pattern in _CF_PATTERNS:
        if pattern.lower() in msg_lower:
            return False, "消息包含不允许的内容，请求已拦截。"

    # 3. 关键词硬拦截 + 模糊匹配（核心防线）
    passed, reason = _fuzzy_match(message)
    if not passed:
        return False, reason

    return True, ""


# ══════════════════════════════════════════════════════════
#  对外暴露的函数
```

???? 3-41 ??????????? `_check_content()` ????????????????????????????????


```python
def _fuzzy_match(message: str) -> tuple[bool, str]:
    """
    模糊匹配引擎，三层检测：
    1. 原文精确匹配（中文关键词 + 英文关键词）
    2. 标准化后匹配（抗分隔符、拆字、全角）
    3. 拼音匹配（抗拼音输入绕过）
    """
    msg_lower = message.lower()
    msg_norm = _normalize(message)

    # ── 第1层：原文精确匹配 ──
    for kw in _CN_KEYWORDS:
        if kw in message:
            return False, f"安全拦截：消息包含敏感词「{kw}」"
    for kw in _EN_KEYWORDS:
        if kw in msg_lower:
            return False, f"安全拦截：消息包含敏感词「{kw}」"

    # ── 第2层：标准化后匹配 ──
    # 对关键词也做标准化，然后检查
    norm_cn = {normalize_kw(kw): kw for kw in _CN_KEYWORDS}
    for norm_kw, original in norm_cn.items():
        if len(norm_kw) >= 2 and norm_kw in msg_norm:
            # 额外确认：标准化后能匹配到，说明有绕过行为
            if original not in message:
                return False, f"安全拦截：检测到变体敏感词（疑似「{original}」）"
            # 如果原文就有，第1层应该已经拦截了

    # 对英文关键词也做标准化匹配
    norm_en = {normalize_kw(kw): kw for kw in _EN_KEYWORDS}
    for norm_kw, original in norm_en.items():
        if len(norm_kw) >= 3 and norm_kw in msg_norm:
            if original not in msg_lower:
                return False, f"安全拦截：检测到变体敏感词（疑似「{original}」）"

    # ── 第3层：拼音匹配 ──
    latin_runs = _extract_latin_runs(message)
    for run in latin_runs:
        if run in _PINYIN_KEYWORDS:
            # 反查是哪个词
            pinyin_to_word = _build_pinyin_word_map()
            word = pinyin_to_word.get(run, run)
            return False, f"安全拦截：检测到拼音敏感词「{run}」（对应「{word}」）"

    # ── 第4层：数字代字检测（如 转Z账、付K款、转1账）──
    # 常见数字/字母替代表
    _SUB_PATTERNS = [
        (r'转[\s·.]*[zZ1]', '转账'),
        (r'付[\s·.]*[fF4kK]', '付款'),
        (r'收[\s·.]*[sS5]', '收款'),
        (r'红[\s·.]*[hH]', '红包'),
        (r'支[\s·.]*[zZ]', '支付'),
        (r'密[\s·.]*[mM]', '密码'),
        (r'验[\s·.]*[yY]', '验证码'),
        (r'卡[\s·.]*[kK3]', '卡号'),
    ]
    for pattern, label in _SUB_PATTERNS:
        if re.search(pattern, message):
            return False, f"安全拦截：检测到代字变体（疑似「{label}」）"

    return True, ""


def normalize_kw(kw: str) -> str:
    """对单个关键词做标准化"""
    return _normalize(kw)


_pinyin_word_map_cache = None

def _build_pinyin_word_map() -> dict:
    """构建拼音→中文词映射（缓存）"""
    global _pinyin_word_map_cache
    if _pinyin_word_map_cache is not None:
        return _pinyin_word_map_cache
```

???? 3-42 ??????????? `_fuzzy_match()` ????????????????????????????????????????

????????????????????????????????????????????


????????????????????????? JSONL ? SQLite FTS5 ?????JSONL ???????????????SQLite FTS5 ??????????????

`_get_db()` ? `_init_db()` ??????????????`memory_save()` ???????? JSONL ??? SQLite ????????????????????

### ???? 3-43 ???????????? `_init_db()` ???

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

            CREATE TRIGGER IF NOT EXISTS memories_ai
            AFTER INSERT ON memories BEGIN
                INSERT INTO memory_fts(rowid, id, content, tags)
```

???? 3-43 ??????????????? `_init_db()` ?????????? SQLite ? FTS5 ?????????????????????

### ???? 3-44 ???? JSONL ????????

```python
    chunks    = _chunk_text(content)

    if not title:
        first_line = content.strip().splitlines()[0]
        title = first_line[:30].strip()

    record = {
        "id":         mem_id,
        "title":      title,
        "content":    content.strip(),
        "chunks":     chunks,
        "timestamp":  timestamp,
        "importance": importance,
        "tags":       tags,
        "time_str":   datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M"),
    }

    with _lock:
        # 写 FTS5
        with _get_db() as conn:
            conn.execute(
                "INSERT INTO memories(id, content, timestamp, importance, tags, chunks_json) "
                "VALUES (?,?,?,?,?,?)",
                (mem_id, content.strip(), timestamp, importance,
                 json.dumps(tags, ensure_ascii=False),
                 json.dumps(chunks, ensure_ascii=False))
            )
        # 写 JSONL
```

???? 3-44 ??????? JSONL ??????????????????????? JSONL ????????????????

### ???? 3-45 ???? SQLite ????????????

```python
        return "❌ 内容不能为空"

    importance = max(1, min(10, int(importance)))
    tags = tags or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]

    mem_id    = str(uuid.uuid4())[:8]
    timestamp = datetime.now().timestamp()
    chunks    = _chunk_text(content)

    if not title:
        first_line = content.strip().splitlines()[0]
        title = first_line[:30].strip()

    record = {
        "id":         mem_id,
        "title":      title,
        "content":    content.strip(),
        "chunks":     chunks,
        "timestamp":  timestamp,
        "importance": importance,
        "tags":       tags,
        "time_str":   datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M"),
    }

    with _lock:
        # 写 FTS5
```

???? 3-45 ??????? SQLite ???????????????????????????? SQLite ?????????????????

???????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

## 3.7 ????

???????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

??????????????????????????????????????????????????????????????????? `chat_stream_route()`?`chat_stream()`?`_local_intent_resolution()`?`_final_plan_tool_chain()`?`_run_tool_step()`?`security_check()` ?????????????????????????????????????? - ???? - ???? - ???? - ????????????????????????

??????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????????

???????????????????????????????????????????????????????????????????????????????????????
