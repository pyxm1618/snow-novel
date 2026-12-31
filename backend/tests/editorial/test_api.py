"""These tests require the project's isolated PostgreSQL database."""

from uuid import uuid4


def operation(**values):
    return {"operation_id": str(uuid4()), **values}


async def test_blocked_request_is_scoped_replayable_and_does_not_enqueue(manuscript, monkeypatch):
    client, book, chapter = manuscript
    monkeypatch.delenv("SNOW_MODEL_POLICY_FILE", raising=False)
    body = operation(scope="chapter", chapter_id=chapter["id"], version=2)
    reviews = book + "/reviews"
    response = await client.post(reviews, json=body)
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["status"] == "blocked" and state["usage"]["calls"] == 0
    assert (await client.post(reviews, json=body)).json() == state
    assert (await client.post(reviews, json={**body, "goal": "改目标"})).status_code == 409
    assert (await client.get(reviews)).json()[0]["run_id"] == state["run_id"]
    path = reviews + "/" + state["run_id"]
    blocked = await client.post(
        path + "/resume", json=operation(report_revision=0, allow_model=True)
    )
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["status"] == "blocked"
    jobs = (await client.get(book + "/jobs")).json()
    assert not any(j["kind"].startswith("editorial") for j in jobs)
    other = (await client.post("books", json={"title": "异书"})).json()
    for suffix in ["", "/trace"]:
        assert (
            await client.get("books/" + other["id"] + "/reviews/" + state["run_id"] + suffix)
        ).status_code == 404
    assert (await client.get(path + "/trace")).json()["calls"] == []


async def test_reject_bad_range_and_stale_anchors(manuscript):
    client, book, chapter = manuscript
    reviews = book + "/reviews"
    body = operation(scope="chapter", chapter_id=chapter["id"], version=2)
    assert (await client.post(reviews, json={**body, "version": 1})).status_code == 409
    assert (
        await client.post(
            reviews, json={**body, "end": {"paragraph_id": str(uuid4()), "offset": 1}}
        )
    ).status_code == 422
    run = (await client.post(reviews, json=body)).json()
    path = reviews + "/" + run["run_id"]
    editing = book + "/chapters/" + chapter["id"]
    changed = await client.put(
        editing,
        json=operation(
            base_version=2,
            title="夜",
            paragraphs=[{**chapter["paragraphs"][0], "text": "她撒谎说，钟楼没有响。"}],
        ),
    )
    assert changed.status_code == 200
    assert (await client.get(path)).json()["status"] == "stale"
    assert (
        await client.post(path + "/resume", json=operation(report_revision=0))
    ).status_code == 409
    again = (await client.post(path + "/rereview", json=operation(report_revision=0))).json()
    assert again["version"] == 3 and again["parent_id"] == run["run_id"]
