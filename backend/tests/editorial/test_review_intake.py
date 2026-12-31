"""Adversarial checks of the offline ledger. All examples here are synthetic."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone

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


def test_wall_time_covers_calls_including_gaps_without_double_counting(tmp_path):
    _, plan, ticket = prepare(tmp_path)
    plan.max_wait_ms = 100
    start = datetime.fromisoformat(ticket["assigned_at"])

    def at(ms):
        return (start + timedelta(milliseconds=ms)).isoformat()

    def call(begin, end):
        return {"started_at": at(begin), "finished_at": at(end), "elapsed_ms": end - begin}

    now = start + timedelta(seconds=1)
    sample = {
        "report": {"created_at": at(0), "report_revision": 1},
        "trace": {"events": [{"stage": "published", "report_revision": 1, "at": at(100)}]},
        "elapsed_ms": 100,
    }
    overlap = [call(25, 100), call(0, 75)]
    blind.check_timing(plan, sample, overlap, start, now, True)
    for calls, elapsed in [
        (overlap, 99),
        ([call(0, 10), call(90, 100)], 90),
        ([call(90, 100)], 10),
        ([call(0, 101)], 100),
        ([call(0, 100)], 101),
        ([call(10, 20)], 1),
        ([call(20, 10)], 20),
        ([dict(call(0, 1), elapsed_ms=2)], 100),
    ]:
        with pytest.raises(RuntimeError):
            blind.check_timing(plan, dict(sample, elapsed_ms=elapsed), calls, start, now, True)
    plan.max_wait_ms = 60000
    with pytest.raises(RuntimeError, match="assignment window"):
        blind.check_timing(plan, dict(sample, elapsed_ms=2000), overlap, start, now, True)


def test_first_publication_precision_and_deadline(tmp_path):
    _, plan, ticket = prepare(tmp_path)
    start = datetime.fromisoformat(ticket["assigned_at"])
    now = start + timedelta(seconds=1)
    end = start + timedelta(milliseconds=20)
    calls = [{"started_at": start.isoformat(), "finished_at": end.isoformat(), "elapsed_ms": 20}]
    event = {"stage": "published", "report_revision": 1}
    capture = {
        "report": {"created_at": start.isoformat(), "report_revision": 1},
        "trace": {"events": [event]},
        "elapsed_ms": 100,
    }

    def check():
        blind.check_timing(plan, capture, calls, start, now, True)

    plan.max_wait_ms = 101
    boundary = start + timedelta(microseconds=100500)
    event["at"] = boundary.astimezone(timezone(timedelta(hours=8))).isoformat()
    check()
    event["at"] = (boundary + timedelta(microseconds=1)).isoformat()
    with pytest.raises(RuntimeError, match="span"):
        check()
    plan.max_wait_ms = 100
    event["at"] = (start + timedelta(microseconds=100001)).isoformat()
    with pytest.raises(RuntimeError, match="span"):
        check()
    event["at"] = (start + timedelta(milliseconds=100)).isoformat().replace("+00:00", "Z")
    check()
    for bad in (
        None,
        "unknown",
        boundary.replace(tzinfo=None).isoformat(),
        "2026-01-01T00:00:00.1000001Z",
        start.isoformat(),
        (now + timedelta(microseconds=1)).isoformat(),
    ):
        capture["trace"]["events"] = [dict(event, at=bad)]
        with pytest.raises(RuntimeError, match="timestamp|Publication"):
            check()
    for events in (
        [],
        [dict(event, stage="finished")],
        [dict(event, report_revision=True)],
        [dict(event, report_revision=2)],
        [event, dict(event)],
        [event, dict(event, stage="followup")],
    ):
        capture["trace"]["events"] = events
        with pytest.raises(RuntimeError, match="publication"):
            check()


def test_overlong_direct_receipt_cannot_hide_behind_short_total(tmp_path):
    _, plan, ticket = prepare(tmp_path)
    plan.max_wait_ms = 100
    ticket["assigned_at"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    start = datetime.fromisoformat(ticket["assigned_at"])
    capture = direct(plan, ticket)
    call = capture["calls"][0]
    call["started_at"] = start.isoformat()
    call["finished_at"] = (start + timedelta(milliseconds=220)).isoformat()
    for elapsed in (1, 100, 220):
        capture["elapsed_ms"] = elapsed
        with pytest.raises(RuntimeError, match="span|timeout"):
            blind.independent(plan, capture, "direct", ticket, set())
    capture["elapsed_ms"] = 100
    call["finished_at"] = (start + timedelta(milliseconds=100)).isoformat()
    plan.max_tokens, plan.max_micro_cny = 150, 300
    blind.independent(plan, capture, "direct", ticket, set())
    plan.max_micro_cny -= 1
    with pytest.raises(RuntimeError, match="Over budget"):
        blind.independent(plan, capture, "direct", ticket, set())


@pytest.mark.parametrize(
    "field,value",
    [
        ("elapsed_ms", False),
        ("elapsed_ms", 1.0),
        ("elapsed_ms", 0),
        ("elapsed_ms", -1),
        ("call.elapsed_ms", -1),
        ("call.elapsed_ms", False),
        ("call.elapsed_ms", 0.0),
        ("call.elapsed_ms", 2000),
        ("call.input_tokens", 100.0),
        ("call.output_tokens", 50.0),
        ("call.cache_hit_tokens", 0),
        ("call.cache_miss_tokens", 100),
        ("call.reasoning_tokens", 0),
        ("call.reserved_cny", "0"),
        ("call.input_upper", 99),
        ("call.output_upper", 4096.0),
        ("call.cost_upper_cny", "NaN"),
        ("call.cost_upper_cny", -1),
        ("call.cost_upper_cny", True),
        ("usage.total_tokens", 150.0),
        ("usage.total_tokens", 151),
        ("usage.prompt_tokens", True),
        ("usage.completion_tokens", 50.0),
        ("usage.prompt_cache_hit_tokens", -1),
        ("usage.prompt_cache_hit_tokens", 101),
        ("usage.prompt_cache_hit_tokens", 1.0),
        ("usage.prompt_cache_miss_tokens", 101),
        ("usage.prompt_cache_miss_tokens", False),
        ("usage.completion_tokens_details", {"reasoning_tokens": 50}),
        ("usage.completion_tokens_details", {"reasoning_tokens": True}),
        ("usage.completion_tokens_details", {"reasoning_tokens": -1}),
        ("usage.completion_tokens_details", {"reasoning_tokens": 1.0}),
    ],
)
def test_malformed_receipts_stay_out_of_packets(tmp_path, field, value):
    seal, plan, ticket = prepare(tmp_path)
    capture = direct(plan, ticket)
    group, _, key = field.rpartition(".")
    record = {
        "": capture,
        "call": capture["calls"][0],
        "usage": capture["wire"][0]["reply"]["usage"],
    }
    record[group][key] = value
    blind.save(tmp_path / "direct.json", capture)
    blind.save(tmp_path / "current.json", {"status": "failed", "reason": "offline failure"})
    assert blind.anonymize(tmp_path, seal) == {"excluded": 1, "failed": 1, "untested": 1}
    assert blind.read(tmp_path / "singles.json") == []
    assert blind.read(tmp_path / "ledger.json")["current"]["reason"] == "offline failure"


@pytest.mark.parametrize(
    "hit,miss,valid",
    [
        (1000, 1000, False),
        (10, 89, False),
        (25, 76, False),
        (0, 100, True),
        (100, 0, True),
        (7, None, True),
        (None, 45, True),
        (20, 80, True),
    ],
)
def test_optional_cache_details_must_agree_with_prompt_and_call(tmp_path, hit, miss, valid):
    seal, plan, ticket = prepare(tmp_path)
    capture = direct(plan, ticket)
    usage = capture["wire"][0]["reply"]["usage"]
    for key, value in (("cache_hit_tokens", hit), ("cache_miss_tokens", miss)):
        if value is not None:
            usage["prompt_" + key] = value
            capture["calls"][0][key] = value
    usage["completion_tokens_details"] = {"reasoning_tokens": 49}
    capture["calls"][0]["reasoning_tokens"] = 49
    blind.save(tmp_path / "direct.json", capture)
    status = "awaiting_review" if valid else "excluded"
    assert blind.anonymize(tmp_path, seal) == {status: 1, "untested": 2}
    if valid:
        assert blind.read(tmp_path / "ledger.json")["direct"]["usage"]["cny_upper"] == "0.0003"
        capture["calls"][0]["reasoning_tokens"] = 48
        with pytest.raises(RuntimeError, match="usage differs"):
            blind.independent(plan, capture, "direct", ticket, set())


@pytest.mark.parametrize(
    "section,field",
    [
        ("root", "elapsed_ms"),
        ("call", "started_at"),
        ("call", "finished_at"),
        ("call", "cost_upper_cny"),
        ("call", "output_tokens"),
        ("usage", "total_tokens"),
    ],
)
def test_missing_required_metering_excludes_incomplete_receipt(tmp_path, section, field):
    seal, plan, ticket = prepare(tmp_path)
    capture = direct(plan, ticket)
    record = {
        "root": capture,
        "call": capture["calls"][0],
        "usage": capture["wire"][0]["reply"]["usage"],
    }
    del record[section][field]
    blind.save(tmp_path / "direct.json", capture)
    assert blind.anonymize(tmp_path, seal) == {"excluded": 1, "untested": 2}


def test_recheck_legacy_admission_even_with_matching_capture_digest(tmp_path):
    seal, plan, ticket = prepare(tmp_path)
    capture = direct(plan, ticket)
    blind.save(tmp_path / "direct.json", capture)
    assert blind.anonymize(tmp_path, seal) == {"awaiting_review": 1, "untested": 2}
    ledger = blind.read(tmp_path / "ledger.json")
    # Simulate a legacy receipt admitted before cache reconciliation.
    capture["wire"][0]["reply"]["usage"]["prompt_cache_hit_tokens"] = 101
    ledger["direct"]["capture"] = blind.digest(capture)
    for name, obj in (("direct", capture), ("ledger", ledger)):
        (tmp_path / (name + ".json")).write_text(json.dumps(obj))
    with pytest.raises(RuntimeError, match="Receipt or usage changed"):
        blind.firsts(tmp_path, seal)
    with pytest.raises(RuntimeError, match="Receipt or usage changed"):
        blind.tally(tmp_path, seal, "unused")
    assert not (tmp_path / "results.json").exists()


@pytest.mark.parametrize(
    "wrong", ["0.000_3", "0.0003 ", "0.000３", "sNaN", "Infinity", "-0", "0.0003_"]
)
def test_non_numeric_cost_rejected_before_blinding(tmp_path, wrong):
    seal, plan, ticket = prepare(tmp_path)
    capture = direct(plan, ticket)
    capture["calls"][0]["cost_upper_cny"] = wrong
    blind.save(tmp_path / "direct.json", capture)
    assert blind.anonymize(tmp_path, seal) == {"excluded": 1, "untested": 2}


@pytest.mark.parametrize("damage", ["assignment", "excluded", "packet", "ledger", "order"])
def test_readbacks_check_all_recordings_and_packets(tmp_path, damage):
    seal, plan, ticket = prepare(tmp_path)
    blind.save(tmp_path / "direct.json", direct(plan, ticket))
    blind.save(tmp_path / "current.json", {"bad": 1})
    assert blind.anonymize(tmp_path, seal) == {"awaiting_review": 1, "excluded": 1, "untested": 1}
    blind.save(tmp_path / "firsts.json", {"author": "writer", "impressions": []})
    first_seal = blind.firsts(tmp_path, seal)
    name = {
        "assignment": "assignment",
        "excluded": "current",
        "packet": ticket["labels"]["direct"],
        "ledger": "ledger",
        "order": "singles",
    }[damage]
    path = tmp_path / (name + ".json")
    value = blind.read(path)
    if damage == "assignment":
        value["order"].reverse()
    elif damage == "excluded":
        value["bad"] += 1
    elif damage == "packet":
        value["text"] = "不同的判断"
    elif damage == "ledger":
        value["direct"]["usage"]["calls"] += 1
    else:
        value *= 2
    path.write_text(json.dumps(value))
    for stage, args in [(blind.firsts, ()), (blind.tally, (first_seal,))]:
        with pytest.raises(RuntimeError, match="assignment|changed|Unexpected packet"):
            stage(tmp_path, seal, *args)
    assert not (tmp_path / "results.json").exists()


def test_intake_requires_the_frozen_plan_even_for_relaxed_limits(tmp_path):
    _, plan, ticket = prepare(tmp_path)
    blind.save(tmp_path / "direct.json", direct(plan, ticket))
    plan.max_micro_cny += 1
    with pytest.raises(RuntimeError, match="Changed plan"):
        blind.intake(tmp_path, plan, ticket)
