"""Public synthetic PostgreSQL / HTTP / actual worker / exact-replay comparisons."""
from copy import deepcopy

import pytest
from test_bounded_protocol import captured
from test_revisions import edit

from app.editorial.check_identity import source_id


def locator(rows, index, quote=None):
    row = rows[index]
    q = quote or row["text"]
    return {"ref": row["ref"], "start": row["start"] + row["text"].index(q), "quote": q}


def base_candidate(row, **updates):
    row.update(
        kind="keep", dimension="阅读效果", perspective="text", extent="local", premises=[],
        counter=[], judgment="具体动作值得保留", effect="记录清晰", condition="只限本段",
        alternative="也可逐项说明", direction="保留具体区分", cost="省略会失去区分",
        impact="core", priority_reason="保留具体取舍",
    )
    row.update(updates)
    return row


def normal_score(name, reply):
    if name == "Grading":
        for grade in reply["assessments"]:
            grade["reason"] = "具体记录利于比较"
    return reply


@pytest.mark.parametrize("policy", ["range_baseline", "range_approved"])
async def test_public_comparison_range_net_effect(manuscript, provider, monkeypatch, tmp_path, policy):
    texts = ["封签。甲项有标注。", "两处之间有记号。", "乙项无标注。封签。",
             "另有与本次事项无关的档案。", "纸本仅供记录。旁注。"]
    current = await edit(manuscript, *texts)
    base = provider.answer

    def answer(name, payload, system):
        reply = normal_score(name, base(name, payload, system))
        if name == "Draft":
            for row in reply["candidates"]:
                core = payload["core"]
                base_candidate(row, evidence=[locator(core, 0)])
                if "商业网文编辑。" not in system:
                    continue
                e = [locator(core, 0, "甲项有标注。"), locator(core, 2, "乙项无标注。")]
                row.update(evidence=e, counter=[locator(core, 4, "纸本仅供记录。")],
                           comparison_occurrences=[0, 1], judgment="两份记录的标注变化值得保留",
                           condition="只限纸本，不作其他推断")
                if policy == "range_approved":
                    row["comparison_plan"] = {
                        "subject": "两份记录", "change": "标注变化", "start": e[0], "end": e[1],
                        "outside": [{"counter_index": 0, "fact": "纸本仅供记录", "role": "qualifies",
                                     "condition": "只限纸本"}],
                    }
        if name == "Checks":
            for item, check in zip(payload["candidates"], reply["checks"], strict=True):
                check["premises"] = []
                if not item["id"].startswith("commercial."):
                    continue
                core = payload["core"]
                e = item["evidence"]
                table = []
                def sub(source, table=table, identity=item["id"]):
                    for slot in table:
                        if {k: v for k, v in slot.items() if k != "id"} == source:
                            return slot["id"]
                    key = source_id(identity, len(table))
                    table.append({"id": key, **source})
                    return key
                proof = {"field": "judgment", "boundary": "两份记录",
                         "occurrences": item["evidence_ids"],
                         "sources": [sub(e[0]), sub(locator(core, 1)), sub(e[1])]}
                c = item["counter"][0]
                if policy == "range_approved":
                    proof["plan_audit"] = {
                        "plan_id": item["comparison_plan_id"], "body_confirmed": True,
                        "outside": [{"counter_index": 0, "relation": "qualifies",
                                     "dependency": "independent", "fact_confirmed": True,
                                     "condition_confirmed": True, "source": sub(c),
                                     "context": [sub(locator(core, 4))],
                                     "checked": ["person", "action", "time", "negation", "reported_speech", "speaker"]}],
                    }
                else:
                    proof["sources"].append(sub(c))
                    proof["counterexamples"] = [{"source": sub(c), "relation": "qualifies"}]
                check["semantic"]["local_scope"] = proof
                check["joins"] = []
                check["source_table"] = table
        return reply

    provider.answer = answer
    report, trace = await captured(current, provider, monkeypatch, tmp_path, policy, verify_measurement=True)
    result = next(f for f in report["findings"] if f["route"] == "commercial")
    assert result["status"] == ("verified" if policy == "range_approved" else "pending")
    assert all(f["status"] == "verified" for f in report["findings"] if f["route"] == "literary")
    assert not [s for s in trace["seals"] if s.get("stage") == "first_revision_result"]


@pytest.mark.parametrize("policy", ["revision_baseline", "revision_approved", "omission_approved"])
async def test_public_refinement_and_omission_separate_net_effect(
    manuscript, provider, monkeypatch, tmp_path, policy,
):
    texts = ["顾禾把座签翻过来。", "小简才看到背面的图案。", "风把两只信封吹在一起。"]
    removed = "两次动作正好相隔七秒。"
    current = await edit(manuscript, *texts)
    base = provider.answer

    def answer(name, payload, system):
        if name == "RepairDifference":
            return {"before_hash": payload["before_hash"], "after_hash": payload["after_hash"],
                    "same_subject": True, "same_core_effect": True, "same_direction": True,
                    "conditions_preserved": True, "cost_preserved": True, "no_new_claim": True,
                    "separable_only": True, "valuable": True, "reason": "原核心仍保留"}
        if name == "OmissionProposal" and policy == "omission_approved":
            # The only supplemental idea is an independently admitted source
            # from the real free-lane Read, not an oracle sent to the product.
            h = next(h for h in payload["source_hypotheses"] if h["route"] == "free"
                     and any(w["ref"] == "p3" for w in h["original_anchors"] + h["supporting_context"]))
            seed = deepcopy(payload["original_catalog"][0]["original"])
            new = base_candidate(seed, criterion_ids=[], evidence=[locator(payload["core"], 2)],
                                 kind="revisit", judgment="封套合并后位置线索变弱",
                                 effect="读者需重新识别封套", direction="核对新的识别线索",
                                 source_units=[{"id": h["id"], "content_hash": h["content_hash"]}])
            return {"route": "free", "hypothesis": h["hypothesis"], "candidate": new}
        if name == "OmissionDifference":
            return {"candidate_hash": payload["candidate_hash"],
                    "original_catalog_hash": payload["original_catalog_hash"],
                    "valuable": True, "complete": True,
                    "reviews": [{"origin": x["origin"], "relation": "distinct"} for x in payload["original_catalog"]]}
        reply = normal_score(name, base(name, payload, system))
        if name == "Read":
            q = locator(payload["core"], 2)
            reply.update(note="封套位置改变", note_sources=[q], effects=[{"source": q, "effect": "辨认位置改变"}],
                         queries=[])
        if name == "Draft":
            for row in reply["candidates"]:
                base_candidate(row, evidence=[locator(payload["core"], 0)])
                if "商业网文编辑。" in system:
                    row.update(evidence=[locator(payload["core"], 0), locator(payload["core"], 1)],
                               judgment="顾禾翻过座签，随后展示图案",
                               effect="图案后显形成辨认。" + removed)
        if name == "Checks":
            for item, check in zip(payload["candidates"], reply["checks"], strict=True):
                check["premises"] = []
                if item["judgment"] != "顾禾翻过座签，随后展示图案":
                    continue
                fields = {f["field"]: f for f in check["semantic"]["fields"]}
                fact = {"subject": "顾禾", "predicate": "翻过来", "object": "座签",
                        "time": "此刻", "channel": "objective", "positive": True}
                fields["judgment"]["claims"] = [{"assertion": "顾禾翻过座签", "fact": fact,
                                                "relation": "supported", "sources": [item["evidence"][0]]}]
                if removed in item["effect"]:
                    fields["effect"]["claims"] = [{"assertion": removed, "relation": "unresolved", "sources": [],
                                                   "fact": {**fact, "subject": "动作", "predicate": "相隔", "object": "七秒"}}]
                    if policy != "revision_baseline":
                        check["semantic"]["repair"] = {
                            "field": "effect", "start": item["effect"].index(removed), "end": len(item["effect"]),
                            "text": removed, "core_field": "judgment", "core_assertion": "顾禾翻过座签",
                            "high_value": True, "separable": True,
                        }
        return reply

    provider.answer = answer
    report, trace = await captured(current, provider, monkeypatch, tmp_path, policy, verify_measurement=True)
    commercial = next(f for f in report["findings"] if f["route"] == "commercial")
    assert commercial["status"] == ("pending" if policy == "revision_baseline" else "verified")
    assert commercial["effect"] == ("图案后显形成辨认。" + removed
                                    if policy == "revision_baseline" else "图案后显形成辨认。")
    original = [s for s in trace["seals"] if s.get("stage") == "numbered"]
    assert sum(s["count"] for s in original) == 2
    rev = [s for s in trace["seals"] if s.get("stage") == "first_revision_result"]
    assert len(rev) == int(policy != "revision_baseline")
    if rev:
        assert rev[0]["original_status"] == "pending" and rev[0]["status"] == "retained"
    omission = next(s for s in trace["seals"] if s.get("stage") == "first_omission" and s["status"] != "planned")
    assert omission["new_count"] == int(policy == "omission_approved")
    assert len(report["findings"]) == 2 + int(policy == "omission_approved")
    assert all(f["status"] == "verified" for f in report["findings"] if f["route"] != "commercial")
