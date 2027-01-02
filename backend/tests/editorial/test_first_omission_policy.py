"""Public synthetic whole-catalogue proposal, independent dedup and actual Check."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from conftest import OfflineEditor

from app.editorial.assessment import Candidate, ReviewLane, bind
from app.editorial.contracts import ReviewRequest
from app.editorial.first_omission import apply_omission
from app.editorial.first_read import ReadPass
from app.editorial.policy import digest
from app.editorial.reading import Scope, Span


@pytest.mark.parametrize("arm", [
    "missed_strength", "missed_weakness", "covered", "paraphrase", "old_pending",
    "none", "missing_dedup_identity", "uncertain", "new_check_held", "unbound_hypothesis",
    "incomplete_catalog", "no_bound_hypothesis",
    "revision_retained_exact", "revision_held_exact", "revision_held_paraphrase", "revision_held_new",
])
async def test_omission_once_real_dedup_and_check(arm):
    chapter = "0b7011b5-6399-49df-837f-0a927f74a2e6"
    texts = [
        "守门人把报时簿合上。", "柜台左边摆着两只信封。",
        "窗开了一条缝。风把两只信封吹在一起。",
    ]
    rows = [Span(f"p{i+1}", chapter, 1, f"row-{i}", None, i, 0, text) for i, text in enumerate(texts)]
    scope = Scope(rows, rows, [], [], {r.ref: r for r in rows}, {}, {})
    req = ReviewRequest(scope="chapter", context="target", chapter_id=chapter, version=1,
                        operation_id="ad996736-38c2-4a8d-bcb7-2bc7fe6bafdc")
    locs = [{"ref": r.ref, "start": 0, "quote": r.text} for r in rows]

    def candidate(**changes):
        return {"kind": "keep", "dimension": "阅读效果", "perspective": "text", "extent": "local",
                "evidence": [locs[0]], "counter": [], "premises": [],
                "judgment": "合簿动作明确", "effect": "报时动作结束", "condition": "只限本段",
                "alternative": "也可延后交代", "direction": "保留具体动作", "cost": "删掉会变模糊",
                "impact": "core", "priority_reason": "保留原有取舍", **changes}

    original = candidate()
    if arm in {"paraphrase", "old_pending"}:
        original = candidate(judgment="封套的位置线索需要留意", effect="读者需要区分两只封套",
                             evidence=[locs[1]], direction="核对封套位置的区分")
    revised = candidate(judgment="信封汇合后位置区分变弱", effect="读者需重新识别封套",
                        kind="revisit", direction="核对新的识别线索", evidence=[locs[2]])
    if arm.startswith("revision_"):
        original = dict(revised, effect=revised["effect"] + "而且必定意味着门外有人。")
    existing = Candidate.model_validate(original)
    old = bind("literary.original.1", "literary", existing, rows, [], [], req)
    if arm == "old_pending" or arm.startswith("revision_held"):
        old.finding.status = "pending"
        old.finding.reason = "待核"
    lanes = [ReviewLane("literary", [], opinions=[old], count=1, collect_revisions=True),
             ReviewLane("commercial", [], collect_revisions=True), ReviewLane("free", [], collect_revisions=True)]
    lanes[0].original_catalog[old.finding.id] = existing.model_dump(mode="json") if arm != "incomplete_catalog" else None
    if arm.startswith("revision_"):
        action = Candidate.model_validate(revised)
        lanes[0].revision_tasks[old.finding.id] = SimpleNamespace(revised=action)
        lanes[0].revision_dispositions[old.finding.id] = (
            "retained" if arm == "revision_retained_exact" else "held")
        if arm == "revision_retained_exact":
            old = bind(old.finding.id, "literary", action, rows, [], [], req)
            lanes[0].opinions[0] = old
    h = {"id": "effects.0", "content_hash": "a"*64, "disposition": "admitted",
         # Match actual independent Read projection, which intentionally has no UUID/version.
         "projected_path": "effects.0", "confirmed_anchors": [
             {"ref": "p3", "start": 0, "end": len(rows[2].text), "quote": rows[2].text}],
         "supporting_context": [], "counter_context": []}
    reading = ReadPass("free", [], [], [], {},
                       {0: {"hypothesis_ledger": [] if arm == "no_bound_hypothesis" else [h], "receipt": "read-1"}})
    calls, seals = [], []

    class Actual:
        request = req
        rate = SimpleNamespace(input_limit=100000, output_tokens=16000,
                               alias="synthetic", thinking=False, bytes_per_token=3)

        def __init__(self):
            self.catalog = {"profile": {}, "profile_version": 1}
            self.state = {"settings": {"goal_source": "default"}}

        async def record(self, kind, key, value):
            seals.append((kind, key, value))

        async def invoke(self, route, stage, part, prompt, payload, schema):
            calls.append((stage, payload))
            if stage == "omission":
                assert "scores" not in payload and "first_screen" not in payload
                assert len(payload["original_catalog"]) == 1
                if arm.startswith("revision_"):
                    # Failed revisions are previous attempts too. Neither
                    # their changed route/evidence nor a new ID entitles a retry.
                    assert payload["original_catalog"][0]["revised"] == action.model_dump(mode="json")
                key = payload["source_hypotheses"][0]["hypothesis"]
                if arm == "none":
                    answer = {"route": None, "hypothesis": None, "candidate": None}
                else:
                    new = (
                        candidate(judgment="信封汇合后位置区分变弱", effect="读者需重新识别封套",
                                  kind="revisit", direction="核对新的识别线索", evidence=[locs[2]])
                        if arm != "missed_strength" else candidate(
                            judgment="合并动作带来意外变化", effect="并置形成对照", evidence=[locs[2]])
                    )
                    if arm in {"revision_retained_exact", "revision_held_exact", "revision_held_paraphrase"}:
                        new = deepcopy(revised)
                        if arm == "revision_held_paraphrase":
                            new["judgment"] = "两只封套的位置变得难以区分"
                    if arm == "revision_held_new":
                        new = candidate(judgment="合并动作带来意外变化", effect="并置形成对照", evidence=[locs[2]])
                    if arm == "covered":
                        new = deepcopy(original)
                        new["evidence"] = [locs[2]]
                    new["source_units"] = [{"id": "effects.0", "content_hash": "a"*64
                                            if arm != "unbound_hypothesis" else "b"*64}]
                    answer = {"route": "free", "hypothesis": key, "candidate": new}
            elif stage == "omission_dedup":
                if arm.startswith("revision_"):
                    assert payload["original_catalog"][0]["revised"] == action.model_dump(mode="json")
                answer = {"candidate_hash": payload["candidate_hash"],
                          "original_catalog_hash": payload["original_catalog_hash"],
                          "valuable": True, "complete": True,
                          "reviews": [] if arm == "missing_dedup_identity" else [
                              {"origin": row["origin"], "relation":
                               "duplicate" if arm in {"paraphrase", "old_pending", "revision_held_paraphrase"} else
                               "uncertain" if arm == "uncertain" else "distinct"}
                              for row in payload["original_catalog"]
                          ]}
            else:
                assert stage == "omission_check"
                assert "original_catalog" not in payload and "expected" not in payload
                answer = OfflineEditor().answer("Checks", payload, prompt)
                unit = answer["checks"][0]
                unit["premises"] = []
                if arm == "new_check_held":
                    unit.update(support=False, verdict="pending")
            return schema.model_validate(answer), {"id": f"receipt-{len(calls)}", "answer_hash": digest(answer)}

    session = Actual()
    await apply_omission(session, scope, [reading], lanes)
    await apply_omission(session, scope, [reading], lanes)
    result = next(s for _, _, s in seals if s.get("stage") == "first_omission" and s["status"] != "planned")
    positive = arm in {"missed_strength", "missed_weakness", "revision_held_new"}
    assert result["new_count"] == int(positive)
    assert sum(l.count for l in lanes) == 1 + int(positive)
    assert lanes[0].opinions == [old] and lanes[0].original_catalog[old.finding.id] == (
        None if arm == "incomplete_catalog" else existing.model_dump(mode="json"))
    if positive:
        assert lanes[2].opinions[0].finding.status == "verified"
        assert lanes[2].omission_ids == {lanes[2].opinions[0].finding.id}
        assert [stage for stage, _ in calls] == ["omission", "omission_dedup", "omission_check"]
    elif arm in {"incomplete_catalog", "no_bound_hypothesis"}:
        assert not calls
    elif arm in {"covered", "none", "unbound_hypothesis", "revision_retained_exact", "revision_held_exact"}:
        assert [stage for stage, _ in calls] == ["omission"]
    elif arm == "new_check_held":
        assert [stage for stage, _ in calls] == ["omission", "omission_dedup", "omission_check"]
    else:
        assert [stage for stage, _ in calls] == ["omission", "omission_dedup"]

    if arm.startswith("revision_held"):
        assert old.finding.status == "pending"
        assert lanes[0].revision_dispositions[old.finding.id] == "held"
