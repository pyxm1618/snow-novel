"""Flag direct, local counterexamples to an objective premise for human review."""

import re

from .intent import QUOTED, compact

# These are vetoes, not inferences about a character or the story. A new time,
# perspective or hypothetical must not become a competing observation.
QUALIFIED = re.compile(
    r'[“”「」『』"‘’？?]|如果|假如|只要|要是|倘若|也许|可能|仿佛|好像|似乎|据说|听说|'
    r"以为|觉得|猜测|传闻|回忆|梦见|声称|表示|说|喊|问|想|拟|准备|打算|险些|差点|是否|能否"
)
TIME_SHIFT = re.compile(
    r"此前|之前|以后|之后|后来|稍后|随后|先前|如今|当初|原来|刚才|直到|终于|次日|翌日|"
    r"[今明昨前后次][天日早夜晚]|[早午晚][晨前后间上]|清晨|黄昏|傍晚|深夜|"
    r"[一二三四五六七八九十两半\d]+[年月天日时分秒](?:钟)?[前后]"
)
NEGATION = re.compile(r"不|没|未|无|别|莫|否认|从未")
DENIAL = re.compile(r"^(?:并|仍|还|一直|始终|从)?(?:没有|没|未曾|未|不曾)")
ACTION = re.compile(r"^(?:轻轻|重重|悄悄|当场|亲自|直接|已经|又|便|就|也|正|已)*")
NUMBER = r"[一二三四五六七八九十两几\d]+"
CURRENT = {"此刻", "此时", "当下", "当时", "现在", "当前", "现场"}


def opposite_event(fact, sentence):
    """Require an actor and a concrete act in the opposite polarity, in order."""
    if QUALIFIED.search(sentence):
        return False
    if sentence.startswith(fact.time):
        sentence = sentence[len(fact.time) :].lstrip("，,")
    subject = fact.subject
    if len(subject) < 2:
        return False
    # A location plus an indefinite person may include the existential 有.
    if subject.endswith("人") and len(subject) >= 3:
        sentence = sentence.replace(subject[:-1] + "有人", subject, 1)
    if not sentence.startswith(subject):
        return False
    action = sentence[len(subject) :]
    if fact.positive:
        negative = DENIAL.match(action)
        if not negative:
            return False
        action = action[negative.end() :]
    if NEGATION.search(action):
        return False
    action = ACTION.sub("", action)
    if action.startswith(fact.predicate):
        rest = action[len(fact.predicate) :].lstrip("了过着")
        return rest == fact.object
    # An event noun can be realized as a split verb and counted complement.
    # Require an overt completed action. Mere word overlap is never enough.
    if fact.positive or fact.predicate not in {"发出", "传出", "作出", "做出"}:
        return False
    obj = fact.object
    return (
        len(obj) >= 2
        and re.fullmatch(rf"{re.escape(obj[:-1])}了{NUMBER}[口下次]?{re.escape(obj[-1])}", action)
        is not None
    )


def local_counterexample(opinion, visible):
    """Use only the text of the bounded check, never the rest of a chapter."""
    if opinion.impact == "local" or opinion.extent != "local" or opinion.perspective != "text":
        return False
    for fact in opinion.facts:
        if fact.channel != "objective":
            continue
        source = opinion.finding.evidence[fact.source]
        if source.chapter_id is None:
            continue
        rows = [
            r
            for r in visible
            if r.chapter_id == str(source.chapter_id) and r.version == source.version
        ]
        positions = {r.index for r in rows if r.paragraph_id == source.paragraph_id}
        if not positions:
            continue
        # A topical citation may be elliptical or synonymous. Do not overrule
        # it using events described elsewhere or treat an omission as denial.
        if any(term in source.quote for term in (fact.subject, fact.predicate, fact.object)):
            continue
        if QUALIFIED.search(source.quote) or TIME_SHIFT.search(source.quote.replace(fact.time, "")):
            continue
        for row in rows:
            if not any(abs(row.index - i) <= 1 for i in positions):
                continue
            text = QUOTED.sub("“”", compact(row.text))
            if TIME_SHIFT.search(text.replace(fact.time, "")):
                continue
            for sentence in re.split(r"[。！!；;\n]", text):
                if (
                    fact.time not in CURRENT
                    and fact.time not in source.quote
                    and fact.time not in sentence
                ):
                    continue
                if opposite_event(fact, sentence):
                    return True
    return False
