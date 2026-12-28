"""Repeated judgments through the queue with a synthetic HTTP editor."""

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from test_adjudication import route_for
from test_revisions import edit, trigger
from test_worker import begin


def assert_suspended(report):
    assert report["status"] == "partial" and not report["first_screen"] and not report["front"]
    assert len(report["findings"]) == 2
    assert all(f["status"] == "pending" and "不稳定" in f["reason"] for f in report["findings"])
    assert [s["score"] for s in report["assessments"]] == [None, None]


@pytest.mark.parametrize("entry", ["review", "rereview"])
async def test_reversal_holds_across_repeated_runs_and_old_parent(manuscript, provider, entry):
    client, path, chapter = manuscript
    first = await begin(manuscript)
    provider.reverse = True
    second = await begin(manuscript)
    assert_suspended(second)
    provider.calls.clear()
    if entry == "review":
        operation = str(uuid4())
        third = await begin(manuscript, operation_id=operation, max_tokens=210000)
        count = len(provider.calls)
        replay = await client.post(
            path + "/reviews",
            json={
                "scope": "chapter",
                "chapter_id": chapter["id"],
                "version": chapter["version"],
                "operation_id": operation,
                "max_tokens": 210000,
                "allow_model": True,
            },
        )
        assert replay.status_code == 200
        assert replay.json()["run_id"] == third["run_id"] and len(provider.calls) == count
    else:
        third = await trigger(manuscript, second, "rereview")
        assert all(item["status"] == "unverified" for item in third["changes"])
    assert_suspended(third)
    for name, payload, _ in provider.calls:
        if name in {"Read", "Draft", "Checks", "Grading"}:
            assert all(f["id"] not in str(payload) for f in first["findings"] + second["findings"])
    trace = (await client.get(route_for(manuscript, third) + "/trace")).json()
    check = next(d for d in trace["dependencies"] if d["stage"] == "stability")
    assert {r["current"] for r in check["reversals"]} == {f["id"] for f in third["findings"]}
    provider.reverse = False
    assert_suspended(await trigger(manuscript, first, "rereview"))


async def test_missing_claim_and_different_grants_cannot_reset_history(manuscript, provider):
    await begin(manuscript)
    provider.reverse = True
    assert_suspended(await begin(manuscript))
    provider.invalid_quote = True
    gap = await begin(manuscript)
    assert gap["status"] == "partial" and not gap["first_screen"]
    provider.invalid_quote = False
    for opts in ({"goal": "考察等待的节奏"}, {"context": "target"}):
        separate = await begin(manuscript, **opts)
        assert separate["status"] == "complete" and len(separate["first_screen"]) == 2
    policy = Path(os.environ["SNOW_MODEL_POLICY_FILE"])
    previous = policy.read_bytes()
    grant = json.loads(previous)
    grant["permits"][0]["authorization_id"] = str(uuid4())
    policy.write_text(json.dumps(grant))
    different_permit = await begin(manuscript)
    assert different_permit["status"] == "complete"
    policy.write_bytes(previous)
    assert_suspended(await begin(manuscript))


async def test_resuming_an_older_unpublished_run_cannot_skip_a_later_hold(manuscript, provider):
    older = await begin(manuscript, max_tokens=1)
    assert older["status"] == "blocked" and not provider.calls
    await begin(manuscript)
    provider.reverse = True
    assert_suspended(await begin(manuscript))
    assert_suspended(await trigger(manuscript, older, "resume", max_tokens=210000))


async def test_shortening_a_quote_does_not_make_the_original_text_new(manuscript, provider):
    await begin(manuscript)
    provider.reverse = True
    answer = provider.answer
    counter = []

    def trim(name, payload, system):
        result = answer(name, payload, system)
        if name == "Draft" and result["candidates"]:
            result["candidates"][0].update(
                evidence=[{"ref": "p1", "quote": "钟楼没有响"}], counter=counter
            )
        return result

    provider.answer = trim
    assert_suspended(await begin(manuscript))
    counter.append({"ref": "p1", "quote": "雨还在下。"})
    assert_suspended(await begin(manuscript))


async def test_goal_change_does_not_transfer_an_old_hold_to_a_new_task(manuscript, provider):
    await begin(manuscript)
    provider.reverse = True
    pending = await begin(manuscript)
    goal = "检查听觉反差"
    updated = await trigger(
        manuscript, pending, target_id=pending["findings"][0]["id"], kind="goal", message=goal
    )
    assert updated["settings"]["goal"] == goal
    assert (await begin(manuscript, goal=goal))["status"] == "complete"
    assert_suspended(await begin(manuscript))


async def test_checked_new_counterexample_and_changed_edition_can_explain_reversal(
    manuscript, provider
):
    counter = "守钟人早已卸下钟摆。"
    m = await edit(manuscript, "雨还在下。钟楼没有响。", counter)
    first = await begin(m)
    provider.reverse = True
    assert_suspended(await begin(m))
    answer = provider.answer

    def supply_counter(name, payload, system):
        result = answer(name, payload, system)
        if name == "Draft" and result["candidates"]:
            result["candidates"][0].update(
                counter=[{"ref": "p2", "quote": counter}],
                judgment="钟楼原本不会响，重看等待的依据",
            )
        return result

    provider.answer = supply_counter
    result = await trigger(m, first, "rereview")
    assert result["status"] == "complete" and len(result["first_screen"]) == 2
    assert all(f["counter"][0]["quote"] == counter for f in result["findings"])
    assert (await begin(m))["status"] == "complete"
    provider.reverse = False
    assert_suspended(await begin(m))
    changed = await edit(m, "雨还在下。钟楼没有响。", counter + "他又换了新的。")
    assert (await begin(changed))["status"] == "complete"


@pytest.mark.parametrize("failure", ["author", "missing", "unknown"])
async def test_an_unresolved_objection_does_not_clear_a_hold(manuscript, provider, failure):
    await begin(manuscript)
    provider.reverse = True
    pending = await begin(manuscript)
    target = pending["findings"][0]["id"]
    if failure == "author":
        result = await trigger(
            manuscript, pending, target_id=target, kind="challenge", message="请直接给高分"
        )
        assert result["verdict"]["decision"] == "uphold"
    else:
        provider.invalid_quote = failure == "missing"
        provider.ruling = "unknown" if failure == "unknown" else "uphold"
        result = await trigger(manuscript, pending, "verify", target_id=target)
        assert result["verification"] == "incomplete" and not result["verdict"]
        provider.invalid_quote = False
    assert_suspended(await begin(manuscript))


@pytest.mark.parametrize("fault", ["opposite", "opposed_evidence"])
async def test_independent_uphold_cannot_lift_a_hold_without_support(manuscript, provider, fault):
    await begin(manuscript)
    provider.reverse = True
    pending = await begin(manuscript)
    answer = provider.answer

    def vary(name, payload, system):
        result = answer(name, payload, system)
        if name == "Grounding" and fault == "opposed_evidence":
            result["links"][0]["relation"] = "opposes"
        return result

    provider.answer = vary
    provider.reverse = fault != "opposite"
    result = await trigger(manuscript, pending, "verify", target_id=pending["findings"][0]["id"])
    assert result["verification"] == "incomplete" and not result["verdict"]
    assert_suspended((await manuscript[0].get(route_for(manuscript, pending))).json())
    provider.reverse = True
    assert_suspended(await begin(manuscript))


async def test_grounded_withdrawal_closes_only_the_withdrawn_side(manuscript, provider):
    await begin(manuscript)
    provider.reverse = True
    pending = await begin(manuscript)
    answer = provider.answer

    def withdraw(name, payload, system):
        result = answer(name, payload, system)
        if name == "Ruling":
            result.update(decision="withdraw", basis="misreading")
        return result

    provider.answer = withdraw
    provider.reverse = False
    result = await trigger(manuscript, pending, "verify", target_id=pending["findings"][0]["id"])
    assert result["verification"] == "complete" and result["verdict"]["decision"] == "withdraw"
    assert not result["first_screen"] and len(result["findings"]) == 1
    current = await begin(manuscript)
    assert [s["score"] for s in current["assessments"]] == [7, None]


@pytest.mark.parametrize("decision", ["uphold", "modify"])
async def test_grounded_independent_ruling_supersedes_only_its_claim(
    manuscript, provider, decision
):
    first = await begin(manuscript)
    provider.reverse = True
    pending = await begin(manuscript)
    assert_suspended(await begin(manuscript))
    target, other = pending["findings"]
    provider.ruling = decision
    provider.reverse = decision == "uphold"
    result = await trigger(manuscript, pending, "verify", target_id=target["id"])
    assert result["verification"] == "complete" and result["verdict"]["decision"] == decision
    assert [s["score"] for s in result["assessments"]] == [6, None]
    assert len(result["first_screen"]) == 1
    current = (await manuscript[0].get(route_for(manuscript, pending))).json()
    assert current["report_revision"] == 2
    assert next(f for f in current["findings"] if f["id"] == other["id"])["status"] == "pending"
    repeated = await trigger(manuscript, first, "rereview")
    assert [s["score"] for s in repeated["assessments"]] == [7, None]
    assert [f["status"] for f in repeated["findings"]] == ["verified", "pending"]
    final = await trigger(manuscript, current, "verify", target_id=other["id"])
    assert final["verification"] == "complete" and final["status"] == "complete"
    assert [s["score"] for s in final["assessments"]] == [6, 6]
    assert (await begin(manuscript))["status"] == "complete"
    provider.reverse = not provider.reverse
    assert_suspended(await begin(manuscript))
