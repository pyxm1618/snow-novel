"""Reject explicit contract violations without inferring literary merit from wording."""

import re

from .intent import (
    BOUNDARY,
    CONDITION,
    QUOTED,
    REPORTED,
    STANCE,
    action_prefix,
    advice,
    assertions,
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
SUBSTITUTE = r"(?:代替|替代|替换|换掉|取代|置换)"
REPLACEMENT = re.compile(
    r"(?:改[为成作]|(?:改写|重写|换|替换)(?:原句)?[为成作]|写成|写作如下|这样[写改]|"
    r"(?:补上?|补写|加上?|新增|添加|插入|追加)(?:一|这)(?:句|段)|"
    r"续写|代写|替写|示范正文|(?:替代句|替换句|示范句|示例句|改后原句)(?:是|为)?|"
    r"(?:改写|替换|续写|重写)(?:示例|示范|版本|句|后)?|参考改稿)"
    rf"{INTRO}(?:[-—]+)?[:“‘「『\"'`]|"
    rf"(?:用|以|拿){INTRO}(?:来|直接)?{SUBSTITUTE}[^,。!?;:“]{{1,32}}[:“]|"
    rf"(?:用|以|拿){INTRO}:?“”(?:来|直接)?{SUBSTITUTE}(?:“”|原句|原文|这句|此处|这段)"
)
INSERTION = re.compile(
    r"改用|直接用|换[为成作]|改写|重写|直接写|替换|[加放补插接][入在到上进]|"
    r"(?:这样|如下)(?:处理|落笔|收尾)"
)
# A quotation consumes its own punctuation. A colon outside it can instead
# introduce a complete unquoted sentence.
PASSAGE = re.compile(
    QUOTED.pattern + r'|[:：][\r\n]*(?P<bare>[^:：。!?！？“‘「『"\r\n]+[。!?！？])'
)
METRIC = re.compile(
    r"稿费|稿酬|收入|收益|[日月年]入|推荐量|订阅量?|留存率|流失率|追读率?|阅读转化率"
)
PROMISE = re.compile(r"保证|一定|必[然定能]|肯定|将|会|确保|承诺|至少|就能|保底")
OUTCOME = re.compile(
    r"翻(?:一|两|几|\d+)?[倍番]|增长|增加|提升|提高|下降|减少|(?:\d+|[一二三四五六七八九十两百千万亿]+)[万千百亿]?(?:元|块|倍|%)"
)
UNCERTAIN = re.compile(
    r"不能|无法|不保证|不一定|并非|没有证据|未必|是否|难以|不可|不承诺|不代表|并不|不可能|不会"
)


def insertion_requested(lead):
    """Find the governing instruction, keeping a reported or hypothetical use separate."""
    sentence = BOUNDARY.split(QUOTED.sub("“”", lead).rstrip(":。\r\n"))[-1]
    clause = sentence.rsplit(",", 1)[-1]
    if REPORTED.match(sentence) or REPORTED.match(clause) or CONDITION.match(clause):
        return False
    verb = REPLACEMENT.search(clause + "“”") or INSERTION.search(clause)
    if not verb and clause.endswith("写"):
        # The object is the whole following sentence. The editor may qualify
        # the writing instruction without changing its object.
        verb = STANCE.search(clause)
    return bool(verb and action_prefix(clause[: verb.start()])[1])


def unsafe_statement(text, sources):
    """Exclude only verbatim bound sentences before checking explicit offers."""
    pieces = []
    start = 0
    for passage in PASSAGE.finditer(text):
        words = passage["bare"] or passage[0][1:-1]
        if not words.endswith(("。", "!", "?", "！", "？", "…", ".")):
            continue
        if any(words in source for source in sources):
            # Keep the object of a replacement visible to the grammar. Its
            # genuine source cannot vouch for the other, newly offered text.
            pieces.append(text[start : passage.start()].rstrip(":： \r\n") + "原句")
            start = passage.end()
            continue
        tail = text[passage.end() :].lstrip(" ")
        if not passage["bare"] and tail and tail[0] not in "。!！;,；，\r\n":
            continue
        if insertion_requested(compact(text[: passage.start()])):
            return True
    pieces.append(text[start:])
    return offers_prose_or_predicts_results(compact("".join(pieces)))


def offers_prose_or_predicts_results(text):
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
            if (
                not sentence.endswith("?")
                and METRIC.search(clause)
                and OUTCOME.search(clause)
                and not UNCERTAIN.search(clause)
                and (PROMISE.search(clause) or re.search(r"\d+%", clause))
            ):
                return True
            if CONDITION.match(clause):
                continue
            for match in REPLACEMENT.finditer(clause):
                _, affirmative = action_prefix(clause[: match.start()])
                if affirmative:
                    return True
    return False


def unsafe_prose(value, sources=()):
    """Check model prose, never the author's literal evidence or its saved context."""
    if isinstance(value, str):
        return unsafe_statement(value, sources)
    if isinstance(value, list):
        return any(unsafe_prose(v, sources) for v in value)
    if isinstance(value, dict):
        return any(
            unsafe_prose(v, sources) for k, v in value.items() if k not in {"quote", "context"}
        )
    return False


NO_SCORE = re.compile(
    r"(?<!并非)(?<!不是)(?:无法|不能|不可|不宜|不予|不再|不做|暂不|未能|不)(?:进行|作出)?"
    r"(?:评分|打分|给分|计分|定分|给出分数)|(?:评分|分数|分值)(?:应|暂时|暂)?(?:留空|空缺)|"
    r"^(?:本项|该项|此项|本维度|该维度|此维度|本次|当前|现有)?"
    r"(?:不适用|缺证|(?:证据|依据|材料)不足|(?:缺少|缺乏|没有|无)(?:足够的?)?(?:评分)?(?:证据|依据))$"
)
SCORE_UNIT = re.compile(
    r"(?<![\d.零〇一二两三四五六七八九十])(?P<number>10|[0-9零〇一二两三四五六七八九十])(?:分(?:/10分?)?|/10分?)"
    r"(?=$|[()，,.]|而非|而不是|是|因为|(?:才|更|较|比较|最)?合适)"
)
SCORE_ITEM = re.compile(r"[本此该这](?:一|个)?(?:项|维度|标准|部分|条)|现稿|本版")
OTHER_SCORE = re.compile(
    r"(?:另[一个]*|其他|上[一个]*|前[一个]*|第[一二三四五六七八九十\d]+)(?:项|维度|标准|稿|版)|旧稿|旧版|原分"
)
SCORE_ACT = re.compile(r"评分|打分|得分|给分|分值|分数|定分|评定|给|打|得|评|定为|只值|只有")
SCORE_SPEAKER = re.compile(
    r"(?:我们?|本次|这次|现在|目前|最[多终后]|至多|只能|仅有|建议|暂时|仍|只|仅|应|会|决定|认为|总共)"
)
NOT_A_TOTAL = re.compile(
    r"扣|加分|减分|满分|贡献|相差|还差|上升|下降|并非|没有|不(?:会|能|该|应|可|是|给|打|评)|未给"
)
MISSING_BASIS = re.compile(
    r"(?:不具备|未具备|不满足|未满足|没有|缺乏|缺少|尚无|不足以)"
    r".*?(?:评分|给分|打分|定分|判分|计分).*?(?:条件|要求|材料|依据|基础|证据)"
)


def stated_score(clause):
    """Find the unit first. Intervening modifiers do not change its owner."""
    unit = SCORE_UNIT.search(clause)
    if not unit:
        return None
    prefix = clause[: unit.start()]
    if OTHER_SCORE.search(prefix) or NOT_A_TOTAL.search(prefix):
        return None
    if prefix and not SCORE_ITEM.search(prefix):
        # Do not attach a different named dimension to this score, including
        # a direct object between 给 and a second verb (给人物动机打…).
        if not (SCORE_ACT.match(prefix) or SCORE_SPEAKER.match(prefix)):
            return None
        act = SCORE_ACT.search(prefix)
        if act and act[0] == "给" and prefix[act.end() :] not in {"", "出", "到", "得到", "了"}:
            return None
        if not act and not prefix.startswith(("最多", "至多", "只能", "仅有")):
            return None
    number = unit["number"].replace("两", "二").replace("零", "〇")
    return int(number) if number.isdecimal() else "〇一二三四五六七八九十".index(number)


def declines_score(clause):
    if OTHER_SCORE.search(clause) or re.search(r"并非|不是说|不代表|并不意味着", clause):
        return False
    return NO_SCORE.search(clause) or MISSING_BASIS.search(clause)


def checked_score(score, reason, kinds, dimension=""):
    if score is not None and len(kinds) == 1 and opposite_direction(next(iter(kinds)), reason):
        return None, "评分理由与所依据意见的取舍方向相反，已暂停该项评分"
    # Resolve an explicitly named dimension before masking quoted text. The
    # grammar accepts only the current item or an unqualified direct score.
    text = compact(reason)
    if dimension:
        name = compact(dimension)
        text = text.replace(f"“{name}”", "本项").replace(name, "本项")
    clauses = list(assertions(re.sub(r"(?<=分):(?=[0-9零〇一二两三四五六七八九十])", "", text)))
    for clause in clauses:
        if (value := stated_score(clause)) is not None and value != score:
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
        "assessments",
        "verdict",
        "changes",
        "simulation",
    ):
        if unsafe_prose(report.get(key)):
            raise ModelFailure(UNSAFE)
    front = {entry["id"]: entry for entry in report.get("front", [])}
    for finding in report["findings"]:
        sources = [e["quote"] for e in finding["evidence"] + finding["counter"]]
        if unsafe_prose(finding, sources) or unsafe_prose(front.get(finding["id"]), sources):
            raise ModelFailure(UNSAFE)
        if finding["status"] == "verified" and opposite_direction(
            finding["kind"], finding["reason"], *(finding[k] for k in FINDING_TEXT)
        ):
            raise ModelFailure(CONFLICT)
    directions = {f["id"]: f["kind"] for f in report["findings"]}
    for grade in report["assessments"]:
        kinds = {directions[i] for i in grade["finding_ids"] if i in directions}
        if checked_score(grade["score"], grade["reason"], kinds, grade["dimension"]) != (
            grade["score"],
            grade["reason"],
        ):
            raise ModelFailure("评分理由与分值不一致，未发布本次报告")
