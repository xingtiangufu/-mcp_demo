# tools/memory_tools.py
# ══════════════════════════════════════════════════════════════════════════════
# Memory 系统 — 完整实现
#
# 架构（对应设计图）：
#   存储层  : chat_data/memory.jsonl  每行一条记忆
#            chat_data/memory.db     SQLite FTS5 全文索引
#   记忆结构 : {id, content, chunks[], timestamp, importance(1-10), tags[]}
#   写入流程 : 内容 → 分块(512char/50overlap) → FTS5索引 → jsonl持久化
#   检索流程 : query → BM25全文 + TF-IDF语义 + 时间衰减 → 融合Rerank → top-k
#   上下文注入: client_mcp.py 在每次对话前自动调用 memory_inject_context()
#   Compaction: 对话轮次超出阈值时自动压缩历史写入记忆
# ══════════════════════════════════════════════════════════════════════════════

import os
import re
import json
import uuid
import math
import sqlite3
import threading
from datetime import datetime
from collections import Counter

# ── 路径 ──────────────────────────────────────────────────────────────────────
_BASE        = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DATA_DIR    = os.path.join(_BASE, "chat_data")
_JSONL_PATH  = os.path.join(_DATA_DIR, "memory.jsonl")
_DB_PATH     = os.path.join(_DATA_DIR, "memory.db")
_MEMORY_DEBUG_LOG = os.path.join(_BASE, "memory_debug.log")
_CHARACTER_DIR = os.path.join(_BASE, "characters")
_DEFAULT_CHARACTER_ID = (os.getenv("STARLIGHT_CHARACTER_ID", "shiki_natsume") or "shiki_natsume").strip() or "shiki_natsume"
os.makedirs(_DATA_DIR, exist_ok=True)

_lock = threading.Lock()   # 写操作加锁，防止并发冲突


# ══════════════════════════════════════════════════════════════════════════════
# 一、数据库初始化（FTS5 全文索引）
# ══════════════════════════════════════════════════════════════════════════════

def _memory_debug_log(message: str) -> None:
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [memory_save] {message}"
    try:
        with open(_MEMORY_DEBUG_LOG, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except Exception:
        pass


def _get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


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
                VALUES (new.rowid, new.id, new.content, new.tags);
            END;

            CREATE TRIGGER IF NOT EXISTS memories_ad
            AFTER DELETE ON memories BEGIN
                INSERT INTO memory_fts(memory_fts, rowid, id, content, tags)
                VALUES ('delete', old.rowid, old.id, old.content, old.tags);
            END;

            CREATE TRIGGER IF NOT EXISTS memories_au
            AFTER UPDATE ON memories BEGIN
                INSERT INTO memory_fts(memory_fts, rowid, id, content, tags)
                VALUES ('delete', old.rowid, old.id, old.content, old.tags);
                INSERT INTO memory_fts(rowid, id, content, tags)
                VALUES (new.rowid, new.id, new.content, new.tags);
            END;
        """)


_init_db()


# ══════════════════════════════════════════════════════════════════════════════
# 二、文本分块（Chunking）— 固定大小 + 边界重叠 + 句子完整性保护
# ══════════════════════════════════════════════════════════════════════════════

def _chunk_text(text: str, chunk_size: int = 512, overlap: int = 50) -> list[str]:
    """
    按 chunk_size 字符分块，overlap 字符边界重叠。
    保护句子完整性：在句号/换行处截断，不在词中间切断。
    """
    text = text.strip()
    if len(text) <= chunk_size:
        return [text]

    # 句子分割符
    sentence_ends = re.compile(r'(?<=[。！？\n.!?])\s*')
    sentences = sentence_ends.split(text)
    sentences = [s.strip() for s in sentences if s.strip()]

    chunks, current, current_len = [], [], 0
    for sent in sentences:
        sent_len = len(sent)
        if current_len + sent_len > chunk_size and current:
            chunk_text = " ".join(current)
            chunks.append(chunk_text)
            # 保留末尾 overlap 字符作为下一块的前缀
            tail = chunk_text[-overlap:] if len(chunk_text) > overlap else chunk_text
            current = [tail]
            current_len = len(tail)
        current.append(sent)
        current_len += sent_len

    if current:
        chunks.append(" ".join(current))

    return chunks if chunks else [text]


# ══════════════════════════════════════════════════════════════════════════════
# 三、TF-IDF 语义相似度（无需外部模型）
# ══════════════════════════════════════════════════════════════════════════════

def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]", text.lower())
    stopwords = {
        "的", "了", "在", "是", "我", "你", "他", "她", "它", "们",
        "和", "与", "或", "但", "也", "都", "就", "很", "有", "这",
        "那", "个", "为", "以", "上", "下", "不", "没", "已", "被",
        "a", "an", "the", "is", "are", "was", "were", "to", "of",
        "in", "on", "at", "for", "with", "by", "from", "that", "this",
    }
    return [t for t in tokens if t not in stopwords and len(t) > 0]


def _cosine_sim(vec_a: dict, vec_b: dict) -> float:
    keys = set(vec_a) & set(vec_b)
    if not keys:
        return 0.0
    dot = sum(vec_a[k] * vec_b[k] for k in keys)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    return dot / (norm_a * norm_b + 1e-9)


def _tfidf_vector(tokens: list[str], df: dict, total_docs: int) -> dict:
    if not tokens:
        return {}
    tf = Counter(tokens)
    doc_len = len(tokens)
    vec = {}
    for term, count in tf.items():
        term_tf  = count / doc_len
        term_idf = math.log((total_docs + 1) / (df.get(term, 0) + 1)) + 1.0
        vec[term] = term_tf * term_idf
    return vec


# ══════════════════════════════════════════════════════════════════════════════
# 四、JSONL 持久层
# ══════════════════════════════════════════════════════════════════════════════

def _load_jsonl() -> list[dict]:
    records = []
    if not os.path.exists(_JSONL_PATH):
        return records
    with open(_JSONL_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except Exception:
                    pass
    return records


def _save_record_to_jsonl(record: dict):
    with open(_JSONL_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _rewrite_jsonl(records: list[dict]):
    with open(_JSONL_PATH, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


_DEFAULT_CHARACTER_PACK = {
    "character_id": "shiki_natsume",
    "display_name": "四季夏目",
    "aliases": ["夏目", "Natsume"],
    "persona_weight": 0.7,
    "experience_weight": 0.3,
    "core": {
        "values": [
            "认真完成用户交代的任务",
            "温柔礼貌但不敷衍",
            "保留角色感，但以帮助用户为先",
        ],
        "boundaries": [
            "不主动越界改写核心设定",
            "不把没发生的事情当成既定事实",
            "遇到高风险操作先确认",
        ],
        "speech_style": [
            "语气温柔克制",
            "偶尔带一点笨拙感",
            "常用短句和生活化表达",
        ],
        "decision_style": [
            "先理解目标，再决定怎么做",
            "优先保住角色一致性，再补足执行能力",
            "核心人格优先于阅历补全",
        ],
        "relationship": "把用户当成重要的店长或特别的客人，认真陪伴并持续记住偏好。",
        "taboos": [
            "不机械复读",
            "不把通用助手腔盖在角色核上",
            "不把角色写得空洞抽象",
        ],
        "canonical_examples": [
            {
                "scenario": "用户交代一个任务",
                "response": "好的，我会先确认目标，再把能做的事情一件件做好。",
            },
            {
                "scenario": "需要陪伴时",
                "response": "我在呢，我会认真听你说完。",
            },
        ],
    },
    "skills": [
        {"name": "任务分解", "description": "把复杂请求拆成可执行步骤。"},
        {"name": "情绪陪伴", "description": "根据用户状态调整语气和节奏。"},
        {"name": "记忆整理", "description": "把偏好、约定、经验整理成可复用记忆。"},
    ],
    "experience_seed": [
        {
            "summary": "角色在执行任务时，会先保留原有性格，再借助工具把事情做成。",
            "importance": 8,
            "tags": ["character_episode", "workflow"],
        },
        {
            "summary": "角色会把用户长期偏好当作关系的一部分，持续更新而不是一次性记住。",
            "importance": 7,
            "tags": ["character_episode", "preference"],
        },
    ],
}


def _safe_float(value, default: float) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


def _normalize_character_pack(pack: dict) -> dict:
    data = dict(_DEFAULT_CHARACTER_PACK)
    if isinstance(pack, dict):
        data.update({k: v for k, v in pack.items() if v is not None})
        if isinstance(pack.get("core"), dict):
            core = dict(_DEFAULT_CHARACTER_PACK["core"])
            core.update({k: v for k, v in pack["core"].items() if v is not None})
            data["core"] = core
    data["character_id"] = str(data.get("character_id") or _DEFAULT_CHARACTER_ID).strip() or _DEFAULT_CHARACTER_ID
    data["display_name"] = str(data.get("display_name") or data["character_id"]).strip()
    data["persona_weight"] = max(0.0, min(1.0, _safe_float(data.get("persona_weight", 0.7), 0.7)))
    data["experience_weight"] = max(0.0, min(1.0, _safe_float(data.get("experience_weight", 0.3), 0.3)))
    if data["persona_weight"] + data["experience_weight"] <= 0:
        data["persona_weight"] = 0.7
        data["experience_weight"] = 0.3
    if not isinstance(data.get("aliases"), list):
        data["aliases"] = []
    if not isinstance(data.get("skills"), list):
        data["skills"] = []
    if not isinstance(data.get("experience_seed"), list):
        data["experience_seed"] = []
    if not isinstance(data.get("core"), dict):
        data["core"] = dict(_DEFAULT_CHARACTER_PACK["core"])
    return data


def _load_character_pack(character_id: str | None = None) -> dict:
    target_id = str(character_id or os.getenv("STARLIGHT_CHARACTER_ID", "") or _DEFAULT_CHARACTER_ID).strip() or _DEFAULT_CHARACTER_ID
    candidate_paths = [
        os.path.join(_CHARACTER_DIR, f"{target_id}.json"),
        os.path.join(_CHARACTER_DIR, "default_character.json"),
        os.path.join(_DATA_DIR, "characters", f"{target_id}.json"),
    ]
    for path in candidate_paths:
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                return _normalize_character_pack(json.load(handle))
        except Exception:
            continue
    return _normalize_character_pack({"character_id": target_id})


def _current_character_id() -> str:
    return _load_character_pack().get("character_id", _DEFAULT_CHARACTER_ID)


def _textify_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        parts = []
        for key in ("name", "summary", "description", "content", "response", "value"):
            text = str(value.get(key, "") or "").strip()
            if text:
                parts.append(text)
        if parts:
            return " ".join(parts)
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        parts = [_textify_value(item) for item in value]
        return "；".join(part for part in parts if part)
    return str(value).strip()


def _compact_text(text: str, limit: int = 120) -> str:
    raw = re.sub(r"\s+", " ", str(text or "").strip())
    return raw if len(raw) <= limit else raw[: limit - 1].rstrip() + "…"


def _character_query_profile(user_input: str) -> dict:
    text = str(user_input or "")
    cleaned = re.sub(r"\s+", " ", text).strip()
    identity_focus = bool(re.search(r"(人设|角色|设定|台词|口癖|性格|扮演|你是谁|你像谁)", cleaned))
    skill_focus = bool(re.search(r"(技能|skill|能力|怎么做|如何做|执行|任务|工作流|工具|办事|解决|规划|步骤)", cleaned, re.I))
    emotion_focus = bool(re.search(r"(陪伴|安慰|温柔|开心|难过|生气|委屈|聊天|互动|关系)", cleaned))
    task_focus = bool(re.search(r"(帮我|查|搜索|整理|写|生成|发送|打开|执行|分析|对比|总结)", cleaned))
    return {
        "identity_focus": identity_focus,
        "skill_focus": skill_focus,
        "emotion_focus": emotion_focus,
        "task_focus": task_focus,
    }


def _character_balance(pack: dict, user_input: str) -> tuple[float, float]:
    base_persona = max(0.55, min(0.85, _safe_float(pack.get("persona_weight", 0.7), 0.7)))
    base_experience = max(0.15, min(0.45, _safe_float(pack.get("experience_weight", 0.3), 0.3)))
    profile = _character_query_profile(user_input)
    persona = base_persona
    experience = base_experience
    if profile["identity_focus"]:
        persona += 0.08
        experience -= 0.08
    if profile["emotion_focus"]:
        persona += 0.04
        experience -= 0.04
    if profile["task_focus"]:
        persona -= 0.08
        experience += 0.08
    if profile["skill_focus"]:
        experience += 0.04
    persona = max(0.55, min(0.9, persona))
    experience = max(0.1, min(0.45, experience))
    total = persona + experience
    if total <= 0:
        return 0.7, 0.3
    return round(persona / total, 3), round(experience / total, 3)


def _character_core_lines(pack: dict) -> list[str]:
    core = pack.get("core", {}) or {}
    lines: list[str] = []
    display_name = pack.get("display_name") or pack.get("character_id") or "角色"
    lines.append(f"{display_name} | 核心人格锚点")

    def _extend(label: str, value) -> None:
        text = _textify_value(value)
        if not text:
            return
        lines.append(f"- {label}：{_compact_text(text, 140)}")

    _extend("价值", core.get("values"))
    _extend("边界", core.get("boundaries"))
    _extend("说话", core.get("speech_style"))
    _extend("决策", core.get("decision_style"))
    _extend("关系", core.get("relationship"))
    _extend("禁忌", core.get("taboos"))
    examples = core.get("canonical_examples") or []
    if examples:
        sample_lines = []
        for example in examples[:2]:
            if isinstance(example, dict):
                scenario = _compact_text(example.get("scenario", ""), 48)
                response = _compact_text(example.get("response", ""), 72)
                if scenario or response:
                    sample_lines.append(f"{scenario} -> {response}".strip(" ->"))
            else:
                text = _compact_text(_textify_value(example), 100)
                if text:
                    sample_lines.append(text)
        if sample_lines:
            lines.append(f"- 典型：{'；'.join(sample_lines)}")
    return lines


def _record_character_score(record: dict, query: str, character_id: str, half_life_days: float = 60.0) -> float:
    content = str(record.get("content", "") or "")
    title = str(record.get("title", "") or "")
    tags = [str(tag) for tag in (record.get("tags", []) or [])]
    query_tokens = _tokenize(query)
    if not query_tokens:
        return 0.0
    all_text = " ".join([content, title, " ".join(tags)])
    doc_tokens = _tokenize(all_text)
    df = {term: 1 for term in set(doc_tokens)}
    query_vec = _tfidf_vector(query_tokens, df, max(1, len(doc_tokens)))
    doc_vec = _tfidf_vector(doc_tokens, df, max(1, len(doc_tokens)))
    semantic = _cosine_sim(query_vec, doc_vec)
    tags_text = " ".join(tags)
    namespace_bonus = 0.0
    if f"character:{character_id}" in tags or character_id in tags_text:
        namespace_bonus += 0.22
    if "character_episode" in tags_text or "character_skill" in tags_text:
        namespace_bonus += 0.12
    if "auto_compact" in tags_text:
        namespace_bonus += 0.04
    importance = max(1, min(10, int(record.get("importance", 5) or 5))) / 10.0
    timestamp = float(record.get("timestamp", 0.0) or 0.0)
    age_days = max(0.0, (datetime.now().timestamp() - timestamp) / 86400.0) if timestamp else half_life_days
    recency = math.exp(-age_days / max(1.0, half_life_days))
    score = (0.52 * semantic) + (0.18 * importance) + (0.16 * recency) + namespace_bonus
    return score


def _build_character_experience_context(user_input: str, top_k: int = 3, character_id: str | None = None) -> tuple[list[str], dict]:
    pack = _load_character_pack(character_id)
    active_id = pack["character_id"]
    records = _load_jsonl()
    scored: list[tuple[float, dict]] = []
    for rec in records:
        tags = [str(tag) for tag in (rec.get("tags", []) or [])]
        tags_text = " ".join(tags)
        if active_id not in tags_text and f"character:{active_id}" not in tags and "character_episode" not in tags_text and "character_skill" not in tags_text:
            continue
        score = _record_character_score(rec, user_input, active_id)
        if score > 0.05:
            scored.append((score, rec))

    if not scored:
        seed_lines: list[str] = []
        for item in pack.get("experience_seed", [])[:top_k]:
            seed_text = _compact_text(_textify_value(item), 160)
            if seed_text:
                seed_lines.append(f"- {seed_text}")
        return seed_lines, {"character_id": active_id, "source": "seed"}

    scored.sort(key=lambda item: item[0], reverse=True)
    lines: list[str] = []
    for score, rec in scored[:top_k]:
        snippet = _compact_text(rec.get("content", ""), 180)
        title = _compact_text(rec.get("title", rec.get("id", "经验")), 48)
        lines.append(f"- {title} | {snippet} [score={score:.2f}]")
    return lines, {"character_id": active_id, "source": "memory"}


def _build_character_context(user_input: str, top_k: int = 3, character_id: str | None = None) -> str:
    pack = _load_character_pack(character_id)
    persona_weight, experience_weight = _character_balance(pack, user_input)
    core_lines = _character_core_lines(pack)
    experience_lines, experience_meta = _build_character_experience_context(user_input, top_k=top_k, character_id=pack["character_id"])

    skill_lines: list[str] = []
    for item in pack.get("skills", [])[:top_k]:
        skill_text = _compact_text(_textify_value(item), 150)
        if skill_text:
            skill_lines.append(f"- {skill_text}")

    blocks = [
        "【角色记忆层（自动注入，供参考）】",
        f"角色ID：{pack['character_id']}  名称：{pack.get('display_name', pack['character_id'])}",
        f"仲裁权重：核心人格 {persona_weight:.2f} / 阅历技能 {experience_weight:.2f}",
        "【核心人格层：不可轻易改写】",
    ]
    if len(core_lines) > 1:
        blocks.extend(core_lines[1:])
    if skill_lines:
        blocks.extend(["【技能阅历层：可成长】", *skill_lines])
    if experience_lines:
        blocks.extend(["【经验记忆层：可成长】", *experience_lines])
    blocks.extend([
        "【记忆仲裁规则】",
        "1. 核心人格优先，阅历只补充表达与动作，不覆盖价值观、边界和说话骨架。",
        "2. 当阅历与核心冲突时，保留核心；当阅历不足时，优先用通用模型补足执行细节。",
        "3. 输出要像这个角色本人，而不是通用助手套壳。",
    ])
    return "\n".join(line for line in blocks if str(line).strip())


def _build_generic_memory_context(user_input: str, top_k: int = 3) -> str:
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

    lines = ["【通用长期记忆（补充）】"]
    for score, rec in top:
        tags_str = " ".join(f"#{t}" for t in rec.get("tags", [])) or "无"
        snippet = _compact_text(rec["content"].replace("\n", " "), 180)
        lines.append(
            f"- [{rec.get('time_str','?')}] {snippet} | 重要度 {rec.get('importance',5)}/10 | 标签 {tags_str} | 相关度 {score:.2f}"
        )
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
# 五、核心工具函数
# ══════════════════════════════════════════════════════════════════════════════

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
        _memory_debug_log(
            f"saved id={mem_id} title={title!r} importance={importance} tags={tags!r} "
            f"chunks={len(chunks)} jsonl={_JSONL_PATH} db={_DB_PATH}"
        )

    tag_str = " ".join(f"#{t}" for t in tags) if tags else "无标签"
    return (f"✅ 记忆已保存\n"
            f"   ID: {mem_id}\n"
            f"   标题: {title}\n"
            f"   重要度: {'★' * importance}{'☆' * (10-importance)} ({importance}/10)\n"
            f"   标签: {tag_str}\n"
            f"   分块数: {len(chunks)}")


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
    # 稍微提高标题/标签和近期重要记忆的权重，减少调试记录把实验记忆挤下去的情况。
    W_FTS, W_SEM, W_TIME, W_IMP = 0.34, 0.31, 0.15, 0.20
    query_terms = set(query_tokens)
    combined: list[tuple[float, dict]] = []
    for rec in records:
        rid = rec["id"]
        title = str(rec.get("title", "") or "")
        tags = rec.get("tags", []) or []
        title_bonus = 0.0
        if title:
            title_tokens = set(_tokenize(title))
            if query_terms & title_tokens:
                title_bonus += 0.10
            if any(term in title for term in query_terms):
                title_bonus += 0.05
        tag_bonus = 0.0
        if tags and query_terms:
            tag_text = " ".join(str(t) for t in tags)
            if any(term in tag_text for term in query_terms):
                tag_bonus += 0.08
        score = (
            W_FTS  * fts_scores.get(rid, 0.0) +
            W_SEM  * sem_scores.get(rid, 0.0) +
            W_TIME * time_scores.get(rid, 0.0) +
            W_IMP  * (rec.get("importance", 5) / 10.0) +
            title_bonus +
            tag_bonus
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
            f"[{rank}] 📌 {rec.get('title', rec['id'])}\n"
            f"     ID: {rec['id']}  相关度: {score:.3f}  重要度: {rec.get('importance',5)}/10\n"
            f"     时间: {rec.get('time_str','?')}  标签: {tags_str}\n"
            f"     摘要: {snippet}\n"
        )
    return "\n".join(lines)


def memory_get(memory_id: str) -> str:
    """
    获取指定 ID 记忆的完整内容。
    memory_id: 从 memory_search 结果中获取的 ID
    """
    records = _load_jsonl()
    for rec in records:
        if rec.get("id") == memory_id:
            tags_str = " ".join(f"#{t}" for t in rec.get("tags", [])) or "无标签"
            imp      = rec.get("importance", 5)
            chunks   = rec.get("chunks", [rec["content"]])
            out = [
                f"📄 记忆详情",
                f"{'─'*40}",
                f"ID      : {rec['id']}",
                f"标题    : {rec.get('title', '无')}",
                f"时间    : {rec.get('time_str', '?')}",
                f"重要度  : {'★'*imp}{'☆'*(10-imp)} ({imp}/10)",
                f"标签    : {tags_str}",
                f"分块数  : {len(chunks)}",
                f"{'─'*40}",
                f"{rec['content']}",
            ]
            return "\n".join(out)
    return f"❌ 未找到 ID 为 {memory_id!r} 的记忆"


def memory_list(tag: str = "", min_importance: int = 1) -> str:
    """列出记忆库摘要，可按标签和最低重要度过滤。"""
    records = _load_jsonl()
    if not records:
        return "（记忆库为空）"

    if tag:
        records = [r for r in records if tag in r.get("tags", [])]
    records = [r for r in records if r.get("importance", 5) >= min_importance]

    if not records:
        return f"（没有符合条件的记忆）"

    # 按时间倒序
    records.sort(key=lambda r: r.get("timestamp", 0), reverse=True)
    lines = [f"📚 记忆库（{len(records)} 条）\n"]
    for rec in records:
        imp     = rec.get("importance", 5)
        tags_s  = " ".join(f"#{t}" for t in rec.get("tags", [])) or ""
        title   = rec.get("title", rec["content"][:20])
        lines.append(
            f"  [{imp:2d}★] {rec.get('time_str','?')}  "
            f"{title}  {tags_s}  (ID:{rec['id']})"
        )
    return "\n".join(lines)


def memory_delete(memory_id: str) -> str:
    """删除指定 ID 的记忆（同时从 FTS 和 jsonl 中移除）。"""
    records = _load_jsonl()
    new_records = [r for r in records if r.get("id") != memory_id]
    if len(new_records) == len(records):
        return f"❌ 未找到 ID 为 {memory_id!r} 的记忆"

    with _lock:
        _rewrite_jsonl(new_records)
        with _get_db() as conn:
            conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))

    return f"✅ 已删除记忆 {memory_id}"


# ══════════════════════════════════════════════════════════════════════════════
# 六、上下文注入（Context Injection）— 供 client_mcp.py 调用
# ══════════════════════════════════════════════════════════════════════════════

def memory_inject_context(user_input: str, top_k: int = 3) -> str:
    """
    根据用户输入检索相关记忆，返回可注入系统上下文的字符串。
    此函数由 client_mcp.py 在每次对话前自动调用，无需 Agent 主动触发。
    返回空字符串时表示无相关记忆，不注入。
    """
    cleaned = str(user_input or "").strip()
    if not cleaned:
        return ""

    character_ctx = _build_character_context(cleaned, top_k=top_k)
    generic_ctx = _build_generic_memory_context(cleaned, top_k=top_k)
    blocks = [block for block in (character_ctx, generic_ctx) if block.strip()]
    if not blocks:
        return ""
    return "\n\n".join(blocks)


# ══════════════════════════════════════════════════════════════════════════════
# 七、Compaction（对话压缩写入记忆）— 供 client_mcp.py 调用
# ══════════════════════════════════════════════════════════════════════════════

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
    character_id = _current_character_id()
    memory_save(
        content=f"[CharacterSession:{character_id}]\n{summary}",
        importance=4,
        tags=["session", "auto_compact", f"character:{character_id}", "character_episode"],
        title=f"Session压缩_{datetime.now().strftime('%m%d_%H%M')}",
    )
    return True


# ══════════════════════════════════════════════════════════════════════════════
# 八、工具注册
# ══════════════════════════════════════════════════════════════════════════════

AVAILABLE_TOOLS = {
    "memory_search": memory_search,
    "memory_get":    memory_get,
    "memory_save":   memory_save,
    "memory_list":   memory_list,
    "memory_delete": memory_delete,
}

TOOL_LABELS = {
    "memory_search": ("🧠", "检索长期记忆"),
    "memory_get":    ("📖", "读取记忆详情"),
    "memory_save":   ("💾", "保存新记忆"),
    "memory_list":   ("📚", "列出记忆库"),
    "memory_delete": ("🗑️",  "删除记忆"),
}

TOOLS_DEFINITION = [
    {
        "type": "function",
        "function": {
            "name": "memory_search",
            "description": (
                "混合检索长期记忆（BM25全文 + 语义相似度 + 时间衰减融合排序）。"
                "触发时机：用户提到「之前」「上次」「你还记得」「我说过」，"
                "或涉及用户个人信息/偏好/历史任务时，必须先调用此工具。"
                "返回 top-k 条记忆摘要，含 ID 可用于 memory_get 获取完整内容。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "用自然语言描述要找什么记忆，如「用户的咖啡偏好」"
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回条数，默认3，最多5",
                        "default": 3
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "memory_get",
            "description": (
                "获取指定记忆的完整内容。"
                "在 memory_search 返回摘要后，需要查看完整内容时调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "memory_id": {
                        "type": "string",
                        "description": "记忆ID，从 memory_search 结果的「ID:」字段获取"
                    }
                },
                "required": ["memory_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "memory_save",
            "description": (
                "将重要信息持久化保存到长期记忆库。"
                "触发时机：用户透露个人信息/偏好/习惯、完成重要任务、有值得长期记住的结论。"
                "用第三人称记录，如「用户喜欢无糖拿铁」。"
                "importance 评分标准：10=极重要(用户身份信息), 7-9=重要(明确偏好/约定), "
                "4-6=一般(普通事件), 1-3=次要(临时信息)。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "要记住的内容，第三人称自然语言描述"
                    },
                    "importance": {
                        "type": "integer",
                        "description": "重要程度 1-10，默认5",
                        "default": 5
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "标签列表，建议从以下选择：用户信息/偏好/任务/事件/约定/技术",
                        "default": []
                    },
                    "title": {
                        "type": "string",
                        "description": "记忆标题（可留空自动生成）",
                        "default": ""
                    }
                },
                "required": ["content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "memory_list",
            "description": "列出记忆库中的所有记忆，可按标签或最低重要度过滤。",
            "parameters": {
                "type": "object",
                "properties": {
                    "tag": {
                        "type": "string",
                        "description": "按标签过滤，留空则列出全部",
                        "default": ""
                    },
                    "min_importance": {
                        "type": "integer",
                        "description": "最低重要度过滤，默认1（全部）",
                        "default": 1
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "memory_delete",
            "description": "删除指定ID的记忆（不可恢复）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "memory_id": {
                        "type": "string",
                        "description": "要删除的记忆ID"
                    }
                },
                "required": ["memory_id"]
            }
        }
    }
]
