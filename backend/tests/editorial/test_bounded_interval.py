"""Exact half-open coordinates of independently witnessed finite comparisons.

All text is original synthetic material, not a model response or a quality sample.
"""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.editorial.assessment import LocalScopeReview
from app.editorial.bounded_scope import BOUNDED_HOLD, bounded_witness
from app.editorial.reading import Locator, Span, citation


def row(index, text):
    return Span(f"p{index + 1}", "3a42cd79-c85f-4520-a153-dbe593e4fbd4",
                3, f"row-{index}", None, index, 0, text)


def locator(span, left=None, right=None):
    left = span.start if left is None else left
    right = span.end if right is None else right
    return Locator(ref=span.ref, quote=span.trim(left, right).text, start=left)


@pytest.mark.parametrize("case,expected", [
    ("interior_ends", None),
    ("reordered_sources", None),
    ("same_paragraph", None),
    ("adjacent_visible_parts", None),
    ("trimmed_visible_boundary", None),
    ("missing_middle_point", BOUNDED_HOLD),
    ("missing_middle_paragraph", BOUNDED_HOLD),
    ("missing_early_evidence", BOUNDED_HOLD),
    ("missing_late_counter", BOUNDED_HOLD),
    ("missing_single_paragraph_gap", BOUNDED_HOLD),
    ("wrong_version", BOUNDED_HOLD),
    ("outside_cut", BOUNDED_HOLD),
    ("same_occurrence", BOUNDED_HOLD),
    ("overlap_occurrence", BOUNDED_HOLD),
    ("wrong_scope", BOUNDED_HOLD),
    ("nonlocal_check", BOUNDED_HOLD),
    ("unlicensed_trend", BOUNDED_HOLD),
    ("remote_counter_hull_gap", BOUNDED_HOLD),
    ("counter_contradicts", "有限比较有独立核对确认的反证，暂不采用此判断"),
])
def test_finite_comparison_covers_its_exact_witness_interval(case, expected):
    # astral codepoint and nonzero offsets exercise Python's codepoint contract.
    a = row(0, "附注🌙甲项已登记。")
    middle = row(1, "核读表册，随后转录。")
    b = row(2, "乙项已登记。另有附注")
    core = full = [a, middle, b]
    evidence = [citation(locator(a, 3, a.end), core), citation(locator(b, 0, 6), core)]
    counter = []
    sources = [locator(a, 3, a.end), locator(middle), locator(b, 0, 6)]
    counters = []
    if case == "reordered_sources":
        sources.reverse()
    if case in {"same_paragraph", "missing_single_paragraph_gap"}:
        a = row(0, "旁注🌙甲记录。间隔。乙记录。余记")
        core = full = [a]
        evidence = [citation(locator(a, 3, 7), core), citation(locator(a, 10, 14), core)]
        sources = [locator(a, 3, 14)] if case == "same_paragraph" else [
            locator(a, 3, 7), locator(a, 10, 14)]
    if case == "adjacent_visible_parts":
        core = [a.trim(0, 5), a.trim(5, a.end), middle, b]
    if case == "trimmed_visible_boundary":
        core = [a.trim(2, a.end), middle, b.trim(0, 7)]
        full = core
    if case == "missing_middle_point":
        sources[1:2] = [locator(middle, 0, 3), locator(middle, 4, middle.end)]
    if case == "missing_middle_paragraph":
        sources.pop(1)
    if case == "missing_early_evidence":
        sources[0] = locator(a, 4, a.end)
    if case in {"missing_late_counter", "counter_contradicts"}:
        counter = [citation(locator(b, 6, 8), core)]
        counters = [{"source": locator(b, 6, 8), "relation":
                     "contradicts" if case == "counter_contradicts" else "qualifies"}]
        if case == "counter_contradicts":
            sources.append(locator(b, 6, 8))
    if case == "wrong_version":
        core = [replace(a, version=4), middle, b]
    if case == "outside_cut":
        core = [a, middle, b.trim(0, 5)]
    if case == "same_occurrence":
        evidence[1] = evidence[0]
    if case == "overlap_occurrence":
        evidence[1] = citation(locator(a, 5, a.end), core)
    if case == "remote_counter_hull_gap":
        extra = row(4, "独立记号。")
        full = core = [a, middle, b, row(3, "此段没有覆盖。"), extra]
        counter = [citation(locator(extra), core)]
        sources.append(locator(extra))
        counters = [{"source": locator(extra), "relation": "qualifies"}]

    proof = LocalScopeReview(
        field="judgment", boundary="无关范围" if case == "wrong_scope" else "这两处记录",
        occurrences=[0, 1], sources=sources, counterexamples=counters,
    )
    opinion = SimpleNamespace(
        comparison_occurrences=[0, 1], comparison_eligible=case != "unlicensed_trend",
        extent="local", finding=SimpleNamespace(
            judgment="只比较这两处记录", evidence=evidence, counter=counter),
    )
    check = SimpleNamespace(
        checked_extent="whole" if case == "nonlocal_check" else "local",
        semantic=SimpleNamespace(local_scope=proof),
    )
    result, actual_counter = bounded_witness(opinion, check, core, full)
    assert result == expected
    assert actual_counter == (counter if case == "counter_contradicts" else [])
