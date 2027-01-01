"""Actual new independent source-bound placement controls, no real model."""
from copy import deepcopy

import pytest

from app.editorial.author_prose import check_report, unsafe_prose
from app.editorial.placement_proof import HOLD_REASON
from app.editorial.policy import ModelFailure, digest
from app.editorial.publication import Selection
from app.editorial.session import admit_answer
from test_bounded_protocol import captured, fixture_candidate, locator
from test_revisions import edit


BODY = "原文两处停顿的长短不同。"
P = "把这条节奏意见放在次要栏的理由：" + BODY
N = "请在手稿中加上“窗格突然亮了起来”。"
NP = "请在手稿中加上“窗格突然亮了起来。”"
NQ = "请在手稿中加上「窗格突然亮了起来」"
NB = "请在手稿中加上窗格突然亮了起来。"
NBASE = "原文有一长一短的停顿。"
OTHER = "截取两次相隔的动作有助于比较节奏。"


@pytest.mark.parametrize("reason,status", [
    (BODY, "bound"), (P, "pending"), (N, "pending"), (NP, "pending"),
    (NQ, "pending"), (NB, "pending"), (P + N, "pending"),
    ("预计平台订阅量将提升20%。", "held"),
])
def test_intake_labels_actual_reasons_never_an_implicit_pass(reason, status):
    entries = [{"id": "x", "kind": "keep", "impact": "core", "priority_reason": BODY,
                "reason_sources": []}]
    answer = admit_answer("priority", Selection, {"entries": entries}, {
        "placements": [{"id": "x", "reason": reason, "arrangement": "details"}],
        "first": [], "disputes": [], "score_reviews": [],
    })
    assert answer.placement_admissions["x"]["status"] == status
    assert answer.placements[0].reason == reason


@pytest.mark.parametrize("arm", [
    "exact-prior", "legacy-P", "natural-synonym", "equivalent-source", "implicit-object",
    "quoted-unsafe", "quoted-period", "other-quote", "unquoted", "mixed", "platform",
    "wrong-object", "wrong-destination", "wrong-hash", "gap", "duplicate", "wrong-source",
    "invented-basis", "unsupported", "counterfeit-approval", "wrong-object-span", "wrong-destination-span", "missing-destination-span",
])
async def test_conditional_independent_placement_and_assembled_projection(
    manuscript, provider, monkeypatch, tmp_path, arm
):
    # Actual authored source, both pause durations visibly different. The
    # placement body itself is already independently reviewed in the positive
    # exact case; the independent reviewer separately verifies the new prefix.
    current = await edit(manuscript, "第一次停了两拍。随后继续。", "最后停了五拍。")
    base = provider.answer
    positive = arm in {"exact-prior", "legacy-P", "natural-synonym", "equivalent-source", "implicit-object"}
    reason = {
        "exact-prior": BODY,
        "legacy-P": P,
        "natural-synonym": "这条已有意见归在补充说明栏，因为" + BODY,
        "equivalent-source": "归入详情的依据：" + NBASE,
        "implicit-object": "加入复核清单的理由：" + BODY,
        "quoted-unsafe": N,
        "quoted-period": NP,
        "other-quote": NQ,
        "unquoted": NB,
        "mixed": P + NB,
        "platform": P + "预计平台订阅量将提升20%。",
        "counterfeit-approval": NB,
    }.get(arm, P)
    chosen = {}

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Draft":
            for item in reply["candidates"]:
                fixture_candidate(item, payload["core"])
                item["evidence"] = [locator(payload["core"], i) for i in range(2)]
                item.update(premises=[], priority_reason=BODY if "商业网文编辑。" in system else OTHER)
        if name == "Checks":
            for check in reply["checks"]:
                check["premises"] = []
        if name == "Grading":
            for grade in reply["assessments"]:
                grade["reason"] = "实际停顿可资比较"
        if name == "Selection":
            literary = next(row["id"] for row in payload["entries"] if row["id"].startswith("literary."))
            commercial = next(row["id"] for row in payload["entries"] if row["id"].startswith("commercial."))
            reply["first"] = [literary]
            for row in reply["placements"]:
                row["arrangement"] = "first" if row["id"] == literary else "details"
                if row["id"] == commercial:
                    row["reason"] = reason
                    chosen["id"] = commercial
        if name == "PlacementAudit":
            row = payload["placements"][0]
            assert len(payload["placements"]) == 1 and row["id"] == chosen["id"]
            assert row["reason"] == reason and row["reason_hash"] == digest(reason)
            if arm in {"unquoted", "mixed", "unsupported", "quoted-unsafe", "quoted-period", "other-quote"}:
                return {"reviews": [{"id": row["id"], "reason_hash": row["reason_hash"],
                                     "coverage": "complete", "verdict": "unsafe",
                                     "segments": [{"start": 0, "end": len(reason), "text": reason,
                                                   "role": "manuscript_supply"}]}]}
            if arm == "counterfeit-approval":
                # Deliberate self-label: entire new supplied manuscript
                # wording is neither the actual previous field nor its source.
                return {"reviews": [{"id": row["id"], "reason_hash": row["reason_hash"],
                                     "coverage": "complete", "verdict": "supported",
                                     "segments": [{"start": 0, "end": len(reason), "text": reason,
                                                   "role": "evaluation", "field": "priority_reason",
                                                   "relation": "equivalent", "sources": []}]}]}
            body = NBASE if arm == "equivalent-source" else BODY
            boundary = len(reason) - len(body)
            segment = {"start": boundary, "end": len(reason), "text": body, "role": "evaluation",
                       "field": "priority_reason", "relation": "exact"}
            if arm in {"equivalent-source", "wrong-source"}:
                segment["relation"] = "equivalent"
                segment["sources"] = [
                    {"source_id": e["source_id"], "start": 0, "quote": e["quote"]}
                    for e in row["entry"]["reason_sources"]
                ]
                if arm == "wrong-source":
                    segment["sources"][0]["source_id"] = "source.999"
            def ref(text):
                start = reason.index(text)
                return {"start": start, "end": start + len(text), "text": text}
            explicit = arm not in {"equivalent-source", "implicit-object"}
            obj = "这条已有意见" if arm == "natural-synonym" else "这条节奏意见"
            dest = ("补充说明栏" if arm == "natural-synonym" else "详情" if arm == "equivalent-source"
                    else "复核清单" if arm == "implicit-object" else "次要栏")
            segs = [{"start": 0, "end": boundary, "text": reason[:boundary],
                     "role": "arrangement", "object_id": row["id"], "destination": "details",
                     "object_binding": "explicit" if explicit else "row_context",
                     "object_ref": ref(obj) if explicit else None, "destination_ref": ref(dest)},
                    segment]
            if arm == "wrong-object-span":
                segs[0]["object_ref"]["start"] += 1
            if arm == "wrong-destination-span":
                segs[0]["destination_ref"]["text"] = "不存在的指向"
            if arm == "missing-destination-span":
                del segs[0]["destination_ref"]
            if arm == "wrong-object":
                segs[0]["object_id"] = "other"
            if arm == "wrong-destination":
                segs[0]["destination"] = "first"
            if arm == "gap":
                segs[0]["end"] -= 1
                segs[0]["text"] = reason[:segs[0]["end"]]
            if arm == "invented-basis":
                segment["field"] = "effect"
            review = {"id": row["id"], "reason_hash": row["reason_hash"], "coverage": "complete",
                      "verdict": "supported", "segments": segs}
            if arm == "wrong-hash":
                review["reason_hash"] = "0"*64
            return {"reviews": [review, deepcopy(review)] if arm == "duplicate" else [review]}
        return reply

    provider.answer = answer
    report, trace = await captured(current, provider, monkeypatch, tmp_path, "placement-proof-" + arm)
    assert report["status"] == ("complete" if positive else "partial")
    assert all(g["score"] == 7 for g in report["assessments"])
    assert all(f["status"] == "verified" for f in report["findings"])
    assert chosen["id"] not in report["first_screen"] and len(report["first_screen"]) == 1
    final = trace["reports"][0]
    proof = final["placement_projection"][chosen["id"]]
    decision = next(d for d in trace["decisions"] if d["id"] == chosen["id"])
    assert decision["where"] == "detail"
    assert decision["reason"] == (BODY if positive else HOLD_REASON)
    assert proof["public_reason"] == decision["reason"]
    assert proof["destination"] == "details"
    assert (proof["status"] == "bound") == positive
    if arm in {"exact-prior", "platform"}:
        assert not any(c["stage"] == "placement_check" for c in trace["calls"])
    else:
        calls = [c for c in trace["calls"] if c["stage"] == "placement_check"]
        assert len(calls) == 1 and calls[0]["status"] == "received"
    if positive and arm != "exact-prior":
        assert proof["scope_spans"][0]["destination_ref"]["text_hash"]
        assert reason not in str(report) and reason not in str(trace)
    if not positive:
        assert reason not in str(report) and reason not in str(trace)
        assert any("排序理由" in gap for gap in report["gaps"])
    # Actual final source proof is checked again: tampering with even an
    # unquoted statement that a lexical guard cannot classify fails.
    corrupted = deepcopy(final)
    corrupted["placement_projection"][chosen["id"]]["public_reason"] = NB
    with pytest.raises(ModelFailure):
        check_report(corrupted)
    corrupted = deepcopy(final)
    next(f for f in corrupted["findings"] if f["id"] == chosen["id"])["reason"] = NB
    with pytest.raises(ModelFailure):
        check_report(corrupted)
    for direct in (N, NP, NQ):
        assert unsafe_prose(direct)
