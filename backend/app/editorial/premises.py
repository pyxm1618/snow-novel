"""Flag direct counterexamples to an objective premise for human review."""

import re
from itertools import groupby, pairwise
from typing import NamedTuple

from app.memory import local
from app.memory.boundaries import denied, direct_denial, named_references, reference
from app.memory.local import STORY_LEAD
from app.memory.projection import namesake_denial
from app.memory.sources import introduction, source_index

from .anchors import merge_intervals
from .events import (
    CORRECTION,
    CURRENT,
    DATED,
    MODIFIER,
    MOMENT,
    UNCERTAIN,
    attributed_source,
    cited_actions,
    events,
    finding_statements,
    reported_events,
    story_time,
    time_parts,
    time_supports,
)
from .events import DENIAL as ACTION_DENIAL
from .intent import QUOTED, compact
from .reading import Locator, Span, citation

# These are vetoes, not inferences about a character or the story. A new time,
# perspective or hypothetical must not become a competing observation.
INDEFINITE_ACTORS = {"他", "她", "它", "他们", "她们", "它们", "有人"}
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
RETRACT = re.compile(r"^(?:上句|上一句|上文|上一条|上一段|这句|这条记录)(?:有误|不实|作废|记错了)$")


def visible_statements(visible):
    """Keep offsets in the original version. Don't read dialogue or a clipped fragment."""
    quoted = False
    chapter = None
    for row in merge_intervals(visible):
        if not row.chapter_id:
            continue
        if chapter != row.chapter_id:
            chapter, quoted = row.chapter_id, False
        masked = QUOTED.sub(lambda m: "□" * len(m[0]), row.text)
        for part in re.finditer(r"[^。！!；;\n？?]*[。！!；;\n？?]|[^。！!；;\n？?]+$", masked):
            in_quote = quoted
            for mark in re.findall(r'[“”「」『』"‘’]', part[0]):
                quoted = not quoted if mark == '"' else mark in "“「『‘"
            if in_quote or quoted or part[0][-1] not in "。！!；;":
                continue
            if row.start and not part.start():
                continue
            yield row, part, compact(part[0][:-1])


def adjacent(old, span, row, part):
    if old.chapter_id != row.chapter_id or old.version != row.version:
        return False
    if old.ref == row.ref:
        return old.start == row.start and span.end() == part.start()
    return (
        old.index + 1 == row.index
        and span.end() == len(old.text)
        and not row.start
        and not part.start()
    )


class ActionRecord(NamedTuple):
    polarities: set[bool]
    row: Span
    part: re.Match
    correction: bool

    def evidence(self, visible):
        quote = self.row.text[self.part.start() : self.part.end()]
        if len(quote) > 1200:
            return None
        start = self.row.start + self.part.start()
        return citation(Locator(ref=self.row.ref, start=start, quote=quote), visible)


def action_records(fact, visible, claimed, *, relative):
    """Read dated statements once, retaining explicit correction and retraction scope."""
    # A plan, letter or attributed claim can begin in the preceding paragraph.
    # Use only an adjacent visible introduction and release it after the first sentence.
    introduced = {
        (row.chapter_id, row.version, row.index + 1)
        for row in merge_intervals(visible)
        if (lead := row.text.rstrip()).endswith((":", "：")) and introduction(lead[:-1])
    }
    records = []
    for row, part, sentence in visible_statements(visible):
        if not part.start() and (row.chapter_id, row.version, row.index) in introduced:
            continue
        if records and RETRACT.fullmatch(sentence):
            previous = records[-1]
            if adjacent(previous.row, previous.part, row, part):
                records.pop()
            continue
        if QUALIFIED.search(sentence) or UNCERTAIN.search(sentence):
            continue
        action = CORRECTION.sub("", sentence)
        # Keep the full statement as the witness, but require all parts of
        # the event to bind in a single clause under the same explicit date.
        polarities = set()
        for start, end, when, positive in events(fact, action, strict=True):
            if time_parts(when) != time_parts(claimed):
                continue
            if relative:
                # A new narrative frame or an additional action can reset
                # the reference of yesterday even in a single paragraph.
                prefix = action[:start].rstrip(",")
                if end != len(action) or (prefix and story_time(prefix) != when):
                    continue
            polarities.add(positive)
        if not polarities:
            continue
        if action != sentence and not relative:
            # Only an explicit correction of this exact dated event can supersede it.
            records.clear()
        records.append(ActionRecord(polarities, row, part, action != sentence))
    return records


def adjacent_counter(fact, source, records, visible):
    """A relative date can raise a local doubt, never supply remote support."""
    for earlier, later in pairwise(records):
        if not adjacent(earlier.row, earlier.part, later.row, later.part):
            continue
        if earlier.polarities == later.polarities:
            continue
        # A later direct correction can displace the earlier account. The
        # mere fact that one side describes a recording grants it no priority.
        cited, opposite = (
            (earlier, later) if fact.positive in earlier.polarities else (later, earlier)
        )
        if cited is later and later.correction:
            continue
        _, row, span, _ = cited
        if (
            row.paragraph_id != source.paragraph_id
            or row.start + span.start() >= source.end
            or row.start + span.end() <= source.start
        ):
            continue
        if counter := opposite.evidence(visible):
            return counter
    return None


def dated_evidence(fact, source, visible):
    """Return only evidence from the actual check in manuscript order."""
    claimed = story_time(fact.time)
    relative = bool(re.match(r"[今昨明前后][日天早晚夜]", claimed) and MOMENT.fullmatch(claimed))
    if not (relative or DATED.fullmatch(claimed)) or fact.subject in INDEFINITE_ACTORS:
        return None, None
    if relative:
        visible = [
            row
            for row in visible
            if row.chapter_id == str(source.chapter_id) and row.version == source.version
        ]
    records = action_records(fact, visible, claimed, relative=relative)
    if relative:
        return adjacent_counter(fact, source, records, visible), None
    support = None
    for record in records:
        if evidence := record.evidence(visible):
            if record.polarities != {fact.positive}:
                return evidence, None
            if not support:
                support = evidence
    return None, support


def reading_aliases(actor, source, visible):
    """Permit a familiar address or a direct, unambiguous in-scope declaration.

    Only a complete statement before this action may introduce a new name.
    A second use outside that declaration and the citation could belong to
    another person. Leave the binding unresolved rather than pool identities.
    """
    if not actor:
        return []
    rows = merge_intervals(row for row in visible if row.chapter_id)
    chapter = [
        row
        for row in rows
        if row.chapter_id == str(source.chapter_id) and row.version == source.version
    ]
    bound = next(
        (i for i, row in enumerate(chapter) if row.paragraph_id == source.paragraph_id), None
    )
    if bound is None or any(namesake_denial(row.text, actor) for row in rows):
        return []
    candidates = {prefix + actor[-1]: None for prefix in "阿小老"}
    if bound and complete_prefix(chapter):
        previous = chapter[bound - 1]
        text = compact(previous.text)
        speaker = source_index(chapter_passages(chapter), clipped=True)
        if text.endswith("。") and not speaker(bound - 1, 0, ""):
            declaration = local.ALIAS.fullmatch(text[:-1])
            if declaration and declaration[1] == actor and declaration[2] != "就是":
                candidates[declaration[3]] = previous
    aliases = []
    for name, declaration in candidates.items():
        if name not in source.quote or chapter[bound].text.count(name) != 1:
            continue
        if any(
            name in row.text and row is not declaration and row is not chapter[bound]
            for row in rows
        ):
            continue
        aliases.append(name)
    return aliases


def semantic_action(fact, aliases):
    """Recognise a possible paraphrase, never a literal witness or a counterexample.

    Keep the slots in one clause. Allow familiar forms of address, pronouns,
    aspect and result complements, classifiers and the 把 construction. Only
    substitute communication verbs within the same semantic channel.
    """
    actor, verb, obj = map(compact, (fact.subject, fact.predicate, fact.object))
    if not actor or not verb or not obj:
        return None
    names = "|".join(map(re.escape, [actor, *aliases]))
    name = rf"(?:{names}|[他她它]们?|本人|自己)"
    if channel := local.CHANNEL.fullmatch(verb):
        predicate = dict(local.CHANNELS)[channel.lastgroup]
    else:
        predicate = rf"{re.escape(verb)}|{re.escape(verb[0])}(?:好|完|起来)"
    determiner = r"[这那一][一二两]?[个只本张件封份枚条盏卷]"
    noun = rf"(?:(?:{determiner})?{re.escape(obj)}|{determiner}{re.escape(obj[-1])}子?)"
    # Preserve colloquial container names in a fronted result construction.
    if obj.endswith(("箱", "盒", "匣")):
        noun = rf"(?:{noun}|[箱盒匣]子)"
    fronted = rf"[把将]{noun}(?:{predicate})了?"
    return re.compile(
        rf"{name}(?:(?:在|于)?(?P<when>{MOMENT.pattern}))?{MODIFIER}"
        rf"(?P<qualified>并非|可能|不一定能?)?(?:(?P<negative>{ACTION_DENIAL}){MODIFIER})?"
        rf"(?:(?:{predicate})(?:了|过|着)?{noun}|{fronted})"
    )


def needs_witness(finding, fact):
    """Only bind an explicit assertion of this premise, not an interpretation."""
    return any(
        positive == fact.positive and (not when or time_supports(story_time(fact.time), when))
        for _, prose in finding_statements(finding)
        for _, _, when, positive in reported_events(fact, prose)
    )


def has_reading(fact, source, visible):
    if any(cited_actions(fact, source, visible)):
        # The literal action has already passed cited_issue's time and polarity checks.
        return True
    reading = semantic_action(fact, reading_aliases(compact(fact.subject), source, visible))
    return reading is not None and any(
        not when or time_supports(when, story_time(fact.time))
        for when, _ in cited_actions(fact, source, visible, reading=reading)
    )


def chapter_passages(rows):
    return [{"id": row.paragraph_id, "text": row.text} for row in rows]


def complete_prefix(rows):
    """Do not invent adjacency, quotation scope or a sentence start across missing text."""
    if rows[0].separator or rows[0].chapter_order is None:
        return False
    return all(
        not row.start and row.index == rows[0].index + n and row.version == rows[0].version
        for n, row in enumerate(rows)
    )


def action_denied(fact, clause, when, target):
    """Compare an already parsed event, without requiring a memory-index verb.

    Keep the complete actor, modifiers and polarity from the witness. Only the
    aspect particle immediately between the known verb and object may vary.
    """
    if stamp := STORY_LEAD.match(target):
        if not time_supports(when, story_time(stamp["day"] + (stamp["clock"] or ""))):
            return False
        target = target[stamp.end() :]
    target = compact(target)
    action = compact(clause)
    subject = compact(fact.subject)
    # events() has validated any attached leading time and provided its value.
    action = action[action.index(subject) :]
    if denied(target, action):
        return True
    verb, obj = compact(fact.predicate), compact(fact.object)
    if action.endswith(verb + "了" + obj):
        return denied(target, action.removesuffix("了" + obj) + obj)
    if action.endswith(verb + obj):
        return denied(target, action.removesuffix(obj) + "了" + obj)
    return False


def named_denial(fact, source, visible):
    """Resolve a unique, direct retraction using only the current check's actual spans."""
    if fact.channel != "objective" or fact.subject in INDEFINITE_ACTORS:
        return None
    origin = str(source.chapter_id)
    if not any(
        row.chapter_id != origin and ("章" in row.text or "回" in row.text) for row in visible
    ):
        return None
    chapters = {
        chapter: list(rows)
        for chapter, rows in groupby(merge_intervals(visible), key=lambda r: r.chapter_id)
        if chapter
    }
    originals = chapters.get(origin)
    if not originals or not complete_prefix(originals) or originals[0].version != source.version:
        return None
    if any(namesake_denial(row.text, fact.subject) for row in originals):
        return None
    first = originals[0]
    speaker = source_index(chapter_passages(originals), clipped=True)
    statements = []
    for row, part, _ in visible_statements(originals):
        if speaker(row.index - first.index, part.start(), ""):
            continue
        raw = row.text[part.start() : part.end()]
        matches = list(events(fact, raw))
        for start, end, when, positive in matches:
            if positive != fact.positive:
                continue
            # A dated clause can identify its own occurrence inside a
            # compound sentence. A bare "now" still needs the whole statement.
            whole = end == len(raw) - 1 and (
                not start or story_time(raw[:start]).rstrip(",") == when
            )
            cited = (
                (whole or DATED.fullmatch(when))
                and row.paragraph_id == source.paragraph_id
                and part.start() + start < source.end
                and source.start < part.start() + end
                and time_supports(when, story_time(fact.time))
            )
            # An index match for a different action in this sentence must
            # never count as a denial of the cited clause.
            statements.append((raw if whole else "", raw[start:end], when, cited))
    if not any(cited for _, _, _, cited in statements):
        return None
    for rows in chapters.values():
        later = rows[0]
        if not complete_prefix(rows) or later.chapter_order <= first.chapter_order:
            continue
        chapter = {
            "id": later.chapter_id,
            "version": later.version,
            "paragraphs": chapter_passages(rows),
        }
        for correction in named_references(chapter, clipped=True):
            if "reversal" in correction:
                continue
            quote = correction["quote"]
            number, target = reference(quote)
            if number is None:
                if first.chapter_order + 1 != later.chapter_order:
                    continue
            elif (
                first.chapter_number != number
                or sum(block[0].chapter_number == number for block in chapters.values()) != 1
            ):
                continue
            affected = [
                cited
                for raw, clause, when, cited in statements
                if action_denied(fact, clause, when, target) or direct_denial(raw, quote)
            ]
            if affected != [True]:
                continue
            row = next(r for r in rows if r.paragraph_id == correction["paragraph_id"])
            return citation(Locator(ref=row.ref, start=correction["start"], quote=quote), visible)
    return None


def evidence_issue(opinion, visible):
    if opinion.perspective == "plan":
        return None
    finding = opinion.finding
    for fact in opinion.facts:
        if fact.channel != "objective" or finding.evidence[fact.source].chapter_id is None:
            continue
        # A reading or belief can survive a later correction. Its explicit
        # assertions of objective events still need their own witnesses.
        asserted = needs_witness(finding, fact)
        if opinion.perspective != "text" and not asserted:
            continue
        source = finding.evidence[fact.source]
        counter, support = dated_evidence(fact, source, visible)
        if counter:
            if counter not in finding.counter:
                finding.counter.append(counter)
            if not DATED.fullmatch(story_time(fact.time)):
                return "相邻原句的动作记载相反，请核实相对时间是否指向同一事件。"
            return "本次核对的原文在同一时点记载了相反的动作，请对照引文和反例复核。"
        if (asserted or attributed_source(fact, source)) and not has_reading(fact, source, visible):
            # Only a single premise can use the report's singular supplement.
            # A second premise must have its own correctly bound citation.
            if not support or len(opinion.facts) != 1:
                return "所引原句未交代这一动作的主体、行为或对象，缺少可核实的依据。"
            source = support
            if support not in finding.evidence:
                finding.checked_support = support
                finding.reason = "原引文未写明这一动作，核验时另有同一时点的原文支持。"
        if correction := named_denial(fact, source, visible):
            if correction not in finding.counter:
                finding.counter.append(correction)
            return "本次核对的后文明确否认了原先的记载，请对照引文与更正复核。"
    return None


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
        if fact.channel != "objective" or DATED.fullmatch(story_time(fact.time)):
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
