"""Explicit finite comparison proof, independent of extended/first/whole scope.

This module binds declared occurrences and independent coverage to the actual
frozen edition. It does not infer repetition or factual truth from word matches.
"""

from itertools import combinations

from .anchors import merge_intervals
from .comparison_plan import planned_proof
from .reading import ScopeError, citation

BOUNDED_HOLD = "有限比较须独立核定具体范围与各处观察"


def location(evidence):
    return (str(evidence.chapter_id), evidence.version, evidence.paragraph_id)


def separate_occurrences(indices, support):
    """Two ordinal names for the same or overlapping text are not two witnesses."""
    if len(indices) < 2 or len(set(indices)) != len(indices) or any(i >= len(support) for i in indices):
        return False
    return all(
        location(a) != location(b) or a.end <= b.start or b.end <= a.start
        for a, b in combinations((support[i] for i in indices), 2)
    )


def covers(chapter, version, paragraph, start, end, witnesses):
    intervals = sorted(
        (e.start, e.end) for e in witnesses
        if location(e) == (str(chapter), version, paragraph)
    )
    cursor = start
    for left, right in intervals:
        if left <= cursor:
            cursor = max(cursor, right)
    return cursor >= end


def covers_evidence(e, witnesses):
    return covers(e.chapter_id, e.version, e.paragraph_id, e.start, e.end, witnesses)


def bounded_witness(opinion, check, core, full_target, *, visible=None, authorized=()):
    """Require independent complete local scope and distinct linked occurrences.

    The relevant frozen region is the contiguous interval named by independent
    witnesses, including actual support and counterexamples. Every target slice
    inside that interval must be visible and witnessed; a gap cannot be filled
    from another edition, input batch or a neighboring quotation.
    """
    proof = check.semantic.local_scope if check.semantic else None
    indices = opinion.comparison_occurrences
    plan = getattr(opinion, "comparison_plan", None)
    if not indices and not plan and not (proof and (proof.occurrences or proof.counterexamples or
                                                    getattr(proof, "plan_audit", None))):
        return None, []
    if (
        not proof or proof.occurrences is None or check.checked_extent != "local"
        or opinion.extent not in {"local", "recurring"}
        or not opinion.comparison_eligible
        or proof.boundary not in getattr(opinion.finding, proof.field)
        or (indices and set(indices) != set(proof.occurrences))
        or not separate_occurrences(proof.occurrences, opinion.finding.evidence)
    ):
        return BOUNDED_HOLD, []
    if plan:
        return planned_proof(opinion, proof, core, full_target, visible if visible is not None else core,
                             authorized)
    if getattr(proof, "plan_audit", None):
        # A Check cannot create an original scope declaration after the fact.
        return BOUNDED_HOLD, []
    try:
        witnessed = [citation(loc, core) for loc in proof.sources]
        counters = [(item.relation, citation(item.source, core)) for item in proof.counterexamples]
    except ScopeError:
        return BOUNDED_HOLD, []
    referenced = [*opinion.finding.evidence, *opinion.finding.counter,
                  *(evidence for _, evidence in counters)]
    if any(not covers_evidence(e, witnessed) for e in referenced):
        return BOUNDED_HOLD, []
    # Citation has already bound each witness to visible, same-edition text.
    # Recover its ordered *codepoint* interval, not whole paragraph boundaries.
    visible = merge_intervals(core)
    starts, ends = [], []
    for e in witnessed:
        matches = {
            row.index for row in visible
            if location(e) == (str(row.chapter_id), row.version, row.paragraph_id)
            and row.start <= e.start and e.end <= row.end
        }
        if len(matches) != 1:
            return BOUNDED_HOLD, []
        index = next(iter(matches))
        starts.append((index, e.start))
        ends.append((index, e.end))
    if not starts:
        return BOUNDED_HOLD, []
    first, last = min(starts), max(ends)
    target = merge_intervals(
        row for row in (full_target or core) if first[0] <= row.index <= last[0]
    )
    required = []
    for row in target:
        left = max(row.start, first[1]) if row.index == first[0] else row.start
        right = min(row.end, last[1]) if row.index == last[0] else row.end
        if left < right:
            required.append((row, left, right))
    if not required or any(
        not covers(row.chapter_id, row.version, row.paragraph_id, left, right, witnessed)
        for row, left, right in required
    ):
        return BOUNDED_HOLD, []
    if any(relation == "contradicts" for relation, _ in counters):
        return "有限比较有独立核对确认的反证，暂不采用此判断", [e for _, e in counters]
    return None, [e for _, e in counters]
