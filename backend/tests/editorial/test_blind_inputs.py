"""Inspect the actual model HTTP bodies, including the boundary of an independent review."""

import json
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

import httpx
import pytest
from test_adjudication import route_for
from test_boundaries import selection
from test_revisions import edit, trigger
from test_worker import begin, command, run_queue

from app.editorial import gateway, runs, worker
from app.editorial.policy import digest


def capture_requests(monkeypatch, provider):
    bodies = []

    async def capture(request):
        bodies.append(request.content)
        return await provider.respond(request)

    transport = httpx.MockTransport(capture)
    monkeypatch.setattr(
        gateway.httpx, "AsyncClient", lambda **kw: httpx.AsyncClient(transport=transport, **kw)
    )
    return bodies


@pytest.mark.parametrize("target", ["finding", "grade", "no_facts"])
async def test_only_the_frozen_standard_and_locations_cross_the_blind_boundary(
    manuscript, provider, monkeypatch, target
):
    original = provider.answer
    old_label, old_reason, new_reading = [str(uuid4()) for _ in range(3)]
    standard = "听觉反差值得保留吗"
    provider.supported_criteria.add(standard)
    initial = True

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft":
            item = reply["candidates"][0]
            if initial:
                item.update(dimension=old_label, judgment="雨声衬托等候。", alternative=old_reason)
            else:
                item.update(dimension="等候中的动静", effect=new_reading)
            if target == "no_facts":
                item["premises"] = []
        if name == "Checks" and target == "no_facts":
            reply["checks"][0]["premises"] = []
        if initial and name == "Grading":
            reply["assessments"][0]["reason"] = old_reason
        return reply

    provider.answer = answer
    first = await begin(manuscript, mode="focused", criteria=[standard])
    initial = False
    assert first["status"] == "complete"
    target_id = first["assessments"][0]["id"] if target == "grade" else first["first_screen"][0]
    bodies = capture_requests(monkeypatch, provider)
    verified = await trigger(manuscript, first, "verify", target_id=target_id)
    trace = (await manuscript[0].get(route_for(manuscript, verified) + "/trace")).json()
    assert [digest(raw) for raw in bodies] == [call["input_hash"] for call in trace["calls"]]
    revealed = [i for i, raw in enumerate(bodies) if old_label.encode() in raw]
    assert revealed
    start = revealed[0]
    assert trace["calls"][start]["stage"] == "counter"
    assert trace["calls"][start - 1]["stage"] == "priority"
    assert all(
        old_reason.encode() not in raw and target_id.encode() not in raw for raw in bodies[:start]
    )
    assert any(standard.encode() in raw for raw in bodies[:start])
    assert any(new_reading.encode() in raw for raw in bodies[:start])
    question = json.loads(json.loads(bodies[1])["messages"][1]["content"])["task"]["neutral_review"]
    assert question["dimensions"] == [standard]
    assert question["questions"][0]["anchors"] == [{"ref": "p1", "start": 0, "end": 11}]
    seal = next(s for s in trace["seals"] if s["stage"] == "blind_submission")
    assert datetime.fromisoformat(seal["recorded_at"]) <= datetime.fromisoformat(
        trace["calls"][start]["started_at"]
    )
    assert new_reading in str(seal["report"]) and old_label not in str(seal["report"])
    assert verified["verification"] == "complete" and verified["verdict"]["target_id"] == target_id
    history = (await manuscript[0].get(route_for(manuscript, first) + "/history")).json()
    assert len(history) == 2 and history[0]["findings"] == first["findings"]
    assert history[0]["assessments"] == history[1]["assessments"]


@pytest.mark.parametrize("field", ["subject", "predicate", "object", "time"])
async def test_free_fact_text_is_private_but_the_internal_match_still_rejects_a_wrong_topic(
    manuscript, provider, monkeypatch, field
):
    secret = str(uuid4())
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft" and "neutral_review" not in payload["task"]:
            reply["candidates"][0]["premises"][0][field] = secret
        return reply

    provider.answer = answer
    first = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    bodies = capture_requests(monkeypatch, provider)
    result = await trigger(manuscript, first, "verify", target_id=first["first_screen"][0])
    assert bodies and all(secret.encode() not in raw for raw in bodies)
    assert result["verification"] == "incomplete" and not result["verdict"]
    assert not any('"original"' in json.loads(raw)["messages"][1]["content"] for raw in bodies)
    current = (await manuscript[0].get(route_for(manuscript, first))).json()
    assert current["report_revision"] == 1 and current["findings"] == first["findings"]


@pytest.mark.parametrize("omit_second", [False, True])
async def test_a_partial_selection_grade_needs_the_correct_anchors_for_each_finding(
    manuscript, provider, monkeypatch, omit_second
):
    prefix, excerpt, later = "门口无人。", "雨还在下。钟楼没有响。", "守钟人正在城外。"
    m = await edit(manuscript, prefix + excerpt + later)
    initial = True
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft" and reply["candidates"]:
            one = reply["candidates"][0]
            one.update(evidence=[{"ref": "p1", "quote": "雨还在下。"}], premises=[])
            if initial or not omit_second:
                another = deepcopy(one)
                another.update(
                    evidence=[{"ref": "p1", "quote": "钟楼没有响。"}],
                    judgment="钟楼没有回应，停顿加重。",
                )
                reply["candidates"].append(another)
        if name == "Checks":
            for row in reply["checks"]:
                row["premises"] = []
        if name == "Grading":
            reply["assessments"][0]["finding_ids"] = [f["id"] for f in payload["verified"]]
        if name == "Ruling":
            reply["evidence"].append({"ref": "p1", "quote": "雨还在下。"})
        return reply

    provider.answer = answer
    first = await selection(m, len(prefix), len(prefix + excerpt), "target")
    initial = False
    grade = first["assessments"][0]
    assert len(grade["finding_ids"]) == 2
    bodies = capture_requests(monkeypatch, provider)
    result = await trigger(m, first, "verify", target_id=grade["id"])
    assert not any(later.encode() in raw or prefix.encode() in raw for raw in bodies)
    task = json.loads(json.loads(bodies[1])["messages"][1]["content"])["task"]["neutral_review"]
    assert [q["anchors"][0]["start"] for q in task["questions"]] == [len(prefix), len(prefix) + 5]
    if omit_second:
        assert result["verification"] == "incomplete" and not result["verdict"]
    else:
        assert (
            result["verification"] == "complete" and result["verdict"]["target_id"] == grade["id"]
        )


@pytest.mark.parametrize("previous_template", ["editorial-4", "editorial-6", "editorial-7", "editorial-8", "editorial-9", "editorial-10", "editorial-11", "editorial-12", "editorial-13", "editorial-14", "editorial-15", "editorial-16", "editorial-17", "editorial-18", "editorial-19", "editorial-20", "editorial-21"])
async def test_previous_template_queue_and_resume_are_fenced_but_history_remains_readable(
    manuscript, provider, monkeypatch, previous_template
):
    client, path, chapter = manuscript
    with monkeypatch.context() as old:
        for module in (runs, worker, gateway):
            old.setattr(module, "REVIEW_TEMPLATE", previous_template)
        history_source = await begin(manuscript)
        request = command(scope="chapter", chapter_id=chapter["id"], version=chapter["version"])
        queued = (await client.post(path + "/reviews", json=request)).json()
        assert queued["status"] == "queued"
    count = len(provider.calls)
    blocked = await run_queue(client, path, queued)
    assert blocked["status"] == "blocked" and "协议" in blocked["error"]
    resumed = await client.post(
        route_for(manuscript, blocked) + "/resume", json=command(report_revision=0)
    )
    assert resumed.status_code == 409 and len(provider.calls) == count
    previous = route_for(manuscript, history_source)
    assert (await client.get(previous + "/history")).json()[0]["findings"] == history_source[
        "findings"
    ]
    rejected = await client.post(
        previous + "/verify",
        json=command(report_revision=history_source["report_revision"],
                     target_id=history_source["first_screen"][0]),
    )
    assert rejected.status_code == 409 and len(provider.calls) == count
    assert rejected.headers["X-Review-Reselect"] == "required"
    fresh = await trigger(manuscript, history_source, "rereview")
    assert fresh["status"] == "complete" and fresh["run_id"] != history_source["run_id"]
    fresh_trace = (await client.get(route_for(manuscript, fresh) + "/trace")).json()
    assert {call["template"] for call in fresh_trace["calls"]} == {gateway.REVIEW_TEMPLATE}
    assert len(provider.calls) - count == len(fresh_trace["calls"]) > 0
    count = len(provider.calls)
    renewed = await trigger(manuscript, fresh, "verify", target_id=fresh["first_screen"][0])
    assert renewed["verification"] == "complete"
    trace = (await client.get(route_for(manuscript, renewed) + "/trace")).json()
    assert {call["template"] for call in trace["calls"]} == {gateway.REVIEW_TEMPLATE}
    assert len(provider.calls) - count == len(trace["calls"]) > 0
    history = (await client.get(previous + "/history")).json()
    assert len(history) == 1 and history[0]["findings"] == history_source["findings"]
