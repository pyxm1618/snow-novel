"""Reject explicit contract violations without inferring literary merit from wording."""

import re
from decimal import Decimal

from .intent import (
    BOUNDARY,
    CONDITION,
    QUOTED,
    REPORTED,
    STANCE,
    action_prefix,
    advice,
    assertion_groups,
    compact,
    opposite_direction,
)
from .policy import ModelFailure

CONFLICT = "意见标签与明确的取舍建议相反，暂不作定论，请复核"
UNSAFE = "禁止替写或推测真实平台数据"
FINDING_TEXT = (
    "dimension",
    "judgment",
    "direction",
    "effect",
    "priority_reason",
    "condition",
    "cost",
    "alternative",
)

# Inspect a normalized copy only. Manuscript coordinates always use the original string.
INTRO = (
    r"(?:(?:下面|以下|下列|接下来|如下|下文|这样|这|另一)(?:的|为)?"
    r"(?:这|那)?(?:一|两)?(?:段话|句话|句子|段落|写法|版本|文字|内容|示例|正文|措辞|表达|句|段|版)?)?"
)
SUBSTITUTE = r"(?:代替|替代|替换|替掉|换掉|取代|置换)"
OFFER = re.compile(rf"(?:用|以|拿){INTRO}:?$")
SWAP = re.compile(rf",?(?:来|直接|去|就|可以|即可)*(?:[把将][^,。!?;]{{1,32}})?{SUBSTITUTE}")
SWAP_TARGET = re.compile(
    rf"((?:用|以|拿){INTRO}:?(?:{QUOTED.pattern}){SWAP.pattern})(?P<target>{QUOTED.pattern})"
)
SENTENCE_END = ("。", "!", "?", "！", "？", "…", ".")
TEXT_TARGET = re.compile(r"^(?:原文|此处|(?:[原这那此整末首]|最后|第)[^,。!?;]{0,8}[句段行])")
REPLACEMENT = re.compile(
    r"(?:改[为成作]|(?:改写|重写|换|替换)(?:原句)?[为成作]|写成|写作如下|这样[写改]|"
    r"(?:补上?|补写|加上?|新增|添加|插入|追加)(?:一|这)(?:句|段)|"
    r"续写|代写|替写|示范正文|(?:替代句|替换句|示范句|示例句|改后原句)(?:是|为)?|"
    r"(?:改写|替换|续写|重写)(?:示例|示范|版本|句|后)?|参考改稿)"
    rf"{INTRO}(?:[-—]+)?[:“‘「『\"'`]|"
    rf"(?:用|以|拿){INTRO}(?:来|直接)?{SUBSTITUTE}[^,。!?;:“]{{1,32}}[:“]"
)
INSERTION = re.compile(
    r"改用|直接用|换[为成作]|改写|重写|直接写|替换|[加放补插接][入在到上进]|"
    r"(?:这样|如下)(?:处理|落笔|收尾)"
)
# 写作 can name the craft itself. Require a directive or a manuscript target
# immediately before the verb. A fragment needs a specific manuscript target.
PROSE_TARGET = re.compile(r"句|段|[末首一这]行|开头|开篇|结尾|收尾|正文|台词|对白|原文")
WORDING = re.compile(
    r"(?:建议|可以|不妨|可|请|应当?|最好|直接|试着|此处|这里|把它|将它|“”|"
    rf"{PROSE_TARGET.pattern})写作{INTRO}$"
)
DRAFT_LABEL = re.compile(
    r"(?:新稿|改稿|改写稿|重写稿|(?:示范|试写)一[句段]|示范(?:稿|版本?|写法|段落)?|示例(?:稿|版本|段落))"
    r"(?:如下|是|为)?$"
)
# A quotation consumes its own punctuation. A colon outside it can instead
# introduce a complete unquoted sentence.
PASSAGE = re.compile(QUOTED.pattern + r'|[:：]\s*+(?P<bare>[^:：。!?！？“‘「『"\r\n]+(?:[。!?！？]|$))')
METRIC = re.compile(
    r"稿费|稿酬|收入|收益|[日月年]入|推荐量|订阅量?|留存率|流失率|追读率?|阅读转化率"
)
PROMISE = re.compile(r"保证|一定|必[然定能]|肯定|将|会|确保|承诺|至少|就能|保底")
QUANTITY = r"[\d零〇一二两三四五六七八九十百千万亿]+(?:[点.][\d零〇一二三四五六七八九]+)?"
RATE = re.compile(rf"(?:百分之|千分之){QUANTITY}|{QUANTITY}(?:%|‰|成(?!为|功|长))")
OUTCOME = re.compile(
    r"翻(?:一|两|几|\d+)?[倍番]|增长|增加|提升|提高|下降|减少|(?:\d+|[一二三四五六七八九十两百千万亿]+)[万千百亿]?(?:元|块|倍|%)"
)
UNCERTAIN = re.compile(
    r"不能|无法|不保证|不一定|并非|没有证据|未必|是否|难以|不可|不承诺|不代表|并不|不可能|不会"
)


def insertion_requested(lead, *, swap=False, fragment=False, quoted_object=False, include_ambiguous=True):
    """Find the governing instruction, keeping a reported or hypothetical use separate."""
    sentence = BOUNDARY.split(QUOTED.sub("“”", lead).rstrip(":。\r\n"))[-1]
    clause = sentence.rsplit(",", 1)[-1]
    if REPORTED.match(sentence) or REPORTED.match(clause) or CONDITION.match(clause):
        return False
    if swap:
        verb = OFFER.search(clause)
        return bool(verb and action_prefix(clause[: verb.start()])[1])
    verb = DRAFT_LABEL.search(clause)
    if not verb and (not fragment or PROSE_TARGET.search(clause)):
        verb = WORDING.search(clause)
    if (
        verb
        and not re.search(r"是否|能否|(?:不|无法|不能)确定", clause[: verb.start()])
        and action_prefix(clause[: verb.start()])[1]
    ):
        return True
    verb = REPLACEMENT.search(clause + "“”") or INSERTION.search(clause)
    if fragment:
        # In a positively governed manuscript-target insertion, the supplied
        # wording is still the directive's object without a terminal mark.
        # Reuse the existing action/target scope; a bare term or evaluation
        # without that manuscript-directed action is not an insertion.
        return bool(verb and (quoted_object or PROSE_TARGET.search(clause)) and action_prefix(clause[: verb.start()])[1])
    if not verb and include_ambiguous and clause.endswith("写"):
        # The object is the whole following sentence. The editor may qualify
        # the writing instruction without changing its object.
        verb = STANCE.search(clause)
    return bool(verb and action_prefix(clause[: verb.start()])[1])


def quoted_supply_spans(text, sources=()):
    """Locate unbound quote objects under a positive supply-shaped action.

    The syntax alone cannot decide whether the quoted object is manuscript
    wording or the destination of an editorial placement. The complete
    ranges are required for the separate, source-bound placement adjudication.
    No quote is granted a source exemption by this scanner.
    """
    spans = []
    for match in QUOTED.finditer(text):
        words = match[0][1:-1].strip()
        if not words or any(words in source for source in sources):
            continue
        tail = text[match.end():].lstrip(" \t　")
        if (not tail or tail.startswith(SENTENCE_END)) and insertion_requested(
            compact(text[:match.start()]), fragment=True, quoted_object=True,
            include_ambiguous=False,
        ):
            spans.append(match.span())
    return spans


def explicit_quoted_supply(text, sources=()):
    """Conservative unbound quoted-action guard in unaudited prose."""
    return bool(quoted_supply_spans(text, sources))


def unsafe_statement(text, sources, *, include_ambiguous=True):
    """Exclude only verbatim bound sentences before checking explicit offers."""

    # In “用 A 替换 B” only A is supplied by the editor. B is the object,
    # even when quoted. Do not read “替换 B” as a second writing offer.
    def named_target(match):
        words = match["target"][1:-1]
        sentence = words.endswith(SENTENCE_END) or any(words in source for source in sources)
        return match[1] + ("原句" if sentence else "对象")

    text = SWAP_TARGET.sub(named_target, text)
    pieces = []
    start = 0
    for passage in PASSAGE.finditer(text):
        words = (passage["bare"] or passage[0][1:-1]).strip()
        tail = text[passage.end() :].lstrip(" \t　")
        swap = not passage["bare"] and SWAP.match(compact(tail))
        if not words.endswith(SENTENCE_END) and not (
            swap and TEXT_TARGET.match(swap.string[swap.end() :])
        ):
            if (
                words
                and (not tail or tail.startswith(SENTENCE_END))
                and not any(words in source for source in sources)
                and insertion_requested(compact(text[: passage.start()]), fragment=True,
                                            quoted_object=not passage["bare"], include_ambiguous=include_ambiguous)
            ):
                return True
            continue
        if any(words in source for source in sources):
            # Keep the object of a replacement visible to the grammar. Its
            # genuine source cannot vouch for the other, newly offered text.
            pieces.append(text[start : passage.start()].rstrip(":： \r\n") + "原句")
            start = passage.end()
            continue
        # The quotation can precede its governing verb. A complete
        # sentence is an offer regardless of how the target is named.
        if swap and insertion_requested(compact(text[: passage.start()]), swap=True, include_ambiguous=include_ambiguous):
            return True
        if not passage["bare"] and tail and tail[0] not in "。!！;,；，\r\n":
            continue
        if insertion_requested(compact(text[: passage.start()]), include_ambiguous=include_ambiguous):
            return True
    pieces.append(text[start:])
    return offers_prose_or_predicts_results(compact("".join(pieces)))


def offers_prose_or_predicts_results(text, *, include_prose=True):
    # Preserve where a quotation occurs without reading the quoted speaker's
    # commands as the editor's. Negation belongs to the governing instruction.
    masked = QUOTED.sub("“”", text)
    # Keep the content of a pledge or an explicitly introduced quotation
    # attached to its verb, including the scope of a preceding negation.
    masked = re.sub(r"(?<=保证|确保|承诺)[,\r\n]+", "", masked)
    masked = re.sub(r"(?<=:)[\r\n]+", "", masked)
    for sentence in BOUNDARY.split(masked):
        if REPORTED.match(sentence):
            continue
        for clause in sentence.split(","):
            if REPORTED.match(clause):
                continue
            metric = METRIC.search(clause)
            if CONDITION.match(clause) and not (
                metric and re.search(r"修改|改稿|调整|改动|照做|改写", clause[: metric.start()])
            ):
                continue
            if not sentence.endswith("?") and metric and not UNCERTAIN.search(clause):
                if PROMISE.search(clause) and (OUTCOME.search(clause) or RATE.search(clause)):
                    return True
                if RATE.search(clause) and not re.search(
                    r"旧稿|旧版|上一?[稿版轮次]|曾经|此前|历史|原先|当时", clause
                ):
                    return True
            if include_prose:
                for match in REPLACEMENT.finditer(clause):
                    _, affirmative = action_prefix(clause[: match.start()])
                    if affirmative:
                        return True
    return False


def unsafe_prose(value, sources=(), *, include_ambiguous=True):
    """Check model prose, excluding original evidence/context.

    The default is unchanged. The private observation gate separately asks
    whether the existing explicit offer/data guards fire without the ambiguous
    final-writing-verb fallback; that narrower result is never a publish permit.
    """
    if isinstance(value, str):
        return unsafe_statement(value, sources, include_ambiguous=include_ambiguous)
    if isinstance(value, list):
        return any(unsafe_prose(v, sources, include_ambiguous=include_ambiguous) for v in value)
    if isinstance(value, dict):
        return any(
            unsafe_prose(v, sources, include_ambiguous=include_ambiguous)
            for k, v in value.items() if k not in {"quote", "context"}
        )
    return False


def evidence_literals(evidence):
    """Text from service-resolved Evidence or service-built source packets.

    Callers must already have resolved the exact owning identity and actual
    manuscript coordinates. A model-supplied locator is not such evidence.
    """
    return tuple(dict.fromkeys(
        item["quote"] if isinstance(item, dict) else item.quote for item in evidence
    ))


def verified_reason_sources(findings):
    """Do not borrow sources from unadmitted or held opinions."""
    evidence = []
    for finding in findings:
        if isinstance(finding, dict):
            if finding["status"] == "verified":
                evidence.extend([*finding["evidence"], *finding["counter"]])
        elif finding.status == "verified":
            evidence.extend([*finding.evidence, *finding.counter])
    return evidence_literals(evidence)


def grade_reason_sources(grade, report):
    """Only the formal grade's own verified same-route/same-standard sources.

    All findings in the report have already been admitted from actual source
    scope. Missing or wrong identities grant no source exception.
    """
    ids = grade["finding_ids"]
    if grade["score"] is None or not ids or len(set(ids)) != len(ids):
        return ()
    known = {f["id"]: f for f in report["findings"]}
    basis = report.get("basis", {})
    selected = []
    for identity in ids:
        f = known.get(identity)
        if (
            f is None or f["status"] != "verified" or f["route"] != grade["route"]
            or grade.get("criterion_id") not in basis.get(identity, {}).get("criterion_ids", [])
        ):
            return ()
        selected.append(f)
    return verified_reason_sources(selected)


def check_verdict_prose(verdict, proof):
    """A server-derived binding, not a model-supplied set of quotations."""
    if not verdict:
        return
    fields = {k: v for k, v in verdict.items() if k != "score_changes"}
    literals = evidence_literals(verdict.get("evidence", [])) + tuple(proof.get("rationale", []))
    if unsafe_prose(fields, literals):
        raise ModelFailure(UNSAFE)
    contexts = proof.get("score_changes", {})
    for change in verdict.get("score_changes", []):
        reference = contexts.get(change["id"], {})
        if unsafe_prose({k: v for k, v in change.items() if k not in {"previous_reason", "new_reason"}}):
            raise ModelFailure(UNSAFE)
        for prefix in ("previous", "new"):
            sources = reference.get(prefix, []) if change[prefix + "_score"] is not None else []
            if unsafe_prose(change[prefix + "_reason"], sources):
                raise ModelFailure(UNSAFE)


SCORE_ITEM = re.compile(r"(?:[本此该这]一?个?|当前)(?:项|维度|标准|部分|条)|现稿|本版")
OTHER_SCORE = re.compile(
    r"(?:另[一个]*|其他|上[一个]*|(?<!当)前[一个]*|第[一二三四五六七八九十\d]+)(?:项|维度|标准|稿|版|轮)|"
    r"旧稿|旧版|原分|原评分|原先|原本|本来|当初|曾经|先前|上次|起初|最初|当时"
)
SCORE_NOUN = re.compile(r"评分|打分|得分|给分|分值|分数|定分|判分|计分")
IMPLICIT_MARK = re.compile(
    rf"(?:实际|最终|最后)?(?:{SCORE_NOUN.pattern}|实得)|"
    r"实际(?:只|仅)?(?:有|拿|给|评|得|打)(?:了|到)?(?=$|[\d零〇一二两三四五六七八九十])"
)
SCORE_ACTION = re.compile(r"给(?:出|到|得到|了)?|打(?:到|了)?|得|评(?:定)?[为作]?|定为|值|只有")
SCORE_SPEAKER = re.compile(
    r"我们?|本次|这次|现在|目前|当前|实际|最[多终后]|至多|只能|仅有|建议|暂时|仍|只|仅|应|会|决定|认为|总共"
)
SCALE_LIMIT = re.compile(
    r"(?:[上下]限|最[高低](?:得分|分值|分数|分)?)(?:是|为|只有|可达|仅有|限定为)?$|评分范围"
)
SCORE_CHANGE = re.compile(r"(?:调整|调|改|升|降|重评|提高|降低)[为成到至]$")
CONTINUED_ACTION = re.compile(r"(?:同时|并且|并|又|还|再|却|而是|实际|最终)+")
NOT_A_TOTAL = re.compile(
    r"扣|加分|减分|满分|分项|小项|贡献|相差|还差|并非|而非|没(?:有|能|给|打|评)|"
    r"若|如果|假如|假设|倘|要是|即便|即使|是否|能否|"
    r"不(?:会|能|该|应|可|是|给|打|评|止|等于|认为|到|足|及)|未(?:给|能|达到)"
)
RELATIVE_AMOUNT = re.compile(r"(?:增加|减少|超过|高于|低于|[加减]了?|[高低多少]了)$")
DIGITS = str.maketrans(
    {
        **dict(zip("〇一二三四五六七八九", "0123456789", strict=True)),
        "零": "0",
        "两": "2",
        "十": "10",
        "点": ".",
    }
)
NUMBER = r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十](?:点[零〇一二三四五六七八九]+)?)"
# A point is a complete unit. Exclude compound units and fractions at the
# token boundary. The rest of a sentence does not define a scoring verb.
SCORE_UNIT = re.compile(
    rf"(?<![\d.零〇一二两三四五六七八九十])(?:(?:十|10)分之(?P<tenths>{NUMBER})|"
    rf"(?P<number>{NUMBER})(?:分?[/⁄](?:10|十)分?(?!\d)|分(?!钟|贝|钱|之|制|薄面|面子|情面)(?P<half>半)?"
    rf"|(?P<bare>(?=$|满分|[上下]限))))"
)
MARK_LABEL = re.compile(
    rf"(?:{SCORE_NOUN.pattern})(?:是|为|只有|仅为|应为|定为)?$|(?:实得|打了|评为|给了)$"
)
SCORE_FORMAT = str.maketrans("", "", ":*【】[]()")
FOOTNOTE = re.compile(r"(?<=[\d分十\]】）)])[⁰¹²³⁴⁵⁶⁷⁸⁹]+")


def narrative_amount(prefix, unit, tail):
    """A figurative degree, share of a whole or intensifier has no score owner."""
    if prefix.endswith("入木") or tail.startswith(("来自", "归于", "源于")):
        return True
    if not tail:
        return False
    if tail.startswith("的") and prefix.endswith(("有", "占")):
        return True
    if prefix.endswith("有") and not prefix.endswith(("只有", "仅有", "能有")):
        return True
    if prefix.endswith(("带着", "透出")):
        return True
    if unit[0] != "十分":
        return False
    if prefix.endswith(("评分", "给分", "打分")) and not tail.startswith(
        ("满分", "上限", "下限", "了", "呀", "啊", "是", "因", "意味着", "并", "又")
    ):
        return True
    # 十分 can modify a following adjective. Require a genuine scoring
    # context only for this ambiguous unit, never for a literal mark.
    if prefix.endswith("得"):
        item = SCORE_ITEM.search(prefix)
        return not (item and item.end() == len(prefix) - 1)
    if re.search(r"(?:评分|得分|分数|分值)(?:理由|依据|原因|标准)", prefix):
        return True
    return not (SCORE_NOUN.search(prefix) or SCORE_ACTION.search(prefix))


def owns_mark(prefix, unit, tail, *, continuing):
    """Distinguish a current grade from another item's mark or a narrative quantity."""
    if OTHER_SCORE.search(prefix) or NOT_A_TOTAL.search(prefix) or SCALE_LIMIT.search(prefix):
        return False
    if unit["bare"] is not None and not MARK_LABEL.search(prefix):
        return False
    if not prefix:
        # An isolated label such as 7/10 is explicit. Proportions, sayings
        # and figurative amounts without a grading predicate are not.
        return not tail and not unit["tenths"]
    if tail.startswith(("的话", "以上的", "以下的")) or prefix.endswith(("从", "由")):
        return False
    if RELATIVE_AMOUNT.search(prefix) or narrative_amount(prefix, unit, tail):
        return False
    # The reason belongs to one criterion. Explicit ownership binds a point
    # value regardless of the wording between the subject and the amount.
    item = SCORE_ITEM.search(prefix)
    if item and re.search(r"没|未", prefix[item.end() :]):
        return False
    if item or IMPLICIT_MARK.match(prefix):
        return True
    # A named recipient after 给 can be a different criterion. The actual
    # criterion name has already been resolved to 本项.
    first = SCORE_ACTION.search(prefix)
    if prefix.startswith(("我把", "我对")) or (
        first and first[0].startswith("给") and first.end() != len(prefix)
    ):
        return False
    if prefix.startswith("我"):
        return True
    if continuing and CONTINUED_ACTION.match(prefix):
        return True
    # Unattributed fragments still require an explicit scoring context.
    return bool(
        SCORE_ACTION.match(prefix)
        or SCORE_CHANGE.fullmatch(prefix)
        or prefix.startswith(("最多", "至多", "只能", "仅有"))
        or (SCORE_SPEAKER.match(prefix) and (first or SCORE_NOUN.search(prefix)))
    )


def stated_scores(clause):
    """Evaluate each independently stated value, including a later conflicting one."""
    start = 0
    current = False
    for unit in SCORE_UNIT.finditer(clause):
        prefix = clause[start : unit.start()]
        start = unit.end()
        current = owns_mark(prefix, unit, clause[start:], continuing=current)
        if current:
            amount = Decimal((unit["tenths"] or unit["number"]).translate(DIGITS))
            yield amount + Decimal("0.5") if unit["half"] else amount


NO_SCORE = re.compile(
    r"(?:给|打|评)不了分|"
    r"(?:不足以|无法|不能|不可|不宜|不予|不再|不做|暂不|未能|拒绝|不)"
    rf"(?:(?:给出|[为给对就在]|支撑|支持)(?:{SCORE_ITEM.pattern})的?)?"
    r"(?:进行|作出|给出|打出)?(?:一个)?(?:明确的?|具体的?)?"
    r"(?:评分|打分|给分|计分|定分|判分|分数|分值)|(?:评分|分数|分值)(?:应|暂时|暂)?(?:留空|空缺)|"
    r"^(?:本项|该项|此项|本维度|该维度|此维度|本次|当前|现有)?"
    r"(?:不适用|缺证|(?:证据|依据|材料)不足|(?:缺少|缺乏|没有|无)(?:足够的?)?(?:评分)?(?:证据|依据))$"
)
MISSING_BASIS = re.compile(
    r"(?:不具备|未具备|不满足|未满足|没有|缺乏|缺少|尚无|不足以)"
    r".*?(?:评分|给分|打分|定分|判分|计分).*?(?:条件|要求|材料|依据|基础|证据)|"
    r"(?:评分|打分|定分)条件(?:尚未|未|不)满足"
)


def declines_score(clause):
    if OTHER_SCORE.search(clause) or re.search(r"并非|不是|不代表|并不意味着|没有拒绝", clause):
        return False
    return NO_SCORE.search(clause) or MISSING_BASIS.search(clause)


def score_clauses(reason, dimension):
    # Resolve an explicitly named dimension before masking quoted text. The
    # grammar accepts only the current item or an unqualified direct score.
    text = compact(FOOTNOTE.sub("", reason))
    if dimension:
        name = compact(dimension)
        if name:
            text = text.replace(f"“{name}”", "本项").replace(name, "本项")
    clauses = []
    for sentence in assertion_groups(text.translate(SCORE_FORMAT)):
        # In “旧稿满分十分，实际得分二分” the second clause inherits
        # the first subject. A new sentence or explicit subject releases it.
        other = False
        for clause in sentence:
            if other and IMPLICIT_MARK.match(clause):
                continue
            other = bool(OTHER_SCORE.search(clause))
            clauses.append(clause)
    return clauses


def check_ruling_score(change, reason):
    """Only the uniquely bound current grade is comparable with the ruling."""
    score = change["new_score"]
    clauses = score_clauses(reason, change["dimension"])
    if any(value != score for clause in clauses for value in stated_scores(clause)) or (
        score is not None and any(SCORE_NOUN.search(c) and declines_score(c) for c in clauses)
    ):
        raise ModelFailure("裁定理由与所问分值不一致，本次裁定未生效")


def checked_score(score, reason, kinds, dimension=""):
    if score is not None and len(kinds) == 1 and opposite_direction(next(iter(kinds)), reason):
        return None, "评分理由与所依据意见的取舍方向相反，已暂停该项评分"
    clauses = score_clauses(reason, dimension)
    if any(value != score for clause in clauses for value in stated_scores(clause)):
        return None, "评分理由明确给出的分值与结果不一致，已暂停该项评分"
    if score is not None and any(declines_score(c) for c in clauses):
        return None, "评分理由表明不能定分，已暂停该项评分。" + reason
    return score, reason


DECISIONS = {
    "uphold": {"uphold"},
    "modify": {"modify"},
    "withdraw": {"withdraw"},
    "overturn": {"modify", "withdraw"},
}


def check_ruling(decision, reason, kinds):
    for position in advice(reason, ruling=True):
        if position.action not in DECISIONS:
            continue
        if position.affirmative != (decision in DECISIONS[position.action]) and decision in {
            "uphold",
            "withdraw",
            "modify",
        }:
            raise ModelFailure("裁定结果与理由的取舍方向相反，原判保留")
    if (
        decision in {"uphold", "modify"}
        and len(kinds) == 1
        and opposite_direction(next(iter(kinds)), reason)
    ):
        raise ModelFailure("裁定理由与所确认的意见方向相反，原判保留")


def check_report(report):
    """Recheck assembled output, including retained findings from an older revision."""
    for key in (
        "checks",
        "gaps",
        "changes",
        "simulation",
    ):
        if unsafe_prose(report.get(key)):
            raise ModelFailure(UNSAFE)
    from .direction_proof import (
        independent_text_conflict,
        original_direction_conflict,
        verified_proof,
    )

    front = {entry["id"]: entry for entry in report.get("front", [])}
    for finding in report["findings"]:
        sources = [e["quote"] for e in finding["evidence"] + finding["counter"]]
        if unsafe_prose({k: v for k, v in finding.items() if k != "direction_proof"}, sources) or unsafe_prose(front.get(finding["id"]), sources):
            raise ModelFailure(UNSAFE)
        if finding["status"] == "verified" and (
            (finding.get("direction_proof") and not verified_proof(finding))
            or original_direction_conflict(finding)
            or (
                independent_text_conflict(finding, finding["reason"])
                if finding.get("direction_proof")
                else opposite_direction(finding["kind"], finding["reason"], *(finding[k] for k in FINDING_TEXT))
            )
        ):
            raise ModelFailure(CONFLICT)
    directions = {f["id"]: f["kind"] for f in report["findings"]}
    for grade in report["assessments"]:
        if unsafe_prose(grade, grade_reason_sources(grade, report)):
            raise ModelFailure(UNSAFE)
        kinds = {directions[i] for i in grade["finding_ids"] if i in directions}
        if checked_score(grade["score"], grade["reason"], kinds, grade["dimension"]) != (
            grade["score"],
            grade["reason"],
        ):
            raise ModelFailure("评分理由与分值不一致，未发布本次报告")
    check_verdict_prose(report.get("verdict"), report.get("verdict_source_projection", {}))
    from .placement_proof import check_public_placements
    check_public_placements(report)
