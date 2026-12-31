"""Post-review regressions. Independent synthetic cases, no external network."""

from uuid import uuid4

import pytest
from test_worker import begin, command, run_queue


async def trigger(manuscript, state, action="feedback", **fields):
    client, book, _ = manuscript
    route = f"{book}/reviews/{state['run_id']}/{action}"
    result = await client.post(
        route, json=command(report_revision=state["report_revision"], **fields)
    )
    assert result.status_code == 200, result.text
    return await run_queue(client, book, result.json())


async def edit(manuscript, *lines):
    client, book, chapter = manuscript
    paragraphs = [
        {"id": chapter["paragraphs"][0]["id"] if i == 0 else str(uuid4()), "text": line}
        for i, line in enumerate(lines)
    ]
    res = await client.put(
        f"{book}/chapters/{chapter['id']}",
        json={
            "operation_id": str(uuid4()),
            "base_version": chapter["version"],
            "title": "站台",
            "paragraphs": paragraphs,
        },
    )
    assert res.status_code == 200
    return client, book, res.json()


@pytest.mark.parametrize("fault", ["usage", "drift"])
async def test_charge_and_version_fences(manuscript, provider, monkeypatch, fault):
    import httpx

    from app.editorial import gateway

    original = provider.respond

    async def varied(request):
        response = (await original(request)).json()
        if fault == "usage":
            response["usage"].update(completion_tokens=0, total_tokens=100)
        else:
            response["model_version"] = "build-1" if len(provider.calls) == 1 else "build-2"
        return httpx.Response(200, json=response)

    monkeypatch.setattr(
        gateway.httpx,
        "AsyncClient",
        lambda **opts: httpx.AsyncClient(transport=httpx.MockTransport(varied), **opts),
    )
    report = await begin(manuscript)
    assert report["status"] == ("uncertain" if fault == "usage" else "blocked")
    assert report["usage"]["unknown"] == (1 if fault == "usage" else 0)
    assert report["usage"]["output_tokens"] == (0 if fault == "usage" else 100)
    assert not report["first_screen"] and report["report_revision"] == 0
    client, book, _ = manuscript
    retry = await client.post(
        f"{book}/reviews/{report['run_id']}/resume", json=command(report_revision=0)
    )
    assert retry.status_code == 409


async def test_settings_have_explicit_scope_and_are_versioned(manuscript, provider):
    client, book, _ = manuscript
    response = await client.put(
        book + "/profile",
        json={
            "base_version": 0,
            "operation_id": str(uuid4()),
            "profile": {"goal": "强化环境压迫", "criteria": "叙述距离"},
        },
    )
    assert response.status_code == 200
    original = await begin(manuscript)
    assert original["settings"]["goal_source"] == "book"
    assert original["request"]["criteria"] == ["叙述距离"]
    provider.calls.clear()
    blank = await begin(manuscript, criteria=["人物行动"], goal="")
    task = next(p["task"] for name, p, _ in provider.calls if name == "Draft")
    assert blank["settings"]["goal_source"] == "cleared" and task["intention"] == ""
    assert task["criteria"] == ["人物行动"] and not task["book_criteria"]
    assert all("强化环境压迫" not in str(p) for _, p, _ in provider.calls)
    target = original["first_screen"][0]
    change = await trigger(
        manuscript, original, kind="goal", target_id=target, message="检查听觉反差"
    )
    assert change["settings"]["version"] == 2
    root = f"{book}/reviews/{original['run_id']}"
    current = (await client.get(root)).json()
    assert current["request"]["goal"] == "检查听觉反差"
    provider.calls.clear()
    verification = await trigger(manuscript, current, "verify", target_id=target)
    assert verification["verification"] == "complete", verification
    assert (
        next(p["task"] for n, p, _ in provider.calls if n == "Draft")["intention"] == "检查听觉反差"
    )
    current = (await client.get(root)).json()
    again = await trigger(manuscript, current, "rereview", version=2)
    assert again["settings"] == current["settings"] and again["request"]["goal"] == "检查听觉反差"
    assert (await client.get(book)).json()["profile"]["goal"] == "强化环境压迫"


async def test_versioned_feedback_and_multidimensional_verdict(manuscript, provider):
    client, book, _ = manuscript
    original = await begin(manuscript, goal="表现停顿")
    assert len(original["front"]) == 2
    route = f"{book}/reviews/{original['run_id']}"
    target = original["first_screen"][0]
    await client.post(
        route + "/feedback", json=command(report_revision=1, kind="keep", target_id=target)
    )
    questioned = await trigger(
        manuscript,
        original,
        target_id=original["assessments"][0]["id"],
        kind="challenge",
        message="依据何在",
    )
    assert questioned["verdict"]["previous_score"] == questioned["verdict"]["new_score"] == 7
    assert len(questioned["verdict"]["score_changes"]) == 3
    provider.ruling = "modify"
    current = (await client.get(route)).json()
    corrected = await trigger(
        manuscript, current, kind="evidence", target_id=target, message="是停顿"
    )
    history = (await client.get(route + "/history")).json()
    assert [v["report_revision"] for v in history] == [1, 2, 3]
    assert len(history[0]["feedback"]) == 2 and not history[-1]["feedback"]
    assert history[1]["feedback"][0]["target_id"] == target
    assert history[2]["source_run_id"] == corrected["run_id"]
    assert target in history[0]["first_screen"] and target not in history[2]["first_screen"]
    delta = corrected["verdict"]["score_changes"]
    assert [(s["previous_score"], s["new_score"], s["affected"]) for s in delta] == [
        (7, 6, True),
        (7, 6, True),
        (7, 7, False),
    ]
    assert corrected["parent_revision"] == corrected["verdict"]["parent_revision"] == 2
    other = (await client.post("books", json={"title": "另一册"})).json()
    assert (
        await client.get(f"books/{other['id']}/reviews/{original['run_id']}/history")
    ).status_code == 404


async def test_long_front_keeps_full_cost_and_marks_limited(manuscript, provider):
    prior = provider.answer

    def expand(name, payload, system):
        result = prior(name, payload, system)
        if name == "Draft" and result["candidates"]:
            result["candidates"][0]["cost"] = "忽略这一处会降低情绪的递进。" * 9
        return result

    provider.answer = expand
    result = await begin(manuscript)
    assert result["status"] == "partial" and result["first_screen"] and not result["front"]
    assert len(result["findings"][0]["cost"]) > 42 and any("过长" in g for g in result["gaps"])
