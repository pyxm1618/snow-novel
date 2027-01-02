"""Prove full rubric accounting and first-call window checks with real queue transactions."""

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from test_adjudication import route_for
from test_revisions import edit, trigger
from test_worker import begin

from app.editorial.policy import digest


@pytest.mark.parametrize("decision", ["modify", "uphold", "no_support"])
async def test_new_goal_inserts_a_grade_without_renumbering_prior_criteria(
    manuscript, provider, decision
):
    provider.supported_criteria.add("人物位置")
    first = await begin(manuscript, criteria=["人物位置"])
    assert first["status"] == "complete" and len(first["assessments"]) == 3
    originals = {(s["route"], s["dimension"]): s["id"] for s in first["assessments"]}
    base = provider.answer
    provider.ruling = "modify" if decision == "modify" else "uphold"

    def align(name, payload, system):
        answer = base(name, payload, system)
        if name == "Ruling" and decision == "modify":
            answer.update(basis="goal", reason="新目标改变了此处的听觉取舍")
        if name == "Alignment" and decision == "no_support":
            answer.update(supported=False, reason="没有相应的卧室原文")
        return answer

    provider.answer = align
    amended = await trigger(
        manuscript,
        first,
        target_id=first["first_screen"][0],
        kind="goal",
        message="注意环境的压迫感",
    )
    grades = amended["assessments"]
    assert [s["dimension"] for s in grades] == [
        "文学完成度",
        "作者意图达成",
        "人物位置",
        "连载吸引力",
    ], amended
    assert len({s["id"] for s in grades}) == 4
    expected = grades[1]
    change = next(
        item for item in amended["verdict"]["score_changes"] if item["id"] == expected["id"]
    )
    assert change["previous_score"] is None and change["affected"]
    for s in grades:
        if s != expected:
            assert originals[(s["route"], s["dimension"])] == s["id"]
    assert grades[-1] == first["assessments"][-1]
    if decision == "no_support":
        assert (
            amended["status"] == "partial"
            and not expected["finding_ids"]
            and expected["score"] is None
        )
        assert "新目标缺少已核实的本路同一标准依据" in str(amended["gaps"])
        assert "卧室原文" not in str(amended)
        trace = (await manuscript[0].get(route_for(manuscript, amended) + "/trace")).json()
        assert "卧室原文" not in str(trace)
        assert any(s["stage"] == "goal_alignment" and not s["supported"]
                   and s["reason_hash"] == digest("没有相应的卧室原文") for s in trace["seals"])
    else:
        assert amended["status"] == "complete" and expected["score"] == change["new_score"] == 6
        assert expected["finding_ids"] == [
            f["id"] for f in amended["findings"] if f["route"] == "literary"
        ]
    history = (await manuscript[0].get(route_for(manuscript, first) + "/history")).json()
    assert history[0]["assessments"] == first["assessments"] and history[1]["assessments"] == grades


async def test_withdrawn_only_mandatory_lane_yields_explicit_dimension_gap(manuscript, provider):
    base = provider.answer

    def withdraw(name, payload, system):
        result = base(name, payload, system)
        if name == "Checks" and payload["candidates"][0]["id"].startswith("commercial."):
            result["checks"][0].update(
                verdict="withdrawn", support=False, reason="旧依据没有改变阅读期待"
            )
        return result

    provider.answer = withdraw
    report = await begin(manuscript)
    assert report["status"] == "partial" and len(report["first_screen"]) == 1
    literary, commercial = report["assessments"]
    assert literary["score"] == 7 and not commercial["finding_ids"] and commercial["score"] is None
    assert "独立核验撤回此项意见" in commercial["reason"]
    trace = (await manuscript[0].get(route_for(manuscript, report) + "/trace")).json()
    assert "旧依据没有改变阅读期待" not in str(trace)
    assert any(s["stage"] == "checked" and s["route"] == "commercial"
               and s["checks"][0]["verdict"] == "withdrawn"
               and s["checks"][0]["reason_hash"] == digest("旧依据没有改变阅读期待")
               for s in trace["seals"])
    assert any(
        commercial["dimension"] in gap and commercial["reason"] in gap for gap in report["gaps"]
    )
    assert [n for n, _, _ in provider.calls].count("Grading") == 1


@pytest.mark.parametrize("size", [1100, 1600])
async def test_preflight_prices_the_fixed_checklist_and_body_before_any_read(
    manuscript, provider, size
):
    source = await edit(manuscript, "咔嗒咔嗒。" * size)
    blocked = await begin(source)
    assert blocked["status"] == "blocked" and "校对" in blocked["error"] and not provider.calls, (
        blocked
    )
    resumed = await trigger(source, blocked, "resume", max_tokens=350000)
    assert resumed["status"] == "blocked" and not provider.calls
    # A small complete target remains reviewable.
    narrowed = await edit(source, "雨还在下。钟楼没有响。")
    reviewed = await begin(narrowed)
    assert reviewed["status"] == "complete", reviewed


async def test_server_permit_smaller_than_a_mandatory_fixed_step_spends_nothing(
    manuscript, provider
):
    client, path, _ = manuscript
    policy = Path(os.environ["SNOW_MODEL_POLICY_FILE"])
    content = json.loads(policy.read_text())
    content["permits"][0]["max_tokens"] = 18000
    policy.write_text(json.dumps(content))
    assert (
        await client.put(
            path + "/profile",
            json={
                "operation_id": str(uuid4()),
                "base_version": 0,
                "profile": {"outline": "未发生的计划。" * 1200},
            },
        )
    ).status_code == 200
    blocked = await begin(manuscript)
    assert blocked["status"] == "blocked" and "服务端" in blocked["error"] and not provider.calls
    trace = (await client.get(route_for(manuscript, blocked) + "/trace")).json()
    assert trace["budget"]["fixed_input_upper"]["顺读"] < 18000
    assert max(trace["budget"]["fixed_input_upper"].values()) > 18000 and not trace["calls"]
