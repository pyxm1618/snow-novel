from uuid import UUID

from app.memory import panels

from .conftest import Book
from .test_changes import apply, quote


def suffix(state, page=1, size=1, section="all"):
    return (
        f"/memory?revision={state['revision']}&memory_version={state['memory_version']}"
        f"&page={page}&page_size={size}&section={section}"
    )


async def test_author_local_and_status_never_build_whole_book(book, monkeypatch):
    first = await book.append("孙默私下提防纪琦。", "马车进城。")
    second = await book.append("纪琦看见白鹿。")
    await book.append("何宁提防郭越。")
    pending = await book.get("/memory/status")
    assert pending["progress"]["pending"] == 3
    await book.work()
    await apply(book, "hook", "create", title="鹿角", evidence=[quote(second)])

    def forbidden(*args, **kwargs):
        raise AssertionError("unexpected full projection")

    monkeypatch.setattr(panels, "load", forbidden)
    current = await book.get("/memory/status")
    assert current["etag"] != pending["etag"]
    assert current["progress"]["done"] == 3
    local = await book.get("/memory?chapter_id=" + second["id"])
    assert local["relations"][0]["evidence"][0]["chapter_id"] == first["id"]
    assert local["hooks"][0]["title"] == "鹿角"
    assert {p["name"] for p in local["people"]} == {"纪琦", "孙默"}
    assert "何宁" not in str(local) and "郭越" not in str(local)
    restricted = await book.get("/memory?through=" + second["id"])
    assert "鹿角" not in str(restricted)
    assert (
        await book.client.get(book.path + suffix(current) + "&through=" + first["id"])
    ).status_code == 422
    assert (await book.client.get(book.path + "/memory?page=2")).status_code == 422


async def test_shared_snapshot_across_pages_ownership_filters_and_refusal(book, monkeypatch):
    one = await book.append("佟杉决定离开，林华执行。", "林华发誓寻找归途。")
    await book.append("佟杉决定修船，林华出手。", "又提起寻找归途。")
    three = await book.append("林华决定南行，佟杉出手。", "再次提起寻找归途。", "林华本名穆棠。")
    await book.work()
    state = await book.get("/memory/status")
    first = await book.get(suffix(state))
    assert first["page_info"]["chapter_ids"] == [one["id"]]
    assert first["page_info"]["next_page"] == 2
    alias = next(p for p in first["people"] if p["name"] == "穆棠")
    assert alias["aliases"] == ["林华"]
    assert all(e["chapter_id"] == one["id"] for e in alias["evidence"])
    decision = next(r for r in first["alerts"] if r["title"].startswith("穆棠"))
    assert decision["counter"][0]["chapter_id"] == three["id"]
    with monkeypatch.context() as patch:

        def forbidden(*args, **kwargs):
            raise AssertionError("a cache hit rebuilt the projection")

        patch.setattr(panels, "load", forbidden)
        last = await book.get(suffix(state, 3))
        assert last["threads"][0]["id"] == first["threads"][0]["id"]
        assert last["threads"][0]["events"][0]["id"] != first["threads"][0]["events"][0]["id"]
        assert last["page_info"]["next_page"] is None
        assert next(p for p in last["people"] if p["name"] == "穆棠")["id"] == alias["id"]
        only = await book.get(suffix(state, 2, section="threads"))
        assert only["threads"] and not only["people"] and not only["alerts"]
    other = (await book.client.post("books", json={"title": "隔离书"})).json()
    isolated = Book(book.client, "books/" + other["id"], book.owner, UUID(other["id"]))
    fresh = await isolated.get(suffix(other))
    assert not fresh["people"] and "穆棠" not in str(fresh)
    await apply(book, "person", "edit", id=alias["id"], name="新称")
    stale = await book.client.get(book.path + suffix(state, 2))
    assert stale.status_code == 409
    corrected = await book.get(suffix(await book.get("/memory/status"), 2))
    assert any(p["name"] == "新称" for p in corrected["people"])


async def test_transport_compression_preserves_identical_verified_anchors(book):
    await book.append(*["秦安看见一盏灯。"] * 20)
    await book.work()
    url = book.path + "/memory"
    raw = await book.client.get(url, headers={"accept-encoding": "identity"})
    zipped = await book.client.get(url, headers={"accept-encoding": "gzip"})
    assert "content-encoding" not in raw.headers
    assert zipped.headers["content-encoding"] == "gzip"
    assert raw.json() == zipped.json()
    assert int(zipped.headers["content-length"]) < int(raw.headers["content-length"])
