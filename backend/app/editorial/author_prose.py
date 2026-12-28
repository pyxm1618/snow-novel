"""Reject explicit contract violations without inferring literary merit from wording."""

import re

from .intent import advice, assertions, compact, opposite_direction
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
REPLACEMENT = re.compile(
    r"(?:改[为成]|(?:改写|重写|换|替换)(?:原句)?[为成]|写成|写作如下|这样[写改]|"
    r"(?:补上?|补写|加上?|新增|添加|插入|追加)(?:一|这)(?:句|段)|"
    r"续写|代写|替写|示范正文|(?:替代句|替换句|示范句|示例句|改后原句)(?:是|为)?|(?:改写|替换|续写|重写)(?:示例|示范|版本|句|后)?|参考改稿)"
    r"(?:如下|这样|这(?:一句|一段))?[:“‘「『\"'`]|"
    r'用[“「『"][^”」』"]+[”」』"](?:来|直接)?(?:替代|代替|替换|换掉)(?:原句|原文|这句|此处|这段)|'
    r"(?:留存率|流失率|追读率|阅读转化率)\D{0,5}\d+%"
)


def unsafe_prose(value):
    """Check model prose, never the author's literal evidence or its saved context."""
    if isinstance(value, str):
        return bool(REPLACEMENT.search(compact(value)))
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
STATED_SCORE = re.compile(
    r"^(?:本项|该项|此项|本维度|该维度|此维度)?(?:只|仅|应|只能)?"
    r"(?:给出?|打|得|评为|得分[为是:]?|评分[为是:]?|分值[为是:]?)"
    r"(10|[1-9一二三四五六七八九十])分"
)


def checked_score(score, reason, kinds):
    if score is not None and len(kinds) == 1 and opposite_direction(next(iter(kinds)), reason):
        return None, "评分理由与所依据意见的取舍方向相反，已暂停该项评分"
    clauses = list(assertions(reason))
    for clause in clauses:
        if stated := STATED_SCORE.match(clause):
            number = stated[1]
            value = int(number) if number.isdecimal() else "〇一二三四五六七八九十".index(number)
            if value != score:
                return None, "评分理由明确给出的分值与结果不一致，已暂停该项评分"
    if score is not None and any(NO_SCORE.search(c) for c in clauses):
        return None, "评分理由表明不能定分，已暂停该项评分。" + reason
    return score, reason


def check_ruling(decision, reason, kinds):
    for position in advice(reason):
        if position.action not in {"uphold", "withdraw", "modify"}:
            continue
        if position.affirmative != (decision == position.action) and decision in {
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
        if checked_score(grade["score"], grade["reason"], kinds) != (
            grade["score"],
            grade["reason"],
        ):
            raise ModelFailure("评分理由与分值不一致，未发布本次报告")
