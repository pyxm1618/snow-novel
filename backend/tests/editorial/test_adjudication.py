"""Synthetic adjudication tests through the real queue and a local HTTP transport."""

import json
import os
from copy import deepcopy
from pathlib import Path

import pytest
from test_boundaries import selection
from test_revisions import edit, trigger
from test_worker import begin, command


def route_for(manuscript, report):
    return f"{manuscript[1]}/reviews/{report['run_id']}"


async def test_same_fact_conflict_stays_suspended_in_other_discipline(manuscript, provider):
    provider.conflict = True
    initial = await begin(manuscript)
    assert initial["status"] == "partial"
    literary, commercial = initial["findings"]
    provider.ruling = "modify"
    updated = await trigger(manuscript, initial, "verify", target_id=literary["id"])
    assert updated["verification"] == "complete" and updated["status"] == "partial", updated
    assert len(updated["findings"]) == 2
    remaining, corrected = updated["findings"]
    assert remaining["id"] == commercial["id"] and remaining["status"] == "pending"
    assert corrected["route"] == "literary" and updated["first_screen"] == [corrected["id"]]
    assert [s["score"] for s in updated["assessments"]] == [6, None]
    assert updated["assessments"][1]["finding_ids"] == [remaining["id"]]
    assert [p["route"] for n, p, _ in provider.calls if n == "Regrade"] == ["literary"]


async def test_correction_rechecks_opposite_facts_and_preserves_original(manuscript, provider):
    original = await begin(manuscript)
    provider.ruling = "modify"
    base = provider.answer

    def flip(name, payload, system):
        answer = base(name, payload, system)
        if name == "Ruling":
            answer["replacement"]["premises"][0]["positive"] = True
            answer["replacement"]["judgment"] = "钟声打断了等候。"
        return answer

    provider.answer = flip
    updated = await trigger(
        manuscript,
        original,
        kind="evidence",
        target_id=original["first_screen"][0],
        message="重新核对钟声",
    )
    assert updated["status"] == "partial" and not updated["first_screen"], updated
    assert len(updated["findings"]) == 2 and all(
        f["status"] == "pending" for f in updated["findings"]
    )
    assert all(s["score"] is None for s in updated["assessments"])
    trace = (await manuscript[0].get(route_for(manuscript, updated) + "/trace")).json()
    seal = next(s for s in trace["seals"] if s["route"] == "revision_joint")
    assert seal["stage"] == "reconciled" and len(seal["pending"]) == 2
    history = (await manuscript[0].get(route_for(manuscript, original) + "/history")).json()
    assert history[0]["first_screen"] == original["first_screen"] and not history[1]["first_screen"]


@pytest.mark.parametrize("action", ["split", "withdraw"])
async def test_split_and_withdrawal_keep_source_and_score_differences(manuscript, provider, action):
    initial = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    target = initial["first_screen"][0]
    provider.ruling = "modify"
    base = provider.answer

    def decide(name, payload, system):
        answer = base(name, payload, system)
        if name == "Ruling":
            if action == "withdraw":
                answer.update(decision="withdraw", replacement=None)
            else:
                second = deepcopy(answer["replacement"])
                second.update(judgment="先听雨，反衬缺席的回应")
                answer["additional_replacements"] = [second]
        return answer

    provider.answer = decide
    updated = await trigger(
        manuscript, initial, kind="evidence", target_id=target, message="核对前后文"
    )
    assert updated["verdict"]["previous_ids"] == [target]
    ids = updated["verdict"]["current_ids"]
    assert ids == [f["id"] for f in updated["findings"]]
    grade = updated["assessments"][0]
    assert grade["finding_ids"] == ids
    if action == "withdraw":
        assert (
            not ids
            and not updated["first_screen"]
            and updated["status"] == "partial"
            and updated["gaps"]
        )
        assert grade["score"] is None
    else:
        assert len(ids) == 2 and grade["score"] == 6 and updated["status"] == "complete"
        assert updated["verdict"]["score_changes"][0]["previous_score"] == 7


@pytest.mark.parametrize("reason", ["gap", "object", "time", "elsewhere"])
async def test_independent_answer_requires_matching_neutral_object(manuscript, provider, reason):
    m = await edit(manuscript, "雨还在下。钟楼没有响。", "修钟人作证，钟摆还未装好。")
    first = await begin(m)
    base = provider.answer
    provider.calls.clear()

    def alter(name, payload, system):
        answer = base(name, payload, system)
        if name == "Draft":
            item = answer["candidates"][0]
            item["evidence"] = [{"ref": "p2", "quote": "钟摆还未装好。"}]
            if reason == "object":
                item["premises"][0]["subject"] = "远方货轮"
            if reason == "time":
                item["premises"][0]["time"] = "十年前"
            if reason == "gap":
                answer["gaps"] = ["尚未核实钟声"]
        return answer

    provider.answer = alter
    target = first["assessments"][0]["id"]
    second = await trigger(m, first, "verify", target_id=target)
    task = next(p["task"]["neutral_review"] for n, p, _ in provider.calls if n == "Draft")
    assert task["dimensions"] == [first["assessments"][0]["dimension"]]
    assert "positive" not in str(task) and target not in str(task)
    question = task["questions"][0]
    assert "objects" not in question and "dimension" not in question
    assert question["anchors"] == [{"ref": "p1", "start": 0, "end": 11}]
    assert question["criterion_ids"] == [first["assessments"][0]["criterion_id"]]
    current = (await m[0].get(route_for(m, first))).json()
    if reason == "elsewhere":
        assert second["verification"] == "complete" and current["report_revision"] == 2, second
    else:
        assert (
            second["verification"] == "incomplete" and second["error"] and not second["verdict"]
        ), second
        assert all(n != "Ruling" for n, _, _ in provider.calls)
        assert current["report_revision"] == 1 and current["first_screen"] == first["first_screen"]


async def test_original_processing_grant_is_checked_even_with_current_verify_permission(
    manuscript, provider
):
    first = await begin(manuscript)
    policy = Path(os.environ["SNOW_MODEL_POLICY_FILE"])
    doc = json.loads(policy.read_text())
    doc["permits"][0]["purposes"] = ["verify"]
    policy.write_text(json.dumps(doc))
    provider.calls.clear()
    response = await manuscript[0].post(
        route_for(manuscript, first) + "/verify",
        json=command(report_revision=1, target_id=first["first_screen"][0]),
    )
    assert response.status_code == 200 and response.json()["status"] == "blocked"
    assert response.json()["verification"] == "incomplete" and not provider.calls


async def test_correction_on_selected_text_cannot_be_based_only_on_context(manuscript, provider):
    base = provider.answer

    def alter(name, payload, system):
        answer = base(name, payload, system)
        if name == "Draft" and answer["candidates"]:
            answer["candidates"][0]["evidence"] = [{"ref": "p1", "quote": "钟楼没有响。"}]
        if name == "Ruling":
            answer["replacement"]["evidence"] = answer["evidence"] = [
                {"ref": "p1", "quote": "雨还在下。"}
            ]
        return answer

    provider.answer = alter
    first = await selection(manuscript, 5, 11)
    target = first["first_screen"][0]
    provider.ruling = "modify"
    attempt = await trigger(
        manuscript, first, kind="evidence", target_id=target, message="请看前句"
    )
    assert attempt["status"] == "failed" and "目标原文" in attempt["error"]
    ruling = next(p for n, p, _ in provider.calls if n == "Ruling")
    assert [r["text"] for r in ruling["core"]] == ["钟楼没有响。"]
    assert [r["text"] for r in ruling["sources"]] == ["雨还在下。"]
    assert (await manuscript[0].get(route_for(manuscript, first))).json()["report_revision"] == 1


async def test_missing_grade_scope_and_unrelated_focused_question_do_not_score(
    manuscript, provider
):
    first = await begin(manuscript, mode="focused", criteria=["船主取得印信的渠道"])
    assert (
        first["status"] == "partial"
        and not first["first_screen"]
        and first["assessments"][0]["score"] is None
    )
    assert first["findings"][0]["status"] == "pending"
    assert not any(n == "Grading" for n, _, _ in provider.calls)
    base = provider.answer

    def empty(name, payload, system):
        answer = base(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system:
            return {"candidates": [], "gaps": []}
        if name == "Draft" and "文学编辑。" in system:
            answer["inspections"].pop()
        return answer

    provider.answer = empty
    second = await begin(manuscript)
    assert second["status"] == "partial" and any("商业审读" in g for g in second["gaps"])
    assert [g["score"] for g in second["assessments"]] == [7, None]
    assert len(second["checks"]) == 7 and second["checks"][-1]["status"] == "missing"
    history = (await manuscript[0].get(route_for(manuscript, second) + "/history")).json()
    assert history[0]["checks"] == second["checks"]


async def test_same_snapshot_reversal_on_rereview_is_not_persistence(manuscript, provider):
    first = await begin(manuscript)
    provider.reverse = True
    second = await trigger(manuscript, first, "rereview", version=first["version"])
    assert second["status"] == "partial" and not second["first_screen"], second
    assert all(s["score"] is None for s in second["assessments"])
    assert {c["status"] for c in second["changes"]} == {"unverified"}
    assert all("不稳定" in f["reason"] for f in second["findings"])


async def test_new_counterevidence_allows_a_changed_judgment_without_false_persistence(
    manuscript, provider
):
    m = await edit(manuscript, "雨还在下。钟楼没有响。", "有人误以为是钟响。")
    initial = await begin(m)
    provider.reverse = True
    original = provider.answer

    def add_counter(name, payload, system):
        answer = original(name, payload, system)
        if name == "Draft" and answer["candidates"]:
            answer["candidates"][0]["counter"] = [{"ref": "p2", "quote": "有人误以为是钟响。"}]
        return answer

    provider.answer = add_counter
    now = await trigger(m, initial, "rereview", version=initial["version"])
    assert now["status"] == "complete" and len(now["first_screen"]) == 2, now
    assert all(f["counter"] and f["kind"] == "revisit" for f in now["findings"])
    assert {c["status"] for c in now["changes"]} == {"unverified"}


async def test_explicit_lack_of_evidence_is_kept_for_the_right_route(manuscript, provider):
    original = provider.answer

    def missing(name, payload, system):
        answer = original(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system:
            answer.update(candidates=[], gaps=["连载吸引力缺少栏目定位"],
                          gap_requests=[{"purpose": "platform_context",
                                         "criterion_ids": [s["id"] for s in payload["task"]["standards"]],
                                         "sources": []}])
        return answer

    provider.answer = missing
    report = await begin(manuscript)
    assert report["status"] == "partial"
    assert (
        report["assessments"][1]["score"] is None
        and "栏目定位" in report["assessments"][1]["reason"]
    )
    assert not any("未交意见" in g for g in report["gaps"])


async def test_on_a_score_only_the_requested_grade_is_explicitly_affected(manuscript, provider):
    initial = await begin(manuscript, goal="保留雨声层次")
    target = initial["assessments"][0]["id"]
    updated = await trigger(
        manuscript, initial, kind="challenge", target_id=target, message="听觉距离意味着什么"
    )
    assert [s["affected"] for s in updated["verdict"]["score_changes"]] == [True, False, False]
