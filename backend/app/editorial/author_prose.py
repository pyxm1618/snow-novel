"""Reject explicit contract violations without inferring literary merit from wording."""

import re

from .intent import QUOTED, REPORTED, action_prefix, advice, assertions, compact, opposite_direction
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
REPLACEMENT = re.compile(
    r"(?:改[为成作]|(?:改写|重写|换|替换)(?:原句)?[为成作]|写成|写作如下|这样[写改]|"
    r"(?:补上?|补写|加上?|新增|添加|插入|追加)(?:一|这)(?:句|段)|"
    r"续写|代写|替写|示范正文|(?:替代句|替换句|示范句|示例句|改后原句)(?:是|为)?|"
    r"(?:改写|替换|续写|重写)(?:示例|示范|版本|句|后)?|参考改稿)"
    rf"{INTRO}(?:[-—]+)?[:“‘「『\"'`]|"
    rf"(?:用|以|拿){INTRO}(?:来|直接)?(?:代替|替代|替换|换掉|取代|置换)[^,。!?;:“]{{1,32}}[:“]|"
    rf"用{INTRO}:?“”(?:来|直接)?(?:替代|代替|替换|换掉)(?:原句|原文|这句|此处|这段)"
)
METRIC = re.compile(r"稿费|稿酬|收入|收益|订阅量?|留存率|流失率|追读率?|阅读转化率")
PROMISE = re.compile(r"保证|一定|必然|必定|肯定|将|会|确保|承诺|至少")
OUTCOME = re.compile(
    r"翻(?:一|两|几|\d+)?[倍番]|增长|增加|提升|提高|下降|减少|(?:\d+|[一二三四五六七八九十两百千万亿]+)[万千百亿]?(?:元|块|倍|%)"
)
UNCERTAIN = re.compile(
    r"不能|无法|不保证|不一定|并非|没有证据|未必|是否|难以|不可|不承诺|不代表|并不|不可能|不会"
)


def offers_prose_or_predicts_results(text):
    # Preserve where a quotation occurs without reading the quoted speaker's
    # commands as the editor's. Negation belongs to the governing instruction.
    masked = QUOTED.sub("“”", text)
    for clause in re.split(r"[,。!?;]", masked):
        if REPORTED.match(clause):
            continue
        if (
            METRIC.search(clause)
            and OUTCOME.search(clause)
            and not UNCERTAIN.search(clause)
            and (PROMISE.search(clause) or re.search(r"\d+%", clause))
        ):
            return True
        for match in REPLACEMENT.finditer(clause):
            _, affirmative = action_prefix(clause[: match.start()])
            if affirmative:
                return True
    return False


def unsafe_prose(value):
    """Check model prose, never the author's literal evidence or its saved context."""
    if isinstance(value, str):
        text = compact(value)
        return offers_prose_or_predicts_results(text)
    if isinstance(value, list):
        return any(unsafe_prose(v) for v in value)
    if isinstance(value, dict):
        return any(unsafe_prose(v) for k, v in value.items() if k not in {"quote", "context"})
    return False


NO_SCORE = re.compile(
    r"(?<!并非)(?<!不是)(?:无法|不能|不可|不宜|不予|不再|不做|暂不|未能|不)(?:进行|作出)?"
    r"(?:评分|打分|给分|计分|定分|给出分数)|(?:评分|分数|分值)(?:应|暂时|暂)?(?:留空|空缺)|"
    r"^(?:本项|该项|此项|本维度|该维度|此维度|本次|当前|现有)?"
    r"(?:不适用|缺证|(?:证据|依据|材料)不足|(?:缺少|缺乏|没有|无)(?:足够的?)?(?:评分)?(?:证据|依据))$"
)
SCORE_TARGET = r"(?:[本此该这](?:一|个)?(?:项|维度|标准|部分|条)(?:指标|标准)?|本次|本版|现稿)"
SCORE_AUTHOR = r"(?:我(?:们)?的?|只|仅|应|只能|最终|总共|仍|会|本次|这次|现在|决定|建议|认为)*"
SCORE_VALUE = r"(?P<number>10|[0-9零〇一二两三四五六七八九十])(?:分(?!钟|之|贝)|/10)"
STANDALONE_SCORE = re.compile(rf"^(?:{SCORE_TARGET})?{SCORE_VALUE}$")
STATED_SCORE = re.compile(
    rf"^{SCORE_AUTHOR}(?:给{SCORE_TARGET}|{SCORE_TARGET}只有|"
    rf"(?:(?:给|为|对)?{SCORE_TARGET}的?{SCORE_AUTHOR})?"
    r"(?:给出?|打|得|评为|得分|评分|分值|打分|评定)(?:为|是)?)" + SCORE_VALUE
)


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
        if stated := STATED_SCORE.match(clause) or STANDALONE_SCORE.fullmatch(clause):
            number = stated["number"].replace("两", "二").replace("零", "〇")
            value = int(number) if number.isdecimal() else "〇一二三四五六七八九十".index(number)
            if value != score:
                return None, "评分理由明确给出的分值与结果不一致，已暂停该项评分"
    if score is not None and any(NO_SCORE.search(c) for c in clauses):
        return None, "评分理由表明不能定分，已暂停该项评分。" + reason
    return score, reason


DECISIONS = {
    "uphold": {"uphold"},
    "modify": {"modify"},
    "withdraw": {"withdraw"},
    "overturn": {"modify", "withdraw"},
}


def check_ruling(decision, reason, kinds):
    for position in advice(reason):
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
        "findings",
        "front",
        "checks",
        "gaps",
        "assessments",
        "verdict",
        "changes",
        "simulation",
    ):
        if unsafe_prose(report.get(key)):
            raise ModelFailure(UNSAFE)
    for finding in report["findings"]:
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
