"""否认感知的症状抽取与故障分类引擎。

设计要点
--------
1. 文本先按强边界切成小句，每个命中的症状词都记录它**实际所在的原句/小句原文**，
   保证多来源场景下每一个模型症状都能回查到具体来源与原句。
2. 否定词（无 / 未 / 没有 / 未见 / 否认 / 排除 …）按小句作用域判定症状极性：
   被否认的症状记为 ``denied`` 并保留在证据明细中，但 ``contributes=False``，
   **永远不参与故障类别计分**。
3. 分类只统计 ``confirmed`` 症状；没有任何可确认症状时返回「未知」，
   并在 ``reason`` 中给出可核查的原因（哪些症状被哪句、哪个否定词否认）。
4. 多来源统一聚合，每条 finding 都带 ``source_id / source_name``，
   跨来源的矛盾结论（一份否认振动、一份确认振动）因此可以逐句对照。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from typing import Any, Iterable

# 故障类别 -> 症状词（与历史本地分类器词表保持一致，避免改变既有业务口径）。
FAULT_KW: dict[str, list[str]] = {
    "轴承故障": ["振动异常", "温度骤升", "异响", "磨损", "游隙"],
    "润滑不良": ["粘度下降", "铁谱异常", "油温过高", "泡沫"],
    "电气故障": ["短路", "过载", "绝缘", "跳闸", "电弧"],
    "密封失效": ["泄漏", "压力下降", "密封圈", "裂纹"],
}

# 否定线索词，长词在前，匹配时优先取更长的说法（如「明确否认」优先于「否认」）。
NEGATION_CUES: list[str] = [
    "明确否认", "予以否认", "表示否认", "已否认", "否认",
    "未发现", "没有发现", "未检出", "未检测到", "未见", "未发现异常",
    "没有", "并无", "并未", "不存在", "排除", "并非", "不是",
    "未", "无", "没", "否", "非",
]

# 转折/重置标记：否定词与症状之间出现这些词时，否定作用域被截断
# （例如「无振动异常，但绝缘下降」里的「绝缘」不受「无」管辖）。
CONTRAST_MARKERS: tuple[str, ...] = ("但是", "但", "然而", "可是", "不过", "却", "反之")

# 小句边界：句末标点、分号、逗号、换行。顿号「、」**不**切分，
# 因为「未发现磨损、异响或游隙超标」是否定词统辖的并列症状。
CLAUSE_BOUNDARIES = "。！？!?；;，,\n\r"
_CLAUSE_SPLIT_RE = re.compile(f"[{re.escape(CLAUSE_BOUNDARIES)}]")
_CUE_RE = re.compile(
    "|".join(re.escape(c) for c in sorted(NEGATION_CUES, key=len, reverse=True))
)
# 症状词之后的后置否定：「振动异常被否认 / 已排除 / 不成立 / 未见」等。
_POST_NEG_RE = re.compile(
    r"(?:被|已|经|予以|遭到|受到|明确|的)?\s*"
    r"(?:否认|否定|排除|不成立|不存在)"
    r"|^(?:未见|未发现|未检出|没有|无)"
)

CATEGORY_ORDER: list[str] = list(FAULT_KW.keys())
UNKNOWN_CATEGORY = "未知"


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def canonical_json(payload: Any) -> str:
    """稳定序列化，用于证据指纹。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _split_clauses(text: str) -> list[tuple[int, int, str]]:
    """返回 ``(全局起始, 全局结束, 小句原文)``，小句原文是原文的精确子串。"""
    clauses: list[tuple[int, int, str]] = []
    start = 0
    for match in _CLAUSE_SPLIT_RE.finditer(text):
        end = match.start()
        if end > start:
            clause = text[start:end].strip()
            if clause:
                # strip 可能改变起始偏移；用 strip 后的真实位置重新定位。
                lead = len(text[start:end]) - len(text[start:end].lstrip())
                cstart = start + lead
                cend = cstart + len(clause)
                clauses.append((cstart, cend, clause))
        start = match.end()
    if start < len(text):
        tail = text[start:]
        stripped = tail.strip()
        if stripped:
            lead = len(tail) - len(tail.lstrip())
            cstart = start + lead
            clauses.append((cstart, cstart + len(stripped), stripped))
    return clauses


def _negation_before(clause: str, rel_start: int) -> tuple[str | None, str | None]:
    """检查症状之前的小句前缀里是否有管辖本症状的否定词。"""
    prefix = clause[:rel_start]
    best: re.Match[str] | None = None
    for cue_match in _CUE_RE.finditer(prefix):
        if best is None or cue_match.end() > best.end():
            best = cue_match
    if best is None:
        return None, None
    between = prefix[best.end():rel_start]
    if any(marker in between for marker in CONTRAST_MARKERS):
        return None, None
    return best.group(0), "before"


def _negation_after(clause: str, rel_end: int) -> tuple[str | None, str | None]:
    """检查症状之后紧邻窗口内的后置否定说法。"""
    window = clause[rel_end:rel_end + 12]
    post = _POST_NEG_RE.search(window)
    if post is not None and post.start() <= 4:
        return post.group(0).strip() or "否认", "after"
    return None, None


def extract_findings(
    text: str,
    source_id: str,
    source_name: str,
    source_seq: int = 0,
) -> list[dict[str, Any]]:
    """抽取一条来源文本中的全部症状判定（含极性与原句回查信息）。"""
    findings: list[dict[str, Any]] = []
    clauses = _split_clauses(text)

    # 先收集全部命中区间，按起点升序、词长降序，重叠时保留更长的症状词。
    hits: list[tuple[int, int, str, str, int]] = []
    for clause_index, (gstart, gend, clause) in enumerate(clauses):
        for category, words in FAULT_KW.items():
            for word in words:
                search_from = 0
                while True:
                    pos = clause.find(word, search_from)
                    if pos < 0:
                        break
                    hits.append((
                        gstart + pos,
                        gstart + pos + len(word),
                        word,
                        category,
                        clause_index,
                    ))
                    search_from = pos + len(word)

    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    occupied: list[tuple[int, int]] = []
    accepted: list[tuple[int, int, str, str, int]] = []
    for hit in hits:
        start, end = hit[0], hit[1]
        if any(start < oe and end > os_ for os_, oe in occupied):
            continue
        occupied.append((start, end))
        accepted.append(hit)

    for start, end, word, category, clause_index in accepted:
        gstart, gend, clause = clauses[clause_index]
        rel_start = start - gstart
        rel_end = end - gstart
        cue, position = _negation_before(clause, rel_start)
        if cue is None:
            cue, position = _negation_after(clause, rel_end)
        denied = cue is not None
        finding_id = "F-" + fingerprint(
            {"source_id": source_id, "start": start, "word": word}
        )[:10]
        findings.append({
            "finding_id": finding_id,
            "source_id": source_id,
            "source_name": source_name,
            "source_seq": source_seq,
            "sentence_index": clause_index + 1,
            # 精确原句（小句原文，是来源文本的真实子串），供人工逐句回查。
            "sentence": clause,
            "char_start": start,
            "char_end": end,
            "symptom": word,
            "category": category,
            "polarity": "denied" if denied else "confirmed",
            "negation_cue": cue,
            "negation_position": position,
            # 关键规则：被否认的症状不能作为已确认故障的贡献项。
            "contributes": not denied,
        })
    findings.sort(key=lambda f: (f["source_seq"], f["char_start"]))
    return findings


def _normalize_source(source: Any, index: int) -> dict[str, Any]:
    if isinstance(source, str):
        return {"source_id": f"SRC-{index + 1:02d}", "name": f"文本来源{index + 1}", "text": source}
    source_id = str(source.get("source_id") or f"SRC-{index + 1:02d}")
    name = str(source.get("name") or source.get("source_name") or f"文本来源{index + 1}")
    text = str(source.get("text") or "")
    normalized: dict[str, Any] = {
        "source_id": source_id,
        "name": name,
        "text": text,
    }
    if source.get("received_at"):
        normalized["received_at"] = str(source["received_at"])
    return normalized


def analyze_source(source: dict[str, Any], index: int = 0) -> dict[str, Any]:
    norm = _normalize_source(source, index)
    findings = extract_findings(
        norm["text"], norm["source_id"], norm["name"], source_seq=index + 1
    )
    return {
        **norm,
        "seq": index + 1,
        "findings": findings,
        "confirmed_count": sum(1 for f in findings if f["polarity"] == "confirmed"),
        "denied_count": sum(1 for f in findings if f["polarity"] == "denied"),
    }


def _build_reason(
    category: str,
    confidence: float,
    findings: list[dict[str, Any]],
    confirmed_by_cat: Counter,
    denied_by_cat: Counter,
) -> str:
    confirmed = [f for f in findings if f["polarity"] == "confirmed"]
    denied = [f for f in findings if f["polarity"] == "denied"]
    if not findings:
        return "文本未命中任何故障症状词，缺少可判定的症状依据，结果为未知；请补充诊断描述或登记文本来源。"
    if not confirmed:
        details = "；".join(
            f"「{f['symptom']}」（归属于 {f['category']}）被{f['negation_cue'] or '否定'}否认，"
            f"见来源「{f['source_name']}」第{f['sentence_index']}句：{f['sentence']}"
            for f in denied
        )
        return (
            f"全部 {len(denied)} 项症状判定均为否认，没有未被否认的确认症状，"
            f"因此不能判定任何故障，结果为未知。否认明细可逐句回查：{details}。"
        )
    parts = [
        f"依据 {len(confirmed)} 项已确认症状判定，分类为「{category}」，置信度 {confidence:.3f}；"
        f"各类确认贡献：" + "、".join(
            f"{cat} {confirmed_by_cat[cat]} 项" for cat in CATEGORY_ORDER if confirmed_by_cat[cat]
        )
    ]
    if denied:
        denied_desc = "、".join(
            f"「{f['symptom']}」（{f['source_name']} 第{f['sentence_index']}句，"
            f"否认词 {f['negation_cue']}）"
            for f in denied
        )
        parts.append(
            f"另有 {len(denied)} 项被否认症状（{denied_desc}），已标记为否认证据并排除在故障贡献之外"
        )
    return "。".join(parts) + "。"


def analyze_sources(sources: Iterable[Any]) -> dict[str, Any]:
    """对一个事件的多个文本来源做聚合诊断，返回完整可复核结果。"""
    source_list = list(sources)
    source_results = [analyze_source(source, i) for i, source in enumerate(source_list)]
    findings: list[dict[str, Any]] = []
    for result in source_results:
        findings.extend(result["findings"])

    confirmed_by_cat: Counter[str] = Counter()
    denied_by_cat: Counter[str] = Counter()
    contribution_ids: dict[str, list[str]] = {cat: [] for cat in CATEGORY_ORDER}
    denied_ids: dict[str, list[str]] = {cat: [] for cat in CATEGORY_ORDER}
    for finding in findings:
        if finding["polarity"] == "confirmed":
            confirmed_by_cat[finding["category"]] += 1
            contribution_ids[finding["category"]].append(finding["finding_id"])
        else:
            denied_by_cat[finding["category"]] += 1
            denied_ids[finding["category"]].append(finding["finding_id"])

    total_confirmed = sum(confirmed_by_cat.values())
    if total_confirmed == 0:
        category = UNKNOWN_CATEGORY
        confidence = 0.0
        basis = "denied_only" if findings else "no_keyword"
    else:
        # 词表顺序作为平局时的稳定次序。
        category = max(
            CATEGORY_ORDER,
            key=lambda cat: (confirmed_by_cat[cat], -CATEGORY_ORDER.index(cat)),
        )
        confidence = round(confirmed_by_cat[category] / total_confirmed, 3)
        basis = "confirmed_symptoms"

    breakdown = [
        {
            "category": cat,
            "confirmed": confirmed_by_cat.get(cat, 0),
            "denied": denied_by_cat.get(cat, 0),
            "contribution_finding_ids": contribution_ids[cat],
            "denied_finding_ids": denied_ids[cat],
        }
        for cat in CATEGORY_ORDER
        if confirmed_by_cat.get(cat, 0) or denied_by_cat.get(cat, 0)
    ]

    normalized_sources = [
        {"source_id": s["source_id"], "name": s["name"], "text": s["text"],
         **({"received_at": s["received_at"]} if s.get("received_at") else {})}
        for s in source_results
    ]
    return {
        "category": category,
        "confidence": confidence,
        "basis": basis,
        "reason": _build_reason(category, confidence, findings, confirmed_by_cat, denied_by_cat),
        "sources": source_results,
        "findings": findings,
        "breakdown": breakdown,
        "confirmed_count": total_confirmed,
        "denied_count": len(findings) - total_confirmed,
        "evidence_hash": fingerprint(normalized_sources),
        "analyzed_at": now_iso(),
    }


def analyze_text(text: str, source_id: str = "TEXT", source_name: str = "诊断文本") -> dict[str, Any]:
    """单段文本入口（兼容历史 ``app.model.classify`` 的调用方式）。"""
    return analyze_sources([{"source_id": source_id, "name": source_name, "text": text}])


def should_review(confidence: float, threshold: float = 0.6) -> bool:
    return confidence < threshold
