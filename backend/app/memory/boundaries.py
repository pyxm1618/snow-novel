"""Reconcile explicit, in-scope denials with a uniquely identifiable earlier assertion."""

import re
from collections import defaultdict
from itertools import pairwise
from uuid import UUID

from sqlalchemy import Text, any_, bindparam, func, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from app.models import Edition, Head
from app.parser import CHAPTER_ATTRIBUTION, HEADING, NUMERALS, ordinal

from .attribution import assertion_frame, qualify
from .event_time import time_key
from .local import (
    BOUNDARY,
    CHANNELS,
    CONDITION,
    CONJECTURE,
    CONTENT,
    DAY,
    DECIDE,
    ENDING,
    EXECUTE,
    INTACT,
    INTRO,
    LAYOUT,
    NEGATION,
    QUESTION,
    SENTENCE,
    SPEECH,
    STORY_LEAD,
    anchor,
    day_number,
    event_at,
    followup_status,
    preceding_time,
)
from .models import Batch, Observation
from .sources import MARK, PAIRS, source_index
from .store import indexed_scope, scoped

PREVIOUS = re.compile(
    r"(?:我|作者)?(?:撤回|收回|更正|纠正)?(?:前|上)(?:面)?(?:的)?(?:那|这)?一?句(?:话)?"
)
CHAPTER = rf"(?:(?:前|上)一?|第([0-9０-９{NUMERALS}]{{1,32}}))([章回])"
NAMED = re.compile(CHAPTER + CHAPTER_ATTRIBUTION.pattern)
SPACE = re.compile(rf"[{LAYOUT}]")
INNER_END = re.compile(rf'[。！!]+[{LAYOUT}]*[”’」』"]')
KINDS = {"object", "knowledge", "choice"}


def statement(text):
    phrase = SPACE.sub("", text)
    while lead := INTRO.match(phrase):
        phrase = phrase[lead.end() :]
    return phrase


def attribution(text):
    """Separate the narrator's date from the date inside a named assertion."""
    phrase = statement(text)
    stamp = STORY_LEAD.match(phrase)
    if stamp:
        phrase = statement(phrase[stamp.end() :])
    return phrase, stamp


def dated_counter(text, day, before):
    """Authorize the correction itself, independently of the event it challenges."""
    phrase, stamp = attribution(text)
    if stamp and NAMED.match(phrase):
        when = day_number(stamp["day"])
        if when is None or when >= before:
            return False
        # An additional date is allowed only on the cited event itself.
        if ref := reference(text):
            target = ref[1]
            event = STORY_LEAD.match(target)
            if event and day_number(event["day"]) == day:
                target = target[event.end() :]
            return not DAY.search(target)
        return False
    stamps = list(DAY.finditer(text))
    return len(stamps) == 1 and day_number(stamps[0][0]) == day


def reference(text):
    """Return the explicit chapter number (if any) and the assertion being challenged."""
    phrase = statement(text)
    if re.search("[？?]", phrase) or phrase.rstrip("。！!；;").endswith("吧"):
        return None
    if (
        (previous := PREVIOUS.match(phrase))
        and not MARK.search(phrase)
        and followup_status(phrase) == "negated"
        and not re.search("[，,]", phrase[previous.end() :].lstrip("，,"))
    ):
        return None, ""
    phrase, _ = attribution(phrase)
    if named := NAMED.match(phrase):
        target = phrase[named.end() :]
        if target.startswith(("：", ":")) and target[1:2] in PAIRS:
            target = target[1:]
        if target and target[0] in PAIRS:
            # Quoting the earlier assertion is distinct from quoting a
            # character's verdict. Require the denial outside the marks.
            original, close, verdict = target[1:].partition(PAIRS[target[0]])
            original = original.rstrip("。！!")
            if (
                not close
                or not original
                or BOUNDARY.search(original)
                or followup_status("上一句" + verdict) != "negated"
            ):
                return None
            target = original + verdict
        if MARK.search(target):
            return None
        if target.rstrip("。！？!?；;"):
            number = (named[2], ordinal(named[1])) if named[1] else None
            # Compare actor-medial and leading dates alike. The original
            # coordinates and text stay in the independently bound witness.
            stamp, action = event_at(target)
            if stamp:
                target = stamp["day"] + (stamp["clock"] or "") + action
            return number, target
    return None


def correction_anchor(chapter, position, start, end, clipped, source):
    """Bind only an immediately adjacent, explicit denial of this verdict."""
    paragraphs = chapter["paragraphs"]
    result = anchor(chapter, paragraphs[position], start, end, context=False)
    for index in range(position, len(paragraphs)):
        para = paragraphs[index]
        text = para["text"]
        if not (content := CONTENT.search(text, end if position == index else 0)):
            continue
        start = content.start()
        stop = ENDING.search(text, start, start + 240)
        if not stop and (len(text) - start > 240 or (clipped and para is paragraphs[-1])):
            break
        end = stop.end() if stop else len(text)
        phrase = statement(text[start:end])
        if (
            (PREVIOUS.match(phrase) or re.match(r"(?:这|此)一?句(?:话)?", phrase))
            and not MARK.search(phrase)
            and not re.search("[，,]", phrase)
            and followup_status(phrase) == "negated"
            and not source(index, start, "")
        ):
            result["reversal"] = anchor(chapter, para, start, end, context=False)
        break
    return result


def opening(chapter, *, clipped=False):
    for position, para in enumerate(chapter["paragraphs"]):
        text = para["text"]
        if not (first := CONTENT.search(text)):
            continue
        start = first.start()
        stop = ENDING.search(text, start, start + 240)
        if stop is None and (
            len(text) - start > 240 or (clipped and para is chapter["paragraphs"][-1])
        ):
            return None
        end = stop.end() if stop else len(text)
        statement = text[start:end]
        if reference(statement) != (None, ""):
            return None
        return correction_anchor(
            chapter,
            position,
            0 if end <= 900 else start,
            end,
            clipped,
            source_index(chapter["paragraphs"], clipped=clipped),
        )
    return None


def named_references(chapter, clipped):
    """Index only chapter references in direct narration, never speech or a plan."""
    paragraphs = chapter["paragraphs"]
    source = None
    for position, para in enumerate(paragraphs):
        text = para["text"]
        if "章" not in text and "回" not in text:
            continue
        for sentence in SENTENCE.finditer(text):
            if sentence.start() and not BOUNDARY.search(text[sentence.start() - 1]):
                continue
            start, end = sentence.span()
            stop = BOUNDARY.search(text, start, end)
            # The local sentence splitter ends at punctuation inside a quote.
            # Extend only to the outer verdict, in the same visible paragraph.
            if stop and (close := INNER_END.match(text, stop.start(), start + 900)):
                verdict = SENTENCE.match(text, close.end(), start + 900)
                if not verdict:
                    continue
                end = verdict.end()
                stop = BOUNDARY.search(text, close.end(), end)
            if not stop and (end != len(text) or (clipped and para is paragraphs[-1])):
                continue
            if not (ref := reference(text[start:end])) or not ref[1]:
                continue
            if source is None:
                source = source_index(paragraphs, clipped=clipped)
            if not source(position, start, ""):
                yield correction_anchor(chapter, position, start, end, clipped, source)


def chapter_boundary(chapter, *, clipped=False, records=()):
    """Record offsets, not a claim about an adjacent (possibly unpublished) edition."""
    last = None
    for para in reversed(chapter["paragraphs"]):
        if end := CONTENT.search(para["text"][::-1]):
            last = [para["id"], len(para["text"]) - end.start()]
            break
    return {
        "last": last,
        "opening": opening(chapter, clipped=clipped),
        "quoted_version": 4,
        "named": list(named_references(chapter, clipped)),
        "repeated": repeated_claims(records),
    }


def in_chapters(column, ids):
    return column == any_(bindparam(None, [UUID(cid) for cid in ids], type_=ARRAY(PG_UUID)))


async def legacy_candidates(ctx, view, legacy):
    """Check stored scene previews and observation witnesses, not full manuscript text."""
    quote = Observation.detail["evidence"][0]["quote"].astext
    compact = func.translate(quote, " \r\n\t　\u00a0\u200b\u200c\u200d\u2060\ufeff", "")
    cropped = (Observation.kind == "scene") & (
        Observation.detail["end"].as_integer() > func.length(quote)
    )
    query = (
        select(
            Observation.chapter_id,
            func.bool_or(compact.regexp_match(PREVIOUS.pattern) | (compact == "")),
            func.bool_or(compact.regexp_match(NAMED.pattern)),
            func.bool_or(cropped),
            func.count(func.distinct(func.coalesce(Observation.story_order, -1))).filter(
                Observation.kind.in_(KINDS)
            ),
        )
        .where(
            scoped(ctx, Observation),
            indexed_scope(ctx, Observation, view),
            in_chapters(Observation.chapter_id, legacy),
            Observation.source == "local",
        )
        .group_by(Observation.chapter_id)
    )
    return {
        str(cid): (direct, named, partial, days)
        for cid, direct, named, partial, days in await ctx.db.execute(query)
    }


async def missing_boundaries(ctx, view, bounds, outdated, required):
    ids = list(view.versions)
    legacy = {cid for cid, value in bounds.items() if value is None}
    # Older receipts indexed unquoted references but stopped inside quotes.
    # Revisit visible candidates without discarding their collision metadata.
    clues = await legacy_candidates(ctx, view, outdated) if outdated else {}
    unknown = set()
    for left, right in pairwise(ids):
        direct, named, partial, _ = clues.get(right, (False, False, False, 0))
        if partial:
            unknown.add(right)
        # Pending edits have no receipt yet. Read only a successor of an
        # indexed edition, never the entire pending tail of a new import.
        edited = right not in bounds and left in bounds
        if (direct and right in legacy) or named or edited:
            required.add(right)
        if left in legacy and (direct or edited or (bounds.get(right) or {}).get("opening")):
            required.add(left)
    if required:
        query = select(Edition.chapter_id, Edition.version, Edition.paragraphs).where(
            scoped(ctx, Edition),
            indexed_scope(ctx, Edition, view),
            in_chapters(Edition.chapter_id, required),
        )
        async for cid, version, paragraphs in await ctx.db.stream(
            query.execution_options(yield_per=8)
        ):
            chapter = {"id": str(cid), "version": version, "paragraphs": paragraphs}
            if old := bounds.get(str(cid)):
                old["named"] = list(named_references(chapter, False))
                old["opening"] = opening(chapter)
            else:
                bounds[str(cid)] = chapter_boundary(chapter)
            unknown.discard(str(cid))
    if unknown:
        locations = [str(i) for i, cid in enumerate(ids, 1) if cid in unknown]
        sample = "、".join(locations[:8]) + ("等" if len(locations) > 8 else "")
        view.reference_gap = (
            f"可见范围内第 {sample} 章共 {len(locations)} 章沿用旧索引。"
            "已检查段首和原有引文，其余正文中的跨章更正仍待核实。"
        )
    # Old receipts have no per-term collision index. Keep an undated
    # attribution unresolved if this chapter spans several receipt dates.
    return {cid for cid, (_, _, _, days) in clues.items() if cid in legacy and days > 1}


async def chapter_numbers(ctx, view):
    """Resolve actual chapter labels. Catalog slots, hidden titles and duplicate numbers cannot stand in."""
    titles = select(Head.id, Head.title).where(
        scoped(ctx, Head),
        Head.position.between(view.chapters[0]["position"], view.chapters[-1]["position"]),
    )
    numbers = {}
    for cid, title in await ctx.db.execute(titles):
        if heading := HEADING.match(title.strip()):
            key = heading[2], ordinal(heading[1])
            numbers[key] = None if key in numbers else str(cid)
    return numbers


async def visible_pairs(ctx, view, *, before_day=None):
    if len(view.chapters) < 2:
        return {}
    query = select(Batch.chapter_id, Batch.coverage["boundary"]).where(
        scoped(ctx, Batch), indexed_scope(ctx, Batch, view), Batch.source == "local"
    )
    bounds = {str(cid): value for cid, value in await ctx.db.execute(query)}
    if view.cut:
        bounds[view.cut["id"]] = chapter_boundary(view.cut, clipped=True)
    legacy_days = set()
    outdated = {cid for cid, value in bounds.items() if not (value or {}).get("quoted_version")}
    # Version one already identifies candidate chapters. Only these need
    # the next sentence checked for a denial of the correction itself.
    version_one = {
        cid for cid, index in bounds.items() if index and index.get("quoted_version") == 1
    }
    required = {
        cid for cid in version_one if bounds[cid].get("named") or bounds[cid].get("opening")
    }
    # Prior indexes omitted dated introductions, including those beyond
    # scene previews. Fetch only matching visible editions, never a cut suffix.
    previous = [cid for cid, b in bounds.items() if b and b.get("quoted_version") in {1, 2}]
    if previous:
        compact = func.regexp_replace(
            Edition.paragraphs.cast(Text),
            "\\\\[nrt]|[[:space:]　\u00a0\u200b\u200c\u200d\u2060\ufeff]",
            "",
            "g",
        )
        candidates = select(Edition.chapter_id).where(
            scoped(ctx, Edition),
            indexed_scope(ctx, Edition, view),
            in_chapters(Edition.chapter_id, previous),
            compact.regexp_match(NAMED.pattern),
        )
        required.update(str(cid) for cid in await ctx.db.scalars(candidates))
    if len(bounds) < len(view.chapters) or outdated or required:
        legacy_days = await missing_boundaries(ctx, view, bounds, outdated, required)
    # V1 lacked several verbs. V2 and V3 did not index collisions for
    # non-receipts. Return only ambiguity flags, never later passages.
    older = {cid for cid, b in bounds.items() if b and b.get("quoted_version") in {1, 2, 3}}
    ambiguous_misses = set()
    if before_day is not None and older and any((b or {}).get("named") for b in bounds.values()):
        grouped = (
            select(Observation.chapter_id)
            .where(
                scoped(ctx, Observation),
                indexed_scope(ctx, Observation, view),
                in_chapters(Observation.chapter_id, older),
                in_chapters(Observation.chapter_id, version_one)
                | (Observation.detail["state"].astext == "missed"),
                Observation.source == "local",
                Observation.kind.in_(KINDS),
            )
            .group_by(Observation.chapter_id)
            .having(func.count(func.distinct(func.coalesce(Observation.story_order, -1))) > 1)
        )
        ambiguous = {str(cid) for cid in await ctx.db.scalars(grouped)}
        legacy_days.update(ambiguous & version_one)
        ambiguous_misses = ambiguous - version_one
    pairs = defaultdict(list)
    earlier = set()
    numbered = None
    legacy_ambiguous = False
    for left, right in pairwise(view.chapters):
        earlier.add(left["id"])
        end = (bounds.get(left["id"]) or {}).get("last")
        index = bounds.get(right["id"]) or {}
        for correction in (index.get("opening"), *index.get("named", [])):
            if not correction or not (ref := reference(correction["quote"])):
                continue
            number, target = ref
            if not target:
                if end:
                    pairs[left["id"]].append((end, "", correction))
                continue
            if before_day is not None:
                _, stamp = attribution(correction["quote"])
                if stamp and ((day := day_number(stamp["day"])) is None or day >= before_day):
                    continue
            origin = left["id"]
            if number:
                if numbered is None:
                    numbered = await chapter_numbers(ctx, view)
                origin = numbered.get(number)
            if origin in earlier:
                if (
                    before_day is not None
                    and not DAY.match(target)
                    and (
                        origin in legacy_days
                        or origin in ambiguous_misses
                        and PERCEPTION["missed"].search(target)
                    )
                ):
                    legacy_ambiguous = True
                    continue
                if (
                    before_day is not None
                    and not DAY.match(target)
                    and any(
                        denies_repeated(target, actor, state, content)
                        for actor, state, content in (bounds.get(origin) or {}).get("repeated", ())
                    )
                ):
                    continue
                pairs[origin].append((None, target, correction))
    if legacy_ambiguous:
        view.reference_gap += "旧索引中存在多个事件日期，未注明日期的更正仍待核实。"
    return pairs


def denied(text, subject):
    """A verdict must apply to the entire named event, not to another noun."""
    if not subject or not text.startswith(subject):
        return False
    tail = text[len(subject) :].lstrip("，,")
    return not re.search("[，,]", tail) and followup_status("上一句" + tail) == "negated"


def named_choice(row, sentence, target):
    for role, verb in (("decider", DECIDE), ("executor", EXECUTE)):
        actor = row.get(role)
        if not actor or not target.startswith(actor):
            continue
        action = verb.match(target, len(actor))
        if not action:
            continue
        for clause in re.split("[，,。！？；;]", sentence):
            if not clause.startswith(actor) or not (old := verb.match(clause, len(actor))):
                continue
            task = clause[old.end() :].removeprefix("了").removesuffix("了")
            # A complete intransitive execution ("某人照办"/"某人执行")
            # can be denied, but never match a different action without a task.
            if not task and old[0] != action[0]:
                continue
            if denied(target, clause) or denied(target, target[: action.end()] + task):
                return role
    return None


# Derive the literal channels from the same verbs that created the rows.
# Equivalent sensory verbs may match one another. Keep other verbs verbatim,
# including sending vs writing, hearing vs learning and mistaken belief vs fact.
PERCEPTION = {
    state: re.compile(rf"(?={pattern})")
    for state, pattern in CHANNELS
    if state
    in {
        "believed",
        "misbelief",
        "guess",
        "corrected",
        "forgotten",
        "withdrawn",
    }
}
PERCEPTION.update(
    {
        # Keep both the negation and the verb in the compared text. A
        # retracted non-receipt establishes neither receipt nor knowledge.
        "missed": re.compile(rf"(?=(?:并)?(?:{dict(CHANNELS)['missed']}))"),
        "received": re.compile(r"收到了?|(?=接到|接过)"),
        "knows": re.compile(r"知道了?|(?=明白)"),
        "sent": re.compile(rf"(?={dict(CHANNELS)['sent']}|把|将)"),
        "heard": re.compile(r"(?:亲耳)?(?:听见|听到|听清)了?|(?=获悉|得知|听说|听闻)"),
        "witnessed": re.compile(r"(?:亲眼)?(?:看见|看到|目睹|见到)了?|(?=瞥见|亲眼)"),
        "read": re.compile(r"(?:读到|读了|读完)了?|(?=看完了信|拆信读)"),
    }
)


def receipt_terms(row, sentence):
    actor = row["subject"]
    channel = PERCEPTION[row["state"]]
    # A local quote is one reception. A short model quote can omit the actor.
    quote = SPACE.sub("", row["evidence"][0]["quote"])
    if actor in quote:
        _, sentence = event_at(quote)
    elif sentence.count(actor) != 1:
        return
    for clause in re.split("[，,。！？；;]", sentence):
        if not clause.startswith(actor) or not (old := channel.match(clause, len(actor))):
            continue
        content = clause[old.end() :].removesuffix("了")
        if content:
            yield content
        # "听见铜钟响了" and "听到钟声" can refer to the same sound.
        if (
            row["state"] == "heard"
            and old[0]
            and (sound := re.fullmatch(r"([\u3400-\u9fff]{1,6})响起?", content))
        ):
            noun = sound[1]
            if not re.search("未|没|不|和|与|及", noun):
                yield noun + "声"
                yield noun[-1] + "声"


def claim_terms(row):
    if row["kind"] == "knowledge" and row["state"] in PERCEPTION:
        for term in receipt_terms(row, ""):
            yield row["subject"], row["state"], term
    # The full sentence and its individual actions have different scopes.
    if row["kind"] == "knowledge" and not (
        row.get("sentence_prefix") or row.get("sentence_suffix")
    ):
        return
    frame = assertion_frame(dict(row, source="local"))
    if not frame:
        return
    _, sentence = event_at(SPACE.sub("", frame).rstrip("。！？；;!?"))
    if row["kind"] == "object" or re.search("[，,]", sentence):
        yield "", "sentence", sentence
    if row["kind"] == "choice":
        for role in ("decider", "executor"):
            if actor := row.get(role):
                for clause in re.split("[，,]", sentence):
                    if clause.startswith(actor):
                        yield actor, role, clause


def denies_repeated(target, actor, state, content):
    if state == "sentence":
        return denied(target, content)
    if state in {"decider", "executor"}:
        return bool(named_choice({state: actor}, content, target))
    return denies_receipt(target, actor, state, content)


def repeated_claims(records):
    """A story-day filter must never make an ambiguous reference unique.

    Record only terms that recur on different days, without the dates or
    any later passages. Role readers still select only their own earlier rows.
    """
    first_day = {}
    repeated = set()
    for row in records:
        if row["kind"] not in KINDS:
            continue
        if row.get("source_modality") or row.get("retracted") or row.get("qualification"):
            continue
        for key in claim_terms(row):
            day = row.get("story_order")
            if first_day.setdefault(key, day) != day:
                repeated.add(key)
    return sorted(repeated)


def denies_receipt(target, actor, state, content):
    if not target.startswith(actor) or not (verb := PERCEPTION[state].match(target, len(actor))):
        return False
    # Receipt terms omit the final aspect marker, verbatim quotations keep it.
    subject = target[: verb.end()] + content
    return denied(target, subject) or denied(target, subject + "了")


def named_reception(row, sentence, target):
    return row["state"] in PERCEPTION and any(
        denies_receipt(target, row["subject"], row["state"], term)
        for term in receipt_terms(row, sentence)
    )


def named_object(row, sentence, target):
    noun = row["name"]
    if not noun or sentence.count(noun) != 1:
        return False
    determiner = re.match(r"(?:唯一的?)?(?:[那这](?:只|个|盏|张|件|块|枚|把|面|柄|座)?)?", target)
    subject = target[determiner.end() :]
    if subject.startswith(noun):
        end = determiner.end() + len(noun)
    elif (
        re.search("这|那", determiner[0])
        and re.search(r"唯一的?(?:[那这]?[只个盏张件块枚把面柄座])?$", sentence.partition(noun)[0])
        and (generic := re.match(re.escape(noun[-1]) + "子?", subject))
        and sentence.count(noun[-1]) == 1
    ):
        end = determiner.end() + generic.end()
    else:
        return False
    if row.get("state") == "intact":
        state = re.match(
            rf"(?:仍然|依然|仍)?(?:{INTACT.pattern}|安然无恙|毫发无损|毫发未损)", target[end:]
        )
        return bool(state and denied(target, target[:end] + state[0]))
    state = re.split("[，,。！？；;]", sentence.partition(noun)[2], maxsplit=1)[0]
    return bool(state and denied(target, target[:end] + state))


def matched_claim(row, ending, target):
    """Return the affected part only when both source and requested action match."""
    if row.get("source_modality") or row.get("modality", "fact") != "fact":
        return None
    if row.get("state") in {"uncertain", "mention", "recall"}:
        return None
    if row["kind"] == "knowledge" and row.get("state") not in PERCEPTION:
        return None
    frame = assertion_frame(row)
    if not frame or BOUNDARY.search(SPACE.sub("", frame).rstrip("。！？；;!?")):
        return None
    # Non-receipts do not go through the role-access checks for positive
    # observations. Require a direct, unqualified witness here as well.
    if row.get("state") == "missed" and (
        row.get("qualification")
        or row.get("retracted")
        or NEGATION.search(row["subject"])
        or any(rule.search(frame) for rule in (SPEECH, QUESTION, CONDITION, CONJECTURE))
    ):
        return None
    if ending:
        pid, end = ending
        evidence = row["evidence"][0]
        extent = evidence["end"] + len(row.get("sentence_suffix") or "")
        return "statement" if evidence["paragraph_id"] == pid and extent >= end else None
    sentence = SPACE.sub("", frame).rstrip("。！？；;!?")
    time, sentence = event_at(sentence)
    if stamp := STORY_LEAD.match(target):
        if row["kind"] == "knowledge":
            own, _ = event_at(SPACE.sub("", row["evidence"][0]["quote"]))
            time = own or time
            if row["source"] == "local" and not own:
                time = preceding_time(row.get("sentence_prefix") or "", time)
        day, clock = time_key(stamp)
        if not time or day is None:
            return None
        actual_day, actual_clock = time_key(time)
        if actual_day != day or (clock and actual_clock != clock):
            return None
        if isinstance(day, int) and day != row.get("story_order"):
            return None
        target = target[stamp.end() :]
    elif DAY.match(target):
        return None
    # A denial of the entire sentence challenges every supported part at
    # that location. A denial naming only one participant takes the narrow path.
    if denied(target, sentence):
        return "sentence"
    if row["kind"] == "choice":
        return named_choice(row, sentence, target)
    matches = named_object if row["kind"] == "object" else named_reception
    return "statement" if matches(row, sentence, target) else None


def occurrence(row, part):
    # A short model witness and the enclosing local assertion describe
    # one occurrence. Two receipts in one sentence can have the same actor.
    e = row["evidence"][0]
    offset = e["start"] - len(row.get("sentence_prefix") or "")
    if part == "sentence":
        return e["paragraph_id"], offset
    if row["kind"] == "knowledge" and row["subject"] in e["quote"]:
        offset = e["start"] + e["quote"].index(row["subject"])
    return e["paragraph_id"], offset, row["kind"], row.get("story_order")


def withdraw(row, part, correction):
    if "reversal" in correction:
        verdict = correction.copy()
        reversal = verdict.pop("reversal")
        return dict(
            row,
            counter=[*row.get("counter", []), verdict, reversal],
            challenged_correction=True,
            reason="后文的更正随即被否认，保留此前记录，请对照两处原文。",
        )
    result = dict(
        row,
        state="待核" if row["kind"] == "object" else "uncertain",
        modality="negated",
        reason="后文明确否定了这条说法，原判断待核。",
        summary=row["evidence"][0]["quote"],
        counter=[*row.get("counter", []), correction],
    )
    if row["kind"] == "choice":
        if part == "executor" and row.get("decider"):
            result.update(state=row["state"], reason="后文只否认执行者，原有决定者记录仍保留。")
        elif part == "decider" and row.get("executor"):
            result["reason"] = "后文只否认决定者，原有执行者记录仍保留。"
        for field in ("decider", "executor"):
            if part in ("sentence", "statement", field):
                result[field] = ""
    return result


def cited_observation(row):
    """An attribution is evidence about a prior statement, not a fresh occurrence.

    A person witness can cover the entire cited sentence and inherit its inner
    date. It cannot expose a later verdict via a dated search either.
    """
    if row["kind"] not in KINDS and row["kind"] != "person":
        return False
    frame = assertion_frame(row)
    if not frame or ("章" not in frame and "回" not in frame):
        return False
    phrase, _ = attribution(frame)
    named = NAMED.match(phrase)
    return bool(named and phrase[named.end() :])


def reconcile(observations, pairs):
    """Only examine the cited chapter. A non-unique named match cannot erase either event."""
    rows = [qualify(row) for row in observations if not cited_observation(row)]
    if not pairs:
        return rows
    candidates = defaultdict(list)
    for index, row in enumerate(rows):
        if row["chapter_id"] in pairs and row["kind"] in KINDS:
            candidates[row["chapter_id"]].append((index, row))
    for cid, corrections in pairs.items():
        letters = defaultdict(list)
        for index, row in candidates[cid]:
            if row.get("delivery") == "letter":
                letters[occurrence(row, "statement")].append(index)
        for ending, target, correction in corrections:
            matches = []
            positions = set()
            for index, row in candidates[cid]:
                if part := matched_claim(row, ending, target):
                    positions.add(occurrence(row, part))
                    if not ending and len(positions) > 1:
                        break
                    matches.append((index, part))
            else:
                for index, part in matches:
                    row = rows[index]
                    rows[index] = withdraw(row, part, correction)
                    # A tentative belief inferred from this exact receipt
                    # cannot supply the letter to the role once delivery fails.
                    if row.get("state") == "received" and "reversal" not in correction:
                        for dependent in letters.get(occurrence(row, "statement"), ()):
                            if rows[dependent]["subject"] == row["subject"]:
                                rows[dependent] = withdraw(rows[dependent], "statement", correction)
    return rows


def direct_denial(original: str, correction: str) -> bool:
    """Check one complete assertion and its explicitly named denial, in supplied text only.

    The caller must establish version, visibility, narration, chapter identity,
    order and uniqueness. A bare "previous sentence" cannot establish adjacency.
    No passage or chapter identifiers are inferred from these excerpts.
    """
    from .local import extract

    if not original.strip() or not correction.strip() or max(len(original), len(correction)) > 900:
        return False
    if BOUNDARY.search(original.strip().rstrip("。！!")):
        return False

    # An isolated string has no edition or coordinates outside its own span.
    def passage(text):
        return {"id": None, "version": None, "paragraphs": [{"id": None, "text": text}]}

    named = list(named_references(passage(correction), False))
    if len(named) != 1 or named[0]["quote"].strip() != correction.strip():
        return False
    target = reference(named[0]["quote"])[1]
    rows = [
        dict(row, source="local", chapter_id=None)
        for row in extract(passage(original))
        if row["kind"] in KINDS
    ]
    return any(
        named[0] in row.get("counter", [])
        for row in reconcile(rows, {None: [(None, target, named[0])]})
    )
