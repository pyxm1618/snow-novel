"""Resolve local actor spans at their source before grouping people across chapters."""

import re

# These are cues for candidate spans, never a dictionary of characters from a manuscript.
NAME = r"[\u3400-\u9fff·]{2,4}?"
LEAD = r"(?:^|[，,；。！？：:、“”\s])(?:后来|原来|当时|其实|此时|于是|随后|直到|那天|当天|只见|却见|据说|据传|传言|传闻)?"
VISIBILITY = r"当众|公开|私下|暗中|表面上"
TRANSITION = r"仍然|开始|转而|不再|终于|依旧|仍|却|又"
IDENTITY = r"本名|又名|原名|别名|绰号|化名|就是"
MODIFIER = re.compile(
    r"曾|又|已|才|也|仍|却|还|终于|从未|没有|不再|并不|并未|不曾|未曾|不|没|未|亲自|亲耳|亲眼|当面|忽然|故意|悄悄"
)
PERSON = re.compile(
    LEAD
    + rf"(?P<name>{NAME})(?=(?:(?P<access>(?:{TRANSITION})?(?:{VISIBILITY}))(?!(?:{IDENTITY})))?(?:{MODIFIER.pattern})*+"
    r"(?:猜想|猜测|推测|决定|定计|下令|拍板|负责|执行|出手|选择|提出|拒绝|答应|喊|说|宣布|告诉|听|看见|看到|目睹|瞥见|看着|相信|深信|确信|误信|误以为|知道|得知|认出|发现|问|答道|低声|递|端|接过|拉住|跑|走|站|坐|转身|回到|写信|读|收到|收信|撒谎|谎称|骗称|声称|假称|宣称|自称|以为|信任|怀疑|提防|欺骗|摇头|点头|解释|回忆|想起|对|向|把|将|从|拿|取|笑|哭|推|敲|想要|发誓|立誓|打算|望|抬|叫|"
    rf"{IDENTITY}))"
)
SKIP = re.compile(
    r"^(?:前|上)一?(?:章|回)(?:中|里|末)?所?$"
    r"|^(?:他|她|我|你|谁|有人|大家|众人|他们|这里|如今|那时|第二|第[一二三四五六七八九十]+|这时|那天|今日|昨日|不会|没有|不是|然而|可是|如果|只要|原来|其实|[一二三四五六七八九十]+天)"
)
RELATION = re.compile(
    LEAD
    + rf"({NAME})(?:对|向)?(?:{TRANSITION})?({VISIBILITY})?(?:{TRANSITION})?(信任|相信|怀疑|提防|戒备|背叛|喜欢|爱慕|讨厌|保护|依赖|畏惧|追随|欺骗|原谅|憎恨|疏远)({NAME})(?=[，。！？；的\s]|$)"
)


def plausible_actor(label):
    # Adverbs are modifiers of a verb. A plural marker belongs to a
    # collective even if the weak name match also absorbed a movement verb.
    return not (
        MODIFIER.fullmatch(label) or re.fullmatch(VISIBILITY, label) or label.endswith("们")
    )


def actor_span(match):
    """Only a relation at this exact occurrence can refine the generic actor cue."""
    text = match.string
    relation = RELATION.match(text, match.start())
    name = match["name"]
    if relation and relation.start(1) == match.start("name"):
        name = relation[1]
    elif (
        text.startswith("向", match.end("name"))
        and len(name) >= 3
        and (name[-1] in "扑冲奔" or name[-2] == "们")
    ):
        # A direction verb belongs to the action, not to the preceding subject.
        name = name[:-1]
    return name if plausible_actor(name) else None


def recheck_local_actor(row):
    """Replay only positively identified mis-splits, leaving immutable evidence untouched."""
    if row["source"] != "local" or (
        row["kind"] not in {"person", "knowledge"} and not row.get("people")
    ):
        return row
    text = row["evidence"][0]["quote"]
    corrections = {}
    for match in PERSON.finditer(text):
        raw = match["name"]
        actual = actor_span(match)
        if match["access"]:
            # An older match could include the modifier preceding this verb.
            corrections.setdefault(raw + match["access"], actual)
        # A separate valid occurrence of the complete name takes priority.
        if actual == raw or raw not in corrections:
            corrections[raw] = actual
    if not any(label != value for label, value in corrections.items()):
        return row
    if row["kind"] == "person":
        name = corrections.get(row["name"], row["name"])
        return dict(row, name=name) if name else None
    if row["kind"] == "knowledge" and row["subject"] in corrections:
        subject = corrections[row["subject"]]
        if not subject:
            return None
        title = row["name"].replace(row["subject"], subject, 1)
        return dict(row, subject=subject, name=title)
    if row.get("people"):
        people = [corrections.get(n, n) for n in row["people"]]
        row = dict(row, people=list(dict.fromkeys(n for n in people if n)))
        for key in ("decider", "executor"):
            if row.get(key) in corrections:
                row[key] = corrections[row[key]] or ""
    return row
