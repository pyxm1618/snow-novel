"""Conservative checks on explicit actions in the visible manuscript."""

import re

from app.parser import ordinal

from .anchors import merge_intervals
from .intent import QUOTED, assertion_groups, compact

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
MODIFIER = r"(?:亲自出面|亲自|亲手|当场|亲身|已经|直接|确实|悄悄|轻轻|也|就|便|已|曾|又|仍|才|却)*+"
DENIAL = r"(?:并|仍|还|一直|始终|从|根本)?(?:没有|没|未曾|未|不曾|从未|并未|不)"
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


def action_pattern(fact, *, dated=False):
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
        labels = [when] + [
            when.removesuffix(value) + key for key, value in CLOCK.items() if when.endswith(value)
        ]
        label = "(?:" + "|".join(map(re.escape, labels)) + ")"
        actor = rf"(?:{label},?{subject}|{subject}{label})"
        # "曾", "又", "还没有" can describe a different occurrence or an earlier state.
        modifier = r"(?:亲自出面|亲自|亲手|当场|亲身|已经|直接|确实|悄悄|轻轻|已)*+"
        denial = r"(?:并|根本)?(?:没有|没|未曾|未|不曾)"
    else:
        actor = rf"{subject}(?P<when>{CLOCK_WORD.pattern}|{MOMENT.pattern})?"
    return re.compile(
        rf"{actor}{modifier}(?:(?P<negative>{denial}){modifier})?{verb}(?:了|过|着)?{obj}"
    )


def events(fact, text):
    """Read complete clauses, preserving context even when the citation is trimmed."""
    pattern = action_pattern(fact)
    actor = compact(fact.subject)
    claimed = story_time(fact.time)
    # Preserve original codepoint offsets and never split a quotation into assertions.
    masked = QUOTED.sub(lambda m: "□" * len(m[0]), text)
    for sentence in re.finditer(r"[^。！!；;\n？?]+[？?]?", masked):
        if UNCERTAIN.search(sentence[0]):
            continue
        moment = ""
        for part in re.finditer(r"[^，,]+", sentence[0]):
            clause = compact(part[0])
            if not clause:
                continue
            when = story_time(clause)
            if when == claimed or MOMENT.fullmatch(when):
                moment = when
                continue
            at = clause.find(actor)
            if at < 0:
                break
            if at:
                moment = story_time(clause[:at])
                if moment != claimed and not MOMENT.fullmatch(moment):
                    break
            match = pattern.fullmatch(clause[at:])
            if not match:
                break
            moment = story_time(match["when"]) if match["when"] else moment
            start = sentence.start() + part.start()
            yield start, start + len(part[0]), moment, not match["negative"]
            moment = ""


def assertion_issue(fact, prose, observed, label, other_times):
    """Only compare literal assertions of this actor, action and object."""
    claimed = story_time(fact.time)
    for clauses in assertion_groups(prose):
        statement = CHECK_LEAD.sub("", ",".join(clauses))
        for _, _, time, positive in events(fact, statement):
            if time and time != claimed and (time, positive) in other_times:
                # Another occurrence in this same finding has its own citation.
                continue
            if positive != fact.positive:
                if (
                    time == claimed
                    or (not time and len(observed) <= 1)
                    or (time and time_supports(claimed, time))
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


def cited_issue(fact, opinion, visible):
    finding = opinion.finding
    source = finding.evidence[fact.source]
    rows = merge_intervals(
        row
        for row in visible
        if row.chapter_id == str(source.chapter_id)
        and row.version == source.version
        and row.paragraph_id == source.paragraph_id
    )
    observed = [
        (time, positive)
        for row in rows
        for start, end, time, positive in events(fact, row.text)
        if row.start + start < source.end and source.start < row.start + end
    ]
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
            return "引文中同一时点的动作有相反记载，请核实事件和时点。"
        if fact.positive not in same:
            if not any(time == claimed for time, _ in observed) and claimed not in CURRENT:
                return "引文中的相反动作缺少对应时点，请核实是否为同一事件。"
            return "引文明确记载的动作与所列事实前提相反，请复核。"
    other_times = {
        (story_time(other.time), other.positive)
        for other in opinion.facts
        if other.channel == fact.channel
        and other.subject == fact.subject
        and other.predicate == fact.predicate
        and other.object == fact.object
    }
    return assertion_issue(
        fact, finding.judgment, observed, "判断", other_times
    ) or assertion_issue(fact, finding.reason, observed, "核验理由", other_times)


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
    """Compare alternate time labels only at one unqualified textual anchor."""
    if fact.channel != "objective" or not source.chapter_id:
        return None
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
        story_time(fact.time),
    )
