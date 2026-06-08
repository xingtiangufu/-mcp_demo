import os
import textwrap

import matplotlib

matplotlib.use("Agg")
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt


def get_font_properties():
    font_paths = [
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
    ]
    for fpath in font_paths:
        if os.path.exists(fpath):
            plt.rcParams["axes.unicode_minus"] = False
            return fm.FontProperties(fname=fpath)

    plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    return fm.FontProperties()


FONT_PROP = get_font_properties()


def wrap_text(text, width):
    value = str(text or "").strip()
    if not value:
        return ""
    if value == "现有版本：Ctrl+F搜索+首项双击+Enter+消息框多点聚焦":
        return value
    return "\n".join(
        textwrap.wrap(
            value,
            width=width,
            break_long_words=True,
            break_on_hyphens=False,
        )
    )


def prepare_table_data(headers, data):
    wrap_widths = [4, 12, 20, 20, 18, 6]
    wrapped_rows = []
    max_lines = 1
    for row in data:
        wrapped_row = []
        row_max = 1
        for idx, cell in enumerate(row):
            width = wrap_widths[idx] if idx < len(wrap_widths) else 16
            wrapped = wrap_text(cell, width)
            wrapped_row.append(wrapped)
            row_max = max(row_max, wrapped.count("\n") + 1 if wrapped else 1)
        wrapped_rows.append(wrapped_row)
        max_lines = max(max_lines, row_max)
    return wrapped_rows, max_lines


def create_table_image(headers, data, title, filename, col_widths=None):
    wrapped_data, max_lines = prepare_table_data(headers, data)
    fig_height = max(3.2, len(wrapped_data) * max(1.1, max_lines * 0.42))
    fig, ax = plt.subplots(figsize=(20, fig_height))
    ax.axis("off")
    ax.set_title(title, fontsize=14, fontweight="bold", fontproperties=FONT_PROP, pad=20)

    table_data = [headers] + wrapped_data
    table = ax.table(cellText=table_data, cellLoc="center", loc="center", colLabels=None)
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1.0, max(1.9, max_lines * 0.55))

    if col_widths:
        for i, width in enumerate(col_widths):
            for j in range(len(table_data)):
                table[j, i].set_width(width)

    for key, cell in table.get_celld().items():
        cell.set_text_props(fontproperties=FONT_PROP)
        cell.set_edgecolor("black")
        cell.set_linewidth(0.5)

        if key[0] == 0:
            cell.set_facecolor("#4472C4")
            cell.set_text_props(color="white", fontweight="bold", fontproperties=FONT_PROP)
            cell.set_fontsize(10)
            cell.get_text().set_ha("center")
            cell.get_text().set_va("center")
        else:
            cell.set_facecolor("#D6E4F0" if key[0] % 2 == 0 else "white")
            if key[1] in {1, 2, 3, 4}:
                cell.get_text().set_ha("left")
            else:
                cell.get_text().set_ha("center")
            cell.get_text().set_va("center")
            if key[1] == len(headers) - 1:
                text = cell.get_text().get_text().strip()
                if "✗" in text or "失败" in text:
                    cell.set_facecolor("#FFB3B3")
                elif "△" in text or "部分通过" in text:
                    cell.set_facecolor("#FFF3B3")
                elif "✓" in text or "通过" in text:
                    cell.set_facecolor("#B3FFB3")

    plt.tight_layout()
    plt.savefig(filename, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"已生成: {filename}")


headers_3_1 = ["轮次", "改动摘要", "实际结果", "根因分析", "对应修复", "状态"]
data_3_1 = [
    ["v1", "初始本地语音识别", "可完成录音，但首次识别耗时较长，交互等待明显", "Whisper 模型加载与识别串行执行，未做预热", "增加运行时初始化与模型预加载", "失败"],
    ["v2", "尝试切换更大模型", "识别精度未稳定提升，反而出现加载缓慢、阻塞时间长的问题", "本地 small 模型加载成本较高，运行环境对大模型支持不稳定", "回退到更稳的基础模型配置", "失败"],
    ["v3", "增加超时控制", "当识别异常时不再长时间卡死，可返回“本地语音识别超时”提示", "早期流程缺少超时中断机制，模型异常时会拖住整条链路", "增加识别超时和错误提示逻辑", "部分通过"],
    ["v4", "增加多后端录音兼容", "可在不同输入设备下完成录音采集，录音链路稳定性提升", "单一录音后端对不同声卡和设备兼容性不足", "同时支持 sounddevice 与 pyaudio，失败时自动切换", "部分通过"],
    ["v5", "稳定版：基础模型 + 多后端 + 超时兜底", "当前版本可在多数短语音场景下完成识别，失败时也能快速返回", "语音识别仍受本地模型状态、设备驱动和环境噪声影响", "保持基础模型为默认配置，并保留超时与后端切换机制", "通过"],
]
create_table_image(headers_3_1, data_3_1, "表3-1 语音识别功能迭代测试记录", "table_3_1_voice.png", col_widths=[0.05, 0.15, 0.25, 0.23, 0.26, 0.06])

headers_3_2 = ["轮次", "改动摘要", "实际结果", "根因分析", "对应修复", "状态"]
data_3_2 = [
    ["v1", "初始记忆保存", "可将用户信息写入本地记忆库，但仅支持简单保存", "早期记忆系统只有基础持久化能力，没有检索和上下文利用机制", "增加记忆检索和结构化存储能力", "失败"],
    ["v2", "增加记忆列表与详情读取", "已能查看记忆摘要和单条详情，基础管理能力形成", "虽可读取，但检索命中仍依赖简单匹配", "引入全文检索和语义相似度融合", "失败"],
    ["v3", "混合检索优化", "记忆搜索可同时结合关键词匹配、语义相似度和时间因素", "单一检索方式无法兼顾关键词准确性和语义召回能力", "采用混合检索排序策略提升命中质量", "部分通过"],
    ["v4", "上下文自动注入", "系统可在对话前自动注入相关历史记忆，回答开始体现连续性", "记忆虽已存在，但如果不参与上下文构造，就无法真正影响模型回答", "增加自动注入机制，在对话前按相关度选择记忆内容", "部分通过"],
    ["v5", "记忆参与工具链编排", "已可将记忆搜索结果自动整理为文档或用于微信预填内容", "仅有检索还不足以体现工程价值，必须打通与其他工具的协作链路", "增加记忆到文档生成、微信填充等场景的参数传递与模板化输出", "通过"],
]
create_table_image(headers_3_2, data_3_2, "表3-2 长期记忆功能迭代测试记录", "table_3_2_memory.png", col_widths=[0.05, 0.15, 0.25, 0.23, 0.26, 0.06])

headers_3_3 = ["轮次", "改动摘要", "实际结果", "根因分析", "对应修复", "状态"]
data_3_3 = [
    ["v1", "初始单工具调用", "系统能识别单一工具请求，但只能逐条执行", "初始方案缺少任务拆解能力，复杂请求无法自动规划为多步执行链", "增加本地意图解析与工具链规划逻辑", "失败"],
    ["v2", "增加多步任务拆解", "对“先检索、再整理、再发送”等复合任务，系统可生成多步调用序列", "早期工具参数之间彼此独立，无法在步骤间共享中间结果", "建立工具链状态管理和步骤输出缓存机制", "失败"],
    ["v3", "参数自动传递", "上一步输出可自动转化为下一步输入，减少人工中间干预", "复合任务的主要难点在于结构化结果无法被后续工具直接消费", "为不同工具定义参数解析与模板拼接逻辑", "部分通过"],
    ["v4", "直达微信链路优化", "对“发给张三：今晚8点开会”类指令，系统可直接规划两步链路", "自然语言命令需要稳定映射为固定工具顺序，否则容易出现执行偏差", "固化常见高频链路的规则模板", "部分通过"],
    ["v5", "稳定版：工具链闭环形成", "已能完成记忆检索、文档写入、浏览器兜底、微信预填等协同调用", "多工具系统真正的难点不在单点能力，而在于工具之间的数据衔接和容错", "持续完善链路规则、异常分支和回退逻辑", "通过"],
]
create_table_image(headers_3_3, data_3_3, "表3-3 工具链编排功能迭代测试记录", "table_3_3_orchestration.png", col_widths=[0.05, 0.15, 0.25, 0.23, 0.26, 0.06])

headers_3_4 = ["轮次", "改动摘要", "实际结果", "根因分析", "对应修复", "状态"]
data_3_4 = [
    ["v1", "初始浏览器打开", "能打开指定网页，但仅限静态 URL，缺乏搜索入口", "早期浏览器工具只具备基础跳转能力，无法支撑开放式信息查询", "增加搜索页构造能力", "失败"],
    ["v2", "增加搜索页跳转", "已能根据查询词直接打开浏览器搜索页面，联网信息入口形成", "仅能打开页面并不等同于完成搜索，抓取失败时仍无后续处理", "增加搜索失败时的回退逻辑", "失败"],
    ["v3", "可见搜索兜底", "当联网抓取失败时，系统会自动打开可见搜索结果页", "网络抓取在开放网页场景下存在较多不确定性，必须保留人工接管通道", "增加浏览器可视化兜底搜索", "部分通过"],
    ["v4", "增加窗口内相对点击", "系统支持按窗口相对坐标执行点击操作", "单纯打开网页无法覆盖交互型场景，需要具备轻量浏览器自动化能力", "引入基于窗口定位的相对点击逻辑", "部分通过"],
    ["v5", "稳定版：联网查询与可视化浏览并存", "已能兼顾“自动抓取结果”和“打开浏览器人工接管”两种模式", "联网工具需要在自动化与可解释性之间平衡", "保留自动搜索、页面打开和人工接管三类并行能力", "通过"],
]
create_table_image(headers_3_4, data_3_4, "表3-4 浏览器搜索与联网兜底功能迭代测试记录", "table_3_4_browser.png", col_widths=[0.05, 0.15, 0.25, 0.23, 0.26, 0.06])

headers_3_5 = ["轮次", "改动摘要", "实际结果", "根因分析", "对应修复", "状态"]
data_3_5 = [
    ["v1", "初始文件读写", "可完成基础文件创建与内容写入，但输出结果偏底层", "早期文件工具仅提供原始读写能力，没有和上层任务语义结合", "增加面向任务输出的文本组织逻辑", "失败"],
    ["v2", "增加文档模板化输出", "系统开始支持将检索、路线、搜索等结果整理为统一格式文本", "不同工具返回格式差异较大，直接写入会导致内容杂乱", "引入统一文档模板，规范标题、摘要、要点和结论结构", "部分通过"],
    ["v3", "引入高风险操作确认", "文件写入不再直接执行，而是先生成预览，等待用户确认", "文件写入属于不可逆本地操作，若误触发会直接修改用户环境", "将 write_file 纳入高风险工具，增加 Y/N 确认机制", "部分通过"],
    ["v4", "打通多工具结果写文件", "记忆检索、路线规划、联网搜索等结果均可自动转换为文档内容", "单一文件工具价值有限，必须能承接其他工具输出才能形成工作流", "增加跨工具参数传递与结果格式化逻辑", "部分通过"],
    ["v5", "稳定版：文件输出参与完整任务闭环", "已可完成“检索/搜索/规划→文档整理→文件生成”完整链路", "文件处理的难点已从“能不能写文件”转向“写出的内容是否可直接交付”", "保持模板化输出，继续优化不同任务场景下的内容组织方式", "通过"],
]
create_table_image(headers_3_5, data_3_5, "表3-5 文件处理与任务输出功能迭代测试记录", "table_3_5_file.png", col_widths=[0.05, 0.15, 0.25, 0.23, 0.26, 0.06])

headers_3_6 = ["轮次", "改动摘要", "实际结果", "根因分析", "对应修复", "状态"]
data_3_6 = [
    ["v1", "初始微信窗口唤起", "可触发微信自动化流程，但无法稳定进入目标联系人会话", "早期实现只有窗口激活能力，缺少联系人搜索与会话确认逻辑", "增加联系人打开链路", "失败"],
    ["v2", "放弃 UIA 主路径", "不再依赖不稳定的 UIA 控件树，联系人打开流程可继续执行", "微信桌面端 UIA 控件识别稳定性不足", "改为键盘驱动 + OCR/窗口兜底方案", "失败"],
    ["v3", "打通联系人搜索与消息填充", "已能在部分简单场景中完成打开联系人和预填消息", "进入联系人后缺少对当前聊天对象是否正确的确认", "增加聊天标题检查与目标联系人校验", "失败"],
    ["v4", "增强聊天状态验证", "系统开始校验当前聊天窗口是否为目标联系人，但窗口标题不稳定", "微信窗口标题刷新滞后，不能单独作为聊天状态判断依据", "增加更多会话确认信号，不再只依赖标题", "失败"],
    ["v5", "优化联系人进入动作", "调整为带焦点切换的进入方式，但仍可能未正确进入会话", "搜索结果出现后焦点可能仍停留在搜索框", "增加焦点切换步骤，避免直接回车", "失败"],
    ["v6", "优化候选结果选择", "联系人选择逻辑进一步调整，命中率有所提升，但仍可能误选", "搜索结果首项并不一定是目标联系人，模糊匹配会优先命中相近名称", "改为显式选择候选项，并增强联系人校验逻辑", "失败"],
    ["v7", "现有版本：Ctrl+F搜索+首项双击+Enter+消息框多点聚焦", "已可完成“打开联系人、进入聊天、聚焦输入框、填入消息”完整链路", "当前联系人选择仍依赖搜索结果首项，复杂场景下存在误选风险", "后续增加联系人精确匹配和二次确认机制", "部分通过"],
]
create_table_image(headers_3_6, data_3_6, "表3-6 微信预填与消息投递功能迭代测试记录", "table_3_6_wechat.png", col_widths=[0.05, 0.24, 0.20, 0.22, 0.23, 0.06])

headers_3_7 = ["轮次", "改动摘要", "实际结果", "根因分析", "对应修复", "状态"]
data_3_7 = [
    ["v1", "初始串行任务执行", "系统只能响应单一工具请求，无法自动处理复合任务", "早期方案没有任务拆解能力，所有工具调用彼此独立", "增加任务拆解与步骤规划机制", "失败"],
    ["v2", "增加链路规划能力", "可对复合自然语言请求生成多步工具序列，但步骤间缺少结果传递", "工具之间没有共享上下文和中间结果的能力", "增加链路状态缓存与步骤输出记录", "失败"],
    ["v3", "增加结果自动传递", "上一步工具输出可作为下一步工具输入，减少人工中转", "工具返回值格式不统一，难以直接被下游消费", "增加结构化结果提取与参数映射逻辑", "部分通过"],
    ["v4", "接入文档模板链路", "系统可将记忆检索、路线规划、网页搜索等结果整理为统一文档", "原始结果可读性不足，不适合作为后续任务输入", "增加模板化整理与中间结果标准化", "部分通过"],
    ["v5", "稳定版：多步链路闭环形成", "已能完成“记忆检索→文档整理→文件写入/微信预填”等复杂链路", "多步链路的难点不在单点工具，而在于数据衔接和失败回退", "持续完善高频任务链规则、失败处理和用户确认机制", "通过"],
]
create_table_image(headers_3_7, data_3_7, "表3-7 多步任务链路功能迭代测试记录", "table_3_7_pipeline.png", col_widths=[0.05, 0.15, 0.25, 0.23, 0.26, 0.06])

headers_summary = ["模块", "当前状态", "核心能力", "主要遗留风险"]
data_summary = [
    ["语音识别", "部分稳定", "短语音识别、超时兜底、多后端兼容", "长语音波动、环境噪声影响"],
    ["长期记忆", "稳定版", "混合检索、上下文注入、工具链协作", "检索精度在复杂语义场景下仍需提升"],
    ["工具链编排", "稳定版", "多步任务拆解、参数自动传递、链路闭环", "链路失败恢复、高频模板沉淀"],
    ["浏览器搜索", "稳定版", "自动搜索、可视化兜底、窗口内交互", "抓取结果结构化提取效率"],
    ["文件处理与输出", "稳定版", "模板化输出、多工具结果整合、预览确认", "内容组织方式在不同任务场景下的适配性"],
    ["微信预填与投递", "部分稳定", "联系人搜索、消息预填、多点聚焦", "重名联系人、状态后缀干扰"],
    ["多步任务链路", "稳定版", "任务拆解、结果传递、闭环执行", "失败恢复、参数传递鲁棒性"],
]
create_table_image(headers_summary, data_summary, "表3-8 各模块成熟度状态汇总", "table_3_8_summary.png", col_widths=[0.14, 0.14, 0.34, 0.38])

headers_3_9 = ["轮次", "改动摘要", "实际结果", "根因分析", "对应修复", "状态"]
data_3_9 = [
    ["v1", "补全 QtWebEngine 打包资源", "PyInstaller 打包后，QtWebEngine 子进程与相关资源文件可被正确加载，应用不再因资源缺失导致启动异常", "PyInstaller 默认自动收集机制未完整覆盖 QtWebEngine 子进程模块、资源文件和依赖目录，导致打包产物中存在运行时缺失", "在 spec 文件中显式增加隐藏导入，并手动补充 QtWebEngine 相关数据目录", "通过"],
    ["v2", "锁定 OpenSSL 动态库版本", "打包后的程序可稳定调用网络相关组件，不再出现 OpenSSL 动态链接库冲突或加载失败问题", "打包环境中 OpenSSL 动态库版本与运行时实际加载版本不一致，导致 libssl 与 libcrypto 的 ABI/版本匹配失败", "在 spec 文件中强制绑定当前 conda 环境内的 libssl 与 libcrypto 版本", "通过"],
    ["v3", "规避 QtWebEngine user-data 目录冲突", "QtWebEngine 运行时目录冲突问题得到解决，多进程初始化更稳定，避免了默认目录争用带来的异常", "QtWebEngine 默认使用公共 user-data 目录，多进程或多实例运行时容易发生资源占用和配置目录冲突", "将 user-data 路径固定到项目内私有目录，并增加单进程运行参数限制冲突场景", "通过"],
]
create_table_image(headers_3_9, data_3_9, "表3-9 打包部署关键问题修复记录", "table_3_9_packaging.png", col_widths=[0.05, 0.16, 0.25, 0.24, 0.24, 0.06])

print("\n所有表格图片已生成完毕。")
