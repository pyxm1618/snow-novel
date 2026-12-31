"""Adversarial checks of the offline ledger. All examples here are synthetic."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from benchmarks.review import blind
from benchmarks.review.stimuli import direct, prepare


def test_receipt_rejection_and_absent_arms(tmp_path):
    seal, plan, ticket = prepare(tmp_path)
    capture = direct(plan, ticket)
    used = set()
    blind.independent(plan, capture, "direct", ticket, used)
    with pytest.raises(RuntimeError, match="Reused"):
        blind.independent(plan, capture, "direct", ticket, used)
    for edits in [
        {"fresh": False},
        {"source": "endpoint"},
        {"edition_sha256": "foreign"},
        {"elapsed_ms": 999999},
    ]:
        with pytest.raises(RuntimeError):
            blind.independent(plan, {**capture, **edits}, "direct", ticket, set())
    for edits in [
        {"started_at": (datetime.now(UTC) - timedelta(days=1)).isoformat()},
        {"input_hash": "unknown"},
        {"provider_id": None},
        {"model_revision": "drift"},
        {"cost_upper_cny": "42"},
        {"answer_hash": "unknown"},
    ]:
        changed = deepcopy(capture)
        changed["calls"][0].update(edits)
        with pytest.raises(RuntimeError):
            blind.independent(plan, changed, "direct", ticket, set())
    blind.save(tmp_path / "direct.json", changed)
    blind.save(tmp_path / "current.json", {"status": "blocked", "reason": "未获授权"})
    assert blind.anonymize(tmp_path, seal) == {"excluded": 1, "blocked": 1, "untested": 1}
    assert blind.read(tmp_path / "singles.json") == []


def test_declining_to_report_does_not_improve_recall():
    from benchmarks.review.facts import assignments, summarize

    cases = list(assignments())
    positives = [case for case in cases if case.expected == "conflict"]
    assert len(positives) == 2
    misses = [
        {
            "case": case.name,
            "expected": "conflict",
            "actual": state,
            "complete": True,
            "passed": False,
            "hit": 0,
            "spurious": 0,
            "strong": 0,
        }
        for case, state in zip(positives, ["clear", "doubt"], strict=True)
    ]
    summary = summarize(cases, misses)
    assert summary["precision"] is None
    assert summary["recall"] == [0, 2]
    assert summary["uncovered"] == len(cases) - 2
    assert summary["missed"] == summary["downgraded"] == 1
    with pytest.raises(ValueError, match="Duplicate"):
        summarize(cases, misses + misses)


def test_firsts_require_a_unique_blind_label_and_separate_author(tmp_path):
    seal, plan, ticket = prepare(tmp_path)
    blind.save(tmp_path / "direct.json", direct(plan, ticket))
    assert blind.anonymize(tmp_path, seal) == {"awaiting_review": 1, "untested": 2}
    item = {
        "label": ticket["labels"]["direct"],
        "keep": "动作",
        "revisit": "停顿",
        "priority": "先听声音",
        "loss": "紧张感",
    }
    blind.save(tmp_path / "firsts.json", {"author": "editor", "impressions": [item]})
    with pytest.raises(RuntimeError, match="independence"):
        blind.firsts(tmp_path, seal)
    assert not (tmp_path / "comparisons.json").exists()


def test_invalid_pair_never_earns_a_vote(tmp_path):
    seal, plan, ticket = prepare(tmp_path)
    blind.save(tmp_path / "direct.json", direct(plan, ticket))
    blind.anonymize(tmp_path, seal)
    label = ticket["labels"]["direct"]
    item = {
        "label": label,
        "keep": "动作",
        "revisit": "停顿",
        "priority": "先听声音",
        "loss": "紧张感",
    }
    blind.save(tmp_path / "firsts.json", {"author": "writer", "impressions": [item]})
    first_seal = blind.firsts(tmp_path, seal)
    vote = {"pair": [label, "unknown"], "winner": label, "reason": "没有比较对象"}
    blind.save(
        tmp_path / "return.json",
        {"author": "writer", "editor": "editor", "assessments": [], "comparisons": [vote]},
    )
    with pytest.raises(RuntimeError, match="Foreign pair"):
        blind.tally(tmp_path, seal, first_seal)
    assert not (tmp_path / "results.json").exists()
