"""Search only the permitted corpus. Rank within, then interleave, source channels."""

import re
from collections import defaultdict
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import or_, select

from .attribution import PERCEIVED
from .boundaries import dated_counter, in_chapters, visible_pairs
from .library import load, progress
from .local import MENTION, MODAL, RECALL, RULE, SPEECH, anchor, event_at, followup_status, names
from .models import Observation
from .projection import anchors, projection
from .store import corrections, indexed_scope, manuscript, observations, scoped, window

PAGE_SIZE = 80
CONDITION = re.compile(RULE.pattern + r"|信号|暗语|为号|只要|一旦|见到.{1,80}就|若.{1,80}就|说好")
ALTERNATIVE = re.compile("除非|例外|否认|纠正|误认|误解|失效|反例|改口|撤回|作废|谎称")
OBSERVED = re.compile("瞥|目睹|看到|看见|望见|注意到|听到|听见|认出|发现|察觉|发觉|意识到")
REPETITION = re.compile(r"第[0-9零一二三四五六七八九十百千万两]+(?=[遍次轮])")


@dataclass
class Hit:
    kind: str
    evidence: dict
    weight: int
    order: tuple
    group: tuple
    state: str = ""
    channel: str = ""
    counter: tuple = ()
    companion: dict | None = None

    def display(self, lib):
        e = self.evidence
        return {
            "id": lib.key(
                "hit", e["chapter_id"], e["version"], e["paragraph_id"], e["start"], e["end"]
            ),
            "kind": self.kind,
            "title": self.kind,
            "summary": e["quote"],
            "evidence": [e, self.companion] if self.companion else [e],
            "counter": list(self.counter),
            "chapter_id": e["chapter_id"],
            "state": self.state,
            "channel": self.channel,
        }


def grams(text):
    return {
        word[n : n + 2]
        for word in re.split(r"[\s，。！？、；]", text)
        for n in range(len(word) - 1)
    }


def visible_terms(lib, q):
    terms = {q}
    for person in lib.bucket("person").values():
        labels = [person["name"], *person["aliases"]]
        if any(term in q for term in labels):
            terms.update(labels)
    for item in lib.bucket("events").values():
        if item["kind"] == "别称" and item.get("state") == "explicit":
            labels = [item["title"], item["after"]]
            if any(v in q for v in labels):
                terms.update(labels)
    return sorted(terms, key=lambda name: (name != q, -len(name), name))


def companion_names(lib, q):
    """Only expand an exact, unambiguous person lookup within a matching paragraph."""
    owners = defaultdict(set)
    for person in lib.bucket("person").values():
        for label in (person["name"], *person["aliases"]):
            owners[label].add(person["id"])
    if len(owners[q]) != 1:
        return None
    person = lib.bucket("person")[next(iter(owners[q]))]
    if person.get("ambiguous"):
        return None
    others = [
        name
        for name in (person["name"], *person["aliases"])
        if name != q and len(owners[name]) == 1
    ]
    return (
        re.compile("|".join(map(re.escape, sorted(others, key=len, reverse=True))))
        if others
        else None
    )


def classify(context, term):
    if MODAL.search(context) or re.search("否认|反驳|改口|撤回|纠正|例外|谎称|误以为", context):
        return "否定或待核反例"
    if RECALL.search(context):
        return "回忆"
    if MENTION.search(context):
        return "提及"
    if SPEECH.search(context):
        return "说法或转述"
    if term in names(context):
        return "出场候选"
    return "原文命中"


# The excerpt is for reading. Only cues governing the selected occurrence
# qualify a lookup, even if another occurrence shares that excerpt.
PAUSE = re.compile(
    r"[。！？!?；;，,：:“”「」『』‘’]|而是|但是|然而|可是|同时|随后|接着|转而|并且|却(?!没|并未)"
    r"|但(?!愿)|而且|而|(?:又|还|并|也)(?=想起|提起|提到|回忆|拿|取|推|说)"
)
INTRODUCES = re.compile(
    r"(?:说道|说过?|声称|喊道|答道|告诉.{0,4}|听说|据说|回忆[起道]?|想起|记得|提到|提起|否认"
    r"|反驳|纠正|更正|改口|谎称|误以为|当年|那时|当初|昔日)$"
)
CONDITIONAL = re.compile("如果|假如|若是|倘若|假使|一旦|只要|除非")
NEGATIVE = re.compile(
    MODAL.pattern
    + r"|否认|反驳|改口|撤回|纠正|更正|例外|谎称|误以为|(?<![沉淹出])没(?=找到|见|来|到|去|拿|能|听|读|收|说|提|进|推|看)|并不"
)
MENTIONS = re.compile("提到|谈起|说起|提起|谈及|提及|听说")
RETRACTS_PREVIOUS = re.compile(
    r"(?:随后|随即|后来)?[\u3400-\u9fff·]{0,4}?(?<![没未不])(?<!没有)(?<!未曾)(?<!不曾)"
    r"(?:否认|反驳|撤回|收回|纠正|更正)了?(?:这|那|此|上述|刚才的?|前面那?|上一)"
    r"(?:一?句(?:话)?|一?说法|个说法|一?番话|一?消息|件事)(?=[。！？!?，,；;”」]|$)"
)


def lookup_prefix(text, start):
    # Track open quotations across sentence breaks, but discard the voices
    # of speakers whose quotations have already ended.
    quotes = []
    lead = ""
    left = 0
    for pause in PAUSE.finditer(text, 0, start):
        mark = pause[0]
        previous = text[left : pause.start()].strip()
        left = pause.end()
        if mark in "“「『‘":
            quotes.append(lead + previous)
        elif mark in "”」』’" and quotes:
            quotes.pop()
        elif mark in "，,：:":
            if CONDITIONAL.search(previous) or INTRODUCES.search(previous):
                lead = previous
                continue
            if lead and (
                not previous or CONDITIONAL.search(lead) and not re.search("就|便|则", previous)
            ):
                continue
        lead = ""

    return left, "".join(quotes) + lead + text[left:start], bool(quotes)


def lookup_kind(text, start, end):
    # Keep an immediately following qualification, including one outside
    # closing quotes. A new noun's predicate cannot retract this assertion.
    stop = PAUSE.search(text, end)
    right = stop.start() if stop else len(text)
    tail = text[right : right + 900].lstrip("”’」』。！？!?；;，, ")
    status = followup_status(tail)
    if (
        status in {"negated", "hypothesis"}
        or RETRACTS_PREVIOUS.match(tail)
        or re.search(r"(?:是假的|纯属虚构|并不属实)$", text[end:right])
    ):
        return "否定或待核反例"
    left, prefix, quoted = lookup_prefix(text, start)
    term = text[start:end]
    # A transition immediately after the name can modify this actor's verb.
    # Read through it for name recognition only, never for unrelated cues.
    name_end = right
    if stop and end == right and stop[0] in {"随后", "又", "也", "却", "接着"}:
        following = PAUSE.search(text, stop.end())
        name_end = following.start() if following else len(text)
    clause = text[left:name_end]
    frame = prefix + term
    suffix = text[end:right]
    if (
        NEGATIVE.search(frame)
        or CONDITIONAL.search(frame)
        or re.match(
            r"(?:并|又|也|却|其实|仍然?|根本|一直|当时|真的|还|本来|早就|就|从来|竟然|似乎"
            r"|今天|昨日|昨天|当日|当天|当晚|当夜|在.{1,6}?[前后里边上中下])*+"
            rf"(?:{NEGATIVE.pattern}|未(?:到|来|去|见|曾))",
            suffix,
        )
    ):
        return "否定或待核反例"
    if RECALL.search(frame) or suffix.startswith(("曾经", "当年", "那时")):
        return "回忆"
    if MENTIONS.search(frame) or re.match(r"(?:被|曾被).{0,5}(?:提及|提起|提到)", suffix):
        return "提及"
    if (
        quoted
        or status == "claim"
        or SPEECH.search(frame)
        or re.search(r"转述|告诉|说(?!起)", prefix)
    ):
        return "说法或转述"
    if term in names(clause) or (left == start and suffix.startswith(("提到", "提起", "谈起"))):
        return "出场候选"
    return "原文命中"


def locate(text, pattern, query_grams):
    if hit := pattern.search(text):
        return hit.start(), hit.end(), 100
    if not query_grams:
        return None
    selected = None
    for i in range(0, len(text), 240):
        section = text[max(0, i - 1) : i + 240]
        shared = query_grams & grams(section)
        if shared and (not selected or len(shared) > selected[2]):
            word = min(shared, key=section.index)
            start = max(0, i - 1) + section.index(word)
            selected = (start, start + len(word), len(shared))
    return selected


def balanced(hits):
    groups = defaultdict(list)
    for hit in hits:
        groups[hit.group].append(hit)
    lists = []
    for group in groups.values():
        group.sort(key=lambda h: (-h.weight, h.order))
        first = min(group, key=lambda h: h.order)
        last = max(group, key=lambda h: h.order)
        priority = [group[0], first, last, group[len(group) // 2], *group]
        lists.append(list({h.order: h for h in priority}.values()))
    lists.sort(key=lambda matches: (-matches[0].weight, matches[0].order))
    # A long noisy channel must not force repeated scans of every exhausted volume.
    active = [iter(group) for group in lists]
    result = []
    while active:
        pending = []
        for stream in active:
            if hit := next(stream, None):
                result.append(hit)
                pending.append(stream)
        active = pending
    return result


def role_hits(lib, person_id, story_order, q):
    person = lib.bucket("person").get(str(person_id))
    if not person:
        raise HTTPException(404, "此截止点没有可定位的该人物身份")
    hits = []
    seen = set()
    labels = [person["name"], *person["aliases"]]
    # The ordinary card can include the narrator's account of a forgery or a
    # gesture. Only the local parser can mark a separately anchored message.
    linked = {
        row["id"]: row["delivery"]
        for row in lib.rows
        if row["source"] == "local" and row.get("delivery")
    }
    for record in lib.bucket("knowledge").values():
        if (
            record.get("person_id") != person["id"]
            or not record.get("channel")
            or record.get("author_corrected")
        ):
            continue
        if story_order is not None and (
            record.get("story_order") is None or record["story_order"] >= story_order
        ):
            continue
        evidence = record["evidence"]
        if not evidence or not any(name in evidence[0]["quote"] for name in labels):
            continue
        state, label = record.get("state"), record["kind"]
        delivery = linked.get(record["id"])
        if delivery == "guess" and state == "guess":
            e = evidence[0]
        elif delivery:
            if record.get("counter") or len(evidence) < 2:
                continue
            if delivery == "letter" and state == "uncertain":
                label = "信件内容（可能采信）"
            elif delivery in {"heard", "witnessed"} and state == delivery:
                label = record["channel"]
            else:
                continue
            e = evidence[1]
        else:
            e = evidence[0]
            # A pause inside an actor's date does not introduce a new
            # clause. Check the remainder, then send only the raw witness.
            _, action = event_at(e["quote"])
            if state not in PERCEIVED or re.search(
                "其实|实际上|但他不知|却不知|殊不知|背地里|[。？！；，,].+", action
            ):
                continue
        key = (e["chapter_id"], e["paragraph_id"], e["start"], e["end"])
        if key in seen:
            continue
        seen.add(key)
        hits.append(
            Hit(
                label,
                {**e, "context": ""},
                10 + len(grams(e["quote"]) & grams(q)),
                (len(hits), 0),
                (state,),
                state,
                label,
            )
        )
    return hits


async def named_chapters(ctx, view, terms):
    # The exact B-tree path helps short Chinese names. Unknown aliases and raw
    # quotations still have the independent scan below, including a clipped end.
    if not view.chapters:
        return set()
    query = (
        select(Observation.chapter_id)
        .where(
            scoped(ctx, Observation),
            indexed_scope(ctx, Observation, view),
            Observation.name.in_(terms),
            Observation.kind.in_(["person", "alias", "object"]),
        )
        .distinct()
    )
    return {str(cid) for cid in await ctx.db.scalars(query)}


def link_conditions(lib, hits, candidates, question):
    """Retain supporting rules and competing explanations outside the lexical shortlist."""
    if not candidates:
        return []
    words = grams(question)
    # A common title or song may occupy thousands of hits. Use evidence
    # across all volumes, including the last action, to find earlier links.
    for hit in balanced(hits)[: PAGE_SIZE * 2]:
        words.update(grams(hit.evidence["quote"]))
    words = {word for word in words if word.isalpha()}
    actors = set()
    for person in lib.bucket("person").values():
        labels = [person["name"], *person["aliases"]]
        if not person.get("ambiguous") and any(grams(name) & words for name in labels):
            for label in labels:
                actors.update(grams(label))
    for item in candidates:
        terms = grams(item.evidence["quote"])
        item.weight += 50 * bool(terms & actors) + min(40, len(terms & words))
    # Limit supplemental passages. The remaining budget is reserved for
    # direct witnesses, including events that may contradict the rules.
    selected = balanced(candidates)[: PAGE_SIZE // 4]
    if len(candidates) > len(selected):
        lib.gaps.append(f"另有 {len(candidates) - len(selected)} 条相关条件或反例候选待核。")
    return selected


def representative_passages(lib, hits):
    """Repeated weak matches share a budget within a volume, never across it."""
    groups = defaultdict(list)
    for hit in hits:
        if hit.kind == "相关词候选":
            text = REPETITION.sub("第几", hit.evidence["quote"])
            groups[hit.group, text].append(hit.order)
    omitted = set()
    for orders in groups.values():
        if len(orders) > 3:
            keep = {orders[0], orders[len(orders) // 2], orders[-1]}
            omitted.update(order for order in orders if order not in keep)
    if omitted:
        lib.gaps.append(f"同卷重复的相关词候选只取首、中、末三处，另有 {len(omitted)} 处未送审。")
    return [hit for hit in hits if hit.order not in omitted]


async def text_hits(ctx, lib, query, *, question):
    from .movement import related_movements

    q = query.q.strip()
    movements = related_movements(lib, q)
    terms = visible_terms(lib, q)
    indexed = await named_chapters(ctx, lib.view, terms)
    companions = companion_names(lib, q) if not question and len(terms) > 1 else None
    # Inputs are literal strings; escape all punctuation, including regex metacharacters.
    exact = re.compile(re.escape(q), re.IGNORECASE)
    pattern = re.compile("|".join(map(re.escape, terms)), re.IGNORECASE)
    query_grams = grams(q) if len(q) > 3 else set()
    order = {c["id"]: (i, c["volume_id"]) for i, c in enumerate(lib.view.chapters)}
    hits = []
    general = []
    candidates = []
    corrections = defaultdict(list)
    for row in lib.rows:
        if row.get("modality") != "negated" and not row.get("challenged_correction"):
            continue
        witness = row["evidence"][0]
        for counter in row.get("counter", []):
            if witness["chapter_id"] != counter["chapter_id"]:
                corrections[witness["chapter_id"], witness["paragraph_id"]].append(
                    (witness, counter)
                )
    selected = defaultdict(list)
    seen = 0
    async for edition in manuscript(ctx, lib.view):
        cid = edition["id"]
        i, volume = order[cid]
        for j, p in enumerate(edition["paragraphs"]):
            text = p["text"]
            if not text.strip():
                continue
            seen += 1
            direct = exact.search(text)
            match = (
                (direct.start(), direct.end(), 200)
                if direct
                else locate(text, pattern, query_grams)
            )
            # A direct correction often omits the search term. Give an
            # author question both passages even after the general budget fills.
            if question and (linked := selected.get((cid, p["id"]))):
                for counter in anchors(linked):
                    hits.append(
                        Hit(
                            "后文更正", counter, 500, (i, j, counter["start"]), (volume, "后文更正")
                        )
                    )
                if match is None or any(
                    c["start"] <= match[0] and match[1] <= c["end"] for c in linked
                ):
                    continue
            if match is None:
                if carried := movements.get((cid, p["id"])):
                    kind = "同地点和容器的物件短称 · 待核"
                    hits.append(Hit(kind, carried, 90, (i, j), (volume, kind)))
                    continue
                if question and (
                    cue := ALTERNATIVE.search(text)
                    or CONDITION.search(text)
                    or OBSERVED.search(text)
                ):
                    if cue.re is ALTERNATIVE:
                        kind = "例外或反证待核"
                    elif cue.re is CONDITION:
                        kind = "约定或条件待核"
                    else:
                        kind = "接收线索待核"
                    witness = anchor(
                        edition, p, max(0, cue.start() - 160), min(len(text), cue.start() + 260)
                    )
                    candidates.append(Hit(kind, witness, 110, (i, j), (kind,)))
                    continue
                if question and len(general) < PAGE_SIZE:
                    general.append(
                        Hit(
                            "范围内原文",
                            anchor(edition, p, 0, min(420, len(text))),
                            0,
                            (i, j),
                            (volume, "context"),
                        )
                    )
                continue
            start, end, rank = match
            left = max(0, start - 130)
            right = min(len(text), end + 130)
            evidence = (
                anchor(edition, p, left, right) if question else anchor(edition, p, start, end)
            )
            kind = (
                classify(text[left:right], text[start:end])
                if question
                else lookup_kind(text, start, end)
            )
            if rank < 100:
                kind = "相关词候选"
            elif rank == 100:
                kind = "别名或相关称谓 · " + kind
            if question:
                if ALTERNATIVE.search(evidence["quote"]):
                    kind = "例外或反证待核"
                    rank += 130
                elif CONDITION.search(evidence["quote"]):
                    kind = "约定或条件待核"
                    rank += 130
                elif OBSERVED.search(evidence["quote"]):
                    kind = "接收线索待核"
                    rank += 120
            counters = anchors(
                counter
                for witness, counter in corrections.get((cid, p["id"]), ())
                if start < witness["end"] and end > witness["start"]
            )
            if counters:
                kind = "后文已更正"
                rank += 300
                for counter in counters:
                    selected[counter["chapter_id"], counter["paragraph_id"]].append(counter)
            companion = None
            if direct and companions:
                other = next(
                    (m for m in companions.finditer(text) if m.end() <= start or m.start() >= end),
                    None,
                )
                if other:
                    companion = anchor(edition, p, other.start(), other.end())
            hits.append(
                Hit(
                    kind,
                    evidence,
                    rank + int(cid in indexed),
                    (i, j),
                    (volume, kind),
                    counter=tuple(counters),
                    companion=companion,
                )
            )
    if question and len(hits) > PAGE_SIZE:
        hits = representative_passages(lib, hits)
    if question and candidates:
        hits.extend(link_conditions(lib, hits, candidates, q))
    if question and len(hits) < PAGE_SIZE:
        hits.extend(general[: PAGE_SIZE - len(hits)])
    return hits, seen


def dated_passages(rows, before):
    # A person cue often covers the sentence that contains the narrower
    # knowledge cue. Keep its original bounds but inherit the qualification.
    paragraphs = defaultdict(list)
    corrections = defaultdict(list)
    for row in rows:
        day = row.get("story_order")
        if day is None or day >= before:
            continue
        # Opposite assertions are both independent passages, not later
        # restatements inside a correction. Neither may hide the other.
        if not row.get("disputed"):
            for counter in row.get("counter", []):
                corrections[
                    counter["chapter_id"], counter["version"], counter["paragraph_id"]
                ].append(counter)
        for witness in row["evidence"]:
            key = witness["chapter_id"], witness["version"], witness["paragraph_id"], day
            paragraphs[key].append((witness, row))
    for (cid, version, pid, day), spans in paragraphs.items():
        outer, related = None, []
        for witness, row in sorted(spans, key=lambda pair: (pair[0]["start"], -pair[0]["end"])):
            if any(
                e["start"] <= witness["start"] and witness["end"] <= e["end"]
                for e in corrections.get((cid, version, pid), ())
            ):
                continue
            if outer is None or witness["end"] > outer["end"]:
                if outer is not None:
                    yield day, outer, related
                outer, related = witness, []
            related.append(row)
        if outer is not None:
            yield day, outer, related


DATED_GAP = "有原句受到更正或限定，但反证日期无法核实，已暂时排除整组材料。请在全文中查证。"


def dated_hits(lib, query, question, *, gaps=None):
    hits = []
    seen = 0
    pattern = re.compile(re.escape(query.q.strip()), re.IGNORECASE)
    terms = grams(query.q)
    for day, witness, rows in dated_passages(lib.rows, query.story_order):
        seen += 1
        if not question and not pattern.search(witness["quote"]):
            continue
        counters = anchors(e for row in rows for e in row.get("counter", []))
        # Reconciliation can rule out a claim using an undated correction.
        # Its wording is not authorized by the date of the original claim.
        visible = tuple(
            {**e, "context": ""}
            for e in counters
            if dated_counter(e["quote"], day, query.story_order)
        )
        if len(visible) != len(counters):
            if gaps is not None and DATED_GAP not in gaps:
                gaps.append(DATED_GAP)
            continue
        uncertain = bool(counters) or any(row.get("state") == "uncertain" for row in rows)
        kind = "后文已更正" if visible else "原文说法待核" if uncertain else "已知故事时点"
        if any(row.get("disputed") for row in rows):
            kind = "同一时点说法不一，待核"
        hits.append(
            Hit(
                kind,
                {**witness, "context": ""},
                10 + len(grams(witness["quote"]) & terms),
                (len(hits), 0),
                (day,),
                state="uncertain" if uncertain else "",
                counter=visible,
            )
        )
    return hits, seen


async def term_library(ctx, view, q):
    """Use the alias and counterevidence channels, not every biography and message.

    Keep every input to the conflict/choice/line comparisons, and replay author
    decisions in order. Names embedded in a longer search may expand the query.
    """
    changes = [] if view.restricted else await corrections(ctx, view)
    kinds = {"alias", "alert", "object", "place", "rule", "choice", "contact", "thread", "hook"}
    if view.profile.get("outline"):
        kinds.add("person")
    if changes:
        # Corrections can target any entity, including a person first named
        # in an observation's participant list. Preserve those dependencies.
        kinds.update({"person", "knowledge", "analysis", "relation", "event", "goal"})
    condition = or_(
        Observation.kind.in_(kinds),
        (Observation.kind == "knowledge") & Observation.detail.has_key("event_point"),
    )
    pairs = await visible_pairs(ctx, view)
    if pairs and "knowledge" not in kinds:
        condition = or_(
            condition,
            (Observation.kind == "knowledge") & in_chapters(Observation.chapter_id, pairs),
        )
    parts = {q[i:j] for i in range(len(q)) for j in range(i + 1, len(q) + 1) if j - i < len(q)}
    if parts:
        condition = or_(
            condition,
            Observation.name.in_(parts),
            Observation.subject.in_(parts),
            Observation.target.in_(parts),
        )
    rows = [r async for r in observations(ctx, view, include_scenes=False, condition=condition)]
    return projection(view, rows, changes, pairs=pairs)


async def reader_library(ctx, view, story_order):
    # Identity resolution itself must see only this prefix. Filtering knowledge
    # after folding names would already have merged a later or undated alias.
    view.restricted = True
    view.profile = {}
    return await load(ctx, view, before_day=story_order)


def question_corrections(lib, results, dated, *, question):
    # Include general and contextual passages too. A model can cite any
    # substring of a selected window, not just the word matching the query.
    by_paragraph = defaultdict(list)
    for row in lib.rows:
        if row.get("counter") and (question or row.get("disputed")):
            for original in row["evidence"]:
                key = original["chapter_id"], original["paragraph_id"]
                by_paragraph[key].append((original, row["counter"], row.get("disputed")))
    for hit in results:
        passage = hit["evidence"][0]
        links = []
        key = passage["chapter_id"], passage["paragraph_id"]
        for original, counters, disputed in by_paragraph.get(key, ()):
            start = max(original["start"], passage["start"])
            end = min(original["end"], passage["end"])
            if start >= end or original["version"] != passage["version"]:
                continue
            for counter in counters:
                # The dated search already applied its stricter visibility
                # check. Never reintroduce a withheld passage here.
                if dated and dict(counter, context="") not in hit["counter"]:
                    continue
                if disputed:
                    hit.update(
                        kind="同一时点说法不一，待核",
                        title="同一时点说法不一，待核",
                        state="uncertain",
                    )
                    hit["counter"] = anchors([*hit["counter"], counter])
                    counter = dict(counter, disputed=disputed)
                if question:
                    links.append((start, end, counter))
        if links:
            hit["corrections"] = links


async def lookup(ctx, query, *, question=False):
    if not query.q.strip():
        raise HTTPException(422, "请输入要查的词句或问题")
    view = await window(ctx, query.first, query.through, query.paragraph_id, query.offset)
    q = query.q.strip()
    if query.person_id or question or query.story_order is not None:
        lib = await reader_library(ctx, view, query.story_order)
    elif len(q) <= 3:
        lib = await term_library(ctx, view, q)
    else:
        lib = await load(ctx, view)
    counts = await progress(ctx, lib)
    gaps = counts["gaps"]
    if (query.person_id or query.story_order is not None) and gaps:
        # Even a model's free-text gap can name someone outside this perspective.
        gaps = ["限定范围存在尚未核实的材料，以下仅列可见证据。"]
    ambiguous = False
    if query.person_id:
        person = lib.bucket("person").get(str(query.person_id))
        if person and person.get("ambiguous"):
            ambiguous = True
            reason = "该称呼在可见范围内可能指向多位人物，身份尚待核实。请按原文查证或另选人物。"
            if question:
                raise HTTPException(409, reason)
            hits = []
            gaps.append(reason)
        else:
            hits = role_hits(lib, query.person_id, query.story_order, query.q)
        seen = len(hits)
        if not hits and not ambiguous:
            gaps.append("未定位经本人接收或相信的材料，不能据此断言不知情。")
    elif query.story_order is not None:
        hits, seen = dated_hits(lib, query, question, gaps=gaps)
    else:
        hits, seen = await text_hits(ctx, lib, query, question=question)
        if question:
            gaps.extend(lib.gaps)
    if query.story_order is not None:
        gaps.append("只计入明确早于所选故事日的材料。同日先后不明和未知日期已排除。")
    if question and not hits:
        if DATED_GAP in gaps:
            raise HTTPException(404, DATED_GAP)
        raise HTTPException(404, "该范围没有可查原句或可确认的本人获知记录，不能据此断言不知情")
    start = (query.page - 1) * PAGE_SIZE
    ordered = balanced(hits)
    page = ordered[start : start + PAGE_SIZE]
    if seen > len(page) and question:
        gaps.append(
            f"共检索 {seen} 个可见段落或认知记录，候选仅取 {len(page)} 处，不能据此作全称判断。"
        )
    if len(hits) > len(page):
        gaps.append(
            f"当前为第 {query.page} 页，命中 {len(hits)} 条，另有 {len(hits) - len(page)} 条未显示。"
        )
    if not hits and not ambiguous:
        gaps.append("所选范围未查到词句，仍可能存在其他称呼或表述。")
    results = [h.display(lib) for h in page]
    if not query.person_id:
        question_corrections(lib, results, query.story_order is not None, question=question)
    if not question and not query.person_id and query.story_order is None:
        for record in results:
            term = record["summary"]
            related = [
                item
                for item in lib.bucket("alerts").values()
                if any(term in e["quote"] for e in item["evidence"])
            ]
            if related:
                record["counter"] = anchors(
                    record["counter"]
                    + [
                        e
                        for item in related
                        for e in item["evidence"] + item.get("counter", [])
                        if e != record["evidence"][0]
                    ]
                )
    return {
        **({"order": {c["id"]: i for i, c in enumerate(view.chapters)}} if question else {}),
        "results": results,
        "gaps": list(dict.fromkeys(gaps)),
        "total": len(ordered),
        "next_page": query.page + 1 if start + PAGE_SIZE < len(ordered) else None,
    }
