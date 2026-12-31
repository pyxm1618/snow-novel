"""Conservative checks on explicit actions in the visible manuscript."""

import re

from .anchors import merge_intervals
from .intent import QUOTED, assertion_groups, compact

# Keep the day, era and any other qualifier. Only exchange the clock expression.
CLOCK = {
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
    "今天": "今日",
    "翌日": "次日",
    "此时": "此刻",
    "当下": "此刻",
}
CLOCK_WORD = re.compile("|".join(sorted(CLOCK, key=len, reverse=True)))
DATE = r"(?:第[一二三四五六七八九十两\d]+[日天]|[一二三四五六七八九十\d]+月[初一二三四五六七八九十\d]+日?)"
DAY = rf"(?:前一日|前一天|次日|翌日|当日|当天|[昨今明前后][日天晚夜早]|{DATE})"
DATED = re.compile(
    rf"(?:{DATE}|初[一二三四五六七八九十]|[一二三四五六七八九十\d]+日)"
    r"(?:正午|午夜|黎明|天亮|早晨|清晨|中午|上午|午后|下午|傍晚|黄昏|夜里|深夜|夜半|"
    r"[子丑寅卯辰巳午未申酉戌亥]时|[一二三四五六七八九十两\d]+[点时])?"
)
MOMENT = re.compile(
    rf"(?:{DAY})?(?:{'|'.join(CLOCK.values())}|早晨|清晨|中午|上午|午后|下午|傍晚|黄昏|"
    rf"夜里|深夜|夜半|当时|[子丑寅卯辰巳午未申酉戌亥]时|[一二三四五六七八九十两\d]+[点时])|{DAY}"
)
MODIFIER = r"(?:亲自出面|亲自|亲手|当场|亲身|已经|直接|确实|悄悄|轻轻|也|就|便|已|曾|又|仍|才|却)*+"
DENIAL = r"(?:并|仍|还|一直|始终|从|根本)?(?:没有|没|未曾|未|不曾|从未|并未|不)"
UNCERTAIN = re.compile(
    r"[“”「」『』\"‘’？?]|如果|若是|倘若|假如|要是|也许|可能|似乎|仿佛|听说|"
    r"以为|相信|误信|误以|声称|猜测|传言|传闻|据说|回忆|梦见|说过|谎称|否认|是否|能否"
)


def story_time(label):
    return CLOCK_WORD.sub(lambda m: CLOCK[m[0]], compact(label))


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


def cited_issue(fact, source, visible, judgment):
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
    if not observed:
        return None
    claimed = story_time(fact.time)
    same = {positive for time, positive in observed if time == claimed}
    if not same and len(observed) == 1 and not observed[0][0]:
        same = {observed[0][1]}
    if not same:
        # A wrong day cannot be proved by today's identical act. A bare clock
        # may still refer to the dated occurrence in its own citation.
        day = re.match(DAY, claimed)
        wrong_day = day and all(time and not time.startswith(day[0]) for time, _ in observed)
        if wrong_day or len(observed) > 1 or any(value != fact.positive for _, value in observed):
            return "引文中同一动作的时点无法与事实前提对应，请核对发生时间。"
        return None
    if len(same) > 1:
        return "引文中同一时点的动作有相反记载，请核实事件和时点。"
    if fact.positive not in same:
        if not any(time == claimed for time, _ in observed) and claimed not in {
            "此刻",
            "当时",
            "现在",
            "当前",
        }:
            return "引文中的相反动作缺少对应时点，请核实是否为同一事件。"
        return "引文明确记载的动作与所列事实前提相反，请复核。"
    for clauses in assertion_groups(judgment):
        for _, _, time, value in events(fact, ",".join(clauses)):
            if (time == claimed or (not time and len(observed) == 1)) and value != fact.positive:
                return "判断对所引动作的肯否与引文和事实前提相反，请复核。"
    return None


def premise_issue(opinion, visible):
    if opinion.perspective == "plan":
        return None
    for fact in opinion.facts:
        if fact.channel != "objective":
            continue
        source = opinion.finding.evidence[fact.source]
        if source.chapter_id is not None:
            issue = cited_issue(fact, source, visible, opinion.finding.judgment)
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
