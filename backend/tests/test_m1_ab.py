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


def ab_projection(monkeypatch, variant="support-only"):
    """Pure localization projection; not actual raw/provider receipt evidence."""
    from benchmarks.review import m1_ab as ab
    from benchmarks.review.stimuli import BAR, SOUND

    old = {
        "checks": [
            {
                "id": "literary.one",
                "support": True,
                "verdict": "supported",
                "reason": "base",
                "safe": True,
            }
        ]
    }
    changed = ab.check_control(old, variant)
    changed_row = changed["checks"][0]
    steps = [
        ("literary", "read"),
        ("commercial", "read"),
        ("free", "read"),
        ("literary", "probe"),
        ("literary", "draft"),
        ("literary", "check"),
        ("commercial", "probe"),
        ("commercial", "draft"),
        ("commercial", "check"),
        ("commercial", "score"),
        ("free", "probe"),
        ("free", "draft"),
        ("joint", "priority"),
    ]
    calls = []
    wire = []
    baselines = {}
    for i, (lane, stage) in enumerate(steps):
        receipt = f"call-{i}"
        provider = f"provider-{i}"
        actual = changed if i == 5 else {"answer": i}
        baseline = old if i == 5 else actual
        baselines[i] = baseline
        calls.append(
            {
                "route": lane,
                "stage": stage,
                "id": receipt,
                "provider_id": provider,
                "input_hash": f"input-{i}",
                "answer_hash": f"answer-{i}",
            }
        )
        wire.append({"request": str(i), "reply": {"id": provider}, "unit": actual})
    monkeypatch.setattr(
        ab,
        "unpack",
        lambda w: (
            "Checks" if w["request"] == "5" else "unit",
            {"index": int(w["request"])},
            "",
            w["unit"],
        ),
    )
    monkeypatch.setattr(
        ab, "fixture_answer", lambda schema, inputs, system, omit=False: baselines[inputs["index"]]
    )
    rows = [
        {
            "candidate": {
                "route": "literary",
                "id": "literary.one",
                "judgment": "保留抽回半寸的动作",
                "evidence": [{"quote": BAR, "verified_chapter_location": {"id": "p"}}],
            },
            "disposition": {"status": "pending", "where": "detail"},
            "api_first_position": None,
            "published_finding": {"status": "pending"},
            "checks": [{"receipt": "call-5", **changed_row}],
        },
        {
            "candidate": {"route": "commercial", "id": "commercial.one"},
            "disposition": {"status": "kept", "where": "first"},
            "api_first_position": 1,
            "published_finding": {"status": "verified"},
        },
    ]
    grades = [
        {"route": "literary", "dimension": d, "score": None, "finding_ids": []}
        for d in ("文学完成度", "作者意图达成")
    ]
    grades.append(
        {
            "route": "commercial",
            "dimension": "连载吸引力",
            "score": 7,
            "finding_ids": ["commercial.one"],
        }
    )
    capture = {
        "chapter": {"paragraphs": [{"text": BAR}, {"text": SOUND}]},
        "report": {"assessments": grades, "status": "partial", "gaps": [1, 2, 3, 4]},
        "trace": {
            "calls": calls,
            "seals": [
                {"receipt": "call-5", "stage": "checked", "checks": [{**changed_row, "joins": []}]}
            ],
        },
        "wire": wire,
        "check_control": None,
    }
    return capture, rows, old, changed


@pytest.mark.parametrize(
    "variant,fields",
    [
        ("support-only", ["reason", "support"]),
        ("pending-verdict", ["reason", "support", "verdict"]),
    ],
)
def test_undeclared_bound_check_deviation_is_localized_but_not_a_pass(monkeypatch, variant, fields):
    from benchmarks.review.m1_ab import control_observation

    c, rows, _, _ = ab_projection(monkeypatch, variant)
    observed = control_observation(c, rows)
    assert observed["arm"] is None and observed["experiment"] == "not_met"
    assert observed["first_observed_difference"] == "check"
    proof = observed["proof"]
    assert proof["source"] == "unannounced_fixture_deviation" and proof["bound_outcome_established"]
    assert proof["changed_fields"] == fields
    assert (
        proof["changed_check_receipt"] == "call-5"
        and len(proof["other_responses_same_fixture_given_actual_inputs"]) == 12
    )


@pytest.mark.parametrize(
    "fault",
    [
        "prior-response",
        "second-response",
        "other-check-field",
        "wrong-seal",
        "wrong-candidate",
        "wrong-outcome",
        "unbound-source",
    ],
)
def test_undeclared_partial_proof_does_not_guess_check(monkeypatch, fault):
    from benchmarks.review.m1_ab import control_observation

    c, rows, _, _ = ab_projection(monkeypatch)
    if fault == "prior-response":
        c["wire"][0]["unit"] = {"different": True}
    elif fault == "second-response":
        c["wire"][9]["unit"] = {"different": True}
    elif fault == "other-check-field":
        c["wire"][5]["unit"] = deepcopy(c["wire"][5]["unit"])
        c["wire"][5]["unit"]["checks"][0]["safe"] = False
    elif fault == "wrong-seal":
        c["trace"]["seals"][0]["checks"][0]["support"] = True
    elif fault == "wrong-candidate":
        rows[0]["candidate"]["id"] = "literary.other"
    elif fault == "wrong-outcome":
        c["report"]["assessments"][0]["score"] = 7
    else:
        rows[0]["candidate"]["evidence"][0]["verified_chapter_location"] = None
    got = control_observation(c, rows)
    assert (
        got["first_observed_difference"] is None
        and got["proof"] is None
        and got["experiment"] == "unknown"
    )


def test_named_control_still_needs_exact_declared_response_and_binding(monkeypatch):
    from app.editorial.policy import digest
    from benchmarks.review.m1_ab import control_observation

    c, rows, old, changed = ab_projection(monkeypatch)
    c["check_control"] = {
        "arm": "support-only",
        "provider_id": "provider-5",
        "request_sha256": digest(b"5"),
        "before": old,
        "after": changed,
    }
    result = control_observation(c, rows)
    assert result["proof"]["source"] == "declared_fixture_control" and result["experiment"] == "met"
    c["check_control"]["request_sha256"] = "incorrect"
    assert control_observation(c, rows)["proof"] is None


def test_normal_responses_without_deviation_do_not_report_a_first_difference(monkeypatch):
    from benchmarks.review.m1_ab import control_observation

    c, rows, old, _ = ab_projection(monkeypatch)
    c["wire"][5]["unit"] = old
    c["report"]["assessments"][0]["score"] = 7
    c["report"]["assessments"][1]["score"] = 7
    rows[0].update(
        disposition={"status": "kept", "where": "first"},
        api_first_position=1,
        published_finding={"status": "verified"},
    )
    assert control_observation(c, rows)["experiment"] == "met"
    assert control_observation(c, rows)["first_observed_difference"] is None
