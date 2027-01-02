"""S2 retrieval and cross-volume comparisons. Search terms only nominate source text."""

import re
from collections import defaultdict, deque
from dataclasses import dataclass

from .anchors import adjoining_text, merge_intervals, span_index, split_span
from .first_read import LookupHint, Probe, ReadPass
from .policy import digest, packed
from .reading import Scope, Span, source_literals, windows
from .rubric import requested_inspections, rubric

PAIR = {"（": "）", "【": "】", "《": "》", "“": "”", "‘": "’", "「": "」", "『": "』", "(": ")"}
REPEAT = re.compile(r"([，。；、：])\1+|([^\s，。！？；：、]{2,12})\2")


def name_candidates(scope, reading):
    """Only compare observed names, never propose a guessed replacement spelling."""
    names = set(scope.aliases)
    for note in reading.notes if reading is not None else ():
        for scene in note.scenes:
            names.update(n for n in scene.involved if n and scope.literal(n))
    buckets = defaultdict(set)
    for name in sorted(names):
        if re.fullmatch("[一-鿿]{2,6}", name):
            for i in range(len(name)):
                buckets[name[:i] + "_" + name[i + 1 :]].add(name)
    result = defaultdict(list)
    for adjacent in buckets.values():
        if len(adjacent) < 2:
            continue
        for name in sorted(adjacent):
            for index in scope.literal(name):
                source = scope.context[index]
                result[source.ref].append(
                    [
                        source.ref,
                        source.start + source.text.index(name),
                        "书内相近专名" + "、".join(sorted(adjacent)) + "，核对是否不同人物或别称",
                    ]
                )
    return result


def proofread(rows):
    """Only flag forms for contextual review. Dialogue, dialect and names need judgment."""
    openers = []
    issues = []
    chapter = None
    for row in rows:
        if chapter != row.chapter_id:
            issues.extend([ref, start, "核对跨段成对标点"] for ref, start, _ in openers)
            openers = []
            chapter = row.chapter_id
        for i, char in enumerate(row.text, row.start):
            if char in PAIR:
                openers.append((row.ref, i, char))
            elif char in PAIR.values():
                if openers and PAIR[openers[-1][2]] == char:
                    openers.pop()
                else:
                    issues.append([row.ref, i, "核对闭合标点"])
        issues.extend(
            [row.ref, row.start + m.start(), "核对重复字词或标点"]
            for m in REPEAT.finditer(row.text)
        )
    issues.extend([ref, start, "核对跨段成对标点"] for ref, start, _ in openers)
    return issues


def form_checks(scope, reading=None):
    issues = name_candidates(scope, reading)
    for entry in proofread(scope.target):
        issues[entry[0]].append(entry)
    return issues


def needs_forms(session, route):
    return session.request.mode == "full" and route != "free" and session.request.scope != "outline"


def local_checks(issues, core):
    return [
        entry
        for row in core
        for entry in issues.get(row.ref, [])
        if row.start <= entry[1] < row.end
    ]


def standards(session, route):
    profile = session.catalog["profile"]
    req = session.request
    author = req.goal
    common = {
        "scope": req.scope,
        "subject": req.subject,
        "chapter_type": req.chapter_type,
        "intention": author,
        "intention_source": session.state["settings"]["goal_source"],
        "genre": profile.get("genre", ""),
        "audience": profile.get("audience", ""),
        "platform": profile.get("platform", ""),
        "criteria": req.criteria,
        "book_criteria": "",
        "profile_version": session.catalog["profile_version"],
        "standards": rubric(session, route),
        "inspection_items": requested_inspections(session, route),
    }
    if route != "free" and req.scope != "outline":
        common["plan_only"] = profile.get("outline", "")
        common["author_character_notes"] = profile.get("characters", "")
    if route != "free" and (intent := session.state["settings"].get("intent")):
        confirmed = {
            key: intent[key]["text"]
            for key in ("effect", "check")
            if intent[key]["source"] == "author"
        }
        if confirmed:
            common["author_requests_to_verify"] = confirmed
    if route == "free":
        common["criteria"] = []
        common["book_criteria"] = ""
    return common


def find_sources(scope: Scope, questions: list[Probe | LookupHint], core: list[Span], budget: int):
    """Interleave independent channels and volumes; don't rank a proposition by occurrence count."""
    channels = defaultdict(list)
    terms = set()
    raw = span_index(core)

    def remaining(row):
        return split_span(row, raw.get(row.ref, ()))[1]

    hints = [
        q if isinstance(q, LookupHint) else LookupHint(f"lookup.{i}", "lookup", q)
        for i, q in enumerate(questions)
    ]

    def expanded(hint):
        return set(hint.probe.terms).union(
            *(scope.aliases.get(term, ()) for term in hint.probe.terms)
        )

    for hint in hints:
        terms.update(expanded(hint))
    memory = set()
    for term in sorted(terms):
        memory.update(scope.anchors.get(term, ()))
    # Merge independent literal and memory channels only after clipping.
    for ref in sorted(memory, key=scope.positions.__getitem__):
        if remaining(scope.by_ref[ref]):
            i = scope.positions[ref]
            channels[("@memory", scope.context[i].volume)].append(i)
    for term in sorted(terms):
        for i in scope.literal(term):
            row = scope.context[i]
            if any(term in part.text for part in remaining(row)):
                channels[(term, row.volume)].append(i)
    selected = {}
    omitted = {}
    spent = 0

    def retain(part):
        nonlocal spent
        key = (part.ref, part.start, part.end)
        if key in selected:
            return
        cost = 1 + len(packed(part.visible()))
        if spent + cost > budget:
            omitted[key] = part
        else:
            selected[key] = part
            spent += cost

    edges, boundaries = adjoining_text(scope, core)
    for part in edges:
        retain(part)
    pending = []
    for positions in channels.values():
        if positions:
            pending.append(
                list(
                    dict.fromkeys(
                        [positions[0], positions[-1], positions[len(positions) // 2], *positions]
                    )
                )
            )
    for turn in range(max((len(x) for x in pending), default=0)):
        for positions in pending:
            if turn >= len(positions):
                continue
            i = positions[turn]
            row = scope.context[i]
            for j in (i, i - 1, i + 1):
                if j < 0 or j >= len(scope.context):
                    continue
                neighbor = scope.context[j]
                if neighbor.chapter_id != row.chapter_id:
                    continue
                for part in remaining(neighbor):
                    if (part.ref, part.start, part.end) in selected:
                        continue
                    # Bound long hits to their actual words and record any part not returned.
                    if len(packed(part.visible())) > budget - spent and j == i:
                        for term in sorted(terms):
                            offset = part.text.find(term)
                            if offset != -1:
                                left = part.start + offset
                                retain(
                                    part.trim(
                                        max(part.start, left - 240),
                                        min(part.end, left + len(term) + 240),
                                    )
                                )
                    retain(part)
    ordered = merge_intervals(selected.values())
    sent = span_index(ordered)
    skipped = [
        piece for row in omitted.values() for piece in split_span(row, sent.get(row.ref, ()))[1]
    ]
    # Raw question/term strings never cross this boundary. The search can
    # nominate unrestricted literal/alias lookups within the authorized scope,
    # but only exact words cut from the actual core/sent sources may be shown.
    visible = merge_intervals([*core, *ordered])
    requests = []
    witnessed = set()
    for hint in hints:
        found = source_literals(expanded(hint), visible)
        # Keep the pre-existing full retrieval; bound only the metadata.
        # The first eight witnessed terms are source coordinates, not advice.
        matches = found[:8]
        witnessed.update(hit.text for hit in matches)
        requests.append(
            {
                "id": hint.id,
                "origin": hint.origin,
                "purpose": hint.purpose,
                "source_unit": hint.source_unit,
                "source_hash": hint.source_hash,
                "status": "source_bound" if matches else "no_visible_witness",
                "matches": [{**hit.anchor(), "quote": hit.text} for hit in matches],
                "additional_matches": len(found) - len(matches),
            }
        )
    return ordered, {
        "queries": requests,
        "terms": sorted(witnessed),
        "selected": [s.anchor() for s in ordered],
        "omitted": sorted({s.ref for s in skipped}),
        "omitted_ranges": [s.anchor() for s in merge_intervals(skipped)],
        "boundaries": boundaries,
        "searched_paragraphs": len(scope.context),
        "empty": not channels,
    }


def lookup_observations(dependency):
    """Draft receives only scoped source coordinates and constrained intent.

    The public dependency includes full author navigation anchors; keep
    chapter UUID, private raw query and extra source metadata out of prompts.
    """
    return [
        {
            "id": request["id"],
            "origin": request["origin"],
            "source_unit": request["source_unit"],
            "purpose": request["purpose"],
            "status": request["status"],
            "sources": [
                {k: match[k] for k in ("ref", "start", "end", "quote")}
                for match in request["matches"]
            ],
            "additional_matches": request["additional_matches"],
        }
        for request in dependency["queries"]
    ]


@dataclass
class Comparison:
    subjects: list[str]
    rows: list[Span]
    scenes: list[dict]
    missing: int
    volume: str | None

    def pointer(self):
        intervals = [[s.ref, s.start, s.end] for s in self.rows]
        return {
            "id": digest(intervals),
            "volume": self.volume,
            "subjects": self.subjects,
            "intervals": intervals,
            "unverified": self.missing,
        }


def span_key(row):
    return row.index, row.start, row.end


def observations(scope, reading):
    """Group by actual opportunity, not by the number of ways it was found."""
    names = defaultdict(set)
    for term, refs in scope.anchors.items():
        canonical = min(scope.aliases.get(term) or {term})
        for ref in refs:
            names[ref].add(canonical)
    groups = defaultdict(dict)
    uncovered = defaultdict(list)
    classified = {}
    unclassified = 0
    for note, batch in zip(reading.notes, reading.batches, strict=True):
        by_ref = {s.ref: s for s in batch}
        covered = set()
        for ordinal, scene in enumerate(note.scenes):
            left, right = by_ref[scene.first].index, by_ref[scene.last].index
            rows = [s for s in batch if left <= s.index <= right]
            covered.update(s.ref for s in rows)
            key = span_key(rows[0]), span_key(rows[-1]), ordinal
            labels = {scene.topic, *scene.involved, scene.decider, scene.actor}
            labels.update(label for row in rows for label in names[row.ref])
            labels.update(
                term
                for q in note.queries
                for term in q.terms
                if any(term in row.text for row in rows)
            )
            item = scene.model_dump(mode="json")
            classified[key] = (rows, item)
            for label in sorted(labels - {"未知", "不明", "无"}):
                name = min(scope.aliases.get(label) or {label})
                groups[name][key] = (rows, item)
        for row in batch:
            if row.ref not in covered and row.text.strip():
                unclassified += 1
                uncovered[row.volume].append(row)
                for label in names[row.ref]:
                    groups[label][(span_key(row), span_key(row))] = (
                        [row],
                        {"opportunity": "unknown", "first": row.ref, "last": row.ref},
                    )
    # Probe each volume's unclassified text deterministically, without calling a
    # sample exhaustive. Include the neighboring boundary when there is one.
    for rows in uncovered.values():
        sample = min(rows, key=lambda row: digest(row.anchor()))
        for row in [rows[0], sample, rows[-1]]:
            groups["未归属的阅读变化"][(span_key(row), span_key(row))] = (
                [row],
                {"opportunity": "unknown", "first": row.ref, "last": row.ref},
            )
    # A different vocabulary in each volume must not hide the only comparison.
    # Sample independently even when chapter reviews produced no nominations.
    repeated = {key for candidates in groups.values() if len(candidates) > 1 for key in candidates}
    ungrouped = defaultdict(list)
    for key, (rows, item) in classified.items():
        if key not in repeated:
            ungrouped[rows[0].volume].append(key)
    for row_keys in ungrouped.values():
        for key in [row_keys[0], min(row_keys, key=digest), row_keys[-1]]:
            groups["跨卷观察机会抽查"][key] = classified[key]
    return groups, unclassified


def round_robin(comparisons):
    per_volume = defaultdict(deque)
    for comparison in comparisons:
        per_volume[comparison.volume].append(comparison)
    queues = deque(per_volume.values())
    while queues:
        queue = queues.popleft()
        yield queue.popleft()
        if queue:
            queues.append(queue)


def compare_scenes(scope: Scope, reading: ReadPass, budget: int):
    """Baseline, predecessor, current. Merge all nominations of an identical interval.

    The per-volume order is fixed before inference and can therefore be resumed.
    No chapter opinion, rating or popularity filter participates in nomination.
    """
    groups, missing = observations(scope, reading)
    combined = {}
    for subject, candidates in sorted(groups.items()):
        opportunities = [value for _, value in sorted(candidates.items())]
        if len(opportunities) < 2:
            continue
        baseline = opportunities[0]
        for i in range(1, len(opportunities)):
            chosen = [baseline, *opportunities[max(1, i - 1) : i + 1]]
            raw = {span_key(s): s for interval, _ in chosen for s in interval}
            rows = [raw[key] for key in sorted(raw)]
            parts = windows_together(rows, budget)
            for part in parts:
                identity = tuple(span_key(s) for s in part)
                if identity not in combined:
                    combined[identity] = Comparison(
                        [], part, [], missing + len(parts) - 1, chosen[-1][0][-1].volume
                    )
                comparison = combined[identity]
                if subject not in comparison.subjects:
                    comparison.subjects.append(subject)
                for _, note in chosen:
                    if note not in comparison.scenes:
                        comparison.scenes.append(note)
                comparison.missing = max(comparison.missing, missing + len(parts) - 1)
    yield from round_robin(combined.values())


def windows_together(rows, budget):
    """Group authorized text from different chapters for S2, never for initial reading."""
    if len(packed([s.visible() for s in rows])) <= budget:
        return [rows]
    parts = []
    for batch in windows(rows, budget):
        if parts and len(packed([s.visible() for s in parts[-1] + batch])) <= budget:
            parts[-1].extend(batch)
        else:
            parts.append(batch)
    return parts
