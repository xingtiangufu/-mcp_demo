from __future__ import annotations

import os
import textwrap
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt

OUT_DIR = Path(r'C:\Users\33059\Desktop\mcp_demo\mcp_demo\chapter3_diagrams')
OUT_DIR.mkdir(parents=True, exist_ok=True)

font_paths = [r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\simhei.ttf']
for fpath in font_paths:
    if os.path.exists(fpath):
        FONT_PROP = fm.FontProperties(fname=fpath)
        break
else:
    FONT_PROP = fm.FontProperties()
plt.rcParams['axes.unicode_minus'] = False


def wrap_text(text: str, width: int) -> str:
    text = str(text or '').strip()
    if not text:
        return ''
    return '\n'.join(textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False))


def create_table_image(headers, data, title, filename, col_widths):
    wrap_widths = [8, 12, 20, 14, 30]
    wrapped_rows = []
    row_line_counts = []
    for row in data:
        wrapped_row = []
        max_lines = 1
        for idx, cell in enumerate(row):
            wrapped = wrap_text(cell, wrap_widths[idx])
            wrapped_row.append(wrapped)
            max_lines = max(max_lines, wrapped.count('\n') + 1 if wrapped else 1)
        wrapped_rows.append(wrapped_row)
        row_line_counts.append(max_lines)

    total_line_units = sum(max(1.8, lines * 0.9) for lines in row_line_counts)
    fig_height = max(10, 1.6 + total_line_units * 0.52)
    fig, ax = plt.subplots(figsize=(16, fig_height))
    ax.axis('off')
    ax.set_position([0.02, 0.02, 0.96, 0.94])
    ax.set_title(title, fontsize=18, fontweight='bold', fontproperties=FONT_PROP, pad=12)

    table_data = [headers] + wrapped_rows
    table = ax.table(cellText=table_data, cellLoc='center', bbox=[0, 0, 1, 0.9])
    table.auto_set_font_size(False)
    table.set_fontsize(10)

    for i, width in enumerate(col_widths):
        for j in range(len(table_data)):
            table[j, i].set_width(width)

    for (r, c), cell in table.get_celld().items():
        cell.set_edgecolor('#6F8FAF')
        cell.set_linewidth(1.0)
        cell.set_text_props(fontproperties=FONT_PROP)
        if r == 0:
            cell.set_facecolor('#46B36E')
            cell.set_text_props(color='white', fontweight='bold', fontproperties=FONT_PROP)
            cell.set_height(0.065)
        else:
            lines = row_line_counts[r - 1]
            cell.set_height(max(0.05, 0.024 * lines + 0.018))
            cell.set_facecolor('#F6FBF6' if r % 2 == 1 else '#EDF6ED')
            if c in (1, 2, 4):
                cell.get_text().set_ha('left')
            else:
                cell.get_text().set_ha('center')
            cell.get_text().set_va('center')

    plt.savefig(OUT_DIR / filename, dpi=260, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    print(f'updated: {OUT_DIR / filename}')

headers = ['层内模块', '技术机制', '实现/调用点', '代码位置', '作用与关系']

service_rows = [
    ['请求接入', 'Flask 本地 HTTP 路由', 'chat_stream_route()', 'app.py:779', '作为服务接口层总入口，承接前端页面或桌面宿主发来的对话请求，是后续预处理和调度执行的起点。'],
    ['请求标准化', 'JSON 请求体统一解析', '_json_body()', 'app.py:409', '把前端提交的数据规范化为后端可处理结构，使文本、图像、控制字段都能以统一格式进入接口层。'],
    ['输入增强', '情绪标签注入', 'inject_emotion_tag()', 'app.py:781; client_mcp.py', '在进入调度层前补充用户情绪上下文，使接口层不仅转发请求，也承担轻量语义预处理职责。'],
    ['安全前置', '接口层统一风控检查', 'security_check()', 'app.py:785; security_server.py:264', '在对话请求真正进入 chat_stream() 之前先执行放行或拦截判断，形成接口层到安全层的前置关系。'],
    ['流式封装', 'SSE 事件流输出', 'generate(), stream_with_context(), Response(..., mimetype="text/event-stream")', 'app.py:789-806', '把后端执行过程持续封装为 SSE 流输出，前端可按事件顺序收到 thinking、tool_start、tool_end、done。'],
    ['记忆管理接口', '本地 HTTP CRUD 接口组', 'memory_list(), memory_delete(), memory_clear()', 'app.py:881,903,933', '服务接口层将长期记忆管理能力独立为可视化操作接口，供前端直接调用，但不暴露内部检索决策链。'],
    ['安全控制接口', '状态查询与热重载接口', 'security_status(), security_reload()', 'app.py:845,849', '服务接口层为安全模块提供独立控制边界，使前端可查询状态、刷新配置，而无需直接依赖安全实现细节。'],
    ['接口到调度关系', 'HTTP 边界转为调度调用', '/chat_stream -> chat_stream()', 'app.py:789-794; client_mcp.py', '接口层的核心关系是把外部请求转化为内部调度调用，因此它与模型调度层之间是“标准化输入 -> 执行主链”的承接关系。'],
    ['接口到记忆关系', '管理接口与内部检索解耦', '/memory/* -> _load_jsonl/_rewrite_jsonl；memory_search() 不直接暴露', 'app.py + tools/memory_tools.py', '记忆管理由接口层开放，记忆检索由调度层内部调用，两者职责边界不同，这是接口层重要的工程划分。'],
    ['接口到安全关系', '状态接口与检查接口并存', '/security/* 查询控制；/chat_stream 触发 security_check()', 'app.py + security_server.py', '同一安全模块在接口层中被拆为“运行时风控入口”和“维护控制入口”两类关系。'],
]

model_rows = [
    ['意图分流', '规则优先的本地意图识别', '_local_intent_resolution()', 'client_mcp.py:980', '优先识别记忆、搜索、文件、路线等高频明确意图，减少大模型自由生成误判，是调度层第一道分流机制。'],
    ['任务分段', '复合自然语言连接词切分', '_final_split_chain_segments()', 'client_mcp.py:2540', '识别“再、然后、最后、随后”等连接结构，把一句复合指令拆成多个子任务片段，是多步规划的前置技术。'],
    ['任务规划', '工具链步骤结构化生成', '_final_plan_tool_chain()', 'client_mcp.py:2553', '把拆分后的任务组织为包含 name、args、segment、source_step、route_kind 的步骤链，是调度层的核心规划技术。'],
    ['执行入口', '统一工具调度入口', '_run_tool_step()', 'client_mcp.py:1493', '调度层并不直接完成外部动作，而是把决策后的步骤交给统一工具入口执行。'],
    ['参数传递', '模板渲染与跨步骤参数映射', '_render_template_value(), _resolve_tool_chain_args()', 'client_mcp.py:1401,1417,2153', '负责把 {last_result} 等占位符替换成真实结果，实现前后步骤之间的结果传递关系。'],
    ['状态维护', '执行状态缓存与中间结果复用', 'chain_state, step_outputs, _update_tool_chain_state()', 'client_mcp.py:1467,1760,2020,2433', '保存文档内容、记忆上下文和最近执行结果，使后续步骤能够安全消费前序输出。'],
    ['高风险确认', '预览拦截与人工确认', '_maybe_prepare_high_risk_action()', 'client_mcp.py:2329', '对文件写入、微信预填、命令执行等带副作用动作先生成预览，再决定是否继续执行。'],
    ['断点恢复', '可恢复任务链继续执行', '_continue_resumable_chain()', 'client_mcp.py:2363', '用户确认后从中断位置继续后续步骤，而不是重新规划整条任务链，保证调度过程可恢复。'],
    ['技术间关系', '分流 -> 分段 -> 规划 -> 执行 -> 状态更新', '_local_intent_resolution() -> _final_split_chain_segments() -> _final_plan_tool_chain() -> _run_tool_step() -> _update_tool_chain_state()', 'client_mcp.py', '这些技术并不是平铺并列，而是按主执行顺序层层衔接，构成模型调度层的完整工程链。'],
    ['代码间关系', '执行循环驱动工具链推进', 'tool_chain = _plan_tool_chain(...); for step in tool_chain: ... pending_preview ... _run_tool_step()', 'client_mcp.py:1760-1796,2428-2455', '代码层面的真实关系是 chat_stream() 内部逐步取出 step，解析参数、检查风险、调用工具、更新状态，再推进下一步。'],
]

tools_rows = [
    ['记忆写入与检索', '双存储写入与混合检索', 'memory_save(), memory_search()', 'tools/memory_tools.py:212,278', '长期记忆工具负责把用户信息结构化写入 JSONL 与 SQLite，并在需要时返回相关检索结果。'],
    ['记忆上下文增强', '自动注入与会话压缩回写', 'memory_inject_context(), memory_compact_session()', 'tools/memory_tools.py:445,499', '一类代码负责对话前自动注入历史记忆，另一类代码负责长会话压缩回写，两者共同构成长期记忆工具链。'],
    ['微信窗口定位', '窗口枚举与微信主窗口识别', '_get_wechat_win()', 'tools/wechat_tools.py:259', '微信自动化链路首先依赖窗口定位，只有获得可操作微信窗口后，后续联系人搜索与消息预填才有执行基础。'],
    ['微信联系人进入', '搜索联系人并进入会话', '_open_contact_by_search(), wechat_open_contact()', 'tools/wechat_tools.py:410,454', '通过搜索框输入联系人并进入聊天窗口，构成微信自动化主链中的中间步骤。'],
    ['微信消息预填', '聚焦输入框并粘贴内容', '_focus_message_box(), wechat_fill_message()', 'tools/wechat_tools.py:393,491', '在会话已打开的前提下把消息填入输入框，但不自动发送，从而将“预填”和“最终发出”解耦。'],
    ['文件工具', '轻量读写与目录枚举', 'read_file(), write_file(), list_files()', 'tools/file_tools.py:5,28,54', '文件工具本身只做基础 IO，风险判断与用户确认由调度层承担，体现工具层“简单动作”定位。'],
    ['联网搜索工具', '搜索抓取与浏览器兜底', '_search_results(), web_search(), _open_visible_search_page()', 'tools/web_tools.py:130,181,169', '先尝试自动抓取结果与正文，失败时再打开浏览器搜索页，形成“自动整理 + 人工接管”双路径。'],
    ['地图工具', '地点解析与路线规划', '_resolve_location(), amap_route_plan()', 'tools/amap_tools.py:104,285', '先将自然语言位置转换为可用参数，再调用高德路线规划接口返回公交、步行或驾车结果。'],
    ['技术间关系', '同层多工具并列，由调度层串联', 'memory / wechat / file / web / amap tools', 'tools/*.py + client_mcp.py', '工具层内部的各技术并不直接彼此控制，而是各自负责清晰动作，再由调度层决定组合顺序。'],
    ['代码间关系', '工具注册 -> 统一调度 -> 单工具执行', 'tools registry / _run_tool_step()', 'tools/__init__.py + client_mcp.py:1493', '代码关系上，各工具先被统一注册，然后由调度层按工具名分发调用，形成标准化执行接口。'],
]

security_rows = [
    ['统一安全入口', '总开关、限流、过滤、审计的一体化入口', 'security_check()', 'security_server.py:264', '安全与数据层通过统一入口把请求风控逻辑集中收敛，供接口层和执行链路统一调用。'],
    ['请求限流', '时间窗口频率控制', '_check_rate_limit()', 'security_server.py:226', '以 identifier 为粒度维护请求时间戳桶，是安全层降低刷接口和高频滥用风险的第一道策略。'],
    ['内容过滤', '长度校验与自定义规则拦截', '_check_content()', 'security_server.py:241', '负责处理输入长度限制、自定义拦截规则和进一步敏感检查的触发关系。'],
    ['敏感匹配', '原词、变体、拼音等多层识别', '_fuzzy_match()', 'security_server.py:96', '增强对敏感输入变体的识别能力，使过滤逻辑不只依赖最直接的关键词匹配。'],
    ['数据库连接管理', 'SQLite 连接封装', '_get_db()', 'tools/memory_tools.py:49', '为长期记忆存储提供统一数据库连接，是数据层所有 SQLite 操作的底层支撑代码。'],
    ['数据库初始化', 'memories 主表与 FTS5 索引建表', '_init_db()', 'tools/memory_tools.py:55', '负责初始化 memories 与 memory_fts 结构，使长期记忆具备结构化存储与全文索引能力。'],
    ['原始记录持久化', 'JSONL 顺序写入', 'memory_save() + _save_record_to_jsonl()', 'tools/memory_tools.py:212', '把每条长期记忆保留为可追溯原始记录，便于检查、导出与恢复。'],
    ['检索索引写入', 'SQLite memories 与 FTS5 同步维护', 'memory_save() -> INSERT memories -> trigger / FTS', 'tools/memory_tools.py:212-250', '数据层并不是单一存储，而是通过原始记录和检索索引并存来兼顾可读性与检索效率。'],
    ['技术间关系', 'security_check() 负责放行；memory 存储链负责落盘与索引', 'security_server.py + tools/memory_tools.py', '安全部分解决“能不能执行”，数据部分解决“如何持续保存与检索”，两者共同构成运行保障层。'],
    ['代码间关系', '_check_rate_limit() / _check_content() / _fuzzy_match() 被 security_check() 顺序调用；memory_save() 调用 _get_db() 和 JSONL 写入', 'security_server.py + tools/memory_tools.py', '这一层的代码关系主要体现为“统一入口串联子检查”和“统一写入入口串联多种存储后端”。'],
]

summary_rows = [
    ['交互入口', '桌面宿主、前端桥接、语音输入与播报', 'DesktopController, QWebChannel, /mic_*, TTS', 'desktop_app.py + app.py + desktop_voice.py', '3.2 负责把用户操作组织成系统可接收的请求入口，是第三章主链的起点。'],
    ['接口接入', '本地 HTTP 服务边界', 'chat_stream_route(), /memory/*, /security/*', 'app.py', '3.3 负责把交互层请求转换成标准服务请求，并把系统能力以统一接口方式暴露出来。'],
    ['调度决策', '意图识别、多步规划与风险确认', '_local_intent_resolution(), _final_plan_tool_chain(), _maybe_prepare_high_risk_action()', 'client_mcp.py', '3.4 决定请求究竟走直接回复、单工具调用还是多步工具链执行路径。'],
    ['能力落地', '本地工具执行', 'memory/wechat/file/web/amap tools', 'tools/*.py', '3.5 把抽象任务真正转化为文件、搜索、路线、桌面自动化等外部动作。'],
    ['运行保障', '安全过滤与数据持久化', 'security_check(), _check_rate_limit(), _get_db(), _init_db()', 'security_server.py + tools/memory_tools.py', '3.6 为整个系统提供风控、审计、持久化和检索基础，保障长期稳定运行。'],
    ['层间主关系', '用户输入 -> 服务请求 -> 调度决策 -> 工具执行 -> 结果回传', '第三章 3.2-3.6 全链路', 'chapter 3 overall', '这五层不是简单堆叠，而是围绕主调用链逐层承接并形成闭环。'],
    ['技术间关系', '交互层与接口层通过 HTTP/Bridge 相连，接口层与调度层通过 chat_stream() 相连，调度层与工具层通过 _run_tool_step() 相连，安全数据层横向支撑其余各层', 'desktop_app.py / app.py / client_mcp.py / tools/* / security_server.py', 'cross-layer', '3.7 需要强调的不是新增技术，而是前面各层如何在工程上协同。'],
    ['代码间关系', 'DesktopController 唤起前端；chat_stream_route() 调 chat_stream()；chat_stream() 调 _plan_tool_chain() 与 _run_tool_step()；工具代码再调用底层文件、数据库、窗口和网络能力', 'desktop_app.py -> app.py -> client_mcp.py -> tools/*.py', 'cross-file', '这一关系链说明系统从入口到执行的真实代码路径，为后续测试、部署与优化章节提供实现依据。'],
]

create_table_image(headers, service_rows, '表 3-10 服务接口层技术构成与代码关系表', 'table_3_10_service_interface_layer.png', [0.13,0.17,0.25,0.13,0.32])
create_table_image(headers, model_rows, '表 3-11 模型调度层技术构成与代码关系表', 'table_3_11_model_orchestration_layer.png', [0.13,0.17,0.25,0.13,0.32])
create_table_image(headers, tools_rows, '表 3-12 工具执行层技术构成与代码关系表', 'table_3_12_tools_execution_layer.png', [0.13,0.17,0.25,0.13,0.32])
create_table_image(headers, security_rows, '表 3-13 安全与数据层技术构成与代码关系表', 'table_3_13_security_and_data_layer.png', [0.13,0.17,0.25,0.13,0.32])
create_table_image(headers, summary_rows, '表 3-14 第三章整体工程链路总结表', 'table_3_14_chapter3_overview.png', [0.13,0.17,0.25,0.13,0.32])
