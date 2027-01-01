"""Offline instrument tests, never grade an unseen manuscript or call a model."""

import copy

import pytest

from benchmarks.review import m1_trace as t
from benchmarks.review import m1_trace_controls as ctl


def paint_projection(text, opacity=1):
    # Unit projection only, not a fabricated real screenshot.
    return {
        "text": text,
        "fully_visible": opacity > 0,
        "geometry_visible": True,
        "paint": {
            "status": "observed" if opacity > 0 else "not_visible",
            "reason": "unit_projection"
            if opacity > 0
            else "computed_hidden_or_zero_effective_opacity",
            "styles": [
                {
                    "display": "block",
                    "visibility": "visible",
                    "ancestor_display_hidden": False,
                    "ancestor_visibility_visible": True,
                    "effective_opacity": opacity,
                    "text_fill_alpha": 1,
                }
            ],
            "texts": [{"geometry_visible": True, "boxes": [[0, 0, 1, 1]], "style": 0}],
            "witness": {
                "changed_pixels_by_grapheme": [1 if opacity > 0 else 0],
                "restored_pixel_changes_by_grapheme": [0],
            },
        },
    }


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
        paint_witness={
            "method": "text-mask-raster-v1",
            "dom_restored": True,
            "original_sha256": "unit",
            "restored_sha256": "unit",
        },
        cards=[
            {
                "id": "one",
                "visible_fields": ["judgment"],
                "judgment": "visible",
                "cost": "folded",
                "fields": {"judgment": paint_projection("visible")},
            }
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


def test_actual_dom_header_and_judgment_not_css_or_extracted_values():
    card = {
        "kind": "keep",
        "css_kind": "keep",
        "kind_label": "值得留",
        "kind_label_status": "known",
        "judgment": "保留动作",
        "quote": "原文",
        "visible_fields": ["kind", "judgment", "quote"],
        "fields": {
            "kind": {"text": "建议重看 · 人物选择\n文学编辑", "fully_visible": True},
            "judgment": {"text": "删掉动作", "fully_visible": True},
            "quote": {"text": "章名 · 版 2　被更换的原文", "fully_visible": True},
        },
    }
    actual = t.compare_front({"kind": "keep", "judgment": "保留动作", "quote": "原文"}, card)
    assert actual["first_boundary_difference"] == "viewport"
    assert {(x["field"], x["browser"]) for x in actual["differences"]} == {
        ("kind", "revisit"),
        ("judgment", "删掉动作"),
        ("quote", "被更换的原文"),
    }
    assert not actual["measurement_gaps"]
    card["fields"]["kind"]["text"] = "再看看 · 人物选择\n文学编辑"
    assert t.compare_front({"kind": "revisit"}, card)["matched_fields"] == ["kind"]
    card["fields"]["kind"]["text"] = "值得留 · 人物选择\n文学编辑"
    assert t.compare_front({"kind": "keep"}, card)["matched_fields"] == ["kind"]


def test_unrecognized_missing_and_offscreen_are_gaps_not_matches_or_faults():
    card = {
        "kind": "keep",
        "judgment": "正确",
        "visible_fields": ["kind", "judgment", "quote"],
        "fields": {
            "kind": {"text": "未知 · 值得留", "fully_visible": True},
            "judgment": {"fully_visible": True},
            "quote": {"text": "章名 · 版 2　原文", "fully_visible": False},
        },
    }
    actual = t.compare_front({"kind": "keep", "judgment": "正确", "quote": "原文"}, card)
    assert not actual["matched_fields"] and not actual["differences"]
    assert actual["first_boundary_difference"] is None
    assert {x["field"]: x["reason"] for x in actual["measurement_gaps"]} == {
        "kind": "unrecognized_label",
        "judgment": "raw_dom_missing",
        "quote": "not_fully_visible",
    }
    assert not t.compare_front({"kind": "keep"}, None)["matched_fields"]


def test_no_original_artifact_is_measurement_gap_not_zero(tmp_path):
    path = tmp_path / "no-such-file.json"
    out = tmp_path / "trace"
    assert t.main(["--capture", str(path), "--viewport", str(path), "--out", str(out)]) == 2
    import json

    r = json.loads((out / "summary.json").read_text())
    assert r["viewport_status"] == "unavailable"
    assert r["observed_api_dom_differences"] is None
    assert r["missing_artifacts"] == ["capture", "viewport"]


def test_actual_browser_path_requires_raster_evidence_even_when_geometry_and_raw_text_agree():
    r = {"run_id": "run", "report_revision": 1, "first_screen": ["card"]}
    v = {
        "mode": "browser",
        "run_id": "run",
        "report_revision": 1,
        "width": 1440,
        "height": 900,
        "scroll_y": 0,
        "panel_scroll": 0,
        "cards": [
            {
                "id": "card",
                "visible_fields": ["judgment"],
                "fields": {"judgment": {"text": "same", "fully_visible": True}},
            }
        ],
    }
    card = t.viewport(r, v)["card"]
    assert t.compare_front({"judgment": "same"}, card)["matched_fields"] == []
    v["paint_witness"] = {
        "method": "text-mask-raster-v1",
        "dom_restored": True,
        "original_sha256": "unit",
        "restored_sha256": "unit",
    }
    v["cards"][0]["fields"]["judgment"] = paint_projection("same", opacity=0)
    # Even an old/incorrect derived fully_visible marker cannot override optical evidence.
    v["cards"][0]["fields"]["judgment"]["fully_visible"] = True
    actual = t.compare_front({"judgment": "same"}, t.viewport(r, v)["card"])
    assert actual["matched_fields"] == [] and actual["differences"] == []
    assert actual["measurement_gaps"][0]["reason"].startswith("paint_unobserved:")
    v["cards"][0]["fields"]["judgment"] = paint_projection("same")
    assert t.compare_front({"judgment": "same"}, t.viewport(r, v)["card"])["matched_fields"] == [
        "judgment"
    ]


def test_optical_witness_rejects_ancestor_hidden_fill_and_zero_contribution():
    from benchmarks.review.m1_route_paint import demonstrated

    original = paint_projection("示例")
    assert demonstrated(original, True)
    assert not demonstrated(original, False)
    for key, value in (
        ("effective_opacity", 0),
        ("ancestor_display_hidden", True),
        ("ancestor_visibility_visible", False),
        ("text_fill_alpha", 0),
    ):
        altered = copy.deepcopy(original)
        altered["paint"]["styles"][0][key] = value
        assert not demonstrated(altered, True)
    for key, value in (
        ("changed_pixels_by_grapheme", [0]),
        ("restored_pixel_changes_by_grapheme", [1]),
    ):
        altered = copy.deepcopy(original)
        altered["paint"]["witness"][key] = value
        assert not demonstrated(altered, True)
