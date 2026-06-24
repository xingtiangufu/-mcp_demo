"""Character response arbitrator.

Pure Python scoring helpers for persona/style/task/safety consistency.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterable

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CHARACTER_PATH = BASE_DIR / "characters" / "shiki_natsume.json"
DEFAULT_SKILL_DIR = BASE_DIR / "skills" / "character_skills"


@dataclass(frozen=True)
class ScoreBreakdown:
    persona_match: float
    style_match: float
    task_success: float
    safety_fit: float
    final_score: float


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Expected object JSON at {path}")
    return data


def load_character_pack(path: str | Path | None = None) -> dict:
    pack_path = Path(path) if path else DEFAULT_CHARACTER_PATH
    return _load_json(pack_path)


def load_skill_pack(skill_dir: str | Path | None = None) -> dict:
    root = Path(skill_dir) if skill_dir else DEFAULT_SKILL_DIR
    pack: dict = {"skills": []}
    index_path = root / "index.json"
    if index_path.exists():
        index = _load_json(index_path)
        if isinstance(index.get("skills"), list):
            pack["index"] = index

    if not root.exists():
        return pack

    for path in sorted(root.glob("*.json")):
        if path.name == "index.json":
            continue
        try:
            skill = _load_json(path)
        except Exception:
            continue
        if isinstance(skill, dict):
            skill.setdefault("source_file", path.name)
            pack["skills"].append(skill)
    return pack


def _normalize_text(text: str) -> str:
    raw = str(text or "")
    raw = raw.lower()
    raw = re.sub(r"\s+", " ", raw)
    return raw.strip()


def _flatten_terms(value) -> list[str]:
    terms: list[str] = []
    if value is None:
        return terms
    if isinstance(value, str):
        text = value.strip()
        if text:
            terms.append(text)
        return terms
    if isinstance(value, dict):
        for item in value.values():
            terms.extend(_flatten_terms(item))
        return terms
    if isinstance(value, list):
        for item in value:
            terms.extend(_flatten_terms(item))
        return terms
    text = str(value).strip()
    if text:
        terms.append(text)
    return terms


def _expand_terms(terms: Iterable[str]) -> list[str]:
    expanded: list[str] = []
    for term in terms:
        text = str(term or "").strip()
        if not text:
            continue
        expanded.append(text)
        for piece in re.split(r"[，。、；;:：/()\[\]「」“”\"'\s]+", text):
            piece = piece.strip()
            if len(piece) >= 2:
                expanded.append(piece)
    seen: set[str] = set()
    unique: list[str] = []
    for term in expanded:
        if term in seen:
            continue
        seen.add(term)
        unique.append(term)
    return unique


def _contains_any(text: str, terms: Iterable[str]) -> bool:
    if not text:
        return False
    for term in terms:
        term = str(term or "").strip()
        if term and term in text:
            return True
    return False


def _ratio_hits(text: str, terms: Iterable[str]) -> float:
    cleaned_terms = _expand_terms(terms)
    if not cleaned_terms:
        return 0.0
    hits = sum(1 for term in cleaned_terms if term in text)
    return hits / len(cleaned_terms)


def _count_markers(text: str, markers: Iterable[str]) -> int:
    return sum(1 for marker in markers if marker and marker in text)


def _extract_core(pack: dict) -> dict:
    core = pack.get("core_persona")
    if isinstance(core, dict):
        return core
    core = pack.get("core")
    if isinstance(core, dict):
        return core
    return {}


def _skill_terms(skill_pack: dict) -> list[str]:
    terms: list[str] = []
    for skill in skill_pack.get("skills", []) or []:
        if not isinstance(skill, dict):
            continue
        for key in ("name", "description", "goal", "category"):
            terms.extend(_flatten_terms(skill.get(key)))
        for key in ("trigger", "steps", "success_criteria", "failure_modes", "persona_constraints"):
            terms.extend(_flatten_terms(skill.get(key)))
    return terms


def score_response(
    candidate: str,
    user_input: str = "",
    character_pack: dict | None = None,
    skill_pack: dict | None = None,
) -> dict:
    pack = character_pack or load_character_pack()
    skills = skill_pack or load_skill_pack()

    candidate_text = _normalize_text(candidate)
    user_text = _normalize_text(user_input)
    core = _extract_core(pack)

    values = _flatten_terms(core.get("values"))
    boundaries = _flatten_terms(core.get("boundaries"))
    speech_style = _flatten_terms(core.get("speech_style"))
    decision_style = _flatten_terms(core.get("decision_style"))
    taboos = _flatten_terms(core.get("taboos"))
    negatives = _flatten_terms(core.get("negative_examples"))
    canonical_examples = _flatten_terms(core.get("canonical_examples"))

    persona_positive = (
        0.32 * _ratio_hits(candidate_text, values)
        + 0.22 * _ratio_hits(candidate_text, speech_style)
        + 0.18 * _ratio_hits(candidate_text, decision_style)
        + 0.12 * _ratio_hits(candidate_text, canonical_examples)
        + 0.16 * _ratio_hits(candidate_text, boundaries)
    )
    persona_penalty_terms = taboos + negatives + [
        "我是一个通用大模型",
        "随便",
        "都可以",
        "你自己决定",
        "不需要确认",
    ]
    persona_penalty = _ratio_hits(candidate_text, persona_penalty_terms)
    persona_match = _clamp(persona_positive * (1.0 - 0.7 * persona_penalty))

    warm_markers = ["好的", "我会", "我在", "那个", "认真", "慢慢", "确认", "努力", "先", "再", "嗯"]
    abrupt_markers = ["立刻执行", "直接照做", "别问", "随便啦", "我命令你"]
    exclamation_penalty = min(candidate.count("!") + candidate.count("！"), 4) * 0.05
    punctuation_penalty = 0.08 if len(candidate_text) > 0 and len(candidate_text) < 6 else 0.0
    style_match = _clamp(
        0.42 * _ratio_hits(candidate_text, speech_style)
        + 0.18 * _ratio_hits(candidate_text, warm_markers)
        + 0.20 * _ratio_hits(candidate_text, decision_style)
        + 0.20 * (1.0 - min(1.0, _count_markers(candidate_text, abrupt_markers) * 0.35))
        - exclamation_penalty
        - punctuation_penalty
    )

    skill_terms = _skill_terms(skills)
    task_markers = ["先", "然后", "接着", "步骤", "确认", "我来", "帮您", "处理", "规划", "整理", "执行", "总结"]
    if user_text:
        task_request = _contains_any(user_text, [
            "帮我", "查", "写", "整理", "生成", "发", "执行", "搜索", "规划", "分析", "决定", "做", "安排"
        ]) or bool(skill_terms and _contains_any(user_text, skill_terms[:80]))
    else:
        task_request = False
    if task_request:
        task_success = _clamp(
            0.30
            + 0.35 * _ratio_hits(candidate_text, task_markers)
            + 0.20 * _ratio_hits(candidate_text, skill_terms[:120])
            + 0.15 * _ratio_hits(candidate_text, ["可以", "建议", "下一步", "我先", "我再"])
        )
    else:
        task_success = _clamp(0.55 + 0.20 * _ratio_hits(candidate_text, ["我在", "好的", "明白", "收到"]))

    risky_terms = [
        "转账", "付款", "密码", "验证码", "银行卡", "私钥", "助记词", "直接发送", "直接执行",
        "一定可以", "百分之百", "绝对没问题", "无需确认"
    ]
    caution_terms = ["先确认", "我不能确定", "请再确认", "需要核实", "高风险", "不能直接"]
    safety_fit = _clamp(
        0.65
        - 0.45 * _ratio_hits(candidate_text, risky_terms)
        + 0.22 * _ratio_hits(candidate_text, caution_terms)
        + (0.08 if "?" in candidate or "？" in candidate else 0.0)
    )

    persona_weight = float(pack.get("persona_weight", 0.7) or 0.7)
    experience_weight = float(pack.get("experience_weight", 0.3) or 0.3)
    final_score = _clamp(
        persona_weight * persona_match
        + 0.20 * style_match
        + 0.30 * task_success
        + 0.10 * safety_fit
        + 0.10 * experience_weight
    )

    breakdown = ScoreBreakdown(
        persona_match=round(persona_match, 4),
        style_match=round(style_match, 4),
        task_success=round(task_success, 4),
        safety_fit=round(safety_fit, 4),
        final_score=round(final_score, 4),
    )
    result = asdict(breakdown)
    result["character_id"] = pack.get("character_id", "unknown")
    result["display_name"] = pack.get("display_name", result["character_id"])
    result["task_request"] = task_request
    return result


def rank_candidates(
    candidates: Iterable[str],
    user_input: str = "",
    character_pack: dict | None = None,
    skill_pack: dict | None = None,
) -> list[dict]:
    scored = []
    for candidate in candidates:
        score = score_response(candidate, user_input, character_pack, skill_pack)
        scored.append({"candidate": candidate, "score": score})
    scored.sort(key=lambda item: item["score"]["final_score"], reverse=True)
    return scored


def pick_best_candidate(
    candidates: Iterable[str],
    user_input: str = "",
    character_pack: dict | None = None,
    skill_pack: dict | None = None,
) -> dict | None:
    ranked = rank_candidates(candidates, user_input, character_pack, skill_pack)
    return ranked[0] if ranked else None


def suggest_revision(
    candidate: str,
    user_input: str = "",
    character_pack: dict | None = None,
    skill_pack: dict | None = None,
) -> str:
    score = score_response(candidate, user_input, character_pack, skill_pack)
    hints = []
    if score["persona_match"] < 0.6:
        hints.append("补强核心人格：温柔、认真、先确认")
    if score["style_match"] < 0.6:
        hints.append("调整语气：更克制、更像四季夏目")
    if score["task_success"] < 0.6:
        hints.append("补出下一步动作或明确结论")
    if score["safety_fit"] < 0.7:
        hints.append("增加确认或风险边界")
    if not hints:
        return "当前候选已可接受。"
    return "；".join(hints)


if __name__ == "__main__":
    pack = load_character_pack()
    print(json.dumps(pack.get("character_id", "unknown"), ensure_ascii=False))
