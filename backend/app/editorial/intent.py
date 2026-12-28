"""Compare explicit editorial actions, independent of the model's approval flag."""

import re
from typing import NamedTuple
from unicodedata import normalize


class Advice(NamedTuple):
    action: str
    affirmative: bool
    target: str


SPACE = re.compile(r"[\s\u200b-\u200d\ufeff]+")
QUOTED = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"]*"')
ALTERNATE = re.compile(r"^(?:若|如果|假如|假设|一旦|倘|要是|另一种|换一种|也有人|有人认为)")
REPORTED = re.compile(
    r"^(?:另一位|另一名|部分|有位|某位)?(?:他|她|角色|人物|主角|读者|作者|老师|旁白|叙述者|编者按|剧中人|对方|原文|台词)"
    r"(?:们|的|曾|也|会|都|却|本人|明确|强烈|提出)*(?:意见|主张|建议|要求|决定|认为|说|写|想|希望|坚持|喊|问)"
)
CONSEQUENCE = re.compile(
    r"(?:就|将|可能|反而|只|则|也|便)?会(?:让|使|削弱|破坏|失去|丢失|损失|影响|失掉|少|抹去|导致|冲淡|打断|打破|错过|减弱)|(?:就|反而|便|则)(?:失去|缺少|没法|无法|不再|不完整)"
)
ACTION = re.compile(
    r"(?P<remove>删[掉除去减]?|去掉|拿掉|移除|舍弃|砍掉|剔除|抹掉)"
    r"|(?P<keep>保留|留下来?|留住|留着|留用|留(?=$|这|此|它|原句))"
    r"|(?P<review>重看|再看|复核|检查|重新审视|重审|推敲|修改|调整|改动)"
    r"|(?P<uphold>维持原(?:判|意见|结论)|原判不变)"
    r"|(?P<withdraw>撤[回销]原(?:判|意见|结论))|(?P<modify>改判)"
)
# Read operators from the action backwards. Stop at a noun instead of
# counting negative characters anywhere in the entire preceding sentence.
OPERATOR = re.compile(
    r"(?:(?P<negative>反对|拒绝|并非|不是|没有|没必要|无需|无须|毫无|不|别|勿|莫|未必)|"
    r"不妨|建议|考虑|主张|认为|应该|应当|必须|需要|希望|提议|赞成|值得|可以|坚持|"
    r"继续|作出|任何|重新|原样|再作|直接|全部|整个|还是|完全|实在|特别|"
    r"应|太|再|就|先|也|能|想|要|会|该|得|宜|愿|用|必|可|去|作|一概)$"
)
STANCE = re.compile(
    r"建议|意见|主张|认为|应当?|请|必须|最好|需要|希望|提议|值得|赞成|倾向|不妨|结论|裁定|务必|可以"
)
CURRENT = re.compile(
    r"(?:[这那本此该](?:一|个)?(?:段落?|句|处|笔|节|部分)|这里|原句|全文|全段|整段|整句|它)"
)
PROHIBITION_LEAD = re.compile(
    rf"(?:{CURRENT.pattern}|请|千万|一定|绝对|最好|还是|建议|务必|切|先)$"
)
MODIFIER = re.compile(
    r"^(?:但|而是|却|同时|直接|就|先|再|请|把|将)+|"
    r"(?:还是|应该|应当|应|建议|整个|全部|直接|完全|值得|就|也|要|得|原样|而|但|必须|不必)+$"
)


def compact(text):
    return SPACE.sub("", normalize("NFKC", text))


def assertions(text, literals=None):
    """Preserve the scope of a speaker or condition across colons and commas."""
    # Mask punctuation and verbs inside literal quotations while keeping
    # distinct quoted objects distinguishable for 'retain A but remove B'.
    if literals is None:
        literals = {}

    def quoted(match):
        word = match[0][1:-1]
        # Quoting the editor's own recommendation does not make it dialogue.
        lead = match.string[: match.start()]
        if re.search(r"我(?:们)?(?:的)?(?:建议|主张|意见|结论)(?:是|为)?:?$", lead):
            return word
        return f"〈{literals.setdefault(word, len(literals))}〉"

    prose = QUOTED.sub(quoted, compact(text))
    for sentence in re.split(r"[。!;]|(?<=\?)|(?=但我|不过我|而我|我的(?:意见|建议|结论))", prose):
        if sentence.endswith("?") or ALTERNATE.match(sentence) or REPORTED.match(sentence):
            continue
        clauses = re.split(r"[,、:]", sentence)
        for index, clause in enumerate(clauses):
            if (
                index + 1 < len(clauses)
                and CONSEQUENCE.search(clauses[index + 1])
                and not STANCE.search(clause)
            ):
                continue
            if clause and not ALTERNATE.match(clause) and not REPORTED.match(clause):
                yield clause


def operators(prefix):
    affirmative = True
    while match := OPERATOR.search(prefix):
        left = prefix[: match.start()]
        if match[0] in {"别", "勿", "莫"} and left and not PROHIBITION_LEAD.search(left):
            # A prohibition needs its own subject or instruction boundary.
            # A nominal ending such as 告别 must stay attached to its noun.
            break
        if match["negative"]:
            affirmative = not affirmative
        prefix = left
    return prefix, affirmative


def target_of(before, after):
    if after and not after.startswith(("的必要", "的价值", "的理由", "才", "为好")):
        # Post-verbal objects are not a source of negation or modality.
        target = after
    else:
        target = before
        if STANCE.search(target) or target in {"我", "我们", "请"}:
            return ""
    target = MODIFIER.sub("", target)
    return "" if CURRENT.search(target) else target


def advice(text, literals=None):
    for clause in assertions(text, literals):
        if "是否" in clause or "要不要" in clause:
            continue
        verbs = list(ACTION.finditer(clause))
        for index, verb in enumerate(verbs):
            start = verbs[index - 1].end() if index else 0
            before = clause[start : verb.start()]
            end = verbs[index + 1].start() if index + 1 < len(verbs) else len(clause)
            after = clause[verb.end() : end]
            if CONSEQUENCE.search(after) and not STANCE.search(before):
                continue
            if after.startswith(("了", "过", "时", "后", "会", "将会", "的话", "可能")):
                continue
            # In 把/将 constructions a negation can precede the object
            # or follow it. Keep the object's text out of both operator chains.
            parts = re.split("[把将]", before, maxsplit=1)
            subject, affirmative = operators(parts[-1])
            if len(parts) == 2:
                _, leading = operators(parts[0])
                affirmative = leading == affirmative
            # A bare description of a character's action is not an instruction.
            if (
                not index
                and before
                and not (
                    STANCE.search(before)
                    or not affirmative
                    or CURRENT.search(before)
                    or before.startswith(
                        ("把", "将", "直接", "同时", "但", "而", "去", "要", "全", "整")
                    )
                )
            ):
                continue
            yield Advice(verb.lastgroup, affirmative, target_of(subject, after))


def opposite_direction(kind, *texts):
    if kind not in {"keep", "revisit"}:
        return False
    literals = {}
    positions = [p for text in texts for p in advice(text, literals)]
    if kind == "revisit":
        return any(p.action == "review" and not p.affirmative for p in positions)
    # Retaining one detail and removing another can be a single coherent
    # recommendation. Never share this allowance across different findings.
    kept = {p.target for p in positions if p.action == "keep" and p.affirmative and p.target}
    for p in positions:
        if (p.action, p.affirmative) not in {("keep", False), ("remove", True)}:
            continue
        if not kept or not p.target or any(t in p.target or p.target in t for t in kept):
            return True
    return False
