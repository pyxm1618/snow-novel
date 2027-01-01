"""Explicit finite comparison proof, independent of extended/first/whole scope.

This module binds declared occurrences and independent coverage to the actual
frozen edition. It does not infer repetition or factual truth from word matches.
"""

from itertools import combinations

from .anchors import merge_intervals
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


def bounded_witness(opinion, check, core, full_target):
    """Require independent complete local scope and distinct linked occurrences.

    The relevant frozen region is the contiguous interval named by independent
    witnesses, including actual support and counterexamples. Every target slice
    inside that interval must be visible and witnessed; a gap cannot be filled
    from another edition, input batch or a neighboring quotation.
    """
    proof = check.semantic.local_scope if check.semantic else None
    indices = opinion.comparison_occurrences
    if not indices and not (proof and (proof.occurrences or proof.counterexamples)):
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
    try:
        witnessed = [citation(loc, core) for loc in proof.sources]
        counters = [(item.relation, citation(item.source, core)) for item in proof.counterexamples]
    except ScopeError:
        return BOUNDED_HOLD, []
    referenced = [*opinion.finding.evidence, *opinion.finding.counter,
                  *(evidence for _, evidence in counters)]
    if any(not covers_evidence(e, witnessed) for e in referenced):
        return BOUNDED_HOLD, []
    indices = [
        row.index for row in core
        if any(location(e) == (str(row.chapter_id), row.version, row.paragraph_id)
               and row.start <= e.start and e.end <= row.end for e in witnessed)
    ]
    if not indices:
        return BOUNDED_HOLD, []
    target = merge_intervals(
        row for row in (full_target or core) if min(indices) <= row.index <= max(indices)
    )
    if not target or any(
        not covers(row.chapter_id, row.version, row.paragraph_id, row.start, row.end, witnessed)
        for row in target
    ):
        return BOUNDED_HOLD, []
    if any(relation == "contradicts" for relation, _ in counters):
        return "有限比较有独立核对确认的反证，暂不采用此判断", [e for _, e in counters]
    return None, [e for _, e in counters]
