"""Compare explicit editorial actions, independent of the model's approval flag."""

import re
from typing import NamedTuple
from unicodedata import normalize


class Advice(NamedTuple):
    action: str
    affirmative: bool
    target: str


SPACE = re.compile(r"[^\S\r\n]|[\u200b-\u200d\ufeff]")
QUOTED = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"]*"')
BOUNDARY = re.compile(
    r"[。!;\r\n]|(?<=\?)|(?<!不)但是?|然而|不过|可是|(?=而我|我的(?:意见|建议|结论))"
)
ALTERNATE = re.compile(r"^(?:另一种|换一种|也有人|有人认为)")
CONDITION = re.compile(r"^(?:若|如果|假如|假设|一旦|倘|要是|只要|为了)")
MAIN_CLAUSE = re.compile(r"[,、:]|(?=(?:就|那么)(?:应|必须|务必|建议|不宜|请))")
REPORTED = re.compile(
    r"^(?:另一位|另一名|部分|有位|某位)?(?:他|她|角色|人物|主角|读者|作者|老师|旁白|叙述者|编者按|剧中人|对方|原文|台词)"
    r"(?:们|的|曾|也|会|都|却|本人|明确|强烈|提出|这样|如此|这么)*(?:意见|主张|建议|要求|决定|认为|说|写|想|希望|坚持|喊|问)"
)
CONSEQUENCE = re.compile(
    r"(?:就|将|可能|反而|只|则|也|便)?会(?:让|使|削弱|破坏|失去|丢失|损失|影响|失掉|少|抹去|导致|冲淡|打断|打破|错过|减弱)|(?:就|反而|便|则)(?:失去|缺少|没法|无法|不再|不完整)"
)
ORIGINAL = r"(?:(?:原[来先]?|此前|之前|先前)的?(?:判断|判定|判|意见|结论|裁定)|初判)"
RULING_VERBS = {
    "uphold": r"维持|保留|沿用|支持|认可",
    "overturn": r"推翻|否定",
    "withdraw": r"撤[回销]|收回",
    "modify": r"改正|修改|修正",
}
FRONTED = re.compile(rf"({ORIGINAL})(.*?)({'|'.join(RULING_VERBS.values())})(?=$|了|才)")
ELLIPTICAL = re.compile(
    rf"(?P<withdraw>{RULING_VERBS['withdraw']})$|(?P<overturn>推翻)$|(?P<uphold>维持)$"
)
RULING_SPEAKER = re.compile(r"(?:据此|因此|故)?(?:我们?)?(?:现在?)?")
ACTION = re.compile(
    "|".join(rf"(?P<{name}>(?:{verbs}){ORIGINAL})" for name, verbs in RULING_VERBS.items())
    + r"|(?P<unchanged>原判不变)|(?P<revised>改判)"
    r"|(?P<remove>删[掉除去减]?|去[除掉]|拿掉|移除|舍弃|砍[掉去]?|剔除|抹掉)"
    r"|(?P<keep>保留|留下来?|留住|留着|留用|留(?=$|这|此|它|原句))"
    r"|(?P<review>重看|再看|复核|检查|重新审视|重审|推敲|修改|调整|改动)"
)
# Read operators from the action backwards. Stop at a noun instead of
# counting negative characters anywhere in the entire preceding sentence.
OPERATOR = re.compile(
    r"(?:(?P<negative>反对|拒绝|并非|不是|没有理由|没有|没必要|不足以|不能据此|无法|无需|无须|毫无|不|别|勿|莫|未必)|"
    r"不妨|建议|考虑|主张|认为|应该|应当|必须|需要|希望|提议|赞成|同意|赞同|值得|可以|坚持|支持|决定|"
    r"继续|作出|任何|重新|原样|再作|直接|全部|整个|还是|完全|实在|特别|予以|被|仍然|仍|"
    r"应|太|再|就|先|也|能|想|要|会|该|得|宜|愿|用|必|可|去|作|一概)$"
)
STANCE = re.compile(
    r"建议|意见|主张|认为|应当?|请|必须|最好|需要|希望|提议|值得|赞成|倾向|不妨|结论|裁定|裁决|决定|务必|可以"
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


def statements(masked):
    """Finish a speaker's turn before evaluating a new paragraph or contrast."""
    for sentence in BOUNDARY.split(masked):
        if sentence and not (
            sentence.endswith("?") or ALTERNATE.match(sentence) or REPORTED.match(sentence)
        ):
            yield sentence


def assertion_groups(text, literals=None, *, recommendations=False):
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
    for sentence in statements(prose):
        if CONDITION.match(sentence):
            # A hypothetical score is not the grade for the present text.
            # An editor can still issue an actual recommendation after "if".
            if not recommendations:
                continue
            parts = MAIN_CLAUSE.split(sentence, maxsplit=1)
            if len(parts) < 2:
                continue
            sentence = parts[1]
        clauses = re.split(r"[,、:]", sentence)
        group = []
        for index, clause in enumerate(clauses):
            if (
                recommendations
                and index + 1 < len(clauses)
                and CONSEQUENCE.search(clauses[index + 1])
                and not STANCE.search(clause)
            ):
                continue
            if (
                clause
                and not CONDITION.match(clause)
                and not ALTERNATE.match(clause)
                and not REPORTED.match(clause)
            ):
                group.append(clause)
        yield group


def assertions(text, literals=None, *, recommendations=False):
    for group in assertion_groups(text, literals, recommendations=recommendations):
        yield from group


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


def action_prefix(before):
    # In 把/将 constructions a negation may precede or follow the object.
    parts = re.split("[把将]", before, maxsplit=1)
    subject, affirmative = operators(parts[-1])
    if len(parts) == 2:
        _, leading = operators(parts[0])
        affirmative = leading == affirmative
    return subject, affirmative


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


def verb_first(match):
    # Move only the argument, never a different object or a condition between
    # it and the verb. The same negation logic then applies in either order.
    original, prefix, action = match.groups()
    if operators(prefix)[0]:
        return match[0]
    return prefix + action + original


def advice(text, literals=None, *, ruling=False):
    if literals is None:
        literals = {}
    for clause in assertions(text, literals, recommendations=True):
        if "是否" in clause or "要不要" in clause:
            continue
        clause = FRONTED.sub(verb_first, clause)
        # An objectless decision in the ruling field refers to the appealed
        # decision. An explicit other subject takes precedence.
        if ruling and (verb := ELLIPTICAL.search(clause)):
            speaker, affirmative = operators(clause[: verb.start()])
            if RULING_SPEAKER.fullmatch(speaker):
                yield Advice(verb.lastgroup, affirmative, "")
                continue
        verbs = list(ACTION.finditer(clause))
        for index, verb in enumerate(verbs):
            start = verbs[index - 1].end() if index else 0
            before = clause[start : verb.start()]
            end = verbs[index + 1].start() if index + 1 < len(verbs) else len(clause)
            after = clause[verb.end() : end]
            if CONSEQUENCE.search(after) and not STANCE.search(before):
                continue
            # In a proposal the perfective particle can mark the requested
            # result. In a narrative, a completed action is still just evidence.
            if (
                verb.lastgroup == "remove"
                and after == "了"
                and (STANCE.search(before) or before.startswith(("把", "将")))
            ):
                after = ""
            if after.startswith(("了", "过", "时", "后", "会", "将会", "的话", "可能")):
                continue
            if after.startswith(("的证据", "的理由", "的说法", "的要求", "尚无依据")):
                continue
            subject, affirmative = action_prefix(before)
            # A bare description of a character's action is not an instruction.
            if (
                not index
                and before
                and not (
                    STANCE.search(before)
                    or not affirmative
                    or CURRENT.search(before)
                    or before.startswith(
                        (
                            "把",
                            "将",
                            "直接",
                            "同时",
                            "但",
                            "而",
                            "去",
                            "要",
                            "全",
                            "整",
                            "就",
                            "可",
                            "本次",
                            "本轮",
                            "此次",
                            "据此",
                            "最终",
                            "我",
                        )
                    )
                )
            ):
                continue
            target = target_of(subject, after)
            # Treat a quoted object and its unquoted name as the same target.
            # Restore literal words only after interpreting the editor's verbs.
            if "〈" in target:
                target = re.sub(r"(?<=〉)我们?$", "", target)
                for word, index in literals.items():
                    target = target.replace(f"〈{index}〉", word)
            action = {"unchanged": "uphold", "revised": "modify"}.get(
                verb.lastgroup, verb.lastgroup
            )
            yield Advice(action, affirmative, target)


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
