"""Bounded segment arithmetic and conservative transport between manuscript editions."""

from collections import defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING

from fastapi import HTTPException

from app.platform import chapter

from .contracts import ReviewRequest

if TYPE_CHECKING:
    from .reading import Span


def anchor_issue():
    return HTTPException(
        409,
        "原选段或截止点已移动、改变或不唯一，请重新选择后再审",
        headers={"X-Review-Reselect": "required"},
    )


def unique_slice(old, new, left, right):
    if old == new:
        return left, right
    quote = old[left:right]
    if not quote:
        raise anchor_issue()
    offset = new.find(quote)
    if (
        offset < 0
        or new.find(quote, offset + 1) >= 0
        or old.find(quote) != left
        or old.find(quote, left + 1) >= 0
    ):
        raise anchor_issue()
    before = old[max(0, left - 24) : left]
    after = old[right : right + 24]
    if (before or after) and not (
        (before and new[:offset].endswith(before))
        or (after and new[offset + len(quote) :].startswith(after))
    ):
        raise anchor_issue()
    return offset, offset + len(quote)


def rebind(req: ReviewRequest, old: list[dict], new: list[dict]):
    from .reading import selection_bounds

    if not req.end:
        return {}
    (a, left), (b, right) = selection_bounds(req, old)
    positions = {p["id"]: i for i, p in enumerate(new)}
    if str(req.end.paragraph_id) not in positions:
        raise anchor_issue()
    end_i = positions[str(req.end.paragraph_id)]
    last = new[end_i]["text"]
    if req.start is None:
        # A chapter cut moves with the identified last piece of visible text.
        # Do not use the hidden suffix as an identifying hint.
        prefix = old[b]["text"][:right]
        if not prefix:
            return {"end": req.end}
        if old[b]["text"] == last:
            end = right
        else:
            _, end = unique_slice(prefix, last, 0, len(prefix))
        return {"end": req.end.model_copy(update={"offset": end})}
    first_i = positions.get(str(req.start.paragraph_id))
    if first_i is None or [p["id"] for p in old[a : b + 1]] != [
        p["id"] for p in new[first_i : end_i + 1]
    ]:
        raise anchor_issue()
    if a == b:
        first, end = unique_slice(old[a]["text"], last, left, right)
    else:
        if [p["text"] for p in old[a + 1 : b]] != [p["text"] for p in new[first_i + 1 : end_i]]:
            raise anchor_issue()
        old_first = old[a]["text"]
        new_first = new[first_i]["text"]
        if not new_first.endswith(old_first[left:]) or not last.startswith(old[b]["text"][:right]):
            raise anchor_issue()
        first = len(new_first) - len(old_first[left:])
        end = right
    return {
        "start": req.start.model_copy(update={"offset": first}),
        "end": req.end.model_copy(update={"offset": end}),
    }


async def rebound_endpoints(ctx, base, version):
    if not base["request"].get("end") or version == base["version"]:
        return {}
    req = ReviewRequest.model_validate(base["request"])
    previous = await chapter(ctx, req.chapter_id, req.version)
    current = await chapter(ctx, req.chapter_id)
    if current["version"] != version:
        raise HTTPException(409, "复审须指定最新稿版")
    return rebind(req, previous["paragraphs"], current["paragraphs"])


def merge_intervals(rows):
    """Coalesce overlapping/adjacent spans without filling invisible gaps."""
    merged = []
    for row in sorted(rows, key=lambda s: (s.index, s.start, s.end)):
        previous = merged[-1] if merged else None
        if previous and previous.ref == row.ref and previous.end >= row.start:
            if (previous.chapter_id, previous.version, previous.paragraph_id) != (
                row.chapter_id,
                row.version,
                row.paragraph_id,
            ):
                raise ValueError("同段引用指向不同稿版")
            overlap = min(previous.end, row.end) - row.start
            if (
                previous.text[row.start - previous.start : row.start - previous.start + overlap]
                != row.text[:overlap]
            ):
                raise ValueError("同一坐标的文字不一致")
            if row.end > previous.end:
                merged[-1] = replace(previous, text=previous.text + row.text[overlap:])
        else:
            merged.append(row)
    return merged


def span_index(rows):
    indexed = defaultdict(list)
    for row in rows:
        indexed[row.ref].append(row)
    return indexed


def split_span(row: Span, targets):
    """Return the exact target intersections and the remaining supporting material."""
    inside = []
    outside = []
    cursor = row.start
    for goal in sorted(targets, key=lambda s: s.start):
        if (goal.chapter_id, goal.version, goal.paragraph_id) != (
            row.chapter_id,
            row.version,
            row.paragraph_id,
        ):
            continue
        left = max(cursor, goal.start)
        right = min(row.end, goal.end)
        if left >= right:
            continue
        if cursor < left:
            outside.append(row.trim(cursor, left))
        inside.append(row.trim(left, right))
        cursor = right
    if cursor < row.end:
        outside.append(row.trim(cursor, row.end))
    return inside, outside


def partition(rows, targets):
    authorized = span_index(targets)
    core = []
    sources = []
    for row in merge_intervals(rows):
        matched, extra = split_span(row, authorized.get(row.ref, ()))
        core.extend(matched)
        sources.extend(extra)
    return core, sources


def adjoining_text(scope, core, radius=240):
    """Carry only visible adjoining text. Describe open clauses on either side."""
    from .reading import tail

    if not core:
        return [], []
    material = []
    boundaries = []
    punctuation = "。！？?!…；\n"
    for piece in core:
        row = scope.by_ref[piece.ref]
        if row.start < piece.start:
            before = row.trim(max(row.start, piece.start - radius), piece.start)
            material.append(before)
            if before.text[-1] not in punctuation:
                stop = next(
                    (i + 1 for i, c in enumerate(piece.text) if c in punctuation), len(piece.text)
                )
                boundaries.append(
                    {
                        "ref": piece.ref,
                        "offset": piece.start,
                        "start": piece.start,
                        "end": piece.start + stop,
                        "closed": before.start == row.start
                        or any(c in punctuation for c in before.text),
                    }
                )
        if piece.end < row.end:
            after = row.trim(piece.end, min(row.end, piece.end + radius))
            material.append(after)
            if piece.text and piece.text[-1] not in punctuation:
                start = max(piece.text.rfind(c) for c in punctuation) + 1
                boundaries.append(
                    {
                        "ref": piece.ref,
                        "offset": piece.end,
                        "start": piece.start + start,
                        "end": piece.end,
                        "closed": after.end == row.end or any(c in punctuation for c in after.text),
                    }
                )
    first = core[0]
    if first.start == scope.by_ref[first.ref].start:
        i = scope.positions[first.ref]
        material.extend(tail(scope.context[max(0, i - 6) : i], radius))
    return partition(material, core)[1], boundaries


def verify_boundaries(opinion, checked, edges, visible):
    from .reading import citation

    if not edges or opinion.finding.status != "verified":
        return
    positions = {s.ref: (s.chapter_id, s.paragraph_id) for s in visible}
    evidence = opinion.finding.evidence + opinion.finding.counter
    for edge in edges:
        ref = edge["ref"]
        if not any(
            (str(e.chapter_id) if e.chapter_id else None, e.paragraph_id) == positions[ref]
            and e.start < edge["end"]
            and edge["start"] < e.end
            for e in evidence
        ):
            continue
        joins = [citation(loc, visible) for loc in checked.joins if loc.ref == ref]
        if not edge["closed"] or not any(j.start < edge["offset"] < j.end for j in joins):
            opinion.finding.status = "pending"
            opinion.finding.reason = "接缝处语句尚未完整回读或缺少跨界原文，语义待核"
            break
