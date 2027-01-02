"""Actual PG/HTTP cutoff proof admission, public synthetic responses only."""
from copy import deepcopy

import pytest
import test_review_benchmark as benchmark
from test_boundaries import add_chapter
from test_proofs import trace
from test_revisions import edit
from test_worker import begin

from app.editorial.assessment import SEMANTIC_FIELDS
from app.editorial.check_identity import source_id
from benchmarks.review.m2_check_controls import source_table_control
from benchmarks.review.m2_evidence import EvidenceAudit

wire = benchmark.wire
OTHER = "窗台摆着陶杯。"
REVEAL = "钟楼没有响。"
FUTURE = "钟摆已拆下。"
TEXT = OTHER + "雨还在下。" + REVEAL + FUTURE
PRIVATE_GAP = "另处尚有未定位的信息。"
DUPLICATE_GAP = "作者为何安排窗台陶杯仍需确认。"


@pytest.mark.parametrize("arm", [
    "independent", "unknown-global", "duplicate-report", "unknown", "dependent", "missing-proof", "wrong-gap",
    "wrong-source", "wrong-evidence", "same-criterion", "overlapping", "after-cut",
    "hard-counter", "wrong-role", "wrong-cut", "check-pending", "incomplete-field", "new-overlap",
    "prefix-earlier", "prefix-alias", "prefix-reports", "missing-prefix", "normal",
    "prefix-gap-overlap", "prefix-gap-partial", "prefix-gap-disjoint", "prefix-gap-same-text", "normal-cited",
])
async def test_first_gap_is_proof_admission_not_publication(manuscript, provider, wire, tmp_path, arm):
    text = OTHER + "雨还在下。" + OTHER + REVEAL + FUTURE if arm == "prefix-gap-same-text" else TEXT
    source = await edit(manuscript, text)
    if arm == "missing-prefix":
        source = await add_chapter(source, text)
    provider.revelation = True
    base = provider.answer
    seen = []
    own, other = None, None

    def answer(name, payload, system):
        nonlocal own, other
        if name == "Earlier":
            assert FUTURE not in str(payload) and REVEAL not in str(payload["core"])
            evidence = []
            if arm in {"prefix-earlier", "prefix-gap-overlap", "normal-cited"}:
                evidence = [{"ref": "p1", "quote": OTHER}]
            if arm == "prefix-gap-partial":
                evidence = [{"ref": "p1", "quote": "摆着陶杯", "start": OTHER.index("摆着陶杯")}]
            if arm == "prefix-gap-disjoint":
                evidence = [{"ref": "p1", "quote": "雨还在下。", "start": len(OTHER)}]
            if arm == "prefix-gap-same-text":
                evidence = [{"ref": "p1", "quote": OTHER, "start": len(OTHER + "雨还在下。")}]
            return {
                "status": "earlier" if arm == "prefix-earlier" else "not_established",
                "checked_aliases": arm != "prefix-alias",
                "checked_reports": arm != "prefix-reports",
                "evidence": evidence,
                "reason": "已核对早先实际文字",
            }
        reply = base(name, payload, system)
        if name == "Draft" and "文学编辑。" in system:
            own, other = [row["id"] for row in payload["task"]["standards"]]
            candidate = reply["candidates"][0]
            candidate.update(
                criterion_ids=[own], perspective="text" if arm == "wrong-role" else "reader",
                extent="first", judgment="读者第一次获知钟楼无声。",
                cut_id="foreign" if arm == "wrong-cut" else "turn.1",
                evidence=[{"ref": "p1", "quote": REVEAL}],
            )
            if arm not in {"normal", "normal-cited"}:
                reply["gap_requests"] = [{
                    "purpose": "goal", "criterion_ids": [own if arm == "same-criterion" else other],
                    "sources": [{"ref": "p1", "quote": REVEAL if arm == "overlapping"
                                 else FUTURE if arm == "after-cut" else OTHER}],
                }]
                if arm == "prefix-gap-same-text":
                    reply["gap_requests"][0]["sources"][0]["start"] = 0
            if arm in {"unknown-global", "duplicate-report"}:
                reply["gaps"] = [PRIVATE_GAP if arm == "unknown-global" else DUPLICATE_GAP]
            if arm == "new-overlap":
                candidate["effect"] = "窗台摆着陶杯，画面有具体物件。"
            if arm == "hard-counter":
                candidate["counter"] = [{"ref": "p1", "quote": FUTURE}]
        if name == "Checks":
            for i, (item, check) in enumerate(zip(payload["candidates"], reply["checks"], strict=True)):
                if not item["id"].startswith("literary.") or item["extent"] != "first":
                    continue
                seen.append(deepcopy(payload))
                assert FUTURE not in str(payload) and PRIVATE_GAP not in str(payload) and DUPLICATE_GAP not in str(payload)
                deps = payload["observations"].get("gap_dependencies", [])
                projected = arm not in {"normal", "normal-cited", "same-criterion", "overlapping", "after-cut"}
                assert bool(deps) == projected
                if deps:
                    (gap,) = deps
                    assert gap["criterion_ids"] == [other] and gap["sources"][0]["quote"] == OTHER
                    result = {
                        "gap_id": gap["gap_id"], "relation": "unknown" if arm == "unknown"
                        else "dependent" if arm == "dependent" else "independent",
                        "evidence_ids": item["evidence_ids"],
                        "gap_sources": [x["id"] for x in gap["sources"]],
                        "fields": list(SEMANTIC_FIELDS),
                    }
                    if arm == "wrong-gap":
                        result["gap_id"] = "G:" + "0"*16
                    if arm == "wrong-source":
                        result["gap_sources"] = ["G:" + "0"*16 + ":0"]
                    if arm == "wrong-evidence":
                        # A same-shaped foreign original-E identity, not even
                        # an actual source-table S or candidate evidence ID.
                        result["evidence_ids"] = ["E:" + "0"*16 + ":0"]
                    if arm != "missing-proof":
                        check["gap_reviews"] = [result]
                if arm == "check-pending":
                    check.update(verdict="pending", support=False)
                if arm == "incomplete-field":
                    check["semantic"]["fields"][1]["coverage"] = "incomplete"
                if arm == "new-overlap":
                    check["semantic"]["fields"][1]["claims"] = [{
                        "assertion": "窗台摆着陶杯",
                        "fact": {"subject": "窗台", "predicate": "摆着", "object": "陶杯",
                                 "time": "此刻", "channel": "objective", "positive": True},
                        "relation": "supported", "sources": [{"ref": "p1", "start": 0, "quote": OTHER}],
                    }]
                # Exercise actual compact wire, not just the expanded test form.
                reply["checks"][i] = source_table_control(check)
                assert source_id(item["id"], 0) not in (
                    reply["checks"][i].get("gap_reviews", [{}])[0].get("gap_sources", [])
                )
        return reply

    provider.answer = answer
    report = await begin(source, mode="full", context="target", goal="说明等候的效果")
    recorded = await trace(source, report)
    literary = next(f for f in report["findings"] if f["route"] == "literary")
    commercial = next(f for f in report["findings"] if f["route"] == "commercial")
    positive = arm in {"independent", "normal", "normal-cited", "prefix-gap-disjoint", "prefix-gap-same-text"}
    hard = arm in {"hard-counter", "wrong-role", "wrong-cut"}
    assert bool(seen) == (not hard)
    if seen:
        assert len(seen) == 1 and len(seen[0]["candidates"]) == 1
        assert seen[0]["core"][0]["text"] == text.removesuffix(FUTURE)
    assert literary["status"] == ("verified" if positive else "pending"), literary
    assert commercial["status"] == "verified" and commercial["id"] in report["first_screen"]
    assert (literary["id"] in report["first_screen"]) == positive
    scores = {a["dimension"]: a["score"] for a in report["assessments"]}
    assert scores["文学完成度"] == (7 if positive else None) and scores["连载吸引力"] == 7
    assert scores["作者意图达成"] is None
    if arm not in {"normal", "normal-cited"}:
        assert report["status"] == "partial" and any("待补" in g for g in report["gaps"])
    if arm in {"unknown-global", "duplicate-report"}:
        assert any("自报 1 项待核材料" in g for g in report["gaps"])
        numbered = next(s["reported_gaps"] for s in recorded["seals"]
                        if s["stage"] == "numbered" and s["route"] == "literary")
        assert numbered["count"] == numbered["request_count"] == 1
    proofs = [d for d in recorded["dependencies"] if d["stage"] == "first_proof" and d["id"] == literary["id"]]
    if arm in {
        "independent", "normal", "normal-cited", "prefix-earlier", "prefix-alias", "prefix-reports",
        "prefix-gap-overlap", "prefix-gap-partial", "prefix-gap-disjoint", "prefix-gap-same-text",
    }:
        (proof,) = proofs
        assert proof["verified"] == positive
        if arm in {"prefix-gap-overlap", "prefix-gap-partial", "prefix-gap-disjoint", "prefix-gap-same-text", "normal-cited"}:
            (returned,) = proof["windows"][0]["evidence"]
            assert proof["windows"][0]["status"] == "not_established"
            if arm == "prefix-gap-same-text":
                assert returned["quote"] == OTHER and returned["start"] == len(OTHER + "雨还在下。")
            if arm in {"prefix-gap-overlap", "prefix-gap-partial"}:
                assert literary["reason"] == "此前机会的新核证证据仍关联待核缺口"
                assert not literary["counter"]
    else:
        assert not proofs
    if arm == "hard-counter":
        assert any(c["quote"] == FUTURE for c in literary["counter"])
    if arm == "prefix-earlier":
        assert any(c["quote"] == OTHER for c in literary["counter"])
    if arm == "missing-prefix":
        assert "完整前缀" in literary["reason"]
    if arm != "missing-prefix":
        # Single-chapter anonymous evidence audit, including real pending
        # states, never relabels a partial report as complete quality.
        audit = EvidenceAudit(source[2], report, recorded, wire)
        audit.verify(literary)
        audit.verify(commercial)
    benchmark.save("first-gap-" + arm, {
        "chapter": source[2], "report": report, "trace": recorded, "wire": wire,
    }, tmp_path)
