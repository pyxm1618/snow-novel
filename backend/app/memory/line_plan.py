"""Read a pause as an author's scoped intention, never as an event in the manuscript."""

import re

from .local import day_number

PERIOD = re.compile(
    r"第([0-9零一二三四五六七八九十百两]+)(卷|章)|(?:本|这|当前|上|下|前|后)一?[卷章]"
)
CHANGE = re.compile(
    r"(?P<resume>恢复|重启|重新启动|重新推进|继续|重开)"
    r"|(?P<pause>暂缓|搁置|暂停|留到|放到下|先不(?:展开|推进|写|提|处理))"
)
HEDGE = re.compile(r"如果|若是|是否|考虑|可能|也许|未定|暂不确定|待定|[?？]")
FUTURE = re.compile(
    r"[0-9一二三四五六七八九十两百]+[年月日天]后|卷末|章末|月底|年末|(?:等|待).{1,24}(?:再|后|时)"
)
NEGATED = re.compile(
    r"(?:并不|不再|尚未|未|没有|不必|取消|结束|停止|无须|不|不用)(?:继续|再次|再|予以)?$"
)
CONTINUATION = re.compile(
    r"^(?:此线|该线|之后|随后|然后|后来|再|先|又|将|计划|到时|接着|才|就|仍)*$"
)


def applies(period, view):
    if period[1]:
        number = day_number("第" + period[1] + "天")
        current = view.current_volume if period[2] == "卷" else len(view.chapters)
        if not number or not current:
            return None
        return number == current
    return period[0].startswith(("本", "这", "当前"))


def direction(text, change):
    if HEDGE.search(text) or FUTURE.search(text):
        return "unknown"
    negated = NEGATED.search(text[: change.start()]) or text[change.end() :].startswith(
        ("结束", "取消", "作废")
    )
    if negated:
        # Removing a pause does not prove actual progress. A cancelled
        # resumption does not itself establish a fresh decision to pause.
        return "cancel" if change.lastgroup == "pause" else "unknown"
    return change.lastgroup


def intention(sentences, title, view):
    """Latest applicable instruction for this line. An unscoped pause stays a question."""
    status, source = None, ""
    for sentence in sentences:
        if title not in sentence:
            continue
        relevant = False
        scope = None
        for clause in re.split(r"[，,]", sentence):
            if period := PERIOD.search(clause):
                scope = applies(period, view)
            text = PERIOD.sub("", clause.replace(title, "")).strip(" ：:")
            changes = list(CHANGE.finditer(text))
            # In "本卷甲暂停，乙恢复" only the period carries over. A bare
            # "随后恢复" can continue the same subject within this sentence.
            relevant = title in clause or (
                relevant
                and bool(changes)
                and (
                    CONTINUATION.fullmatch(text[: changes[0].start()]) is not None
                    or FUTURE.search(clause)
                    or NEGATED.search(text[: changes[0].start()])
                )
                and text[changes[-1].end() :] in {"", "推进", "此线", "该线"}
            )
            if not relevant or not changes or scope is False:
                continue
            change = changes[-1]
            status = (
                "unknown" if scope is None or FUTURE.search(clause) else direction(text, change)
            )
            source = sentence.strip()
    return status, source[:160]


def explicit_change(state):
    changes = list(CHANGE.finditer(state))
    if not changes:
        return None
    return direction(state, changes[-1])
