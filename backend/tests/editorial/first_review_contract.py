"""Exact full-first-review request contract for the existing short public fixtures.

The default OfflineEditor explicitly proposes no supplement. These fixtures
still must take the authorised one-time omission step after all originals are
sealed and before either score. A required malformed reply stops earlier.
"""
import json

from app.editorial.policy import digest

_READS = [(route, "read", "Read") for route in ("literary", "commercial", "free")]
_CHECKED = [(route, stage, schema) for route in ("literary", "commercial")
            for stage, schema in (("discover", "ProbeList"), ("draft", "Draft"), ("check", "Checks"))]
_FREE = [("free", "discover", "ProbeList"), ("free", "draft", "Draft")]
_AFTER = [("joint", "omission", "OmissionProposal"), ("literary", "score", "Grading"),
          ("commercial", "score", "Grading"), ("joint", "priority", "Selection")]


def _assert_calls(trace, provider, expected, *, invalid_last=False):
    assert len(trace["calls"]) == len(provider.calls) == len(expected)
    assert [(c["route"], c["stage"]) for c in trace["calls"]] == [(r, s) for r, s, _ in expected]
    assert [name for name, _, _ in provider.calls] == [schema for _, _, schema in expected]
    statuses = ["received"] * len(expected)
    if invalid_last:
        statuses[-1] = "invalid"
    assert [c["status"] for c in trace["calls"]] == statuses
    assert len({c["id"] for c in trace["calls"]}) == len(expected)


def assert_first_report_without_supplement(trace, provider, *, cut=False):
    turns = [("free", "cut", "AtCut"), ("free", "revealed", "AtCut")] if cut else []
    _assert_calls(trace, provider, [*_READS, *_CHECKED, *turns, *_FREE, *_AFTER])
    assert len(trace["reports"]) == 1
    originals = [s for s in trace["seals"] if s["stage"] == "first_review_originals"]
    assert [s["route"] for s in originals] == ["literary", "commercial", "free"]
    assert [s["count"] for s in originals] == [1, 1, 0]
    assert all(len(s["dispositions"]) == s["count"] for s in originals)
    omissions = [s for s in trace["seals"] if s["stage"] == "first_omission"]
    assert [s["status"] for s in omissions] == ["planned", "none"]
    assert max(trace["seals"].index(s) for s in originals) < trace["seals"].index(omissions[0])
    proposal = trace["calls"][-4]
    payload = provider.calls[-4][1]
    empty = {"route": None, "hypothesis": None, "candidate": None}
    assert proposal["answer_hash"] == digest(json.dumps(empty, ensure_ascii=False))
    assert omissions[1]["proposal_receipt"] == proposal["id"]
    assert omissions[1]["proposal_hash"] == digest(empty)
    assert omissions[0]["catalog_hash"] == omissions[1]["catalog_hash"] == digest(payload["original_catalog"])
    assert omissions[0]["hypotheses_hash"] == omissions[1]["hypotheses_hash"] == digest(
        {h["hypothesis"]: h for h in payload["source_hypotheses"]}
    )
    assert len(payload["original_catalog"]) == omissions[1]["original_count"] == 2
    assert {row["origin"] for row in payload["original_catalog"]} == {
        identity for row in originals for identity in row["dispositions"]
    }
    assert all(row["revised"] is None for row in payload["original_catalog"])
    assert omissions[1]["new_count"] == 0


def assert_missing_free_discovery_stops_before_score(trace, provider):
    _assert_calls(trace, provider, [*_READS, *_CHECKED, _FREE[0]], invalid_last=True)
    assert trace["calls"][-1]["key"] == "free.discover.0"
    assert trace["calls"][-1]["answer_hash"]
    assert not trace["reports"]
    assert not any(s["stage"] in {"first_review_originals", "first_omission", "reconciled"}
                   for s in trace["seals"])
    assert {s["route"] for s in trace["seals"] if s["stage"] == "checked"} == {"literary", "commercial"}
