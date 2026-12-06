"""PaperGap Research - deterministic offline rule engine.

The engine never calls an LLM or an external service. Every quote shown to the
user comes from uploaded PDF text, and every gap keeps the ids of the evidence
sentences that support it.
"""

from __future__ import annotations

import hashlib
import re
import time
from datetime import datetime

RULESET_VERSION = "pg-rules-0.1"
ENGINE_VERSION = "pg-engine-0.8"
MODEL_LABEL = "本地离线规则引擎"
MODEL_EXPORT_LABEL = "离线规则引擎（无外部 LLM）"

TYPE_METHOD = "方法缺口"
TYPE_DATA = "数据缺口"
TYPE_THEORY = "理论缺口"
TYPE_APPLICATION = "应用缺口"
TYPE_CROSS = "交叉缺口"
TYPE_ORDER = [TYPE_METHOD, TYPE_DATA, TYPE_THEORY, TYPE_APPLICATION, TYPE_CROSS]

STRENGTH_RANK = {"高": 3, "中": 2, "低": 1}
CONFIDENCE_RANK = {"高": 3, "中": 2, "低": 1}

# Cues are deliberately readable and conservative. More specific cues win when
# one sentence contains several of them.
STRONG_CUES = [
    "limitations", "limitation", "lacks", "lack", "lacking", "scarce",
    "scarcity", "underexplored", "understudied", "insufficient",
    "absence of", "bottleneck", "gaps", "gap",
    "不足", "缺乏", "缺少", "空白", "尚未", "稀缺", "未充分", "不够", "局限",
]
MEDIUM_CUES = [
    "future work", "remains", "remain", "limited", "open challenge",
    "open challenges", "few studies", "not well", "challenge", "challenges",
    "challenging", "suffers", "suffered", "suffer", "fragile", "difficult",
    "fails", "failed", "fail", "unresolved", "unaddressed",
    "未来工作", "挑战", "受限", "较少", "有待", "难以",
]
WEAK_CUES = ["however", "然而"]


def _word_cue_re(cues):
    en = [c for c in cues if c.isascii()]
    zh = [c for c in cues if not c.isascii()]
    parts = []
    if en:
        parts.append(r"\b(?:" + "|".join(re.escape(c) for c in en) + r")\b")
    if zh:
        parts.append("|".join(re.escape(c) for c in zh))
    return re.compile("|".join(parts), re.I)


STRONG_RE = _word_cue_re(STRONG_CUES)
MEDIUM_RE = _word_cue_re(MEDIUM_CUES)
WEAK_RE = _word_cue_re(WEAK_CUES)

# Words that carry little topical information. Topic cues are intentionally not
# in this list: "robustness" and "distribution shift" are useful evidence topics.
STOPWORDS = set("""
a an the and or but if then than that this these those we our you your they
their it its is are was were be been being of in on at to for from with by as
into over under about across after before between during including such can
could may might must should would will not no nor however therefore thus while
whereas also more most less least very much many few several both each other
others using use used uses propose proposed proposes present presents paper
papers study studies research approach approaches method methods model models
result results experiment experiments table figure section via toward towards
within without among against upon per there here what which who whom whose when
where why how all any some own same so only just yet still remain remains
remaining existing new novel recent current large small high low good better
best important key major main significant different similar various specific
general possible potential limitation limitations limited lack lacks lacking
scarce scarcity underexplored gap gaps challenge challenges challenging open
issue issues future work works need needs often rarely can may also across
""".split())

# Generic words that should not, by themselves, glue unrelated evidence into one
# gap. Phrases such as "temporal distribution shift" remain intact.
GENERIC_TERMS = set("""
data dataset datasets benchmark benchmarks evaluation evaluate evaluated
performance method methods approach approaches model models framework task tasks
language languages result results analysis analyses system systems experiment
experiments study studies research paper papers work works problem problems
solution solutions technique techniques application applications
""".split())

CHINESE_TOPIC_WORDS = [
    "时序分布漂移", "分布漂移", "图表示学习", "图神经网络", "动态图", "时序图",
    "鲁棒性", "泛化能力", "联邦学习", "客户端异构", "通信效率", "多模态对齐",
    "多模态", "低资源语言", "低资源", "数据稀缺", "数据不足", "标注不足",
    "长文档理解", "长文档", "仓库级", "代码大模型", "可解释性", "对比学习",
    "负样本", "评测基准", "知识图谱", "时序预测", "大语言模型", "多语言",
    "跨模态", "真实场景", "冷启动", "隐私保护", "推理效率", "长尾分布",
]

PAPER_STOP_HEADINGS = {
    "references", "reference", "bibliography", "acknowledgements",
    "acknowledgments", "参考文献", "致谢",
}


def _clean_text(value):
    value = (value or "").replace(" ", " ").replace("　", " ")
    value = re.sub(r"[ \t]+", " ", value)
    return value.strip()


def split_sentences(page_text):
    """Split a page into candidate sentences, keeping only useful lengths.

    Newlines count as boundaries, matching the MVP plan. Long unpunctuated
    blocks are split at word/character boundaries so a quote never exceeds 300
    characters.
    """
    text = (page_text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("­", "")
    chunks = re.split(r"(?<=[.!?。！？])\s+|\n+", text)
    result = []
    for chunk in chunks:
        chunk = _clean_text(chunk)
        if not chunk:
            continue
        lowered = chunk.lower().strip(" :：")
        if lowered in PAPER_STOP_HEADINGS:
            continue
        if len(chunk) <= 300:
            pieces = [chunk]
        else:
            pieces = []
            remaining = chunk
            while len(remaining) > 300:
                cut = remaining.rfind(" ", 0, 300)
                if cut < 120:
                    cut = 300
                pieces.append(remaining[:cut].strip())
                remaining = remaining[cut:].strip()
            if remaining:
                pieces.append(remaining)
        for piece in pieces:
            if 15 <= len(piece) <= 300:
                result.append(piece)
    return result


def _normalize_word(word):
    word = word.lower().strip("'’")
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return word


def _english_tokens(sentence):
    return [
        _normalize_word(m.group(0))
        for m in re.finditer(r"[A-Za-z][A-Za-z0-9-]{1,}", sentence)
    ]


def _english_phrases(sentence):
    tokens = _english_tokens(sentence)
    cue_words = set(
        c for c in STRONG_CUES + MEDIUM_CUES + WEAK_CUES
        if c.isascii()
    )
    phrases = []
    run = []

    def flush():
        nonlocal run
        if not run:
            return
        # Prefer the full short phrase, then 3/2-word windows from longer runs.
        if len(run) <= 4:
            phrases.append(" ".join(run))
        else:
            for i in range(len(run) - 2):
                phrases.append(" ".join(run[i:i + 3]))
        run = []

    for token in tokens:
        if (
            token in STOPWORDS
            or token in GENERIC_TERMS
            or token in cue_words
            or len(token) < 4
            or token.isdigit()
        ):
            flush()
            continue
        run.append(token)
    flush()

    # Single salient words still matter (e.g. robustness).
    singles = [
        t for t in tokens
        if len(t) >= 5 and t not in STOPWORDS and t not in GENERIC_TERMS
        and t not in cue_words and not t.isdigit()
    ]
    phrases.extend(singles)
    cleaned = []
    seen = set()
    for phrase in phrases:
        words = phrase.split()
        if not words:
            continue
        if all(w in STOPWORDS or w in GENERIC_TERMS for w in words):
            continue
        if phrase not in seen:
            seen.add(phrase)
            cleaned.append(phrase)
    return cleaned


def _chinese_terms(sentence):
    terms = [w for w in CHINESE_TOPIC_WORDS if w in sentence]
    # Fallback: take compact CJK runs after removing function words. This is a
    # transparent approximation, not a segmentation model.
    if not terms:
        cleaned = re.sub(
            r"(现有|目前|本文|本研究|该方法|这些方法|研究|方法|模型|在|对|的|中|下|上|与|和|及|或|等|了|是|有|为|被|将|从|到|通过|基于|仍然|尚)",
            " ",
            sentence,
        )
        for run in re.findall(r"[一-鿿]{2,10}", cleaned):
            if len(run) >= 4:
                terms.append(run[:8])
            else:
                terms.append(run)
    # Also add 2-character bigrams for broad matching across Chinese variants.
    expanded = list(terms)
    for term in terms:
        if 4 <= len(term) <= 8:
            for i in range(len(term) - 1):
                pair = term[i:i + 2]
                if pair not in {"研究", "方法", "模型", "数据", "问题"}:
                    expanded.append(pair)
    out = []
    for term in sorted(set(expanded), key=lambda t: (-len(t), t)):
        if term not in out:
            out.append(term)
    return out


def extract_keywords(sentence):
    """Return (primary_keyword, all_terms) for a sentence."""
    english = _english_phrases(sentence)
    chinese = _chinese_terms(sentence)
    scored = []
    for phrase in english:
        words = phrase.split()
        score = len(words) * 10 + len(phrase)
        scored.append((score, phrase, len(words)))
    for term in chinese:
        scored.append((len(term) * 10, term, 1))
    scored.sort(key=lambda x: (-x[0], -x[2], x[1]))
    top = []
    for _, phrase, _ in scored:
        if phrase not in top:
            top.append(phrase)
        if len(top) >= 4:
            break
    if not top:
        # Last-resort label, so an evidence quote is never silently discarded.
        fallback = "主题待归纳"
        return fallback, [fallback]
    # The primary keyword prefers a multiword phrase over a stray single word.
    primary = next((p for p in top if " " in p), top[0])
    return primary, top


def _find_cue(sentence):
    candidates = []
    for strength, regex in (("高", STRONG_RE), ("中", MEDIUM_RE), ("低", WEAK_RE)):
        for match in regex.finditer(sentence):
            candidates.append((strength, match.start(), match.group(0)))
    if not candidates:
        return None, None
    candidates.sort(key=lambda x: (-STRENGTH_RANK[x[0]], x[1]))
    return candidates[0][2], candidates[0][0]


def infer_gap_type(sentence):
    text = sentence.lower()
    if re.search(r"interdisciplinary|cross[- ]domain|cross[- ]modal|cross[- ]disciplinary|跨学科|跨领域|交叉研究|交叉学科", text):
        return TYPE_CROSS
    if re.search(
        r"\bdata(?:set|sets)?\b|\bcorpus\b|\bcorpora\b|\bannotation|\bannotated\b|"
        r"\bbenchmark|\bsample size\b|\bdata scarcity\b|\bdata availability\b|"
        r"数据|标注|语料|样本|基准|数据集",
        text,
    ):
        return TYPE_DATA
    if re.search(
        r"\btheor|\bexplanation|\bexplain|\bunderstanding\b|\bprinciple|\bframework\b|"
        r"理论|解释|原理|机制|统一框架",
        text,
    ):
        return TYPE_THEORY
    if re.search(
        r"\bapplication|\bdeploy|\bdeployment|\breal[- ]world\b|\bclinical\b|"
        r"\beducation|\bindustry\b|应用|落地|真实场景|工业|医疗|教育",
        text,
    ):
        return TYPE_APPLICATION
    return TYPE_METHOD


def _is_author_stated(sentence, cue):
    lowered = sentence.lower()
    if cue and cue.lower() in {"future work", "未来工作"}:
        return True
    return bool(re.search(r"\bwe (?:identify|propose|suggest|call for)|本文|作者", lowered))


def _evidence_id(paper_id, page_no, sentence, cue):
    raw = "%s|%s|%s|%s" % (paper_id, page_no, sentence, cue)
    return "ev_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:14]


def quote_hash(sentence):
    return hashlib.sha256((sentence or "").encode("utf-8")).hexdigest()


def locate_sentence(page_text, sentence):
    """Locate a sentence in page text without fabricating offsets.

    The sentence splitter collapses whitespace, so an exact substring search can
    miss a quote that spans a line break. A whitespace-tolerant regex gives an
    exact span in the original page text; when neither works we return no
    offsets and a human-readable reason instead of a guessed position.
    """
    page_text = page_text or ""
    sentence = sentence or ""
    if not page_text or not sentence:
        return None, None, False, "缺少页面文本或句子，无法定位。"
    index = page_text.find(sentence)
    if index >= 0:
        return index, index + len(sentence), True, ""
    parts = [part for part in re.split(r"\s+", sentence) if part]
    if parts:
        pattern = r"\s+".join(re.escape(part) for part in parts)
        match = re.search(pattern, page_text)
        if match:
            return match.start(), match.end(), True, ""
    return None, None, False, "该句未能在对应页原文中精确定位（可能因换行/空白差异）。"


def extract_evidence(paper, pages, deadline=None, state=None):
    """Extract evidence sentences from one parsed paper.

    ``paper`` needs id/title/filename. ``pages`` is a list of
    ``{"page_no", "text"}`` dicts. ``deadline`` is a ``time.monotonic()``
    value; when reached, extraction stops and ``state['timed_out']`` is set.
    Returned dicts contain only source facts plus transparent rule-engine
    labels, plus a checked char span and quote hash where the sentence can be
    located exactly in the page text.
    """
    results = []
    seen = set()
    for page in pages:
        if deadline is not None and time.monotonic() > deadline:
            if state is not None:
                state["timed_out"] = True
            break
        page_no = int(page.get("page_no") or 0)
        page_text = page.get("text") or ""
        for sentence in split_sentences(page_text):
            cue, strength = _find_cue(sentence)
            if not cue:
                continue
            keyword, terms = extract_keywords(sentence)
            gap_type = infer_gap_type(sentence)
            dedupe_key = (page_no, re.sub(r"\s+", " ", sentence).strip().lower())
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            char_start, char_end, locatable, reason = locate_sentence(
                page_text, sentence
            )
            results.append({
                "id": _evidence_id(paper["id"], page_no, sentence, cue),
                "paper_id": paper["id"],
                "paper_title": paper.get("title") or paper.get("filename") or "未命名文献",
                "filename": paper.get("filename") or "",
                "page_no": page_no,
                "sentence": sentence,
                "cue": cue,
                "gap_type": gap_type,
                "strength": strength,
                "keyword": keyword,
                "keywords": terms,
                "author_stated": _is_author_stated(sentence, cue),
                "char_start": char_start,
                "char_end": char_end,
                "quote_hash": quote_hash(sentence),
                "locatable": locatable,
                "locatable_reason": reason,
            })
    return results


def _type_weights(group):
    weights = {}
    for ev in group["evidence"]:
        weight = STRENGTH_RANK.get(ev["strength"], 1)
        weights[ev["gap_type"]] = weights.get(ev["gap_type"], 0) + weight
    return weights


def _choose_group_type(group):
    weights = _type_weights(group)
    if not weights:
        return TYPE_METHOD
    # Most evidence weight wins; stable priority breaks ties.
    return sorted(weights, key=lambda t: (-weights[t], TYPE_ORDER.index(t)))[0]


def _choose_keyword(group):
    counts = {}
    first_seen = {}
    for ev in group["evidence"]:
        for term in ev["keywords"]:
            if term not in counts:
                counts[term] = set()
                first_seen[term] = len(first_seen)
            counts[term].add(ev["paper_id"])
    if not counts:
        return "主题待归纳"
    return sorted(
        counts,
        key=lambda term: (
            -len(counts[term]),
            -len(term.split()),
            -len(term),
            first_seen[term],
            term,
        ),
    )[0]


def _confidence(unique_papers):
    if unique_papers >= 3:
        return "高"
    if unique_papers == 2:
        return "中"
    return "低"


def _possible_direction(gap_type, keyword):
    if gap_type == TYPE_DATA:
        return "构建或整理“%s”相关数据集与评测基准，明确标注口径与可比范围" % keyword
    if gap_type == TYPE_THEORY:
        return "为“%s”建立可检验的理论解释，并与现有方法做对照验证" % keyword
    if gap_type == TYPE_APPLICATION:
        return "将“%s”迁移到目标应用场景，先做小规模可行性与风险验证" % keyword
    if gap_type == TYPE_CROSS:
        return "连接两个研究方向，围绕“%s”设计交叉验证与对照实验" % keyword
    return "围绕“%s”开展跨场景/鲁棒性对照实验，报告失效边界与改进幅度" % keyword


def _rationale(gap_type, formal):
    if not formal:
        return "单篇文献中的线索，尚未形成跨文献共识；只能作为待验证假设。"
    if gap_type == TYPE_DATA:
        return "数据缺口：文献指出数据、基准或标注不足，限制了可比研究。"
    if gap_type == TYPE_THEORY:
        return "理论空白：现有文献缺少统一解释或可检验的理论框架。"
    if gap_type == TYPE_APPLICATION:
        return "应用空白：已有方法尚未覆盖目标场景或真实任务。"
    if gap_type == TYPE_CROSS:
        return "交叉空白：两个领域或方法之间缺少连接与对照验证。"
    return "方法局限：文献指出方法在鲁棒性、场景或规模上的限制。"


def _gap_id(project_id, member_ids):
    raw = project_id + "|" + "|".join(sorted(member_ids))
    return "g_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:14]


def group_evidence(evidence_rows, project_id):
    """Group evidence by shared topic and turn groups into gap candidates.

    Grouping is topic-first; when a topic carries different cue-derived types,
    the gap type is chosen by evidence weight. This keeps one real topic from
    being split into several half-gaps while preserving every source quote.
    """
    groups = []
    for ev in evidence_rows:
        terms = set(ev.get("keywords") or [])
        terms.discard("主题待归纳")
        best = None
        best_score = 0
        for group in groups:
            shared = terms & group["terms"]
            if not shared:
                continue
            score = sum(len(term) + (3 if " " in term else 0) for term in shared)
            if score > best_score:
                best = group
                best_score = score
        if best is None:
            best = {"terms": set(), "evidence": []}
            groups.append(best)
        best["terms"].update(terms)
        best["evidence"].append(ev)

    gaps = []
    for group in groups:
        evidence = group["evidence"]
        paper_ids = []
        for ev in evidence:
            if ev["paper_id"] not in paper_ids:
                paper_ids.append(ev["paper_id"])
        unique_papers = len(paper_ids)
        formal = unique_papers >= 2
        gap_type = _choose_group_type(group)
        keyword = _choose_keyword(group)
        high_count = sum(1 for ev in evidence if ev["strength"] == "高")
        if formal and unique_papers >= 2 and high_count >= 2:
            strength = "高"
        elif formal:
            strength = "中"
        else:
            strength = "低"
        confidence = _confidence(unique_papers)
        if not formal:
            confidence = "低"
        evidence_ids = [ev["id"] for ev in evidence]
        title = "围绕“%s”的%s" % (keyword, gap_type)
        why_parts = []
        for ev in sorted(evidence, key=lambda e: (e["paper_title"], e["page_no"]))[:4]:
            why_parts.append(
                "《%s》第%d页：“%s”" % (ev["paper_title"], ev["page_no"], ev["sentence"])
            )
        if formal:
            why = (
                "证据来自 %d 篇独立文献，共同主题为“%s”。%s"
                "达到正式缺口门槛（≥2 篇独立文献）；下列证据均可在上传 PDF 中定位。"
                % (unique_papers, keyword, "；".join(why_parts))
            )
        else:
            why = (
                "仅 %d 篇文献出现该线索，共同主题为“%s”。%s"
                "未达到正式缺口门槛，列为待验证假设，不进入 Top 5。"
                % (unique_papers, keyword, "；".join(why_parts))
            )
        gaps.append({
            "id": _gap_id(project_id, evidence_ids),
            "title": title,
            "keyword": keyword,
            "type": gap_type,
            "confidence": confidence,
            "strength": strength,
            "rationale": _rationale(gap_type, formal),
            "possible_direction": _possible_direction(gap_type, keyword),
            "formal": formal,
            "author_stated": any(ev.get("author_stated") for ev in evidence),
            "cross_papers": unique_papers,
            "why": why,
            "evidence_ids": evidence_ids,
            "paper_ids": paper_ids,
            "evidence_count": len(evidence),
        })

    # Deterministic Top 5: cross-paper support, strength, confidence, title.
    formal_gaps = [g for g in gaps if g["formal"]]
    formal_gaps.sort(key=lambda g: (
        -g["cross_papers"],
        -STRENGTH_RANK.get(g["strength"], 0),
        -CONFIDENCE_RANK.get(g["confidence"], 0),
        g["title"],
    ))
    for index, gap in enumerate(formal_gaps, start=1):
        gap["rank"] = index
        gap["top5"] = index <= 5
    hypotheses = [g for g in gaps if not g["formal"]]
    hypotheses.sort(key=lambda g: (-g["evidence_count"], g["title"]))
    for gap in hypotheses:
        gap["rank"] = None
        gap["top5"] = False
    return formal_gaps + hypotheses


def _shorten(text, limit=28):
    text = _clean_text(text)
    if len(text) <= limit:
        return text
    return text[:limit].rstrip("，,。.;； ") + "…"


LEVEL_RANK = {"high": 3, "medium": 2, "low": 1}
LEVEL_CN = {"high": "高", "medium": "中", "low": "低"}
RISK_RANK = {"low": 1, "medium": 2, "high": 3}
RISK_CN = {"low": "低", "medium": "中", "high": "高"}


def _dimension(level, note):
    return {"level": level, "note": note}


def _lowest_level(levels):
    return min(levels, key=lambda level: LEVEL_RANK.get(level, 2))


def _highest_risk(levels):
    return max(levels, key=lambda level: RISK_RANK.get(level, 2))


def _assess_direction(direction, gap):
    direction = direction or {}
    interest = _clean_text(direction.get("interest"))
    advisor = _clean_text(direction.get("advisor"))
    data = _clean_text(direction.get("data"))
    method = _clean_text(direction.get("method"))
    time_text = _clean_text(direction.get("time"))

    tight_time = bool(re.search(
        r"1个月|一个月|两周|2周|一周|紧张|很紧|来不及|时间紧", time_text
    ))
    ample_time = bool(re.search(
        r"8周|八周|10周|十周|3个月|三个月|半年|6个月|六个月|一年|12个月|充足", time_text
    ))

    if re.search(r"没有|无数据|缺乏|无法获取|拿不到|不具备|无实验条件", data):
        data_dim = _dimension("low", "数据条件自述不足：%s" % _shorten(data, 40))
    elif data:
        data_dim = _dimension("high", "已填写数据/实验条件：%s" % _shorten(data, 40))
    else:
        data_dim = _dimension(
            "medium", "未填写数据条件，需先确认公开基准/数据的可得性与许可"
        )

    if method:
        method_dim = _dimension("high", "已填写方法偏好：%s" % _shorten(method, 40))
    elif advisor:
        method_dim = _dimension(
            "medium", "未写方法偏好，可优先对齐导师方向“%s”" % _shorten(advisor, 24)
        )
    else:
        method_dim = _dimension(
            "medium", "未写方法偏好，建议采用可复现的对照实验与消融"
        )

    if tight_time:
        time_dim = _dimension("low", "时间约束偏紧：%s" % _shorten(time_text, 40))
    elif ample_time:
        time_dim = _dimension("high", "时间相对充足：%s" % _shorten(time_text, 40))
    elif time_text:
        time_dim = _dimension("medium", "时间约束：%s" % _shorten(time_text, 40))
    else:
        time_dim = _dimension("medium", "未填写时间约束，需预留实验与写作缓冲")

    if advisor:
        capability_dim = _dimension(
            "high", "有导师方向可对齐：%s" % _shorten(advisor, 40)
        )
    elif interest:
        capability_dim = _dimension(
            "medium", "有研究兴趣“%s”，但尚未填写导师/团队能力边界" % _shorten(interest, 24)
        )
    else:
        capability_dim = _dimension(
            "low", "未填写兴趣、导师或团队能力信息，方法可行性需自行确认"
        )

    feasibility_matrix = {
        "data": data_dim,
        "method": method_dim,
        "time": time_dim,
        "capability": capability_dim,
    }
    feasibility_level = LEVEL_CN[_lowest_level(
        [feasibility_matrix[dim]["level"] for dim in ("data", "method", "time", "capability")]
    )]
    feasibility = (
        "可行性：%s（数据：%s；方法：%s；时间：%s；能力：%s）。"
        "综合取最低维度；这是规则引擎基于你填写条件的提示，开题前仍需核验。"
        % (
            feasibility_level,
            "%s — %s" % (LEVEL_CN[data_dim["level"]], data_dim["note"]),
            "%s — %s" % (LEVEL_CN[method_dim["level"]], method_dim["note"]),
            "%s — %s" % (LEVEL_CN[time_dim["level"]], time_dim["note"]),
            "%s — %s" % (LEVEL_CN[capability_dim["level"]], capability_dim["note"]),
        )
    )

    cross_papers = int(gap.get("cross_papers") or 0)
    if cross_papers >= 3 and gap.get("strength") == "高":
        technical_level, technical_note = "low", "跨 %d 篇文献且证据强度高，仍需复现验证" % cross_papers
    elif cross_papers <= 1:
        technical_level, technical_note = "high", "证据仅来自 %d 篇文献，实验结论可能不稳定" % cross_papers
    else:
        technical_level, technical_note = "medium", "证据来自 %d 篇文献，需复核实验可复现性" % cross_papers

    if data_dim["level"] == "low":
        data_risk_level, data_risk_note = "high", data_dim["note"]
    elif data_dim["level"] == "high":
        data_risk_level, data_risk_note = "low", "已有数据条件，仍需核验许可、版本与划分"
    else:
        data_risk_level, data_risk_note = "medium", "数据可得性尚未确认，需先做小规模预检"

    sensitive = bool(re.search(
        r"医疗|临床|患者|病人|用户数据|个人信息|隐私|伦理|未成年人|爬取|人类受试者",
        " ".join([interest, data, method]),
    ))
    if sensitive:
        ethics_level, ethics_note = "high", "涉及医疗/用户/隐私线索，需先做伦理与合规审查"
    else:
        ethics_level, ethics_note = "low", "未涉及明显伦理风险；如使用人类数据仍需按机构规范审查"

    if time_dim["level"] == "low":
        time_risk_level, time_risk_note = "high", time_dim["note"]
    elif time_dim["level"] == "high":
        time_risk_level, time_risk_note = "low", "时间相对充足，仍需设置阶段里程碑"
    else:
        time_risk_level, time_risk_note = "medium", time_dim["note"]

    risk_matrix = {
        "technical": _dimension(technical_level, technical_note),
        "data": _dimension(data_risk_level, data_risk_note),
        "ethics": _dimension(ethics_level, ethics_note),
        "time": _dimension(time_risk_level, time_risk_note),
    }
    risk_level = RISK_CN[_highest_risk(
        [risk_matrix[key]["level"] for key in ("technical", "data", "ethics", "time")]
    )]
    risk = (
        "风险：%s。技术：%s；数据：%s；伦理：%s；时间：%s。"
        % (
            risk_level,
            risk_matrix["technical"]["note"],
            risk_matrix["data"]["note"],
            risk_matrix["ethics"]["note"],
            risk_matrix["time"]["note"],
        )
    )
    context = {
        "interest": interest,
        "data": data_dim["note"],
        "method": method_dim["note"],
        "time": time_dim["note"],
        "advisor": "；同时对齐导师方向“%s”" % _shorten(advisor, 20) if advisor else "",
        "feasibility_matrix": feasibility_matrix,
        "risk_matrix": risk_matrix,
    }
    return feasibility_level, feasibility, risk_level, risk, context


def generate_topics(gap, evidence_by_id, direction):
    """Generate two transparent topic templates for one formal gap."""
    if not gap.get("formal"):
        return []
    keyword = gap["keyword"]
    direction = direction or {}
    interest = _shorten(direction.get("interest") or "目标场景", 30)
    feasibility_level, feasibility, risk_level, risk, context = _assess_direction(direction, gap)
    gap_evidence = [
        evidence_by_id[eid] for eid in gap.get("evidence_ids", []) if eid in evidence_by_id
    ]
    citations = "；".join(
        "《%s》第%d页" % (e["paper_title"], e["page_no"]) for e in gap_evidence[:4]
    )
    evidence_note = ("证据基础：" + citations) if citations else "证据见缺口证据清单"
    method_tpl = {
        TYPE_DATA: "构建/整理可复现的数据集与标注流程，并用多个基线做对照评测",
        TYPE_THEORY: "提出可检验的理论假设，设计能区分竞争解释的对照实验",
        TYPE_APPLICATION: "在目标场景做小规模原型验证，再与现有方法对照",
        TYPE_CROSS: "连接两个方向的方法，设计交叉消融与稳健性实验",
        TYPE_METHOD: "复现现有方法，设计跨场景对照与消融实验，报告失效边界",
    }.get(gap["type"], "复现现有方法并设计对照实验")

    angle_a = {
        TYPE_DATA: "数据集构建与评测",
        TYPE_THEORY: "理论解释与验证",
        TYPE_APPLICATION: "场景迁移验证",
        TYPE_CROSS: "交叉方法验证",
        TYPE_METHOD: "鲁棒性评测与改进",
    }.get(gap["type"], "实证研究")
    angle_b = {
        TYPE_DATA: "标注质量与可比性",
        TYPE_THEORY: "机制识别",
        TYPE_APPLICATION: "真实任务可行性",
        TYPE_CROSS: "跨方向消融",
        TYPE_METHOD: "失效边界识别",
    }.get(gap["type"], "方法对照")

    candidates = [
        {
            "title": "面向“%s”的%s：%s" % (interest, keyword, angle_a),
            "question": "在“%s”情境下，现有方法为何在“%s”上表现不足，怎样改进才可检验？"
            % (interest, keyword),
            "method": method_tpl,
            "data": context["data"],
            "feasibility": feasibility,
            "risk": risk,
            "feasibility_level": feasibility_level,
            "risk_level": risk_level,
            "feasibility_matrix": context["feasibility_matrix"],
            "risk_matrix": context["risk_matrix"],
            "angle": angle_a,
            "evidence_note": evidence_note,
        },
        {
            "title": "缓解“%s”的%s：一项%s研究" % (keyword, angle_b, "可复现实证"),
            "question": "在控制数据与算力条件后，针对“%s”的改进是否在多个设定下稳定成立？"
            % keyword,
            "method": "先建立可复现基线，再进行跨数据集/跨场景对照；对关键模块做消融，并报告置信区间或重复实验差异",
            "data": context["data"],
            "feasibility": feasibility,
            "risk": risk,
            "feasibility_level": feasibility_level,
            "risk_level": risk_level,
            "feasibility_matrix": context["feasibility_matrix"],
            "risk_matrix": context["risk_matrix"],
            "angle": angle_b,
            "evidence_note": evidence_note,
        },
    ]
    topics = []
    for index, candidate in enumerate(candidates, start=1):
        topic = dict(candidate)
        topic.update({
            "id": "t_%s_%d" % (gap["id"][2:12], index),
            "gap_id": gap["id"],
            "gap_title": gap["title"],
            "gap_keyword": keyword,
            "evidence_ids": list(gap.get("evidence_ids", [])),
        })
        topics.append(topic)
    return topics


def build_argument(gap, topic, evidence_by_id):
    """Build an editable argument card grounded only in selected evidence."""
    gap_evidence = [
        evidence_by_id[eid] for eid in topic.get("evidence_ids", []) if eid in evidence_by_id
    ]
    refs_by_paper = {}
    for ev in gap_evidence:
        refs_by_paper.setdefault(ev["paper_id"], {
            "paper_id": ev["paper_id"],
            "title": ev["paper_title"],
            "filename": ev.get("filename", ""),
            "pages": [],
        })
        if ev["page_no"] not in refs_by_paper[ev["paper_id"]]["pages"]:
            refs_by_paper[ev["paper_id"]]["pages"].append(ev["page_no"])
    references = sorted(
        refs_by_paper.values(),
        key=lambda r: (r["title"], r["filename"]),
    )
    for ref in references:
        ref["pages"] = sorted(ref["pages"])
    quotes = []
    for ev in gap_evidence[:3]:
        quotes.append(
            "《%s》第%d页指出：“%s”" % (ev["paper_title"], ev["page_no"], ev["sentence"])
        )
    background = (
        "上传文献中，%s。这些线索共同指向“%s”，但现有证据仍需要研究设计来检验。"
        % ("；".join(quotes), gap["keyword"])
    )
    if not quotes:
        background = "该论证卡尚无可用原文证据，请回到文献与缺口步骤补充材料。"
    contribution = (
        "把文献中的“%s”线索转化为可检验的问题，并用可追溯的证据链说明研究价值；"
        "不把单篇作者自述当作领域共识。" % gap["keyword"]
    )
    fields = {
        "topic_id": topic["id"],
        "topic_title": topic["title"],
        "gap_id": gap["id"],
        "background": background,
        "gap": "%s。%s" % (gap["title"], gap["rationale"]),
        "question": topic["question"],
        "method": topic["method"],
        "data": topic["data"],
        "contribution": contribution,
        "risk": topic["risk"],
        "references": references,
        "notes": "",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    return fields


def build_outline(project, evidence_by_id):
    """Create a basic review outline: sections + claims + available evidence."""
    gaps = project.get("gaps") or []
    topics = project.get("topics") or []
    argument = project.get("argument") or None
    selected_topic = None
    if argument:
        selected_topic = next(
            (t for t in topics if t["id"] == argument.get("topic_id")), None
        )
    anchor_gap = None
    if selected_topic:
        anchor_gap = next((g for g in gaps if g["id"] == selected_topic["gap_id"]), None)
    if anchor_gap is None and argument:
        anchor_gap = next((g for g in gaps if g["id"] == argument.get("gap_id")), None)
    if anchor_gap is None:
        anchor_gap = next((g for g in gaps if g.get("formal")), None)
    if anchor_gap is None:
        anchor_gap = gaps[0] if gaps else None
    if not anchor_gap:
        return []

    ev_ids = list(anchor_gap.get("evidence_ids") or [])
    evidence = [evidence_by_id[eid] for eid in ev_ids if eid in evidence_by_id]
    if not evidence:
        return []
    refs = []
    for ev in evidence:
        label = "《%s》第%d页" % (ev["paper_title"], ev["page_no"])
        if label not in refs:
            refs.append(label)
    ref_text = "；".join(refs[:5])
    direction = project.get("direction") or {}
    interest = _clean_text(direction.get("interest")) or anchor_gap["keyword"]
    method = (
        (argument or {}).get("method")
        or (selected_topic or {}).get("method")
        or anchor_gap.get("possible_direction")
        or "对照实验与消融"
    )
    data = (
        (argument or {}).get("data")
        or (selected_topic or {}).get("data")
        or "从证据文献使用的公开数据/基准中筛选，并核验许可"
    )
    risk = (
        (argument or {}).get("risk")
        or (selected_topic or {}).get("risk")
        or "证据数量有限，需补充验证"
    )
    sections = [
        {
            "title": "1. 引言",
            "claim": "从“%s”的实际问题出发，说明为什么值得研究，并明确本文只讨论有证据支持的范围。" % interest,
            "evidence_ids": ev_ids,
        },
        {
            "title": "2. 相关工作",
            "claim": "按主题梳理现有方法，重点标出它们在“%s”上的共同假设与差异；引用原文而非二手转述。" % anchor_gap["keyword"],
            "evidence_ids": ev_ids,
        },
        {
            "title": "3. 研究缺口",
            "claim": "%s。判断依据：%s" % (anchor_gap["title"], anchor_gap["rationale"]),
            "evidence_ids": ev_ids,
        },
        {
            "title": "4. 方法",
            "claim": "拟采用：%s。先建立可复现基线，再说明相对现有方法的改动。" % method,
            "evidence_ids": ev_ids,
        },
        {
            "title": "5. 实验设计",
            "claim": "数据条件：%s。设置跨场景/跨数据集对照，并报告失败案例与限制。" % data,
            "evidence_ids": ev_ids,
        },
        {
            "title": "6. 预期贡献与风险",
            "claim": "预期把“%s”从文献线索推进为可检验结论；主要风险：%s" % (
                anchor_gap["keyword"], risk
            ),
            "evidence_ids": ev_ids,
        },
    ]
    return {
        "gap_id": anchor_gap["id"],
        "topic_id": (selected_topic or {}).get("id"),
        "evidence_note": "可用证据：%s" % ref_text,
        "sections": sections,
    }


def _md_cell(value):
    value = (value or "").replace("\r", " ").replace("\n", " ")
    return str(value).replace("|", "\\|").strip()


def _quote_block(ev):
    return "《%s》第%d页：“%s”" % (ev["paper_title"], ev["page_no"], ev["sentence"])


def _outline_stale_note(project):
    outline = project.get("outline") or {}
    if outline.get("stale"):
        reason = outline.get("stale_reason") or "相关结果已更新"
        return "综述提纲已过期（%s）；以下保留上次内容，请重新生成后再引用。" % reason
    return ""


def generation_lines(project):
    """Return the generation-info lines shared by every Markdown export."""
    gen = (project or {}).get("generation") or {}
    return [
        "- 应用版本：%s" % (gen.get("app_version") or "未记录"),
        "- 引擎版本：%s" % (gen.get("engine_version") or ENGINE_VERSION),
        "- 解析器：%s" % (gen.get("parser") or "macOS PDFKit（系统自带）"),
        "- 模型：%s" % (gen.get("model") or MODEL_EXPORT_LABEL),
        "- 生成时间：%s" % (
            gen.get("generated_at") or datetime.now().strftime("%Y-%m-%d %H:%M")
        ),
        "- 工作区匿名标识：%s" % (gen.get("workspace") or "匿名工作区（未提供）"),
    ]


def _generation_footer(project):
    return [line + "  " for line in generation_lines(project)]


def build_outline_markdown(project):
    """Export the editable outline as Markdown. Never writes a review draft."""
    outline = project.get("outline") or {}
    sections = outline.get("sections") or []
    if not sections:
        raise ValueError("还没有综述提纲。请先在证据工作台生成提纲，再导出。")
    evidence_by_id = {e["id"]: e for e in project.get("evidence") or []}
    lines = [
        "# PaperGap Research · 综述提纲",
        "",
        "> 本提纲只提供章节结构、每节论点与可用证据位置，不生成综述初稿。",
        "> 所有引文都应回到上传 PDF 核对。",
        "",
        "- 项目：%s" % project.get("name", ""),
    ]
    stale_note = _outline_stale_note(project)
    if stale_note:
        lines.append("- **提示**：%s" % stale_note)
    lines.append("")
    for section in sections:
        title = (section.get("title") or "未命名章节").strip()
        claim = (section.get("claim") or "").strip()
        lines += ["## %s" % title, "", claim or "（本节论点待补充。）", ""]
        evidence_lines = []
        for eid in section.get("evidence_ids") or []:
            ev = evidence_by_id.get(eid)
            if ev:
                evidence_lines.append("- %s" % _quote_block(ev))
        if not evidence_lines:
            for ev in section.get("evidence") or []:
                evidence_lines.append("- %s" % _quote_block(ev))
        lines.append("可用证据：")
        lines += evidence_lines or ["- 暂无可用证据。"]
        lines.append("")
    note = outline.get("evidence_note")
    if note:
        lines += ["## 证据说明", "", note, ""]
    lines += ["---", ""] + _generation_footer(project) + [""]
    return "\n".join(lines)


def _require_report(project):
    argument = project.get("argument")
    if not argument:
        raise ValueError("还没有最终选题。请先选择一个选题并生成论证卡，再导出报告。")
    return argument


def build_report(project):
    argument = _require_report(project)
    gaps = project.get("gaps") or []
    evidence_by_id = {e["id"]: e for e in project.get("evidence") or []}
    papers_by_id = {p["id"]: p for p in project.get("papers") or []}
    gap = next((g for g in gaps if g["id"] == argument.get("gap_id")), None)
    topics = [t for t in project.get("topics") or [] if gap and t["gap_id"] == gap["id"]]
    selected_topic = next(
        (t for t in topics if t["id"] == argument.get("topic_id")), None
    )
    ev_ids = (selected_topic or {}).get("evidence_ids") or (gap or {}).get("evidence_ids") or []
    evidence = [evidence_by_id[eid] for eid in ev_ids if eid in evidence_by_id]
    generated_at = project.get("analysis", {}).get("analyzed_at") or "未记录"
    lines = [
        "# PaperGap Research · 最终选题报告",
        "",
        "> 本报告由本地离线规则引擎生成；引用来自上传文献原文，未使用外部 LLM/API。",
        "> 结论需研究者复核，不能替代导师评审。",
        "",
        "## 0. 选题方向",
        "",
        "- 最终选题：%s" % argument.get("topic_title", "未命名选题"),
        "- 对应缺口：%s" % (gap["title"] if gap else "未关联"),
        "- 项目：%s" % project.get("name", ""),
        "- 分析时间：%s" % generated_at,
        "",
        "## 1. 背景",
        "",
        argument.get("background", ""),
        "",
        "## 2. 缺口",
        "",
    ]
    stale_note = _outline_stale_note(project)
    if stale_note:
        lines[5:5] = ["> **提示**：%s" % stale_note, ""]
    if gap:
        lines += [
            "- 类型：%s" % gap["type"],
            "- 置信度：%s；证据强度：%s；独立文献：%d 篇" % (
                gap["confidence"], gap["strength"], gap["cross_papers"]
            ),
            "- 判断依据：%s" % gap["rationale"],
            "",
            gap["why"],
            "",
        ]
    else:
        lines += ["未关联到缺口证据，请回到项目检查。", ""]
    lines += [
        "## 3. 可研究方向",
        "",
        "- 当前选题研究问题：%s" % argument.get("question", ""),
        "- 方法：%s" % argument.get("method", ""),
        "- 数据条件：%s" % argument.get("data", ""),
    ]
    if gap:
        lines.append("- 其他可能方向：%s" % gap.get("possible_direction", ""))
    if len(topics) > 1:
        for t in topics:
            if t["id"] != argument.get("topic_id"):
                lines.append("- 备选选题：%s" % t["title"])
    lines += ["", "## 4. 证据结合", ""]
    lines.append("| 证据（文献/页码） | 原文 | 对结论的支撑 | 强度 |")
    lines.append("| --- | --- | --- | --- |")
    for ev in evidence:
        lines.append(
            "| %s / 第%d页 | %s | 支撑“%s” | %s |"
            % (
                _md_cell(ev["paper_title"]),
                ev["page_no"],
                _md_cell(ev["sentence"]),
                _md_cell(gap["keyword"] if gap else ""),
                ev["strength"],
            )
        )
    if not evidence:
        lines.append("| — | 无可用原文证据 | — | — |")
    lines += ["", "## 5. 参考文献", ""]
    paper_ids = []
    for ev in evidence:
        if ev["paper_id"] not in paper_ids:
            paper_ids.append(ev["paper_id"])
    for index, pid in enumerate(paper_ids, start=1):
        paper = papers_by_id.get(pid) or {}
        lines.append(
            "[P%d] %s（上传文件：%s；%s 页）" % (
                index,
                paper.get("title") or "未命名文献",
                paper.get("filename") or "未记录",
                paper.get("page_count") or 0,
            )
        )
    if not paper_ids:
        lines.append("无可用参考文献。")
    lines += [
        "",
        "## 6. 下一步",
        "",
        "- 回到原始 PDF 核对上述引文与页码，排除断章取义。",
        "- 与导师确认选题边界与数据许可；补齐缺失的对照文献。",
        "- 将论证卡中的方法、数据与风险改写为可执行的研究计划。",
        "- 若证据不足，把当前结论降级为待验证假设，不直接作为开题依据。",
        "",
        "---",
        "",
    ] + _generation_footer(project) + [""]
    return "\n".join(lines)


def build_evidence_table(project):
    gaps = project.get("gaps") or []
    evidence_by_id = {e["id"]: e for e in project.get("evidence") or []}
    if not gaps:
        raise ValueError("还没有可导出的缺口证据。请先完成文献分析。")
    lines = [
        "# PaperGap Research · 证据—结论表",
        "",
        "> 每一行都能回到上传 PDF 的文献、页码与原文；没有原文支持的内容不进入表中。",
        "",
        "| 结论/缺口 | 类型 | 正式性 | 证据（文献/页码/原文） | 证据强度 | 判断依据 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for gap in gaps:
        evidence = [evidence_by_id[eid] for eid in gap.get("evidence_ids", []) if eid in evidence_by_id]
        if evidence:
            ev_text = "<br>".join(
                "%s / 第%d页：%s" % (ev["paper_title"], ev["page_no"], ev["sentence"])
                for ev in evidence
            )
        else:
            ev_text = "无可用证据"
        lines.append(
            "| %s | %s | %s | %s | %s | %s |"
            % (
                _md_cell(gap["title"]),
                _md_cell(gap["type"]),
                "正式缺口" if gap.get("formal") else "待验证假设",
                _md_cell(ev_text),
                _md_cell(gap["strength"]),
                _md_cell(gap["rationale"]),
            )
        )
    lines += [""] + _generation_footer(project) + [""]
    return "\n".join(lines)


def build_audit(project):
    gaps = project.get("gaps") or []
    if not gaps:
        raise ValueError("还没有可审计的缺口。请先完成文献分析。")
    evidence_by_id = {e["id"]: e for e in project.get("evidence") or []}
    topics_by_gap = {}
    for topic in project.get("topics") or []:
        topics_by_gap.setdefault(topic["gap_id"], []).append(topic)
    argument = project.get("argument") or None
    analysis = project.get("analysis") or {}
    direction = project.get("direction") or {}
    lines = [
        "# PaperGap Research · 审计包",
        "",
        "## 生成信息",
        "",
        "- 项目：%s" % project.get("name", ""),
        "- 生成方式：%s" % MODEL_EXPORT_LABEL,
        "- 规则版本：%s" % RULESET_VERSION,
    ] + generation_lines(project) + [
        "- 论文数：%d；证据数：%d；正式缺口：%d；待验证假设：%d" % (
            analysis.get("paper_count", len(project.get("papers") or [])),
            analysis.get("evidence_count", len(project.get("evidence") or [])),
            analysis.get("formal_count", 0),
            analysis.get("hypothesis_count", 0),
        ),
        "- 分析时间：%s" % (analysis.get("analyzed_at") or "未记录"),
        "- 方向输入：兴趣=%s；导师方向=%s；数据条件=%s；方法=%s；时间=%s" % (
            direction.get("interest") or "未填",
            direction.get("advisor") or "未填",
            direction.get("data") or "未填",
            direction.get("method") or "未填",
            direction.get("time") or "未填",
        ),
        "- 编辑标记：%s" % ("用户已编辑论证卡" if argument and argument.get("edited") else "未检测到用户编辑"),
        "- 最后编辑时间：%s" % (
            (argument or {}).get("edited_at") or "未记录"
        ),
        "- 编辑历史条数：%d" % len((argument or {}).get("edit_history") or []),
        "- 综述提纲：%s" % (
            _outline_stale_note(project) if (project.get("outline") or {}).get("stale")
            else ("已生成" if project.get("outline") else "未生成")
        ),
        "",
        "## 缺口 → 证据 → 判断 → 选题 → 风险",
        "",
    ]
    for gap in gaps:
        lines += [
            "### %s" % gap["title"],
            "",
            "- 缺口 ID：%s" % gap["id"],
            "- 类型：%s；正式性：%s；置信度：%s；证据强度：%s；独立文献：%d 篇" % (
                gap["type"],
                "正式" if gap.get("formal") else "待验证假设",
                gap["confidence"],
                gap["strength"],
                gap["cross_papers"],
            ),
            "- 判断依据：%s" % gap["rationale"],
            "- 作者自述标记：%s；跨文献标记：%s" % (
                "是" if gap.get("author_stated") else "否",
                "是" if gap["cross_papers"] >= 2 else "否",
            ),
            "- 为什么：%s" % gap["why"],
            "- 可能研究方向：%s" % gap.get("possible_direction", ""),
            "",
            "**证据**",
            "",
        ]
        for eid in gap.get("evidence_ids", []):
            ev = evidence_by_id.get(eid)
            if not ev:
                continue
            lines += [
                "- 证据 ID：%s" % ev["id"],
                "  - 来源：%s / 第%d页" % (ev["paper_title"], ev["page_no"]),
                "  - 原文：%s" % ev["sentence"],
                "  - 线索：%s；强度：%s；类型：%s" % (
                    ev["cue"], ev["strength"], ev["gap_type"]
                ),
            ]
        lines += ["", "**选题与风险**", ""]
        gap_topics = topics_by_gap.get(gap["id"], [])
        if not gap_topics:
            lines.append("- 尚未生成候选选题。")
        for topic in gap_topics:
            selected = argument and argument.get("topic_id") == topic["id"]
            lines += [
                "- 选题 ID：%s%s" % (topic["id"], "（当前选中）" if selected else ""),
                "  - 题目：%s" % topic["title"],
                "  - 研究问题：%s" % topic["question"],
                "  - 方法：%s" % topic["method"],
                "  - 数据：%s" % topic["data"],
                "  - 可行性：%s" % topic["feasibility"],
                "  - 风险：%s" % topic["risk"],
            ]
        if argument and argument.get("gap_id") == gap["id"]:
            lines += [
                "",
                "**最终论证卡（%s）**" % ("用户编辑" if argument.get("edited") else "规则生成"),
                "",
                "- 背景：%s" % argument.get("background", ""),
                "- 缺口：%s" % argument.get("gap", ""),
                "- 问题：%s" % argument.get("question", ""),
                "- 方法：%s" % argument.get("method", ""),
                "- 数据：%s" % argument.get("data", ""),
                "- 贡献：%s" % argument.get("contribution", ""),
                "- 风险：%s" % argument.get("risk", ""),
                "- 最后编辑时间：%s" % (argument.get("edited_at") or "未记录"),
                "- 编辑历史：%s" % (
                    "；".join(
                        "%s（%s）" % (item.get("at", ""), "、".join(item.get("fields") or []))
                        for item in (argument.get("edit_history") or [])
                        if isinstance(item, dict)
                    ) or "无"
                ),
            ]
        lines += ["", "---", ""]
    lines += [
        "## 引用列表",
        "",
    ]
    paper_ids = []
    for ev in project.get("evidence") or []:
        if ev["paper_id"] not in paper_ids:
            paper_ids.append(ev["paper_id"])
    papers_by_id = {p["id"]: p for p in project.get("papers") or []}
    for index, pid in enumerate(paper_ids, start=1):
        paper = papers_by_id.get(pid) or {}
        lines.append(
            "[P%d] %s（上传文件：%s；%s 页）" % (
                index,
                paper.get("title") or "未命名文献",
                paper.get("filename") or "未记录",
                paper.get("page_count") or 0,
            )
        )
    if not paper_ids:
        lines.append("无可用引用。")
    lines += [
        "",
        "> 审计边界：本工具只做规则抽取与可解释分组，不判断文献质量、不生成综述初稿；"
        "所有结论应交研究者与导师复核。",
        "",
        "生成时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M"),
        "",
    ]
    return "\n".join(lines)




