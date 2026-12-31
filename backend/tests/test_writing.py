import asyncio
from uuid import uuid4

from httpx import ASGITransport, AsyncClient


def operation(**fields):
    return {"operation_id": str(uuid4()), **fields}


async def test_atomic_save_replay_conflict_restore(author):
    client, book, _ = author
    body = operation(title="序", catalog_version=0)
    first = await client.post(f"{book}/chapters", json=body)
    assert first.status_code == 200, first.text
    assert (await client.post(f"{book}/chapters", json=body)).json() == first.json()
    path = f"{book}/chapters/{first.json()['id']}"
    original = first.json()["paragraphs"][0]
    edits = [
        operation(base_version=1, title="序", paragraphs=[{**original, "text": text}])
        for text in ["  𠮷⭐️💧\u0301  ", "两端各写一句"]
    ]
    results = await asyncio.gather(*(client.put(path, json=edit) for edit in edits))
    assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
    winner = next(i for i, r in enumerate(results) if r.status_code == 200)
    conflict = results[1 - winner].json()
    assert conflict["base"] == first.json()
    assert conflict["local"]["paragraphs"] == edits[1 - winner]["paragraphs"]
    assert conflict["current"] == results[winner].json()
    replay = await client.put(path, json=edits[winner])
    assert replay.json() == results[winner].json()
    assert (await client.put(path, json={**edits[winner], "title": "异稿"})).status_code == 409
    restored = await client.post(path + "/restore", json=operation(base_version=2, version=1))
    assert restored.json()["paragraphs"] == [original]
    assert restored.json()["version"] == 3
    assert (await client.get(path + "?version=2")).json() == replay.json()
    assert [e["version"] for e in (await client.get(path + "/history")).json()] == [3, 2, 1]
    assert len((await client.get(book + "/jobs")).json()) == 3
    repeated = operation(base_version=3, title="序", paragraphs=[original, original])
    assert (await client.put(path, json=repeated)).status_code == 422
    assert (await client.get(book)).json()["revision"] == 3


async def test_user_and_book_isolation(author):
    from app.main import app

    client, book, credentials = author
    created = await client.post(book + "/chapters", json=operation(title="开头", catalog_version=0))
    other = (await client.post("books", json={"title": "另一册"})).json()["id"]
    path = "/chapters/" + created.json()["id"]
    assert (await client.get(f"books/{other}" + path)).status_code == 404
    assert (await client.get(book, headers={"X-Snow-User": str(uuid4())})).status_code == 401
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://localhost/api/"
    ) as peer:
        assert (await peer.post("auth/register", json=credentials)).status_code == 403
        peer.headers["X-Snow-Novel"] = "1"
        assert (await peer.post("auth/login", json=credentials)).status_code == 200
        assert (await peer.get(book + path)).status_code == 200
        assert (await peer.post("auth/logout")).status_code == 200
        assert (await peer.get(book + path)).status_code == 401
        assert (
            await peer.post("auth/register", json={**credentials, "username": uuid4().hex})
        ).status_code == 200
        assert (await peer.get("books")).json() == []
        assert (await peer.get(book + path)).status_code == 404
        assert (await peer.get(book + "/jobs")).status_code == 404
    assert (await client.get(book + path)).status_code == 200


async def test_profile_and_catalog_have_independent_conflict_guards(author):
    client, book, _ = author
    volume = (
        await client.post(book + "/volumes", json=operation(catalog_version=0, title="甲卷"))
    ).json()
    first = (
        await client.post(book + "/chapters", json=operation(catalog_version=1, title="甲"))
    ).json()
    second = (
        await client.post(book + "/chapters", json=operation(catalog_version=2, title="乙"))
    ).json()
    draft = operation(base_version=0, profile={"goal": "保留慢节奏", "outline": "未写的未来计划"})
    assert (await client.put(book + "/profile", json=draft)).json()["profile_version"] == 1
    assert (await client.put(book + "/profile", json=draft)).json()["profile_version"] == 1
    conflict = await client.put(
        book + "/profile", json=operation(base_version=0, profile={"goal": "新目标"})
    )
    assert conflict.status_code == 409
    assert conflict.json()["profile"]["goal"] == draft["profile"]["goal"]
    ids = [second["id"], first["id"]]
    chapters = [{"id": value, "volume_id": volume["id"]} for value in ids]
    invalid = operation(catalog_version=3, volumes=[volume], chapters=chapters[:1])
    assert (await client.put(book + "/catalog", json=invalid)).status_code == 409
    order = operation(catalog_version=3, volumes=[volume], chapters=chapters)
    catalog = (await client.put(book + "/catalog", json=order)).json()
    assert catalog["catalog_version"] == 4
    assert [c["id"] for c in catalog["chapters"]] == ids
    assert (await client.put(book + "/catalog", json=order)).json() == catalog
    assert (
        await client.put(book + "/catalog", json={**order, "operation_id": str(uuid4())})
    ).status_code == 409
    updated = operation(base_version=1, profile={"goal": "目标已纠正"})
    assert (await client.put(book + "/profile", json=updated)).json()["profile_version"] == 2
    versions = (await client.get(book + "/profiles")).json()
    assert [v["profile"]["goal"] for v in versions] == ["目标已纠正", "保留慢节奏"]


async def test_database_policy_fails_closed_and_resets_scope(author):
    from uuid import UUID

    from sqlalchemy import text

    from app.db import bind_scope, sessions

    client, book, _ = author
    owner = UUID((await client.get("auth/me")).json()["id"])
    target = UUID(book.split("/")[-1])
    assert (
        await client.post(book + "/chapters", json=operation(catalog_version=0, title="章"))
    ).status_code == 200
    async with sessions()() as db:
        async with db.begin():
            role = await db.scalar(text("SELECT current_user"))
            assert role == "snow_app"
            assert await db.scalar(text("SELECT count(*) FROM edition")) == 0
            await bind_scope(db, owner)
            assert await db.scalar(text("SELECT count(*) FROM edition")) == 0
            await bind_scope(db, owner, uuid4())
            assert await db.scalar(text("SELECT count(*) FROM edition")) == 0
            await bind_scope(db, owner, target)
            assert await db.scalar(text("SELECT count(*) FROM edition")) == 1
        async with db.begin():
            assert await db.scalar(text("SELECT count(*) FROM edition")) == 0


async def test_pending_job_failure_rolls_back_edition_and_receipt(author, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    from app import writing

    client, book, _ = author
    first = (
        await client.post(book + "/chapters", json=operation(catalog_version=0, title="草稿"))
    ).json()
    path = book + "/chapters/" + first["id"]
    request = operation(
        base_version=1,
        title="草稿",
        paragraphs=[{"id": first["paragraphs"][0]["id"], "text": "准备保存"}],
    )

    async def fail_queue(*args, **kwargs):
        raise SQLAlchemyError("interrupted outbox INSERT")

    with monkeypatch.context() as patch:
        patch.setattr(writing, "enqueue", fail_queue)
        assert (await client.put(path, json=request)).status_code == 503
    assert (await client.get(path)).json() == first
    assert len((await client.get(book + "/jobs")).json()) == 1
    assert (await client.put(path, json=request)).json()["version"] == 2
    assert len((await client.get(book + "/jobs")).json()) == 2


async def test_api_checks_restricted_database_role(author):
    from app.access import verify_database_role

    await verify_database_role()
