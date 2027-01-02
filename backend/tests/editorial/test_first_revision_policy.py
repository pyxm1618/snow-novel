"""Actual first review check/recheck/difference flow on invented public text."""
from types import SimpleNamespace

import pytest
from conftest import OfflineEditor

from app.editorial.assessment import Candidate, ReviewLane, bind, check_candidates
from app.editorial.contracts import ReviewRequest
from app.editorial.first_revision import apply_revisions
from app.editorial.policy import ModelBlocked, ModelFailure, ReturnedAnswerRejected, digest
from app.editorial.reading import Span
from app.platform import ExternalUncertain


@pytest.mark.parametrize("arm", [
    "baseline", "eligible", "core_unresolved", "core_contradiction", "local_impact",
    "nonseparable", "wrong_span", "whole", "new_check_pending", "diff_reject",
    "diff_identity", "no_repair",
    "check_rejected", "diff_rejected", "blocked", "invariant", "unknown",
])
async def test_one_first_revision_actual_independent_requests(arm):
    book = "7257bfd3-eb13-4cf6-bd38-f43de0f059b1"
    text = ["顾禾把座签翻过来。", "小简才看到背面的图案。", "另有记录说明顺序。"]
    core = [Span(f"p{i+1}", book, 1, f"row-{i}", None, i, 0, t) for i, t in enumerate(text)]
    loc = lambda i: {"ref": f"p{i+1}", "start": 0, "quote": text[i]}
    removed = "两次动作正好相隔七秒。"
    original = Candidate.model_validate({
        "kind": "keep", "dimension": "阅读效果", "perspective": "text",
        "extent": "whole" if arm == "whole" else "local",
        "evidence": [loc(0), loc(1)], "counter": [], "premises": [],
        "judgment": "顾禾翻过座签，随后展示图案", "effect": "图案后显形成辨认。" + removed,
        "condition": "只限当前记录", "alternative": "也可提前说明图案",
        "direction": "保留实际顺序", "cost": "提前说明会损失辨认",
        "impact": "local" if arm == "local_impact" else "core", "priority_reason": "保留具体取舍",
    })
    req = ReviewRequest(scope="chapter", context="target", chapter_id=book, version=1,
                        operation_id="cd2791a9-43cc-4826-aff0-8baee71e23bf")
    origin = "free.original.1"
    opinion = bind(origin, "free", original, core, [], [], req)
    lane = ReviewLane("free", [], collect_revisions=arm != "baseline")
    calls, seals = [], []

    def factual(subject, predicate, obj):
        return {"subject": subject, "predicate": predicate, "object": obj, "time": "此刻",
                "channel": "objective", "positive": True}

    class ActualDispatch:
        request = req
        rate = SimpleNamespace(input_limit=100000, output_tokens=16000,
                               alias="synthetic", thinking=False, bytes_per_token=3)

        async def record(self, kind, key, data):
            seals.append((kind, key, data))

        async def invoke(self, route, stage, part, prompt, payload, schema):
            calls.append((stage, payload))
            if stage == "first_revision_check" and arm in {"blocked", "invariant", "unknown"}:
                raise {"blocked": ModelBlocked, "invariant": ModelFailure,
                       "unknown": ExternalUncertain}[arm]("synthetic hard stop")
            if (stage, arm) in {("first_revision_check", "check_rejected"), ("first_revision_diff", "diff_rejected")}:
                raise ReturnedAnswerRejected(
                    {"id": f"receipt-{len(calls)}", "key": f"{route}.{stage}.{part}",
                     "answer_hash": digest("{}"), "raw_wire_sha256": digest(b"{}")},
                    "invalid_return", "known returned rejection",
                )
            if stage in {"check", "first_revision_check"}:
                answer = OfflineEditor().answer("Checks", payload, prompt)
                packet = payload["candidates"][0]
                unit = answer["checks"][0]
                unit["premises"] = []
                semantic = unit["semantic"]
                fields = {f["field"]: f for f in semantic["fields"]}
                fields["judgment"]["claims"] = [{
                    "assertion": "顾禾翻过座签",
                    "fact": factual("顾禾", "翻过来", "座签"),
                    "relation": "supported" if arm != "core_unresolved" else "unresolved",
                    "sources": [loc(0)] if arm != "core_unresolved" else [],
                }]
                if stage == "check":
                    fields["effect"]["claims"] = [{
                        "assertion": removed,
                        "fact": factual("动作", "相隔", "七秒"),
                        "relation": "contradicted" if arm == "core_contradiction" else "unresolved",
                        "sources": [loc(1)] if arm == "core_contradiction" else [],
                    }]
                    if arm != "no_repair":
                        semantic["repair"] = {
                            "field": "effect", "start": packet["effect"].index(removed),
                            "end": len(packet["effect"]) - (1 if arm == "wrong_span" else 0),
                            "text": removed, "core_field": "judgment", "core_assertion": "顾禾翻过座签",
                            "high_value": True, "separable": arm != "nonseparable",
                        }
                else:
                    assert "repair" not in packet and removed not in packet["effect"]
                    assert payload["observations"] == {"boundaries": []}
                    assert "previous" not in payload and "verified" not in payload and "score" not in payload
                    if arm == "new_check_pending":
                        unit.update(support=False, verdict="pending")
            else:
                assert stage == "first_revision_diff"
                assert payload["before"]["effect"].endswith(removed)
                assert payload["after"]["effect"] == "图案后显形成辨认。"
                answer = {"before_hash": payload["before_hash"],
                          "after_hash": "0"*64 if arm == "diff_identity" else payload["after_hash"],
                          "same_subject": True, "same_core_effect": True, "same_direction": True,
                          "conditions_preserved": arm != "diff_reject", "cost_preserved": True,
                          "no_new_claim": True, "separable_only": True, "valuable": True, "reason": "原判断仍保留"}
            return schema.model_validate(answer), {"id": f"receipt-{len(calls)}", "answer_hash": digest(answer)}

    session = ActualDispatch()
    await check_candidates(
        session, lane, "part.0", core, [],
        {"task": {"scope": "chapter", "standards": []}, "observations": {"boundaries": []},
         "gaps": [], "core": [s.visible() for s in core], "sources": []},
        [(opinion, original)], full_target=core, comparison_context=core,
    )
    assert len(lane.opinions) == 1 and lane.opinions[0].finding.status == "pending"
    if arm in {"blocked", "invariant", "unknown"}:
        with pytest.raises({"blocked": ModelBlocked, "invariant": ModelFailure, "unknown": ExternalUncertain}[arm]):
            await apply_revisions(session, lane)
        assert [stage for stage, _ in calls] == ["check", "first_revision_check"]
        assert not any(s.get("stage") == "first_revision_result" for _, _, s in seals)
        assert lane.opinions[0].finding.status == "pending"
        return
    await apply_revisions(session, lane)
    await apply_revisions(session, lane)  # cannot draw another check in the same report
    result = lane.opinions[0]
    assert result.finding.id == origin
    assert result.finding.status == ("verified" if arm == "eligible" else "pending")
    assert result.finding.effect == ("图案后显形成辨认。" if arm == "eligible" else original.effect)
    expected = ["check"]
    if arm in {"eligible", "new_check_pending", "diff_reject", "diff_identity", "check_rejected", "diff_rejected"}:
        expected += ["first_revision_check"]
        if arm not in {"new_check_pending", "check_rejected"}:
            expected += ["first_revision_diff"]
    assert [stage for stage, _ in calls] == expected
    if arm in {"check_rejected", "diff_rejected"}:
        event = next(v for _, _, v in seals if v.get("stage") == "first_revision_result")
        assert event["status"] == "held" and event["rejected_return"]["kind"] == "invalid_return"
        assert len([v for _, _, v in seals if v.get("stage") == "first_revision_result"]) == 1
        assert lane.revision_dispositions[origin] == "held" and lane.opinions[0] is opinion
    if arm == "eligible":
        event = next(v for _, _, v in seals if v.get("stage") == "first_revision_result")
        assert event["original_status"] == "pending" and event["status"] == "retained"
        assert event["before_hash"] == digest(original.model_dump(mode="json"))
        assert len(lane.opinions) == 1


def test_non_full_focused_wire_matches_original_f2_contract():
    from app.editorial.assessment import check_contract, draft_instruction
    from app.editorial.session import instruction

    session = SimpleNamespace(request=SimpleNamespace(mode="focused", scope="chapter"))
    prompt, schema = check_contract(session)
    assert digest(instruction(prompt, schema)) == "37fce553eb56f3ce910db4b765a30b7fdf2ae7eaa2f73635b4f56f702059e9ed"
    assert digest(draft_instruction(session, "focused")) == "002957be32d731b6c7d16593d24dc3987fd112011b0e357ee625f19079cbf25a"
