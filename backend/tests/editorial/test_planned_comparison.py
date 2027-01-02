"""Public synthetic actual candidate-to-Check flow (not editorial-quality data)."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from conftest import OfflineEditor

from app.editorial.assessment import Candidate, ReviewLane, bind, check_candidates
from app.editorial.check_identity import source_id
from app.editorial.contracts import ReviewRequest
from app.editorial.policy import digest
from app.editorial.reading import Span


@pytest.mark.parametrize("arm", [
    "independent", "legacy", "internal_gap", "contradiction", "dependent",
    "wrong_version", "after_cut", "wrong_plan", "unresolved", "missing_context",
    "missing_condition", "role_change",
])
async def test_actual_planned_comparison_gate(arm):
    chapter = "877abf7d-78a8-4f48-9c2e-799c6d42a040"
    target = [
        Span(f"p{i + 1}", chapter, 1, f"fixture-{i}", None, i, 0, text)
        for i, text in enumerate([
            "封签。甲项有标注。", "两处之间有记号。", "乙项无标注。封签。",
            "与本次事项无关的档案。", "纸本仅供记录。旁注。",
        ])
    ]
    core = target if arm == "legacy" else target[:3]
    sources = [] if arm == "legacy" else [target[4]]

    def loc(row, quote=None):
        quote = quote or row.text
        return {"ref": row.ref, "start": row.start + row.text.index(quote), "quote": quote}

    e = [loc(target[0], "甲项有标注。"), loc(target[2], "乙项无标注。")]
    c = loc(target[4], "纸本仅供记录。")
    raw = {
        "kind": "keep", "dimension": "标注变化", "perspective": "text", "extent": "local",
        "evidence": e, "counter": [c], "premises": [], "comparison_occurrences": [0, 1],
        "judgment": "两份记录的标注变化值得保留", "effect": "区别清晰",
        "condition": "只限纸本，不作其他推断", "alternative": "可逐条观察",
        "direction": "保留具体区分", "cost": "合并会失去区分", "impact": "core",
        "priority_reason": "保留具体取舍",
        "comparison_plan": {
            "subject": "两份记录", "change": "标注变化", "start": e[0], "end": e[1],
            "outside": [{"counter_index": 0, "fact": "纸本仅供记录",
                         "role": "contradicts" if arm == "role_change" else "qualifies",
                         "condition": "无法找到这项限制" if arm == "missing_condition" else "只限纸本"}],
        },
    }
    if arm == "legacy":
        del raw["comparison_plan"]
    candidate = Candidate.model_validate(raw)
    request = ReviewRequest(scope="chapter", context="target", chapter_id=chapter,
                            version=1, operation_id="4d889236-24bc-4ecb-b864-09e9cbadae54")
    session_data = []

    class Offline:
        rate = SimpleNamespace(input_limit=160000, output_tokens=16000,
                               alias="synthetic", thinking=False, bytes_per_token=3)

        def __init__(self):
            self.request = request

        async def record(self, kind, key, payload):
            session_data.append((kind, key, payload))

        async def invoke(self, route, stage, part, prompt, payload, schema):
            assert stage == "check"
            packet = payload["candidates"][0]
            reply = OfflineEditor().answer("Checks", payload, prompt)
            unit = reply["checks"][0]
            unit["premises"] = []
            body = [e[0], loc(target[1]), e[1]]
            if arm == "internal_gap":
                body[1] = loc(target[1], target[1].text[1:])
            table = []

            def sub(source):
                for item in table:
                    if {k: v for k, v in item.items() if k != "id"} == source:
                        return item["id"]
                index = source_id(packet["id"], len(table))
                table.append({"id": index, **source})
                return index

            body_ids = [sub(v) for v in body]
            unit["semantic"]["local_scope"] = {
                "field": "judgment", "boundary": "两份记录",
                "occurrences": packet["evidence_ids"], "sources": body_ids,
            }
            unit["joins"] = []
            if arm == "legacy":
                unit["semantic"]["local_scope"]["sources"].append(sub(c))
                unit["semantic"]["local_scope"]["counterexamples"] = [
                    {"source": sub(c), "relation": "qualifies"},
                ]
            else:
                external_source = sub(c)
                context = sub(c if arm == "missing_context" else loc(target[4]))
                unit["semantic"]["local_scope"]["plan_audit"] = {
                    "plan_id": "0" * 64 if arm == "wrong_plan" else packet["comparison_plan_id"],
                    "body_confirmed": True,
                    "outside": [{
                        "counter_index": 0, "source": external_source, "context": [context],
                        "relation": "contradicts" if arm == "contradiction" else "qualifies",
                        "dependency": {"dependent": "requires_continuity", "unresolved": "uncertain"}.get(arm, "independent"),
                        "fact_confirmed": True, "condition_confirmed": True,
                        "checked": ["person", "action", "time", "negation", "reported_speech", "speaker"],
                    }],
                }
            unit["source_table"] = table
            return schema.model_validate(reply), {"id": "independent-check-1", "answer_hash": digest(reply)}

    identity = "commercial.original.1"
    opinion = bind(identity, "commercial", candidate, core, sources, [], request)
    lane = ReviewLane("commercial", [])
    context = target[:-1] if arm == "after_cut" else target
    if arm == "wrong_version":
        context = [*target[:-1], replace(target[4], version=2)]
    await check_candidates(
        Offline(), lane, "part.0", core, sources,
        {"task": {"standards": [], "scope": "chapter"}, "observations": {}, "gaps": [],
         "core": [r.visible() for r in core], "sources": [r.visible() for r in sources]},
        [(opinion, candidate)], full_target=target, comparison_context=context,
    )
    assert not lane.failures and len(lane.opinions) == 1
    assert lane.opinions[0].finding.status == ("verified" if arm == "independent" else "pending")
    check = next(v for _, _, v in session_data if v.get("stage") == "checked")["checks"][0]
    assert check["disposition"] == "received", check
    if arm != "legacy":
        assert check["semantic"]["local_scope"]["plan_audit"]["outside"][0]["source"]["witnesses"]
    if arm == "independent":
        assert lane.opinions[0].finding.counter[0].quote == c["quote"]
    elif arm == "contradiction":
        assert "反证" in lane.opinions[0].finding.reason
