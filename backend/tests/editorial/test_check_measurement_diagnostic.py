"""Offline actual Check dispatch/admission versus recorded measurement.

The multi-candidate unit controls are not supplier output or quality samples.
"""

import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest
from conftest import OfflineEditor
from conftest import test_candidate as fixture_candidate

from app.editorial.assessment import Candidate, ReviewLane, bind, check_candidates
from app.editorial.contracts import ReviewRequest
from app.editorial.evidence_projection import checked_projection
from app.editorial.policy import digest
from app.editorial.reading import Span
from benchmarks.review.m2_evidence import EvidenceAudit


@pytest.mark.parametrize(
    "arm,held,issue",
    [
        ("normal", False, None),
        ("missing", True, "missing_identity"),
        ("duplicate", True, "duplicate_identity"),
        ("unknown", True, "missing_identity"),
        ("broken", True, "invalid_unit"),
        ("unsafe", True, "unsafe_unit"),
        ("extra-unknown", False, "unidentified_or_unknown"),
    ],
)
def test_actual_multicandidate_check_receipt_keeps_only_admitted_units(arm, held, issue):
    chapter = "10000000-0000-4000-8000-000000000001"
    req = ReviewRequest(
        operation_id="10000000-0000-4000-8000-000000000002",
        scope="chapter",
        chapter_id=chapter,
        version=1,
        context="target",
    )
    raw = fixture_candidate()
    raw.update(premises=[], judgment="节奏有层次", effect="停顿有余韵", direction="保持当前节奏")
    core = [
        Span(
            "p1",
            chapter,
            1,
            "10000000-0000-4000-8000-000000000003",
            None,
            0,
            0,
            raw["evidence"][0]["quote"],
        )
    ]
    route = "literary"
    ids = [route + ".draft-receipt." + str(i) for i in (1, 2)]
    candidates = [Candidate.model_validate(raw) for _ in ids]
    opinions = [bind(i, route, c, core, [], [], req) for i, c in zip(ids, candidates, strict=True)]
    draft_inputs = {
        "core": [s.visible() for s in core],
        "sources": [],
        "observations": {},
        "task": {"standards": [], "scope": "chapter"},
        "gaps": [],
    }
    draft_call = {"id": "draft-receipt", "route": route, "stage": "draft", "finished_at": "2027-01-01T00:00:00Z"}

    class ActualDispatch:
        request = req
        rate = SimpleNamespace(
            input_limit=2000000,
            output_tokens=1000000,
            alias="synthetic",
            thinking=False,
            bytes_per_token=3,
        )

        async def invoke(self, route, stage, part, prompt, payload, schema):
            assert stage == "check" and len(payload["candidates"]) == 2
            answer = OfflineEditor().answer("Checks", payload, prompt)
            units = answer["checks"]
            for item, unit in zip(payload["candidates"], units, strict=True):
                unit["premises"] = [True for _ in item["premises"]]
            if arm == "missing":
                units.pop(1)
            elif arm == "duplicate":
                units.append(deepcopy(units[1]))
            elif arm == "unknown":
                units[1]["id"] = "unknown"
            elif arm == "broken":
                del units[1]["verdict"]
            elif arm == "unsafe":
                units[1]["reason"] = "平台真实留存率必然达到百分之八十。"
            elif arm == "extra-unknown":
                units.append({"id": "unknown"})
            self.inputs, self.answer = payload, answer
            self.call = {
                "id": "check-receipt",
                "route": route,
                "stage": stage,
                "started_at": "2027-01-01T00:00:01Z",
                "answer_hash": digest(answer),
            }
            return schema.model_validate(answer), self.call

        async def record(self, kind, key, data):
            if kind == "seal":
                self.seal = data

    session = ActualDispatch()
    lane = ReviewLane(route, [])
    asyncio.run(
        check_candidates(
            session,
            lane,
            "part.0",
            core,
            [],
            draft_inputs,
            list(zip(opinions, candidates, strict=True)),
            full_target=core,
        )
    )

    audit = EvidenceAudit.__new__(EvidenceAudit)
    audit.scope = SimpleNamespace(target=core, context=core)
    audit.request = req
    audit.trace = {"seals": [session.seal]}
    audit.drafts = {i: (draft_call, draft_inputs, raw, []) for i in ids}
    audit.checks, audit.check_ledgers = {}, {}
    audit.revision_checks, audit.revision_ledgers = {}, {}
    audit.record_check_receipt(session.call, session.inputs, session.answer)
    assert set(audit.checks) == set(ids)
    assert (audit.checks[ids[1]][-1] is None) == held
    assert audit.checks[ids[0]][-1] is not None
    if issue:
        assert issue in {row["issue"] for row in audit.check_ledgers[ids[0]]}
    expected = ["verified"] if arm == "unsafe" else ["verified", "pending" if held else "verified"]
    assert [op.finding.status for op in lane.opinions] == expected, [
        op.finding.reason for op in lane.opinions
    ]
    if arm == "unsafe":
        assert [failure["id"] for failure in lane.failures] == [ids[1]]
        with pytest.raises(RuntimeError, match="Candidate did not survive actual check"):
            audit.reconstruct(ids[1])
    for i, result in zip(ids[: len(expected)], lane.opinions, strict=True):
        _, measured = audit.reconstruct(i)
        assert measured.finding == result.finding
        assert measured.facts == result.facts
        assert measured.finding.status == result.finding.status
    # Even a structurally held answer cannot disguise a wrong *request*.
    forged = deepcopy(session.inputs)
    forged["candidates"][1]["id"] = "foreign-draft"
    forged_seal = deepcopy(session.seal)
    from app.editorial.assessment import Checks

    forged_seal["checks"] = checked_projection(
        Checks.model_validate(session.answer), forged["candidates"], core
    )
    audit.trace = {"seals": [forged_seal]}
    audit.checks, audit.check_ledgers = {}, {}
    audit.revision_checks, audit.revision_ledgers = {}, {}
    with pytest.raises(RuntimeError, match="Semantic candidate identity mismatch"):
        audit.record_check_receipt(session.call, forged, session.answer)
