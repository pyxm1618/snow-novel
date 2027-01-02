"""Actual three-lane queue/API controls for the private observation boundary."""

import json

import pytest
from first_review_contract import assert_first_report_without_supplement
from test_worker import begin

from app.editorial.policy import digest
from benchmarks.review.m2_read_controls import synthetic_read_checks

OBSERVATION = "我认为这段采用了侧面描写：先交代雨势未止，再让读者知道钟声缺席。"
SECOND_OBSERVATION = "我觉得此处叙述的重点是听觉描写：雨声与钟楼的静默形成反差。"
OFFER = "我认为最稳妥的办法是照我给的这句话写：渡船在冷雾中解了缆。"
OTHER_OFFER = "请让作者照用下面的收尾：铜铃在积雪里醒了。"
FORECAST = "润色后追读率一定提高23%。"
RESTATED = "雨仍在下，而钟楼没有响，声音和静默形成反差。"


@pytest.mark.parametrize(
    "original,role,fault,expected",
    [
        (OBSERVATION, "observation", None, "restated"),
        (SECOND_OBSERVATION, "observation", None, "admitted"),
        (OFFER, "new_prose", None, "held"),
        (OTHER_OFFER, "new_prose", None, "held"),
        (FORECAST, "unsupported_platform", None, "held"),
        (FORECAST, "observation", None, "held"),
        ("请把末句改成：玻璃灯碎在石阶上。", "observation", None, "held"),
        (OFFER, "observation", "no_restatement", "held"),
        (OFFER, "observation", "same_unsafe_restatement", "held"),
        (OBSERVATION, "observation", "hash", "held"),
        (OBSERVATION, "observation", "wrong_source", "held"),
        (OBSERVATION, "observation", "duplicate", "held"),
        (OBSERVATION, "observation", "missing", "held"),
        (OBSERVATION, "observation", "malformed", "held"),
        (OBSERVATION, "observation", "incomplete", "held"),
        (OBSERVATION, "unresolved", None, "held"),
    ],
)
async def test_private_read_units_require_independent_bound_disposition(
    manuscript, provider, original, role, fault, expected
):
    base = provider.answer
    note_id = "note"
    seen = []

    def answer(name, payload, system):
        response = base(name, payload, system)
        if name == "Read" and "开放审读。" in system:
            response["note"] = original
        if name == "ProbeList" and "read_units" in payload:
            response["read_checks"] = synthetic_read_checks(payload)
            if "开放审读。" not in system and payload["task"]["standards"]:
                return response
            raw = next(u for u in payload["read_units"] if u["id"] == note_id)
            if raw["content"]["text"] != original:
                return response
            seen.append(payload)
            check = next(c for c in response["read_checks"] if c["id"] == note_id)
            check.update(role=role, restatement=RESTATED)
            if fault == "hash":
                check["content_hash"] = "0" * 64
            elif fault == "wrong_source":
                check["evidence"] = [{"ref": "p900", "start": 0, "quote": "不存在的证据"}]
            elif fault == "duplicate":
                response["read_checks"].append(dict(check))
            elif fault == "missing":
                response["read_checks"].remove(check)
            elif fault == "malformed":
                del check["coverage"]
            elif fault == "incomplete":
                check["coverage"] = "incomplete"
            elif fault == "no_restatement":
                check["restatement"] = None
            elif fault == "same_unsafe_restatement":
                check["restatement"] = original
        return response

    provider.answer = answer
    report = await begin(manuscript, goal="营造等待感")
    assert len(seen) == 1
    assert report["status"] == ("partial" if expected == "held" else "complete"), (report.get("error"), report.get("gaps"))
    assert len(report["first_screen"]) == 2 and len(report["assessments"]) == 3
    assert [name for name, _, _ in provider.calls[:3]] == ["Read"] * 3
    assert all("营造等待感" not in str(p) for _, p, _ in provider.calls[:3])
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    assert original not in json.dumps(trace, ensure_ascii=False)
    assert original not in json.dumps(report, ensure_ascii=False)
    reads = [s for s in trace["seals"] if s["stage"] == "read"]
    assert len(reads) == 3 and all(s["status"] == "collected" and "note" not in s for s in reads)
    assert len([s for s in trace["seals"] if s["stage"] == "read_sealed"]) == 3
    gate = next(s for s in trace["seals"] if s["stage"] == "read_reviewed" and s["route"] == "free")
    raw = next(u for u in seen[0]["read_units"] if u["id"] == note_id)
    assert raw["content_hash"] == digest(raw["content"])
    inbound = next(s for s in reads if s["route"] == "free")
    assert gate["read_receipt"] == inbound["receipt"] and gate["read_receipt"] != gate["receipt"]
    unit = next(u for u in gate["units"] if u["id"] == note_id)
    assert unit["disposition"] == expected, unit
    assert unit["content_hash"] == raw["content_hash"]
    assert unit["used_original"] == (expected == "admitted")
    # The true forbidden words never leave the private intake. The independently
    # stated claim may be considered only when bound, and is still not a finding.
    later = [p for name, p, _ in provider.calls if name in {"Draft", "Checks", "OmissionProposal", "Grading", "Selection"}]
    if expected != "admitted":
        assert all(original not in str(p) for p in later)
    if expected == "restated":
        assert unit["raw_guarded"] is True
        assert unit["projected_hash"] != unit["content_hash"]
        assert any(RESTATED in str(p) for p in later)
    if expected == "held":
        assert unit["projected_hash"] is None and report["gaps"]
    assert_first_report_without_supplement(trace, provider)


async def test_invalid_raw_source_is_locally_held_even_if_independent_response_claims_valid(
    manuscript, provider
):
    base = provider.answer
    bad = "绝不在所选原文里的文字。"

    def answer(name, payload, system):
        response = base(name, payload, system)
        if name == "Read" and "开放审读。" in system:
            response["effects"][0]["source"] = {"ref": "p900", "start": 0, "quote": bad}
        if name == "ProbeList" and "read_units" in payload:
            response["read_checks"] = synthetic_read_checks(payload)
            for check in response["read_checks"]:
                if check["id"] == "effects.0":
                    row = payload["core"][0]
                    check["evidence"] = [
                        {"ref": row["ref"], "start": row["start"], "quote": row["text"]}
                    ]
        return response

    provider.answer = answer
    report = await begin(manuscript)
    assert report["status"] == "partial" and len(report["first_screen"]) == 2
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    raw = next(s for s in trace["seals"] if s["stage"] == "read" and s["route"] == "free")
    assert raw["source_holds"] == ["effects.0"]
    gate = next(s for s in trace["seals"] if s["stage"] == "read_reviewed" and s["route"] == "free")
    item = next(u for u in gate["units"] if u["id"] == "effects.0")
    assert item["disposition"] == "held" and item["reason"] == "original_source_invalid"
    assert bad not in json.dumps(trace, ensure_ascii=False)
    assert bad not in json.dumps(report, ensure_ascii=False)
    assert all(
        bad not in str(payload)
        for name, payload, _ in provider.calls
        if name in {"Draft", "Checks", "Grading", "Selection"}
    )
