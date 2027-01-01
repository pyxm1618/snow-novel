"""Offline instrument tests, never grade an unseen manuscript or call a model."""

import copy

import pytest

from benchmarks.review import m1_trace as t
from benchmarks.review import m1_trace_controls as ctl


def test_control_suite_uses_observed_deltas_not_scenario_labels():
    base, mutations = ctl.control_copies()
    pristine = copy.deepcopy(base)
    expected = {
        "retained": None,
        "unrelated_metadata": None,
        "highlight_lost_in_draft": "draft",
        "reversed_and_scored": "draft",
        "valid_opinion_held": "check",
        "api_browser_disagree": "viewport",
        "not_observed": None,
    }
    for case, actual in mutations.items():
        result = ctl.compare(base, actual)
        assert result["first_difference"] == expected[case]
        assert (result["status"] == "partial") == (case == "not_observed")
    assert base == pristine
    changed = copy.deepcopy(mutations["reversed_and_scored"])
    changed["stages"]["read"]["effect"] = "changed"
    assert ctl.compare(base, changed)["first_difference"] == "read"


def test_stage_boundaries_score_selection_and_compare():
    base, _ = ctl.control_copies()
    for stage in ctl.STAGES:
        new = copy.deepcopy(base)
        new["stages"][stage] = {**base["stages"][stage], "fault": "observable copy"}
        assert ctl.compare(base, new)["first_difference"] == stage
    new = copy.deepcopy(base)
    new["stages"]["read"] = None
    new["stages"]["grade"]["score"] = 2
    r = ctl.compare(base, new)
    assert r["status"] == "partial"
    assert r["first_difference"] is None
    assert r["first_observed_difference"] == "grade"
    assert "read" in r["unobserved"]


def test_viewport_wrong_run_raises_and_hidden_text_is_not_an_observed_difference():
    r = {"run_id": "a", "report_revision": 1, "first_screen": ["one"]}
    v = {
        "run_id": "b",
        "report_revision": 1,
        "mode": "browser",
        "width": 800,
        "height": 600,
        "scroll_y": 0,
        "panel_scroll": 0,
        "cards": [],
    }
    with pytest.raises(ValueError):
        t.viewport(r, v)
    v.update(
        run_id="a",
        cards=[
            {"id": "one", "visible_fields": ["judgment"], "judgment": "visible", "cost": "folded"}
        ],
    )
    vq = t.viewport(r, v)["one"]
    d = t.compare_front({"judgment": "visible", "cost": "different"}, vq)
    assert d["differences"] == []
    assert "cost" in d["not_visible_or_not_sampled"]
    assert t.compare_front({"judgment": "old"}, vq)["differences"][0]["field"] == "judgment"


def test_unique_exact_source_is_not_a_semantic_verdict():
    anchor = {
        "ref": "p1",
        "start": 0,
        "quote": "abc",
        "verified_chapter_location": {"chapter_id": "c", "version": 1, "paragraph_id": "x"},
    }
    effects = [
        {"id": "r.1", "route": "r", "source": anchor},
        {"id": "r.2", "route": "r", "source": dict(anchor, ref="p2")},
    ]
    draft = {"id": "c", "route": "r", "evidence": [dict(anchor)]}
    result = t.link_effects(effects, [draft])
    assert result[0]["link"] == "same_source_only" and result[0]["candidate_ids"] == ["c"]
    assert result[1]["link"] == "no_explicit_source_link"
    result = t.link_effects(effects, [draft, {**draft, "id": "d"}])
    assert result[0]["link"] == "multiple_candidates_same_source"
    for wrong in (None, {"chapter_id": "c", "version": 2, "paragraph_id": "x"}):
        bad = {**draft, "evidence": [dict(anchor, verified_chapter_location=wrong)]}
        assert t.link_effects(effects, [bad])[0]["link"] == "no_explicit_source_link"


def test_relative_order_and_membership_do_not_hide_behind_matched_field_texts():
    assert t.layout_differences(["a", "b"], ["b", "c", "a"]) == [
        {"issue": "extra_dom_id", "id": "c"},
        {"issue": "relative_order_differs", "api": ["a", "b"], "dom": ["b", "a"]},
    ]
    assert t.layout_differences(["a", "b"], ["a"]) == [{"issue": "api_id_not_in_sample", "id": "b"}]
    assert t.layout_differences(["a"], ["a"]) == []


def test_source_observation_requires_matching_chapter_version_and_exact_location():
    loc = {"ref": "p1", "start": 1, "quote": "two"}
    chapter = {"id": "c", "version": 3, "paragraphs": [{"id": "x", "text": "$two$"}]}
    target = [
        {"chapter_id": "c", "version": 3, "paragraph_id": "x", "ref": "p1", "start": 0, "end": 5}
    ]
    assert (
        t.source_observation(loc, target, chapter)["verified_chapter_location"]["paragraph_id"]
        == "x"
    )
    for changed in ({**loc, "start": 0}, {**loc, "quote": "TWO"}, {**loc, "ref": "p2"}):
        assert t.source_observation(changed, target, chapter)["verified_chapter_location"] is None
    assert (
        t.source_observation(loc, target, {**chapter, "version": 4})["verified_chapter_location"]
        is None
    )
