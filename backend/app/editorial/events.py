"""Conservative checks on explicit actions in the visible manuscript."""

import re

from app.memory.sources import source_index
from app.parser import ordinal

from .anchors import merge_intervals
from .author_prose import FINDING_TEXT
from .intent import ALTERNATE, CONDITION, QUOTED, REPORTED, compact

# Keep the day, era and any other qualifier. Only exchange the clock expression.
CLOCK = {
    "清晨": "早晨",
    "早上": "早晨",
    "黄昏": "傍晚",
    "晚上": "夜里",
    "夜半": "午夜",
    "午正": "正午",
    "中午十二点": "正午",
    "正午十二点": "正午",
    "子正": "午夜",
    "半夜十二点": "午夜",
    "凌晨零点": "午夜",
    "零点": "午夜",
    "拂晓": "黎明",
    "天明": "天亮",
    "前一天": "昨日",
    "前一日": "昨日",
    "昨天": "昨日",
    "当天": "当日",
    "明天": "明日",
    "今天": "今日",
    "翌日": "次日",
    "此时": "此刻",
    "当下": "此刻",
}
CLOCK_WORD = re.compile("|".join(sorted(CLOCK, key=len, reverse=True)))
DATE = r"(?:第[一二三四五六七八九十两\d]+[日天]|[一二三四五六七八九十\d]+月[初一二三四五六七八九十\d]+日?)"
DAY = rf"(?:前一日|前一天|次日|翌日|当日|当天|[昨今明前后][日天晚夜早]|{DATE})"
PERIOD = (
    r"(?:凌晨|正午|午夜|黎明|天亮|早晨|清晨|早上|中午|上午|午后|下午|傍晚|黄昏|晚上|夜里|深夜|夜半)"
)
HOUR = r"[零一二三四五六七八九十两\d]{1,3}[点时]"
CLOCK_TIME = rf"(?:{PERIOD}(?:{HOUR})?|[子丑寅卯辰巳午未申酉戌亥]时|{HOUR})"
DATED = re.compile(rf"(?:{DATE}|初[一二三四五六七八九十]|[一二三四五六七八九十\d]+日){CLOCK_TIME}?")
MOMENT = re.compile(rf"(?:{DAY})?(?:{CLOCK_TIME}|{CLOCK_WORD.pattern}|此刻|当时)|{DAY}")
CURRENT = {"此刻", "此时", "当下", "当时", "现在", "当前", "现场"}
PERIODS = {
    "上午": {"早晨"},
    "中午": {"正午"},
    "下午": {"午后"},
    "夜里": {"深夜", "午夜"},
}
DAY_NUMBER = re.compile(r"第([一二三四五六七八九十两\d]{1,12})[日天]")
CHECK_LEAD = re.compile(
    r"^(?:原文|引文|正文|核验(?:结果)?|核对(?:后)?)(?:明确)?(?:(?:可见|表明|显示|记载|写明|确认|发现|是)[:,]?|[:,])"
)
CORRECTION = re.compile(r"^(?:更正|订正|勘误|前文有误|原记录有误)[:,]")
RECORDED = re.compile(
    r"^(?:现场录像|监控(?:录像|视频|画面)?|录像|视频|摄像头)(?:清楚地?|清晰地?|明确)?"
    r"(?:拍到|拍下|记录下|显示)了?:?"
)
SPOKEN = re.compile(
    r"(?:说(?:道)?|声称|表示|转述|宣称|告诉[^，,：:。！？!?]{1,8})[，,：:]\s*[“「『‘\"]?"
)
MODIFIER = r"(?:亲自出面|亲自|亲手|当场|亲身|已经|直接|确实|悄悄|轻轻|也|就|便|已|曾|又|仍|才|却)*+"
DENIAL = r"(?:并|仍|还|一直|始终|从|根本)?(?:没有|没能|未能|没|未曾|未|不曾|从未|并未|不)"
UNCERTAIN = re.compile(
    r"[“”「」『』\"‘’？?]|如果|若是|倘若|假如|要是|也许|可能|似乎|仿佛|听说|"
    r"以为|相信|误信|误以|声称|猜测|传言|传闻|据说|回忆|梦见|说过|谎称|否认|是否|能否"
)


def story_time(label):
    return CLOCK_WORD.sub(lambda m: CLOCK[m[0]], compact(label))


def time_parts(label):
    day = re.match(DAY, label)
    if not day:
        return "", label
    number = DAY_NUMBER.fullmatch(day[0])
    date = f"第{ordinal(number[1])}日" if number else day[0]
    return date, label[day.end() :]


def time_supports(observed, claimed):
    """A narrower observation can support a broader claim, never the reverse."""
    if observed == claimed or (not observed and claimed in CURRENT):
        return True
    day, clock = time_parts(claimed)
    seen_day, seen_clock = time_parts(observed)
    if day and day != seen_day:
        return False
    if not clock or clock == seen_clock:
        return True
    # An exact hour after a daypart preserves that daypart.
    part = re.match(PERIOD, seen_clock)
    if not part:
        return False
    return clock == part[0] or part[0] in PERIODS.get(clock, ())


def dated_label(when):
    """Expand an explicit ordinal day only. Calendar dates and relative days stay distinct."""
    day = DAY_NUMBER.match(when)
    prefix = ""
    if day:
        digits = "零一二三四五六七八九"
        value = ordinal(day[1])
        forms = {day[1], str(value)}
        if 0 < value < 100:
            tens, ones = divmod(value, 10)
            lead = (digits[tens] if tens > 1 else "") + ("十" if tens else "")
            forms.add(lead + (digits[ones] if ones else ""))
        prefix = "第(?:" + "|".join(sorted(forms)) + ")[日天]"
        when = when[day.end() :]
    labels = [when] + [
        when.removesuffix(value) + key for key, value in CLOCK.items() if when.endswith(value)
    ]
    return prefix + "(?:" + "|".join(map(re.escape, labels)) + ")"


def action_pattern(fact, *, dated=False, strict=False):
    subject, verb, obj = (
        re.escape(compact(v)) for v in (fact.subject, fact.predicate, fact.object)
    )
    modifier, denial = MODIFIER, DENIAL
    if dated:
        # Across passages neither "now" nor an hour without its day identifies an event.
        when = story_time(fact.time)
        if not DATED.fullmatch(when):
            return None
        # Only normalize time labels. A clock word may also occur in a person's name.
        label = dated_label(when)
        actor = rf"(?:{label},?{subject}|{subject}{label})"
    else:
        actor = rf"{subject}(?:(?:在|于)?(?P<when>{CLOCK_WORD.pattern}|{MOMENT.pattern}))?"
    if strict or dated:
        # "曾", "又", "还没有" can describe a different occurrence or an earlier state.
        modifier = r"(?:亲自出面|亲自|亲手|当场|亲身|已经|直接|确实|悄悄|轻轻|已)*+"
        denial = r"(?:并|根本)?(?:没有|没能|未能|没|未曾|未|不曾)"
    return re.compile(
        rf"{actor}{modifier}(?:(?P<negative>{denial}){modifier})?{verb}(?:了|过|着)?{obj}"
    )


# A comma can separate narrative clauses without closing the scope of a
# speaker, a conditional or a proposed revision. Do not recover an isolated
# "fact" by dropping that governing clause, including in the editor's prose.
QUALIFIER = re.compile(
    r"若|假设|倘|一旦|只要|即使|就算|要不是|本来|原本|或许|好像|看来|大概|"
    r"认为|觉得|表示|说|宣称|转述|告诉|听闻|传来消息|猜想|怀疑|质疑|并非|不代表|"
    r"计划|打算|梦中|假定|设想|建议|试想|改成|改为|改作|不妨|不如|读作|可以理解为|"
    r"另一种|旧稿|原稿中|初稿|前一版|旧版|原先的判断"
)
SHIFT = re.compile(r"^(?:后来|稍后|此前|之后|之前|随后|先前|直到|过了)")
ATTRIBUTION = re.compile(
    r"[,，](?:这|那|此事|以上)(?:也|都)?(?:只|仅|不过)?是(?:[^,，。]{0,12}的)?"
    r"(?:说法|传闻|传言|假设|推测|猜测|臆想|想象|误会|谎言|误解|误读)"
)
CONTRAST = re.compile(r"^(?:但是?|然而|不过|可是|事实上|其实|实际上)")
FIELD_LABELS = {
    "dimension": "维度",
    "judgment": "判断",
    "direction": "修改方向",
    "effect": "作用",
    "priority_reason": "优先理由",
    "condition": "适用条件",
    "cost": "代价",
    "alternative": "另一种读法",
}


def finding_statements(finding):
    for field in FINDING_TEXT:
        yield FIELD_LABELS[field], getattr(finding, field)
    yield "核验理由", finding.reason


def combine_moment(previous, current):
    """Keep the day when a later clause supplies just the clock."""
    if (day := re.match(DAY, previous)) and re.fullmatch(CLOCK_TIME, current):
        return day[0] + current
    return current or previous


def events(fact, text, *, editorial=False, reading=None, strict=False):
    """Read bound actions at the original offsets, even after a narrative lead-in."""
    pattern = reading or action_pattern(fact, strict=strict)
    actor = compact(fact.subject)
    claimed = story_time(fact.time)
    masked = QUOTED.sub(lambda m: "□" * len(m[0]), text)
    for sentence in re.finditer(r"[^。！!；;\n？?]+[？?]?", masked):
        if sentence[0].endswith(("?", "？")) or ATTRIBUTION.search(sentence[0]):
            continue
        moment = ""
        continued = False
        for part in re.finditer(r"[^，,]+", sentence[0]):
            clause = compact(part[0])
            if not clause:
                continue
            if editorial:
                clause = CHECK_LEAD.sub("", CONTRAST.sub("", clause))
            else:
                # Only a narrator's direct observation can introduce a recording.
                # Speech, conjecture and negation must keep their governing scope.
                clause = RECORDED.sub("", CORRECTION.sub("", clause))
            when = story_time(clause)
            if when == claimed or MOMENT.fullmatch(when):
                moment = combine_moment(moment, when)
                continue
            # Prefer the intact subject before considering an attached time.
            # A subject can itself contain a clock word.
            head = MOMENT.match(clause)
            body = clause
            match = pattern.fullmatch(body)
            if not match and head:
                moment = combine_moment(moment, story_time(head[0]))
                body = clause[head.end() :]
                match = pattern.fullmatch(body)
            if reading and not match and continued:
                match = pattern.fullmatch(actor + body)
            if match:
                moment = combine_moment(moment, story_time(match["when"] or ""))
                start = sentence.start() + part.start()
                if not reading or match["qualified"] or bool(match["negative"]) != fact.positive:
                    yield start, start + len(part[0]), moment, not match["negative"]
                continued = body.startswith(actor)
                continue
            if (
                UNCERTAIN.search(clause)
                or QUALIFIER.search(clause)
                or CONDITION.match(clause)
                or ALTERNATE.match(clause)
                or REPORTED.match(clause)
                or ":" in clause
                or SHIFT.match(clause)
            ):
                break
            # Ellipsis is left to the semantic checker only after the
            # same actor and verb, not after a new actor or a narrative aside.
            continued = bool(reading and body.startswith(actor + compact(fact.predicate)))


def reported_events(fact, prose):
    """Compare literal assertions only, leaving the submitted prose untouched."""
    return events(fact, compact(prose), editorial=True)


def assertion_issue(fact, prose, observed, label, other_times):
    claimed = story_time(fact.time)
    for _, _, time, positive in reported_events(fact, prose):
        if any(value == positive and time_supports(moment, time) for moment, value in other_times):
            # Another occurrence has a separate premise and must pass its own check.
            continue
        if positive != fact.positive:
            if not time and len(observed) > 1 and any(v == positive for _, v in observed):
                continue
            if (
                not time
                or time_supports(claimed, time)
                or any(
                    value == fact.positive and time_supports(moment, time)
                    for moment, value in observed
                )
            ):
                return f"{label}对同一动作的肯否与事实前提相反，请对照引文复核。"
        elif (
            time
            and observed
            and not any(
                time_supports(moment, time) and value == positive for moment, value in observed
            )
        ):
            return f"引文未能支持{label}所述动作的发生时间，请核实。"
    return None


def matching_times(fact, facts):
    return {
        (story_time(other.time), other.positive)
        for other in facts
        if other is not fact
        and other.channel == fact.channel
        and other.subject == fact.subject
        and other.predicate == fact.predicate
        and other.object == fact.object
    }


def reason_issue(opinions, reason, label):
    """Later stages can reuse only the premises actually linked to this explanation."""
    linked = [
        (fact, op.finding.checked_support or op.finding.evidence[fact.source])
        for op in opinions
        if op.perspective != "plan"
        for fact in op.facts
        if fact.channel == "objective" and op.finding.evidence[fact.source].chapter_id
    ]
    facts = [fact for fact, _ in linked]
    for fact, source in linked:
        claimed = story_time(fact.time)
        observed = [
            (when, positive)
            for _, _, when, positive in events(fact, source.quote)
            if positive == fact.positive and time_supports(when, claimed)
        ] or [(claimed, fact.positive)]
        if issue := assertion_issue(fact, reason, observed, label, matching_times(fact, facts)):
            return issue
    return None


def attributed_source(fact, source):
    """Check who did what within a report, including direct camera observations.

    Check the original wording even if the editor paraphrases its action. A
    short quotation may omit the speaker, so use only its supplied context.
    """
    if RECORDED.match(CORRECTION.sub("", compact(source.quote))):
        return True
    context = source.context or source.quote
    if context.count(source.quote) != 1:
        context = source.quote
    left = context.index(source.quote)
    right = left + len(source.quote)
    for lead in SPOKEN.finditer(context, 0, right):
        tail = re.split(r"[。！？!?；;\n”」』’\"]", context[lead.end() :], maxsplit=1)[0]
        for start, end, _, _ in events(fact, tail):
            if lead.end() + start < right and left < lead.end() + end:
                return True
    return False


def cited_actions(fact, source, visible, *, reading=None):
    rows = merge_intervals(
        row
        for row in visible
        if row.chapter_id == str(source.chapter_id) and row.version == source.version
    )
    for index, row in enumerate(rows):
        if row.paragraph_id != source.paragraph_id:
            continue
        # Only a contiguous visible prefix can establish a speaker across paragraphs.
        first = index
        while first and not rows[first].start and rows[first - 1].index + 1 == rows[first].index:
            first -= 1
        speaker = source_index([{"text": r.text} for r in rows[first : index + 1]], clipped=True)
        for start, end, time, positive in events(fact, row.text, reading=reading):
            if row.start + start >= source.end or source.start >= row.start + end:
                continue
            lead = re.split(r"[。！？!?；;\n]", row.text[:start])[-1]
            if speaker(index - first, start, lead):
                continue
            yield time, positive


def cited_issue(fact, opinion, visible):
    finding = opinion.finding
    source = finding.evidence[fact.source]
    observed = list(cited_actions(fact, source, visible))
    claimed = story_time(fact.time)
    if observed:
        same = {value for time, value in observed if time_supports(time, claimed)}
        if (
            not same
            and len(observed) == 1
            and (claimed in CURRENT or not MOMENT.fullmatch(claimed))
        ):
            # Deictic or unspecified labels do not add a date or a clock.
            same = {observed[0][1]}
        if not same:
            return "引文中同一动作的时点无法与事实前提对应，请核对发生时间。"
        if len(same) > 1:
            return "引文中动作的肯否有相反记载，请核实是否为同一事件和时点。"
        if fact.positive not in same:
            if (
                not any(time_parts(time) == time_parts(claimed) for time, _ in observed)
                and claimed not in CURRENT
            ):
                return "引文中的相反动作缺少对应时点，请核实是否为同一事件。"
            return "引文明确记载的动作与所列事实前提相反，请复核。"
    other_times = matching_times(fact, opinion.facts)
    for label, prose in finding_statements(finding):
        if issue := assertion_issue(fact, prose, observed, label, other_times):
            return issue
    return None


def premise_issue(opinion, visible):
    if opinion.perspective == "plan":
        return None
    for fact in opinion.facts:
        if fact.channel != "objective":
            continue
        source = opinion.finding.evidence[fact.source]
        if source.chapter_id is not None:
            issue = cited_issue(fact, opinion, visible)
            if issue:
                return issue
    return None


def shared_event(fact, source):
    """Only explicit story dates can identify an event across different anchors."""
    if fact.channel != "objective" or not source.chapter_id:
        return None
    moment = story_time(fact.time)
    if DATED.fullmatch(moment):
        return time_parts(moment)
    quote = compact(source.quote).strip("。!;")
    if UNCERTAIN.search(quote) or re.search(r"[。!;\n]", quote):
        return None
    if quote.count(compact(fact.subject)) != 1 or quote.count(compact(fact.object)) != 1:
        return None
    return (
        source.chapter_id,
        source.version,
        source.paragraph_id,
        source.start,
        source.end,
        time_parts(story_time(fact.time)),
    )
