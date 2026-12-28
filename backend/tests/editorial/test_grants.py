"""Revision fences acknowledge the catalogue the author actually approved."""

from uuid import UUID, uuid4

import pytest
from test_boundaries import add_chapter
from test_worker import begin, command, run_queue


def versions(entry):
    return {key: entry[key] for key in ("revision", "memory_version")}


@pytest.mark.parametrize("change", ["profile", "chapter", "memory"])
async def test_stale_snapshot_cannot_start_or_rereview_a_new_catalogue(
    manuscript, provider, change
):
    client, path, chapter = manuscript
    previous = await begin(manuscript)
    baseline = versions(previous)
    provider.calls.clear()
    if change == "profile":
        assert (
            await client.put(
                path + "/profile",
                json={
                    "operation_id": str(uuid4()),
                    "base_version": 0,
                    "profile": {"goal": "写出夜色的压迫感"},
                },
            )
        ).status_code == 200
    elif change == "chapter":
        await add_chapter(manuscript, "多了一段原文。")
    else:
        from app.db import bind_scope, sessions
        from app.platform import BookContext, invalidate_memory, load_book

        account = UUID((await client.get("auth/me")).json()["id"])
        book = UUID(path.split("/")[-1])
        async with sessions().begin() as db:
            await bind_scope(db, account, book)
            await invalidate_memory(BookContext(db, await load_book(db, account, book)))
    fresh = versions((await client.get(path)).json())
    assert fresh != baseline
    reviews = path + "/reviews"
    route = reviews + "/" + previous["run_id"] + "/rereview"
    for url, opts in [
        (reviews, {"scope": "book"}),
        (route, {"report_revision": 1, "version": chapter["version"]}),
    ]:
        stale = await client.post(url, json=command(**opts, **baseline))
        assert stale.status_code == 409 and stale.headers["X-Review-Reselect"] == "required"
    assert not provider.calls and len((await client.get(reviews)).json()) == 1
    approved = await client.post(
        route, json=command(report_revision=1, version=chapter["version"], **fresh)
    )
    assert approved.status_code == 200, approved.text
    revised = await run_queue(client, path, approved.json())
    assert revised["status"] == "complete" and versions(revised["request"]) == fresh, revised
    assert provider.calls


@pytest.mark.parametrize("mismatch", ["revision", "memory_version"])
async def test_stale_grant_is_rejected_for_feedback_verify_reader_and_resume(
    manuscript, provider, mismatch
):
    client, path, ch = manuscript
    previous = await begin(manuscript)
    blocked = await begin(manuscript, max_tokens=1)
    assert blocked["status"] == "blocked"
    provider.calls.clear()
    stale = versions(previous)
    stale[mismatch] += 1
    reviews = path + "/reviews"
    target = {"target_id": previous["first_screen"][0], "report_revision": 1}
    parent = reviews + "/" + previous["run_id"]
    for url, opts in [
        (
            reviews,
            {
                "scope": "chapter",
                "chapter_id": ch["id"],
                "version": ch["version"],
                "mode": "reader",
            },
        ),
        (parent + "/feedback", {**target, "kind": "goal", "message": "改目标"}),
        (parent + "/verify", target),
        (reviews + "/" + blocked["run_id"] + "/resume", {"report_revision": 0}),
    ]:
        result = await client.post(url, json=command(**opts, **stale))
        assert result.status_code == 409 and result.headers["X-Review-Reselect"] == "required"
    assert not provider.calls and not (await client.get(parent)).json()["feedback"]
    grant = command(report_revision=0, **versions(previous))
    response = await client.post(reviews + "/" + blocked["run_id"] + "/resume", json=grant)
    assert response.status_code == 200
    completed = await run_queue(client, path, response.json())
    assert completed["status"] == "complete"
    assert (
        await client.post(reviews + "/" + blocked["run_id"] + "/resume", json={**grant, **stale})
    ).status_code == 409
