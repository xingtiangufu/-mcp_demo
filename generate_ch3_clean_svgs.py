from __future__ import annotations

from pathlib import Path
import html
import math
import textwrap


OUT_DIR = Path(r"C:\Users\33059\Desktop\毕设\第三章SVG重绘_黑白版")
FONT = '"SimSun","宋体",serif'
BASE_FONT_PT = 10.5
SMALL_FONT_PT = 10
TITLE_FONT_PT = 10.5


def esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def wrap_cn(text: str, width: int) -> list[str]:
    text = str(text).strip()
    if not text:
        return [""]
    lines: list[str] = []
    for part in text.split("\n"):
        current = ""
        units = []
        for ch in part:
            units.append(ch)
        for ch in units:
            current += ch
            visual = sum(2 if "\u4e00" <= c <= "\u9fff" else 1 for c in current)
            if visual >= width:
                lines.append(current)
                current = ""
        if current:
            lines.append(current)
    return lines or [""]


def text_block(x: float, y: float, text: str, size: float = BASE_FONT_PT, anchor: str = "middle", width: int = 18, line_h: int = 18) -> str:
    lines = wrap_cn(text, width)
    out = [f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}">']
    start_dy = 0
    for i, line in enumerate(lines):
        dy = start_dy if i == 0 else line_h
        out.append(f'<tspan x="{x}" dy="{dy}">{esc(line)}</tspan>')
    out.append("</text>")
    return "\n".join(out)


def svg_shell(width: int, height: int, body: str) -> str:
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="170mm" height="{height / width * 170:.1f}mm" viewBox="0 0 {width} {height}">
<style>
  svg {{ background:#fff; }}
  text {{ font-family:{FONT}; fill:#000; font-size:{BASE_FONT_PT}pt; }}
  .title {{ font-size:{TITLE_FONT_PT}pt; font-weight:bold; }}
  .label {{ font-size:{BASE_FONT_PT}pt; }}
  .small {{ font-size:{SMALL_FONT_PT}pt; }}
  .box {{ fill:#fff; stroke:#000; stroke-width:1.2; }}
  .group {{ fill:#fff; stroke:#000; stroke-width:1.1; stroke-dasharray:5 4; }}
  .line {{ stroke:#000; stroke-width:1.2; fill:none; marker-end:url(#arrow); }}
  .thin {{ stroke:#000; stroke-width:0.8; fill:none; }}
  .head {{ font-weight:bold; }}
</style>
<defs>
  <marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto" markerUnits="strokeWidth">
    <path d="M0,0 L8,3 L0,6 Z" fill="#000"/>
  </marker>
</defs>
<rect x="0" y="0" width="{width}" height="{height}" fill="#fff"/>
{body}
</svg>
'''


def rect(x: float, y: float, w: float, h: float, cls: str = "box", rx: int = 0) -> str:
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" class="{cls}"/>'


def line(x1: float, y1: float, x2: float, y2: float, cls: str = "line") -> str:
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" class="{cls}"/>'


def save(name: str, content: str) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(content, encoding="utf-8")


def flow_diagram(name: str, title: str, nodes: list[str], note: str = "", width: int = 1120) -> None:
    box_w, box_h = 220, 76
    cols = 3 if len(nodes) > 3 else len(nodes)
    rows = math.ceil(len(nodes) / cols)
    x_gap = (width - cols * box_w) / (cols + 1)
    y0 = 76
    y_gap = 42
    note_h = 58 if note else 0
    height = y0 + rows * box_h + (rows - 1) * y_gap + note_h + 42
    body = [text_block(width / 2, 34, title, size=TITLE_FONT_PT, width=60)]
    positions: list[tuple[float, float]] = []
    for i, node in enumerate(nodes):
        row, col = divmod(i, cols)
        x = x_gap + col * (box_w + x_gap)
        y = y0 + row * (box_h + y_gap)
        positions.append((x, y))
        body.append(rect(x, y, box_w, box_h))
        body.append(text_block(x + box_w / 2, y + 29, node, size=BASE_FONT_PT, width=20, line_h=22))
        if i:
            px, py = positions[i - 1]
            if col > 0:
                body.append(line(px + box_w, py + box_h / 2, x - 8, y + box_h / 2))
            else:
                body.append(f'<path d="M {px + box_w / 2} {py + box_h} L {px + box_w / 2} {y - 22} L {x + box_w / 2} {y - 22} L {x + box_w / 2} {y - 8}" class="line"/>')
    if note:
        ny = y0 + rows * box_h + (rows - 1) * y_gap + 24
        body.append(rect(80, ny, width - 160, 46, cls="group"))
        body.append(text_block(width / 2, ny + 19, note, size=SMALL_FONT_PT, width=80, line_h=18))
    save(name, svg_shell(width, height, "\n".join(body)))


def layered_diagram(name: str, title: str, layers: list[tuple[str, str]], width: int = 1120) -> None:
    row_h = 86
    height = 96 + len(layers) * row_h + 30
    body = [text_block(width / 2, 34, title, size=TITLE_FONT_PT, width=60)]
    x, w = 110, width - 220
    y = 74
    for i, (layer, desc) in enumerate(layers):
        yy = y + i * row_h
        body.append(rect(x, yy, w, 66))
        body.append(text_block(x + 92, yy + 28, layer, size=BASE_FONT_PT, width=14, line_h=22))
        body.append(line(x + 195, yy, x + 195, yy + 66, cls="thin"))
        body.append(text_block(x + 220, yy + 27, desc, size=BASE_FONT_PT, anchor="start", width=55, line_h=22))
        if i < len(layers) - 1:
            body.append(line(width / 2, yy + 66, width / 2, yy + row_h - 8))
    save(name, svg_shell(width, height, "\n".join(body)))


def branch_diagram(name: str, title: str, center: str, branches: list[tuple[str, str]], width: int = 1120) -> None:
    height = 560
    body = [text_block(width / 2, 34, title, size=TITLE_FONT_PT, width=60)]
    cx, cy = width / 2, 235
    body.append(rect(cx - 140, cy - 42, 280, 84))
    body.append(text_block(cx, cy - 14, center, size=BASE_FONT_PT, width=25, line_h=22))
    positions = [(95, 96), (470, 96), (845, 96), (95, 382), (470, 382), (845, 382)]
    for (label, desc), (x, y) in zip(branches, positions):
        body.append(rect(x, y, 220, 88))
        body.append(text_block(x + 110, y + 28, label, size=BASE_FONT_PT, width=18, line_h=21))
        body.append(text_block(x + 110, y + 58, desc, size=SMALL_FONT_PT, width=22, line_h=18))
        body.append(line(cx, cy, x + 110, y + (88 if y < cy else 0)))
    save(name, svg_shell(width, height, "\n".join(body)))


def table_svg(name: str, title: str, headers: list[str], rows: list[list[str]], widths: list[int], width: int = 1120) -> None:
    margin = 38
    usable = width - margin * 2
    col_ws = [usable * w / sum(widths) for w in widths]
    header_h = 48
    row_heights = []
    for row in rows:
        max_lines = 1
        for text, cw in zip(row, col_ws):
            max_lines = max(max_lines, len(wrap_cn(text, max(8, int(cw / 10)))))
        row_heights.append(max(58, 24 + max_lines * 22))
    height = 92 + header_h + sum(row_heights) + 34
    body = [text_block(width / 2, 34, title, size=TITLE_FONT_PT, width=70)]
    x = margin
    y = 70
    body.append(rect(x, y, usable, header_h))
    cx = x
    for i, (h, cw) in enumerate(zip(headers, col_ws)):
        if i:
            body.append(line(cx, y, cx, y + header_h, cls="thin"))
        body.append(text_block(cx + cw / 2, y + 29, h, size=BASE_FONT_PT, width=max(8, int(cw / 10)), line_h=22))
        cx += cw
    y += header_h
    for row, rh in zip(rows, row_heights):
        body.append(rect(x, y, usable, rh))
        cx = x
        for i, (text, cw) in enumerate(zip(row, col_ws)):
            if i:
                body.append(line(cx, y, cx, y + rh, cls="thin"))
            body.append(text_block(cx + 10, y + 28, text, size=BASE_FONT_PT, anchor="start", width=max(8, int((cw - 20) / 10)), line_h=22))
            cx += cw
        y += rh
    save(name, svg_shell(width, height, "\n".join(body)))


def make_all() -> None:
    flow_diagram(
        "图3-1_系统演进流程图.svg",
        "系统能力演进流程图",
        ["环境搭建\n与服务启动", "本地对话\n服务联通", "工具注册\n与调用", "多步任务\n编排", "桌面宿主\n集成", "测试验证\n与交付"],
        "系统从本地运行环境出发，逐步形成对话服务、工具调用、多步编排和桌面端交互能力。",
    )
    layered_diagram(
        "图3-2_成品版五层结构图.svg",
        "成品版系统五层结构图",
        [
            ("用户交互层", "PyQt 桌面宿主、WebView、语音输入、语音播报、托盘与热键"),
            ("服务接口层", "Flask 本地 HTTP 接口、SSE 流式对话、记忆管理、安全控制"),
            ("模型调度层", "意图分流、多步任务规划、链路状态维护、高风险确认"),
            ("工具执行层", "记忆、文件、联网、地图、微信自动化等独立工具模块"),
            ("安全与数据层", "安全过滤、审计日志、JSONL 与 SQLite FTS5 长期记忆"),
        ],
    )
    branch_diagram(
        "图3-3_用户交互层结构图.svg",
        "用户交互层结构图",
        "DesktopController",
        [
            ("桌面宿主", "FloatingChatWindow\nQSystemTrayIcon"),
            ("网页承载", "QWebEngineView\n本地页面"),
            ("前后端桥接", "QWebChannel\nTTSBridge"),
            ("语音输入", "/mic_start\n/mic_stop"),
            ("语音播报", "Edge TTS\nStyle-Bert-VITS2"),
            ("热键唤醒", "HotkeyManager\nctrl+space"),
        ],
    )
    flow_diagram("图3-4_桌面控制器初始化流程图.svg", "桌面控制器初始化流程图", ["配置 Qt\nWebEngine", "创建 TTS\n与角色视图", "构建 WebView\n与桥接对象", "创建窗口\n托盘和热键", "探测并连接\n本地后端"], "")
    flow_diagram("图3-5_QWebChannel桥接关系图.svg", "QWebChannel 前后端桥接关系图", ["前端 JavaScript", "QWebChannel", "TTSBridge\nAppStateBridge", "本地 TTS\n角色状态", "PyQt 桌面宿主"], "")
    flow_diagram("图3-6_语音输入流程图.svg", "语音输入流程图", ["点击录音\n/mic_start", "sounddevice\n优先采集", "PyAudio\n失败回退", "停止录音\n/mic_stop", "Whisper 转写\n/mic_result"], "录音、识别和结果轮询分离，避免界面被长时间阻塞。")
    flow_diagram("图3-7_语音播报流程图.svg", "语音播报统一调用流程图", ["前端播报请求", "TTSBridge", "create_desktop_tts_engine()", "EdgeTTSEngineAdapter\n或 StyleBertVITS2Engine", "本地播放\n状态回传"], "")
    layered_diagram(
        "图3-8_服务接口层结构图.svg",
        "服务接口层结构图",
        [
            ("对话入口", "POST /chat_stream：安全检查、情绪标签、SSE 事件返回"),
            ("记忆管理", "GET /memory/list、POST /memory/delete、POST /memory/clear"),
            ("安全控制", "GET /security/status、POST /security/reload、POST /security/toggle"),
            ("工具开关", "POST /tools/toggle：控制工具模块是否允许执行"),
        ],
    )
    flow_diagram("图3-9_流式对话接口调用链路图.svg", "流式对话接口调用链路图", ["前端提交\nmessage", "_json_body\n解析请求", "security_check\n安全过滤", "chat_stream\n调度执行", "SSE 返回\n工具与回复事件"], "")
    branch_diagram(
        "图3-10_模型调度层结构图.svg",
        "模型调度层结构图",
        "chat_stream()",
        [
            ("闲聊判断", "_is_small_talk"),
            ("本地意图", "_local_intent_resolution"),
            ("多步规划", "_final_plan_tool_chain"),
            ("工具执行", "_run_tool_step"),
            ("状态维护", "chain_state\nstep_outputs"),
            ("风险确认", "_maybe_prepare_high_risk_action"),
        ],
    )
    flow_diagram("图3-11_本地意图分流逻辑图.svg", "本地意图分流逻辑图", ["用户输入", "记忆保存\n或查询", "路线/文件\n联网/微信", "生成工具\n调用描述", "进入执行\n或返回追问"], "")
    flow_diagram("图3-12_多步任务与确认流程图.svg", "多步任务与高风险确认流程图", ["复合指令", "拆解为\n工具步骤", "执行前序\n低风险步骤", "遇到写文件\n或微信预填", "生成预览\n等待 Y/N", "确认后\n继续链路"], "")
    branch_diagram(
        "图3-13_工具执行层结构图.svg",
        "工具执行层结构图",
        "_run_tool_step()",
        [
            ("长期记忆", "memory_save\nmemory_search"),
            ("文件工具", "read_file\nwrite_file"),
            ("联网搜索", "web_search\nweb_read_page"),
            ("地图路线", "_resolve_location\namap_route_plan"),
            ("微信自动化", "wechat_open_contact\nwechat_fill_message"),
            ("系统工具", "run_command\n日期/系统信息"),
        ],
    )
    flow_diagram("图3-14_微信自动化流程图.svg", "微信自动化流程图", ["定位微信窗口", "搜索联系人", "打开候选聊天", "确认联系人", "聚焦输入框", "预填消息\n不自动发送"], "微信相关动作属于高风险桌面自动化，执行前必须经过预览与确认。")
    branch_diagram(
        "图3-15_安全与数据层结构图.svg",
        "安全与数据层结构图",
        "security_check()\n长期记忆存储",
        [
            ("请求限流", "_check_rate_limit"),
            ("内容过滤", "_check_content"),
            ("审计日志", "security_audit.log"),
            ("原始记忆", "JSONL"),
            ("检索索引", "SQLite FTS5"),
            ("工具开关", "config.json"),
        ],
    )
    flow_diagram("图3-16_长期记忆双存储流程图.svg", "长期记忆双存储流程图", ["memory_save", "写入 JSONL\n原始记录", "文本分块", "写入 SQLite\nFTS5 索引", "memory_search\n混合检索"], "")
    layered_diagram(
        "图3-17_软件结构总览图.svg",
        "软件结构总览图",
        [
            ("入口", "桌面快捷方式、desktop_app_launcher.vbs、desktop_app.py"),
            ("宿主", "PyQt 桌面窗口、WebView、托盘、热键、语音桥接"),
            ("服务", "app.py 提供本地 HTTP 接口与流式对话服务"),
            ("调度", "client_mcp.py 完成意图识别、工具链规划和确认控制"),
            ("工具", "tools 目录下按模块注册文件、记忆、地图、联网、微信等能力"),
            ("数据", "config.json、chat_data、memory.db、日志与审计文件"),
        ],
    )

    table_svg(
        "表3-1_开发问题与解决措施.svg",
        "开发过程中遇到的主要问题及解决措施",
        ["问题类别", "典型表现", "解决措施"],
        [
            ["环境配置", "依赖缺失、虚拟环境混用、路径嵌套导致导入失败", "统一 Conda 环境、整理目录结构、规范启动脚本与配置文件"],
            ["接口联调", "工具列表解析失败、返回结构与预期不一致", "补充日志与异常追踪，统一工具返回结构"],
            ["模型调用", "模型名或接口配置错误，前端只显示 network error", "调整兼容接口与参数，补充友好错误提示"],
            ["语音识别", "录音过短、识别超时、设备选择不稳定", "增加 sounddevice/PyAudio 双后端、超时控制和识别日志"],
            ["工具调度", "自然语言无法稳定命中正确工具", "增强本地规则，前置地图、文件、记忆等高频意图"],
            ["多工具协同", "前一步结果无法传递到后一步", "引入 chain_state 与 step_outputs 保存中间结果"],
            ["微信自动化", "联系人定位和输入框聚焦不稳定", "采用窗口定位、搜索、预填确认和人工确认机制"],
            ["打包部署", "源码修改后仍启动旧版本", "梳理快捷方式、源码入口和打包入口，保留运行日志"],
        ],
        [1.1, 2.0, 2.2],
    )
    table_svg(
        "表3-2_用户交互层技术表.svg",
        "用户交互层技术平铺表",
        ["模块", "实现对象/函数", "作用"],
        [
            ["桌面宿主", "DesktopController、FloatingChatWindow、QSystemTrayIcon", "承载聊天窗口，提供托盘常驻、显示隐藏和退出控制"],
            ["网页承载", "QWebEngineView、_configure_qtwebengine_profile()", "加载本地前端页面并维护 WebEngine 缓存与存储"],
            ["桥接对象", "QWebChannel、TTSBridge、AppStateBridge", "连接前端 JavaScript 与本地 Python 能力"],
            ["热键唤醒", "HotkeyManager", "注册全局快捷键，快速唤起桌面窗口"],
            ["语音输入", "/mic_start、/mic_stop、/mic_result/<job_id>", "完成录音、停止、转写和结果轮询"],
            ["语音播报", "create_desktop_tts_engine()、EdgeTTSEngineAdapter、StyleBertVITS2Engine", "将回复文本转为语音并播放"],
        ],
        [1.0, 2.4, 2.2],
    )
    table_svg(
        "表3-3_服务接口层技术表.svg",
        "服务接口层技术平铺表",
        ["接口组", "主要接口", "说明"],
        [
            ["对话服务", "POST /chat_stream", "统一处理文本与图片输入，经过安全检查后以 SSE 返回结果"],
            ["配置与工具", "GET /config_full、POST /tools/toggle", "向前端提供配置并控制工具模块启停"],
            ["记忆管理", "GET /memory/list、POST /memory/delete、POST /memory/clear", "提供长期记忆的查看、删除和清空能力"],
            ["安全控制", "GET /security/status、POST /security/reload、POST /security/toggle", "查看安全状态并热更新安全策略"],
            ["语音输入", "POST /mic_start、POST /mic_stop、GET /mic_result/<job_id>", "管理录音任务和异步识别结果"],
        ],
        [1.0, 2.4, 2.2],
    )
    table_svg(
        "表3-4_模型调度层技术表.svg",
        "模型调度层技术平铺表",
        ["机制", "实现函数", "作用"],
        [
            ["闲聊识别", "_is_small_talk()", "避免普通闲聊误触发工具"],
            ["意图分流", "_local_intent_resolution()", "将明确请求转为标准化工具调用"],
            ["多步规划", "_final_plan_tool_chain()", "把复合指令拆成可执行工具序列"],
            ["链路状态", "chain_state、step_outputs", "保存前序工具结果供后续步骤复用"],
            ["工具执行", "_run_tool_step()", "检查工具开关并调用注册工具"],
            ["风险确认", "_maybe_prepare_high_risk_action()", "对写文件、微信、命令等动作先预览再确认"],
        ],
        [1.0, 2.2, 2.4],
    )
    table_svg(
        "表3-5_工具执行层技术表.svg",
        "工具执行层技术平铺表",
        ["工具类别", "核心函数", "执行边界"],
        [
            ["长期记忆", "memory_save()、memory_search()", "负责写入和检索用户长期信息"],
            ["文件工具", "read_file()、write_file()、list_files()", "负责本地文件读写和目录列出，风险确认由上层控制"],
            ["联网搜索", "web_search()、_search_results()、_open_visible_search_page()", "搜索公开信息，失败时打开浏览器搜索页兜底"],
            ["地图路线", "_resolve_location()、amap_route_plan()", "解析地点并返回公交、步行或驾车路线"],
            ["微信自动化", "wechat_open_contact()、wechat_fill_message()", "打开联系人并预填消息，不自动点击发送"],
            ["系统工具", "run_command()", "执行系统命令，必须经过高风险确认"],
        ],
        [1.0, 2.4, 2.2],
    )
    table_svg(
        "表3-6_安全与数据层技术表.svg",
        "安全与数据层技术平铺表",
        ["模块", "实现对象/文件", "说明"],
        [
            ["统一检查", "security_check()", "组织限流、内容过滤和审计写入"],
            ["请求限流", "_check_rate_limit()", "限制时间窗口内请求数量，降低滥用风险"],
            ["内容过滤", "_check_content()", "检查长度、自定义规则和敏感内容"],
            ["审计日志", "security_audit.log", "记录放行和拦截结果，便于追踪问题"],
            ["原始记忆", "memory.jsonl", "保存可读、可追溯的长期记忆记录"],
            ["检索索引", "memory.db / SQLite FTS5", "提供高效全文检索能力"],
        ],
        [1.0, 2.2, 2.4],
    )

    guide = """# 第三章图表删改建议

建议把第三章图控制在 17 张左右，表控制在 6 张左右。截图类、函数截图类、重复的单函数流程图建议删除或合并。

## 建议保留/替换
- 3.1 保留：系统演进流程图、五层结构图、开发问题表。
- 3.2 保留：用户交互层结构图、桌面控制器初始化、QWebChannel 桥接、语音输入、语音播报、用户交互层技术表。
- 3.3 保留：服务接口层结构图、流式对话接口链路、服务接口层技术表。
- 3.4 保留：模型调度层结构图、意图分流、多步任务与高风险确认、模型调度层技术表。
- 3.5 保留：工具执行层结构图、微信自动化流程、工具执行层技术表。
- 3.6 保留：安全与数据层结构图、长期记忆双存储流程、安全与数据层技术表。
- 3.7 保留：软件结构总览图。

## 建议删除或合并
- 大量环境异常截图、修复后截图：正文用文字概括，必要时保留 1 张综合图即可。
- 单个函数截图：改为流程图或技术表，不直接截代码。
- Edge TTS 与 Style-Bert-VITS2 分别成图：合并为“语音播报统一调用流程图”。
- 记忆写入、混合检索、自动注入、压缩写入：正文很长时保留 1 张“双存储流程图”，其余用文字说明。
- 安全过滤中的限流、内容过滤、敏感匹配：合并到“安全与数据层结构图”和技术表。
"""
    (OUT_DIR / "00_第三章图表替换建议.md").write_text(guide, encoding="utf-8")


if __name__ == "__main__":
    make_all()
    print(f"generated: {OUT_DIR}")
