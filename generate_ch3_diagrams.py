from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape


OUT_DIR = Path(__file__).resolve().parent / "chapter3_diagrams"

FONT = "'Microsoft YaHei','PingFang SC','Noto Sans SC',sans-serif"
EDGE = "#4f5875"
BOX_FILL = "#f3edff"
BOX_STROKE = "#8676c5"
TECH_FILL = "#ece4ff"
CODE_FILL = "#f7f3ff"
ROOT_FILL = "#e2d6ff"
ACCENT_FILL = "#fff5f0"
SUPPORT_FILL = "#eef7ff"


@dataclass
class Node:
    id: str
    x: int
    y: int
    w: int
    h: int
    title: str
    lines: list[str]
    kind: str = "code"


class Canvas:
    def __init__(self, width: int, height: int, title: str) -> None:
        self.width = width
        self.height = height
        self.title = title
        self.parts: list[str] = []
        self.nodes: dict[str, Node] = {}
        self._start()

    def _start(self) -> None:
        self.parts.extend(
            [
                '<?xml version="1.0" encoding="UTF-8"?>',
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" viewBox="0 0 {self.width} {self.height}">',
                "<defs>",
                "<style>",
                f".title{{font:700 28px {FONT};fill:#2b2348;}}",
                f".cap{{font:600 17px {FONT};fill:#4d4472;}}",
                f".nodeTitle{{font:700 16px {FONT};fill:#2f2752;}}",
                f".nodeText{{font:13px {FONT};fill:#413b63;}}",
                f".edgeText{{font:12px {FONT};fill:#5a527f;}}",
                f".note{{font:14px {FONT};fill:#433d67;}}",
                "</style>",
                '<filter id="shadow" x="-20%" y="-20%" width="160%" height="160%">',
                '<feDropShadow dx="0" dy="3" stdDeviation="6" flood-color="#b5a7eb" flood-opacity="0.20"/>',
                "</filter>",
                '<marker id="arrow" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto" markerUnits="strokeWidth">',
                f'<path d="M0,0 L10,5 L0,10 z" fill="{EDGE}"/>',
                "</marker>",
                "</defs>",
                f'<rect x="0" y="0" width="{self.width}" height="{self.height}" fill="#ffffff"/>',
                f'<text class="title" x="40" y="50">{escape(self.title)}</text>',
            ]
        )

    def add_caption(self, text: str) -> None:
        self.parts.append(f'<text class="cap" x="40" y="82">{escape(text)}</text>')

    def add_note(self, x: int, y: int, text: str, anchor: str = "start") -> None:
        self.parts.append(f'<text class="note" text-anchor="{anchor}" x="{x}" y="{y}">{escape(text)}</text>')

    def add_node(self, node: Node) -> None:
        fill = {
            "root": ROOT_FILL,
            "tech": TECH_FILL,
            "support": SUPPORT_FILL,
            "accent": ACCENT_FILL,
            "code": CODE_FILL,
        }.get(node.kind, BOX_FILL)
        stroke = {
            "root": "#6f5cc1",
            "tech": "#7b69c7",
            "support": "#6a98d5",
            "accent": "#db9071",
            "code": BOX_STROKE,
        }.get(node.kind, BOX_STROKE)
        self.parts.append(
            f'<rect x="{node.x}" y="{node.y}" width="{node.w}" height="{node.h}" rx="16" fill="{fill}" stroke="{stroke}" stroke-width="1.6" filter="url(#shadow)"/>'
        )
        self.parts.append(f'<text class="nodeTitle" x="{node.x + 14}" y="{node.y + 24}">{escape(node.title)}</text>')
        ty = node.y + 46
        for line in node.lines:
            self.parts.append(f'<text class="nodeText" x="{node.x + 14}" y="{ty}">{escape(line)}</text>')
            ty += 18
        self.nodes[node.id] = node

    def _anchor(self, node_id: str, side: str) -> tuple[float, float]:
        n = self.nodes[node_id]
        if side == "left":
            return n.x, n.y + n.h / 2
        if side == "right":
            return n.x + n.w, n.y + n.h / 2
        if side == "top":
            return n.x + n.w / 2, n.y
        return n.x + n.w / 2, n.y + n.h

    def edge(
        self,
        src: str,
        dst: str,
        src_side: str = "right",
        dst_side: str = "left",
        label: str | None = None,
        dashed: bool = False,
        bend: float | None = None,
    ) -> None:
        x1, y1 = self._anchor(src, src_side)
        x2, y2 = self._anchor(dst, dst_side)
        dash = ' stroke-dasharray="7 6"' if dashed else ""
        if bend is None:
            if src_side in ("left", "right") and dst_side in ("left", "right"):
                bend = max(42, abs(x2 - x1) * 0.28)
            else:
                bend = max(42, abs(y2 - y1) * 0.28)

        if src_side == "right":
            c1x, c1y = x1 + bend, y1
        elif src_side == "left":
            c1x, c1y = x1 - bend, y1
        elif src_side == "top":
            c1x, c1y = x1, y1 - bend
        else:
            c1x, c1y = x1, y1 + bend

        if dst_side == "left":
            c2x, c2y = x2 - bend, y2
        elif dst_side == "right":
            c2x, c2y = x2 + bend, y2
        elif dst_side == "top":
            c2x, c2y = x2, y2 - bend
        else:
            c2x, c2y = x2, y2 + bend

        self.parts.append(
            f'<path d="M {x1:.1f},{y1:.1f} C {c1x:.1f},{c1y:.1f} {c2x:.1f},{c2y:.1f} {x2:.1f},{y2:.1f}" '
            f'stroke="{EDGE}" stroke-width="1.8" fill="none" marker-end="url(#arrow)"{dash}/>'
        )
        if label:
            mx = (x1 + x2) / 2
            my = (y1 + y2) / 2 - 8
            self.parts.append(f'<text class="edgeText" text-anchor="middle" x="{mx:.1f}" y="{my:.1f}">{escape(label)}</text>')

    def save(self, name: str) -> None:
        content = "\n".join(self.parts + ["</svg>"])
        (OUT_DIR / name).write_text(content, encoding="utf-8")


def draw_33() -> None:
    c = Canvas(2100, 1280, "图3-8 服务接口层技术构成与关系图")
    c.add_caption("面向工程实践文档，突出“接口技术 - 代码实现 - 请求流转 - 能力依赖”四类关系")

    nodes = [
        Node("root", 930, 70, 240, 86, "服务接口层", ["前端请求标准化", "本地 HTTP 边界", "流式输出统一入口"], "root"),
        Node("frontend", 90, 120, 250, 96, "前端请求源", ["Web 页面 / 桌面宿主", "fetch / JSON POST", "通过接口层访问后端"], "support"),
        Node("dialog_tech", 220, 310, 250, 104, "技术A：对话主入口", ["统一承接文本与图像对话", "完成解析、预处理、安全检查", "以 SSE 持续回传执行结果"], "tech"),
        Node("json_body", 120, 500, 230, 94, "_json_body()", ["app.py", "解析 JSON 请求体", "提供 message / image 参数"], "code"),
        Node("emotion_tag", 390, 500, 230, 94, "inject_emotion_tag()", ["app.py", "注入情绪标签", "补充对话输入语气"], "code"),
        Node("security_check_route", 650, 500, 230, 94, "security_check()", ["security_server.py", "接口层输入风控", "拦截危险请求"], "accent"),
        Node("chat_route", 180, 660, 260, 112, "chat_stream_route()", ["app.py", "POST /chat_stream", "组织 generate() 流式响应", "返回 text/event-stream"], "code"),
        Node("generate_fn", 490, 660, 240, 112, "generate()", ["app.py 内部生成器", "逐条 yield SSE 事件", "异常时回退友好回复"], "code"),
        Node("stream_ctx", 780, 660, 250, 112, "stream_with_context()", ["Flask 流式上下文", "保证请求上下文持续有效", "驱动前端实时接收"], "code"),
        Node("chat_stream", 1080, 660, 240, 112, "chat_stream()", ["client_mcp.py", "进入模型调度链路", "产出 thinking / tool / done"], "support"),
        Node("memory_tech", 820, 260, 260, 104, "技术B：记忆管理接口", ["将长期记忆管理能力 HTTP 化", "面向前端可视化列表与删除操作", "保持与检索链路解耦"], "tech"),
        Node("memory_list", 820, 430, 220, 112, "memory_list()", ["GET /memory/list", "加载 JSONL", "返回记忆条目列表"], "code"),
        Node("memory_delete", 1070, 430, 220, 112, "memory_delete()", ["POST /memory/delete", "改写 JSONL", "同步删除 SQLite 记录"], "code"),
        Node("memory_clear", 1320, 430, 220, 112, "memory_clear()", ["POST /memory/clear", "清空 JSONL", "清空 memories / memory_fts"], "code"),
        Node("memory_store", 1550, 600, 260, 112, "memory_tools + SQLite/JSONL", ["tools/memory_tools.py", "长期记忆原始记录与索引", "被接口层管理接口访问"], "support"),
        Node("security_tech", 1400, 260, 260, 104, "技术C：安全控制接口", ["面向运维与调试暴露状态能力", "支持安全状态查询与热重载", "不直接侵入业务逻辑"], "tech"),
        Node("security_status", 1370, 430, 220, 96, "security_status()", ["GET /security/status", "返回当前安全模块状态"], "code"),
        Node("security_reload", 1620, 430, 220, 96, "security_reload()", ["POST /security/reload", "触发 reload_security_config()"], "code"),
        Node("security_module", 1710, 620, 250, 112, "security_server.py", ["get_security_status()", "reload_security_config()", "统一安全配置中心"], "support"),
        Node("response", 1810, 180, 220, 96, "前端接收结果", ["SSE 消费事件", "刷新消息 / 状态 / 记忆页"], "support"),
    ]
    for node in nodes:
        c.add_node(node)

    c.edge("frontend", "root", "right", "left", "请求进入")
    c.edge("root", "dialog_tech", "left", "top", "对话入口")
    c.edge("root", "memory_tech", "bottom", "top", "记忆管理")
    c.edge("root", "security_tech", "right", "top", "安全控制")

    c.edge("dialog_tech", "json_body", "bottom", "top", "解析体")
    c.edge("dialog_tech", "emotion_tag", "bottom", "top", "预处理")
    c.edge("dialog_tech", "security_check_route", "bottom", "top", "风控")
    c.edge("json_body", "chat_route", "bottom", "top")
    c.edge("emotion_tag", "chat_route", "bottom", "top")
    c.edge("security_check_route", "chat_route", "bottom", "top")
    c.edge("chat_route", "generate_fn", "right", "left", "内部生成")
    c.edge("generate_fn", "stream_ctx", "right", "left", "包装流")
    c.edge("stream_ctx", "chat_stream", "right", "left", "调度事件源")
    c.edge("stream_ctx", "response", "right", "left", "SSE 推送", bend=120)

    c.edge("memory_tech", "memory_list", "bottom", "top", "列表")
    c.edge("memory_tech", "memory_delete", "bottom", "top", "删除")
    c.edge("memory_tech", "memory_clear", "bottom", "top", "清空")
    c.edge("memory_list", "memory_store", "right", "left", "读取")
    c.edge("memory_delete", "memory_store", "right", "left", "重写+删库")
    c.edge("memory_clear", "memory_store", "right", "left", "全量清空")

    c.edge("security_tech", "security_status", "bottom", "top", "状态查询")
    c.edge("security_tech", "security_reload", "bottom", "top", "热重载")
    c.edge("security_status", "security_module", "bottom", "top", "读取状态")
    c.edge("security_reload", "security_module", "bottom", "top", "刷新配置")
    c.edge("security_module", "security_check_route", "left", "right", "为对话接口提供风控", dashed=True, bend=170)

    c.add_note(1050, 1185, "接口层把前端操作收敛为稳定的本地 HTTP 服务边界，再分别连接调度、记忆与安全模块。", "middle")
    c.save("fig_3_8_service_interface_layer.svg")


def draw_34() -> None:
    c = Canvas(2200, 1320, "图3-9 模型调度层技术构成与关系图")
    c.add_caption("突出“意图分流 - 任务分段 - 工具规划 - 状态维护 - 风险确认 - 断点恢复”的调度主链")

    nodes = [
        Node("root", 980, 60, 260, 86, "模型调度层", ["自然语言转执行链路", "在回复/单工具/多步任务间切换"], "root"),
        Node("input", 80, 140, 240, 96, "用户输入", ["文本 / 图像", "自然语言任务表达"], "support"),
        Node("chat_stream", 360, 140, 250, 112, "chat_stream()", ["client_mcp.py", "调度主入口", "组织对话、工具与链路执行"], "support"),
        Node("intent_tech", 240, 340, 260, 104, "技术A：意图分流", ["优先用本地规则命中高频明确意图", "降低模型误判与自由生成成本"], "tech"),
        Node("intent_fn", 170, 520, 290, 130, "_local_intent_resolution()", ["memory_search / memory_save", "web_search / write_file", "amap_route_plan 等规则分流"], "code"),
        Node("reply_path", 80, 760, 240, 110, "直接回复 / 单工具", ["命中明确意图后快速收敛", "减少不必要规划"], "accent"),

        Node("segment_tech", 620, 340, 250, 104, "技术B：复合指令分段", ["把“再/然后/最后”拆成子片段", "为多步规划建立顺序结构"], "tech"),
        Node("segment_fn", 580, 520, 300, 112, "_final_split_chain_segments()", ["基于连接词切分 segment", "清洗标点与空片段"], "code"),

        Node("plan_tech", 1010, 340, 250, 104, "技术C：多步任务规划", ["将自然语言目标转为步骤数组", "显式记录 source_step / route_kind"], "tech"),
        Node("plan_fn", 960, 520, 320, 130, "_final_plan_tool_chain()", ["组合 memory / file / wechat 等步骤", "输出 tool_chain 列表", "固化为默认规划器实现"], "code"),

        Node("resolve_args", 1370, 500, 280, 112, "_resolve_tool_chain_args()", ["解析 {last_result} 等模板参数", "把前一步输出映射为下一步入参"], "code"),
        Node("render_template", 1370, 650, 280, 94, "_render_template_value()", ["模板值替换", "支持链路中结果复用"], "code"),

        Node("exec_tech", 1710, 340, 250, 104, "技术D：链路执行", ["逐步调用工具", "保存步骤结果与中间状态", "持续向前端推送进度"], "tech"),
        Node("run_step", 1700, 520, 250, 112, "_run_tool_step()", ["根据工具名调度执行模块", "返回 raw_text / structured_data"], "code"),
        Node("update_state", 1700, 680, 270, 112, "_update_tool_chain_state()", ["写入 chain_state.memory", "维护 step_outputs / last_result"], "code"),
        Node("chain_state", 1610, 860, 360, 128, "chain_state + step_outputs", ["状态容器", "保存步骤结果、记忆上下文、文档内容", "供后续步骤安全消费"], "support"),

        Node("risk_tech", 780, 820, 250, 104, "技术E：高风险确认", ["把外部副作用操作从自动执行链中隔离", "先预览、再确认、后执行"], "tech"),
        Node("risk_fn", 730, 990, 310, 130, "_maybe_prepare_high_risk_action()", ["拦截 write_file / wechat_fill_message / run_command", "生成预览文本与 pending token"], "accent"),
        Node("resume_fn", 1080, 980, 340, 130, "_continue_resumable_chain()", ["确认后从中断位置继续", "不重新规划整条任务链"], "accent"),
        Node("done", 1960, 150, 180, 96, "最终回复", ["done 事件", "工具结果汇总"], "support"),
    ]
    for node in nodes:
        c.add_node(node)

    c.edge("input", "chat_stream", "right", "left", "进入调度")
    c.edge("chat_stream", "root", "right", "left")
    c.edge("root", "intent_tech", "left", "top", "规则优先")
    c.edge("root", "segment_tech", "bottom", "top", "多步前置")
    c.edge("root", "plan_tech", "bottom", "top", "任务规划")
    c.edge("root", "exec_tech", "right", "top", "执行推进")

    c.edge("intent_tech", "intent_fn", "bottom", "top", "规则实现")
    c.edge("intent_fn", "reply_path", "bottom", "top", "命中后直接收敛")

    c.edge("segment_tech", "segment_fn", "bottom", "top", "分段实现")
    c.edge("segment_fn", "plan_fn", "right", "left", "segments 输入")
    c.edge("plan_tech", "plan_fn", "bottom", "top", "规划实现")

    c.edge("plan_fn", "resolve_args", "right", "left", "逐步解参")
    c.edge("resolve_args", "render_template", "bottom", "top", "模板替换")
    c.edge("resolve_args", "run_step", "right", "left", "形成最终调用参数")

    c.edge("exec_tech", "run_step", "bottom", "top", "执行")
    c.edge("run_step", "update_state", "bottom", "top", "回写结果")
    c.edge("update_state", "chain_state", "bottom", "top", "保存上下文")
    c.edge("chain_state", "resolve_args", "left", "bottom", "为后续步骤供值", dashed=True, bend=180)

    c.edge("exec_tech", "risk_tech", "left", "right", "高风险动作预检", dashed=True, bend=80)
    c.edge("risk_tech", "risk_fn", "bottom", "top", "预览生成")
    c.edge("risk_fn", "resume_fn", "right", "left", "确认后恢复")
    c.edge("resume_fn", "run_step", "right", "bottom", "从中断步骤继续", bend=150)
    c.edge("run_step", "done", "top", "bottom", "普通结果输出", bend=180)
    c.edge("resume_fn", "done", "right", "bottom", "恢复后汇总", dashed=True, bend=200)
    c.edge("reply_path", "done", "top", "left", "快速返回", dashed=True, bend=260)

    c.add_note(1110, 1255, "调度层的核心不是单次函数调用，而是把用户自然语言稳定转成可控、可恢复、可解释的执行链。", "middle")
    c.save("fig_3_9_model_orchestration_layer.svg")


def draw_35() -> None:
    c = Canvas(2220, 1380, "图3-10 工具执行层技术构成与关系图")
    c.add_caption("以统一调用入口串联五类工具模块，强调“技术能力 - 关键代码 - 工具间依赖关系”")

    nodes = [
        Node("root", 980, 60, 260, 86, "工具执行层", ["把调度决策落为真实动作", "多工具模块解耦组合"], "root"),
        Node("dispatch", 950, 210, 320, 112, "_run_tool_step() / 工具注册表", ["client_mcp.py", "统一工具分发入口", "根据 name 调度不同模块"], "support"),

        Node("memory_tech", 120, 240, 260, 104, "技术A：长期记忆工具", ["承接记忆写入、检索、注入与会话压缩", "支撑个性化与跨轮持续上下文"], "tech"),
        Node("memory_save", 70, 430, 220, 112, "memory_save()", ["写入 JSONL + SQLite", "规范化内容/标签/重要度"], "code"),
        Node("memory_search", 320, 430, 220, 130, "memory_search()", ["FTS + TF-IDF + 时间衰减", "按综合相关度返回记忆"], "code"),
        Node("memory_inject", 70, 620, 220, 112, "memory_inject_context()", ["自动挑选相关历史记忆", "生成注入式上下文片段"], "code"),
        Node("memory_compact", 320, 620, 220, 112, "memory_compact_session()", ["长会话压缩回写", "缓解上下文窗口膨胀"], "code"),
        Node("memory_db", 190, 820, 260, 112, "JSONL + SQLite FTS5", ["记忆原始记录与全文索引", "由 memory_tools.py 管理"], "support"),

        Node("wechat_tech", 620, 240, 260, 104, "技术B：微信自动化工具", ["窗口定位、联系人打开、消息预填", "强调前台确认与诊断目录"], "tech"),
        Node("wechat_win", 570, 430, 220, 112, "_get_wechat_win()", ["枚举窗口 + 进程识别", "必要时尝试唤起微信"], "code"),
        Node("wechat_open", 820, 430, 220, 130, "wechat_open_contact()", ["激活微信窗口", "搜索联系人并进入会话", "失败时回传调试目录"], "code"),
        Node("wechat_search", 570, 620, 220, 112, "_open_contact_by_search()", ["操作搜索框", "点击搜索结果进入聊天"], "code"),
        Node("wechat_fill", 820, 620, 220, 130, "wechat_fill_message()", ["聚焦消息框并粘贴内容", "只预填不自动发送"], "code"),
        Node("focus_box", 690, 820, 220, 112, "_focus_message_box()", ["退出搜索态", "定位并聚焦输入区域"], "code"),

        Node("file_tech", 1120, 240, 250, 104, "技术C：文件工具", ["轻量实现读、写、列目录", "风险控制由调度层统一承担"], "tech"),
        Node("read_file", 1080, 430, 200, 96, "read_file()", ["UTF-8 读取文本", "统一结构化返回"], "code"),
        Node("write_file", 1310, 430, 200, 112, "write_file()", ["自动创建目录", "完成文本写入"], "code"),
        Node("list_files", 1195, 620, 200, 96, "list_files()", ["列出目录项", "补充文件环境信息"], "code"),

        Node("web_tech", 1600, 240, 250, 104, "技术D：联网搜索工具", ["抓取搜索结果并尝试读取正文", "失败时保留浏览器接管通道"], "tech"),
        Node("search_results", 1540, 430, 220, 112, "_search_results()", ["构造搜索请求", "抓取标题/链接/摘要"], "code"),
        Node("web_search", 1790, 430, 220, 130, "web_search()", ["组织搜索结果文本", "读取部分网页正文"], "code"),
        Node("open_page", 1665, 620, 220, 112, "_open_visible_search_page()", ["自动抓取失败后", "打开浏览器搜索页兜底"], "code"),

        Node("map_tech", 840, 1020, 250, 104, "技术E：地图路线工具", ["地点解析 + 路线规划", "把自然语言位置转为结构化参数"], "tech"),
        Node("resolve_location", 720, 1190, 220, 112, "_resolve_location()", ["别名/文本/经纬度解析", "转为可用 location 参数"], "code"),
        Node("route_plan", 980, 1190, 240, 130, "amap_route_plan()", ["公交/步行/驾车分支", "整理路线距离、时长、费用"], "code"),
    ]
    for node in nodes:
        c.add_node(node)

    c.edge("root", "dispatch", "bottom", "top", "统一执行入口")
    c.edge("dispatch", "memory_tech", "left", "top", "分发 memory", bend=180)
    c.edge("dispatch", "wechat_tech", "left", "top", "分发 wechat", bend=110)
    c.edge("dispatch", "file_tech", "right", "top", "分发 file", bend=80)
    c.edge("dispatch", "web_tech", "right", "top", "分发 web", bend=180)
    c.edge("dispatch", "map_tech", "bottom", "top", "分发 amap")

    c.edge("memory_tech", "memory_save", "bottom", "top", "写入")
    c.edge("memory_tech", "memory_search", "bottom", "top", "检索")
    c.edge("memory_tech", "memory_inject", "bottom", "top", "注入")
    c.edge("memory_tech", "memory_compact", "bottom", "top", "压缩")
    c.edge("memory_save", "memory_db", "bottom", "top", "双写")
    c.edge("memory_search", "memory_db", "bottom", "top", "查询索引")
    c.edge("memory_inject", "memory_search", "right", "left", "复用相关性逻辑", dashed=True)
    c.edge("memory_compact", "memory_save", "left", "bottom", "压缩结果回写", dashed=True, bend=120)

    c.edge("wechat_tech", "wechat_win", "bottom", "top", "窗口定位")
    c.edge("wechat_tech", "wechat_open", "bottom", "top", "打开联系人")
    c.edge("wechat_tech", "wechat_fill", "bottom", "top", "预填消息")
    c.edge("wechat_win", "wechat_open", "right", "left", "提供窗口上下文")
    c.edge("wechat_open", "wechat_search", "left", "top", "通过搜索进入会话")
    c.edge("wechat_fill", "focus_box", "left", "top", "输入框聚焦")
    c.edge("wechat_open", "wechat_fill", "bottom", "top", "会话已进入", dashed=True)

    c.edge("file_tech", "read_file", "bottom", "top", "读")
    c.edge("file_tech", "write_file", "bottom", "top", "写")
    c.edge("file_tech", "list_files", "bottom", "top", "列目录")

    c.edge("web_tech", "search_results", "bottom", "top", "抓取")
    c.edge("web_tech", "web_search", "bottom", "top", "组织输出")
    c.edge("search_results", "web_search", "right", "left", "结果输入")
    c.edge("web_search", "open_page", "bottom", "top", "抓取失败时兜底", dashed=True)

    c.edge("map_tech", "resolve_location", "bottom", "top", "位置解析")
    c.edge("map_tech", "route_plan", "bottom", "top", "路线规划")
    c.edge("resolve_location", "route_plan", "right", "left", "提供 origin/destination")

    c.add_note(1110, 1350, "工具层保持单工具边界清晰，复杂任务通过调度层串联，多工具结果再统一回流给上层。", "middle")
    c.save("fig_3_10_tools_execution_layer.svg")


def draw_36() -> None:
    c = Canvas(2140, 1320, "图3-11 安全与数据层技术构成与关系图")
    c.add_caption("分为“安全过滤链”和“长期记忆数据链”两条主线，强调统一入口、存储结构与横向支撑关系")

    nodes = [
        Node("root", 950, 60, 280, 86, "安全与数据层", ["安全控制 + 数据持久化", "为系统持续运行提供底座"], "root"),
        Node("security_tech", 260, 220, 260, 104, "技术A：统一安全过滤", ["集中组织总开关、限流、内容过滤与审计", "作为接口层与执行链路的安全边界"], "tech"),
        Node("security_check", 210, 400, 260, 112, "security_check()", ["统一入口", "顺序调用限流与内容过滤", "写入审计结果"], "accent"),
        Node("rate_limit", 70, 610, 230, 112, "_check_rate_limit()", ["时间窗口请求桶", "超阈值直接拦截"], "code"),
        Node("content_check", 340, 610, 230, 112, "_check_content()", ["长度限制", "自定义规则判定"], "code"),
        Node("fuzzy_match", 610, 610, 230, 130, "_fuzzy_match()", ["原词命中", "标准化变体匹配", "拼音与替代写法识别"], "code"),
        Node("audit", 610, 810, 230, 112, "_write_audit()", ["写入 security_audit.log", "保留放行/拦截记录"], "code"),
        Node("service_layer", 60, 960, 250, 96, "服务接口层", ["/chat_stream 等入口接入安全检查"], "support"),
        Node("orchestration", 360, 960, 250, 96, "模型调度层", ["高风险确认与执行控制依赖安全边界"], "support"),

        Node("data_tech", 1230, 220, 280, 104, "技术B：长期记忆双存储", ["JSONL 保留原始记录", "SQLite FTS5 提供全文检索"], "tech"),
        Node("memory_save", 1190, 400, 240, 112, "memory_save()", ["长期记忆写入入口", "构造结构化 record"], "code"),
        Node("chunk_text", 1460, 400, 220, 112, "_chunk_text()", ["长文本分块", "提升检索粒度"], "code"),
        Node("db_conn", 1720, 390, 240, 130, "_get_db() / _init_db()", ["连接管理", "初始化 memories 主表", "初始化 memory_fts 虚表"], "code"),
        Node("jsonl_store", 1120, 650, 230, 112, "_save_record_to_jsonl()", ["顺序写入 JSONL", "保留 title/tags/time 等元数据"], "support"),
        Node("sqlite_mem", 1410, 650, 220, 112, "SQLite memories", ["结构化主表", "长期记忆正文与元数据"], "support"),
        Node("sqlite_fts", 1680, 650, 220, 112, "SQLite FTS5", ["全文检索索引", "支撑高效搜索"], "support"),
        Node("memory_search", 1410, 860, 240, 130, "memory_search()", ["FTS 分数 + TF-IDF", "时间衰减 + 重要度加权", "返回相关记忆摘要"], "code"),
        Node("memory_inject", 1690, 860, 240, 112, "memory_inject_context()", ["会话前自动注入相关记忆", "供模型生成阶段参考"], "code"),
        Node("tool_layer", 1180, 1030, 250, 96, "工具执行层", ["长期记忆工具直接操作数据层"], "support"),
    ]
    for node in nodes:
        c.add_node(node)

    c.edge("root", "security_tech", "left", "top", "安全主线")
    c.edge("root", "data_tech", "right", "top", "数据主线")

    c.edge("security_tech", "security_check", "bottom", "top", "统一入口")
    c.edge("security_check", "rate_limit", "bottom", "top", "先限流")
    c.edge("security_check", "content_check", "bottom", "top", "再内容过滤")
    c.edge("content_check", "fuzzy_match", "right", "left", "敏感匹配")
    c.edge("security_check", "audit", "right", "top", "写审计", dashed=True)
    c.edge("fuzzy_match", "audit", "bottom", "top", "拦截/放行记录")
    c.edge("service_layer", "security_check", "top", "left", "接口请求接入")
    c.edge("orchestration", "security_check", "top", "bottom", "执行链安全约束", dashed=True, bend=120)

    c.edge("data_tech", "memory_save", "bottom", "top", "写入入口")
    c.edge("data_tech", "chunk_text", "bottom", "top", "分块")
    c.edge("data_tech", "db_conn", "bottom", "top", "建库与连接")
    c.edge("memory_save", "jsonl_store", "bottom", "top", "原始记录持久化")
    c.edge("memory_save", "sqlite_mem", "bottom", "top", "写 memories")
    c.edge("chunk_text", "sqlite_mem", "bottom", "top", "分块后入库")
    c.edge("db_conn", "sqlite_mem", "bottom", "top", "表结构支撑")
    c.edge("db_conn", "sqlite_fts", "bottom", "top", "索引结构支撑")
    c.edge("sqlite_mem", "sqlite_fts", "right", "left", "内容索引化", dashed=True)
    c.edge("sqlite_fts", "memory_search", "bottom", "top", "全文检索")
    c.edge("jsonl_store", "memory_search", "right", "left", "回读原始记录")
    c.edge("memory_search", "memory_inject", "right", "left", "复用检索结果", dashed=True)
    c.edge("tool_layer", "memory_save", "top", "left", "工具写入")
    c.edge("tool_layer", "memory_search", "top", "bottom", "工具检索")
    c.edge("security_check", "memory_save", "right", "left", "对写入动作形成前置约束", dashed=True, bend=240)

    c.add_note(1070, 1260, "安全链负责放行与拦截判定，数据链负责长期记忆的原始记录保存、索引构建与检索支撑。", "middle")
    c.save("fig_3_11_security_and_data_layer.svg")


def draw_37() -> None:
    c = Canvas(2260, 1360, "图3-12 第三章核心工程链路总览图")
    c.add_caption("将 3.2-3.6 五层能力合并展示，突出主调用链、横向支撑层与关键技术节点之间的协同关系")

    nodes = [
        Node("user", 70, 300, 220, 104, "用户请求", ["文本输入", "语音输入", "图像输入"], "support"),
        Node("ui_root", 340, 210, 300, 138, "3.2 用户交互层", ["DesktopController", "QWebChannel", "/mic_* 接口", "Edge TTS / Style-Bert-VITS2", "桌面宿主 + 前端桥接 + 语音闭环"], "root"),
        Node("ui_host", 330, 420, 220, 112, "桌面宿主技术", ["窗口 / 托盘 / 热键", "桌面角色状态管理"], "tech"),
        Node("ui_voice", 580, 420, 220, 112, "语音技术", ["录音识别接口", "本地播报引擎"], "tech"),

        Node("service_root", 760, 210, 300, 138, "3.3 服务接口层", ["Flask + HTTP", "/chat_stream", "/memory/*", "/security/*", "SSE 流式响应"], "root"),
        Node("service_dialog", 760, 420, 220, 112, "接口技术", ["请求标准化", "记忆管理接口", "安全控制接口"], "tech"),
        Node("service_code", 1000, 420, 220, 130, "关键代码", ["chat_stream_route()", "memory_list()/delete()/clear()", "security_status()/reload()"], "code"),

        Node("orch_root", 1180, 210, 300, 138, "3.4 模型调度层", ["意图分流", "任务分段", "多步规划", "链路执行 + 风险确认"], "root"),
        Node("orch_tech", 1180, 420, 220, 112, "调度技术", ["规则优先", "状态维护", "断点恢复"], "tech"),
        Node("orch_code", 1420, 420, 220, 130, "关键代码", ["_local_intent_resolution()", "_final_plan_tool_chain()", "_maybe_prepare_high_risk_action()", "_continue_resumable_chain()"], "code"),

        Node("tool_root", 1600, 210, 300, 138, "3.5 工具执行层", ["长期记忆", "微信自动化", "文件工具", "联网搜索", "地图路线"], "root"),
        Node("tool_tech", 1600, 420, 220, 130, "工具技术", ["外部动作执行", "模块化工具边界", "统一工具入口"], "tech"),
        Node("tool_code", 1840, 420, 240, 148, "关键代码", ["memory_search()", "wechat_open_contact()", "write_file()", "web_search()", "amap_route_plan()"], "code"),

        Node("result", 1980, 300, 210, 104, "结果回传", ["文本回复", "工具结果", "语音播报反馈"], "support"),

        Node("security_root", 680, 760, 360, 138, "3.6 安全与数据层", ["security_check()", "_check_rate_limit()", "_check_content()", "_fuzzy_match()", "security_audit.log"], "root"),
        Node("data_root", 1120, 760, 360, 138, "长期记忆数据支撑", ["_get_db() / _init_db()", "JSONL 原始记录", "SQLite memories", "SQLite FTS5"], "root"),
        Node("support_note", 1560, 790, 500, 120, "横向支撑关系", ["安全层向接口层和执行层提供风控约束", "数据层向记忆工具和调度上下文提供持久化支撑", "两者共同保证本地智能体可控、可追溯、可持续运行"], "support"),
    ]
    for node in nodes:
        c.add_node(node)

    c.edge("user", "ui_root", "right", "left", "交互进入")
    c.edge("ui_root", "service_root", "right", "left", "转服务请求")
    c.edge("service_root", "orch_root", "right", "left", "标准化后进入调度")
    c.edge("orch_root", "tool_root", "right", "left", "需要执行时调用工具")
    c.edge("tool_root", "result", "right", "left", "执行结果")
    c.edge("result", "ui_root", "left", "right", "界面显示 / 语音播报", dashed=True, bend=260)

    c.edge("ui_root", "ui_host", "bottom", "top", "宿主能力")
    c.edge("ui_root", "ui_voice", "bottom", "top", "语音能力")

    c.edge("service_root", "service_dialog", "bottom", "top", "接口技术")
    c.edge("service_root", "service_code", "bottom", "top", "接口代码")
    c.edge("service_dialog", "service_code", "right", "left", "由代码实现", dashed=True)

    c.edge("orch_root", "orch_tech", "bottom", "top", "调度技术")
    c.edge("orch_root", "orch_code", "bottom", "top", "调度代码")
    c.edge("orch_tech", "orch_code", "right", "left", "由代码实现", dashed=True)

    c.edge("tool_root", "tool_tech", "bottom", "top", "工具技术")
    c.edge("tool_root", "tool_code", "bottom", "top", "工具代码")
    c.edge("tool_tech", "tool_code", "right", "left", "由代码实现", dashed=True)

    c.edge("security_root", "service_root", "top", "bottom", "接口安全检查", dashed=True, bend=180)
    c.edge("security_root", "tool_root", "top", "bottom", "高风险动作约束", dashed=True, bend=220)
    c.edge("data_root", "orch_root", "top", "bottom", "记忆注入与状态复用", dashed=True, bend=200)
    c.edge("data_root", "tool_root", "top", "bottom", "长期记忆读写", dashed=True, bend=150)
    c.edge("security_root", "data_root", "right", "left", "共同构成底层运行保障", dashed=True)

    c.add_note(1130, 1300, "系统主链围绕“用户交互 - 接口标准化 - 调度决策 - 工具执行 - 结果回传”展开，安全与数据层提供横向支撑。", "middle")
    c.save("fig_3_12_chapter3_overview.svg")


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    draw_33()
    draw_34()
    draw_35()
    draw_36()
    draw_37()
    print("chapter3 diagrams regenerated")


if __name__ == "__main__":
    main()
