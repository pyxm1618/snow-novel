"""Pure comparison checks; actual browser controls run via m1_route.sh."""

import copy
from hashlib import sha256

import pytest

from benchmarks.review.m1_route_test import (
    FIRST_ARTIFACTS,
    finalize_interaction,
    observe_view,
    save,
)


def example():
    # This independently exercises the capture summary contract; it does not
    # replace the browser's real text/visibility capture or the separate trace.
    front = {
        "id": "f",
        "judgment": "保留抽回动作",
        "effect": "表现迟疑",
        "condition": "尚不揭名",
        "priority_reason": "先表明态度",
        "cost": "失去回旋",
        "quote": "抽回门闩",
    }
    finding = {**front, "kind": "keep", "evidence": [{"quote": front["quote"]}]}
    card = {
        **front,
        "kind": "keep",
        "css_kind": "keep",
        "visible_fields": [*[k for k in front if k != "id"], "kind"],
    }
    return (
        {"first_screen": ["f"], "front": [front], "findings": [finding]},
        {"cards": [card], "ui_received_same_first_report": True},
    )


@pytest.mark.parametrize(
    "changes,hidden,expected",
    [
        ({}, None, []),
        ({"kind": "revisit"}, None, [("kind", "mismatch"), ("css_kind", "mismatch")]),
        ({"judgment": "删除抽回动作"}, None, [("judgment", "mismatch")]),
        ({"kind": None}, None, [("kind", "unavailable")]),
        ({}, "kind", [("kind", "not_visible")]),
    ],
)
def test_m1_route_capture_keeps_product_discrepancies(changes, hidden, expected):
    report, screen = example()
    prior = copy.deepcopy(report)
    screen["cards"][0].update(changes)
    if hidden:
        screen["cards"][0]["visible_fields"].remove(hidden)
    got = observe_view(report, screen)
    assert [(r["field"], r["status"]) for r in got] == expected
    assert report == prior


def test_m1_route_missing_card_observation_not_acquisition_failure():
    report, screen = example()
    screen["cards"].clear()
    assert observe_view(report, screen) == [
        {
            "id": None,
            "field": "primary_ids",
            "expected": ["f"],
            "observed": [],
            "status": "mismatch",
        }
    ]


def test_m1_route_duplicate_identity_or_wrong_response_still_fails_acquisition():
    report, screen = example()
    screen["cards"].append(screen["cards"][0])
    with pytest.raises(AssertionError):
        observe_view(report, screen)
    screen["cards"].pop()
    screen["ui_received_same_first_report"] = False
    with pytest.raises(AssertionError):
        observe_view(report, screen)


def first_stage(folder, *, read_stage="read"):
    binding = {"run_id": "first", "chapter_version": 2}
    summary = {"D": {"interaction_status": "pending", "observations": [], "evidence": []}}
    save(folder / "first-binding.json", binding)
    save(folder / "first-summary.json", summary)
    # These after-first-seal unit controls intentionally use placeholders,
    # not real author receipts. The frozen editorial-5 M1 trace contains a
    # seals array with read/read_sealed; editorial-26 also has read_reviewed.
    # Represent that actual discriminator before hashing the fixture, rather
    # than allowing a missing trace to imply a trusted historical M1 run.
    if read_stage is not None:
        save(folder / "capture.json", {"test": "fixture only", "trace": {"seals": [{"stage": read_stage}]}})
    for name in FIRST_ARTIFACTS:
        if not (folder / name).exists():
            save(folder / name, {"test": "fixture only"})
    hashes = {name: sha256((folder / name).read_bytes()).hexdigest() for name in FIRST_ARTIFACTS}
    save(folder / "first-seal.json", {**binding, "artifacts": hashes})
    return summary


@pytest.mark.parametrize("status,rc", [("unavailable", 0), ("failed", 1)])
def test_m1_route_records_later_failure_without_overwriting_first_seal(tmp_path, status, rc):
    summary = first_stage(tmp_path)
    immutable = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    save(
        tmp_path / "interaction.json",
        {
            "first_run": "first",
            "source_run_revision": 1,
            "saved_version": 2,
            "save_http": 200,
            "original_reads_equal": True,
            "status": status,
            "stage": "history_readback",
            "reason": "injected unit failure",
            "feedback_http": 200,
            "challenge_run": "followup",
        },
    )
    assert finalize_interaction(tmp_path, summary, rc) == status
    assert summary["D"]["interaction_status"] == status
    assert summary["D"]["interaction_stage"] == "history_readback"
    assert all((tmp_path / name).read_bytes() == value for name, value in immutable.items())


def test_m1_route_does_not_treat_unrecorded_success_as_a_later_failure(tmp_path):
    summary = first_stage(tmp_path)
    with pytest.raises(AssertionError):
        finalize_interaction(tmp_path, summary, 0)
    assert not (tmp_path / "route-summary.json").exists()


def test_m1_finalizer_does_not_default_missing_trace_to_legacy(tmp_path):
    summary = first_stage(tmp_path, read_stage=None)
    with pytest.raises(KeyError, match="trace"):
        finalize_interaction(tmp_path, summary, 1)
    assert not (tmp_path / "route-summary.json").exists()


def test_m1_finalizer_cannot_downgrade_a_current_trace_without_trusted_m2_seal(tmp_path):
    summary = first_stage(tmp_path, read_stage="read_reviewed")
    with pytest.raises(FileNotFoundError, match="raw-first-seal"):
        finalize_interaction(tmp_path, summary, 1)
    assert not (tmp_path / "route-summary.json").exists()


def test_m1_route_does_not_accept_changed_first_artifacts(tmp_path):
    summary = first_stage(tmp_path)
    (tmp_path / "capture.json").write_text("tampered")
    with pytest.raises(AssertionError):
        finalize_interaction(tmp_path, summary, 1)
    assert not (tmp_path / "route-summary.json").exists()


def test_m1_route_rejects_unsealed_first_artifact(tmp_path):
    summary = first_stage(tmp_path)
    import json

    seal = tmp_path / "first-seal.json"
    data = json.loads(seal.read_text())
    del data["artifacts"]["viewport.json"]
    seal.write_text(json.dumps(data))
    with pytest.raises(AssertionError):
        finalize_interaction(tmp_path, summary, 1)
