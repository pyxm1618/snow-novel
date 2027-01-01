"""Bound A/B fixture controls, separate source labels, and conservative gaps."""

from copy import deepcopy

import pytest

from benchmarks.review.m1_ab import check_control, citation_parts, source_fields
from benchmarks.review.m1_trace import compare_front


@pytest.mark.parametrize(
    "arm,changes",
    [
        ("pending-verdict", {"support", "reason", "verdict"}),
        ("support-only", {"support", "reason"}),
    ],
)
def test_only_literary_check_response_fields_change(arm, changes):
    base = {
        "checks": [
            {
                "id": "literary.test.1",
                "support": True,
                "verdict": "supported",
                "reason": "base",
                "safe": True,
            }
        ]
    }
    pristine = deepcopy(base)
    got = check_control(base, arm)
    assert base == pristine
    assert {k for k, v in base["checks"][0].items() if got["checks"][0][k] != v} == changes
    assert got["checks"][0]["support"] is False


def test_citation_fields_are_independent_and_source_selected_from_catalog_and_evidence():
    chapter = {"id": "ch", "version": 2, "paragraphs": [{"id": "p", "text": "abcdefgh"}]}
    catalog = {"chapters": [{"id": "ch", "version": 2}]}
    first = {
        "chapter_id": "ch",
        "version": 2,
        "paragraph_id": "p",
        "start": 0,
        "end": 3,
        "quote": "abc",
    }
    actual = {**first, "start": 3, "end": 8, "quote": "defgh"}
    finding = {"evidence": [first, actual]}
    front = {"quote": "efg"}
    expected = source_fields(chapter, catalog, finding, front)
    assert expected == {"quote_chapter": 1, "quote_version": 2, "quote": "efg", "source": actual}
    assert (
        source_fields(chapter, catalog, {**finding, "checked_support": first}, front)["quote"]
        == "abc"
    )
    with pytest.raises(ValueError, match="source edition"):
        source_fields(
            chapter, catalog, {**finding, "checked_support": {**first, "version": 3}}, front
        )
    assert citation_parts("第1章 · 版 3　efg") == {
        "quote_chapter": 1,
        "quote_version": 3,
        "quote": "efg",
    }
    assert citation_parts("原章节 · 版 2　efg")["quote_chapter"] is None
    assert citation_parts("第1章 · 版 未知　efg")["quote_version"] is None


@pytest.mark.parametrize(
    "text,field,value",
    [
        ("第2章 · 版 2　原引", "quote_chapter", 2),
        ("第1章 · 版 3　原引", "quote_version", 3),
    ],
)
def test_label_only_reversal_and_hidden_citation_not_a_semantic_mismatch(text, field, value):
    api = {"quote": "原引", "quote_chapter": 1, "quote_version": 2}
    card = {"visible_fields": ["quote"], "fields": {"quote": {"text": text, "fully_visible": True}}}
    observed = compare_front(api, card)
    assert observed["differences"] == [{"field": field, "api": api[field], "browser": value}]
    assert len(observed["matched_fields"]) == 2
    card["fields"]["quote"]["fully_visible"] = False
    result = compare_front(api, card)
    assert result["differences"] == [] and not result["matched_fields"]
    assert len(result["measurement_gaps"]) == 3


def test_unbound_source_identity_cannot_count_as_observed():
    card = {
        "visible_fields": ["quote"],
        "fields": {"quote": {"text": "第1章 · 版 2　原引", "fully_visible": True}},
    }
    result = compare_front({"quote": "原引", "quote_chapter": None, "quote_version": None}, card)
    assert result["matched_fields"] == ["quote"]
    assert {g["field"] for g in result["measurement_gaps"]} == {"quote_chapter", "quote_version"}


def test_first_seal_rejects_wrong_manuscript_receipts_or_identity_before_product_expectation():
    from benchmarks.review.m1_ab import validate_first_evidence
    from benchmarks.review.stimuli import BAR, SOUND

    chapter = {"id": "ch", "version": 2, "paragraphs": [{"text": BAR}, {"text": SOUND}]}
    report = {
        "run_id": "original",
        "report_revision": 1,
        "parent_id": None,
        "stage": "published",
        "status": "partial",
        "chapter_id": "ch",
        "version": 2,
        "front": [],
        "findings": [],
        "assessments": [],
        "first_screen": [],
        "gaps": [],
    }
    publication = {
        k: report[k] for k in ("front", "findings", "assessments", "first_screen", "gaps")
    }
    publication["source_run_id"] = "original"
    meta = {"catalog_version": 1, "revision": 2, "memory_version": 2, "profile_version": 0}
    capture = {
        "chapter": chapter,
        "report": report,
        "catalog": {**meta, "chapters": [{"id": "ch", "version": 2}]},
        "trace": {**meta, "calls": [], "reports": [publication]},
        "wire": [],
        "fixture_mode": "default",
    }
    with pytest.raises(RuntimeError, match="receipt count"):
        validate_first_evidence(capture)
    wrong = deepcopy(capture)
    wrong["chapter"]["paragraphs"][0]["text"] = "another manuscript"
    with pytest.raises(ValueError, match="Wrong fixed public manuscript"):
        validate_first_evidence(wrong)
    wrong = deepcopy(capture)
    wrong["trace"]["reports"][0]["source_run_id"] = "different"
    with pytest.raises(ValueError, match="publication identity mismatch"):
        validate_first_evidence(wrong)
    wrong = deepcopy(capture)
    wrong["catalog"]["chapters"][0]["version"] = 3
    with pytest.raises(ValueError, match="catalog/version"):
        validate_first_evidence(wrong)
