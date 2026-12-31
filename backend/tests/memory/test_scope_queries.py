"""Cold-plan and concurrency regressions; latency belongs to the isolated scale runs."""

from uuid import UUID

from sqlalchemy import event, text

from app.memory import search
from app.memory.contracts import Search
from app.memory.panels import chapter_panel, status

from .test_changes import apply


async def test_status_reads_one_live_snapshot_without_invalidating_poll(book, offline):
    await book.append("闻歌决定靠岸。")
    async with book.context() as poll:
        start = await status(poll)
        assert start["progress"]["pending"] == 1
        # Publish between authorization and the status query, as a batch would do
        # while the author watches the progress indicator.
        await book.work()
        current = await status(poll)
        assert current["progress"]["done"] == 1
        assert current["memory_version"] == start["memory_version"] + 1
        assert current["etag"] != start["etag"]
        assert (await book.post("consent", enabled=True)).status_code == 200
        enabled = await status(poll)
        assert (
            enabled["model_enabled"] and enabled["memory_version"] == current["memory_version"] + 1
        )
        assert (await book.post("consent", enabled=False)).status_code == 200
        revoked = await status(poll)
        assert not revoked["model_enabled"] and revoked["etag"] != enabled["etag"]


async def test_lookup_preserves_corrections_and_counterevidence_with_bounded_sql(book, monkeypatch):
    first = await book.append("许禾决定渡河，宁雪执行。", "第一天，唯一的木牌摔碎了。")
    second = await book.append("宁雪决定回城，许禾出手。", "第二天，木牌完好。")
    for i in range(12):
        await book.append(f"第{i + 3}天，芦苇在风里摇动。")
    last = await book.append("许禾决定离开，宁雪执行。", "宁雪又名阿茹。")
    await book.work()

    def forbidden(*args, **kwargs):
        raise AssertionError("short lookups must not load a whole book of cards")

    monkeypatch.setattr(search, "load", forbidden)
    async with book.context() as ctx:
        await ctx.db.execute(text("SET LOCAL plan_cache_mode=force_generic_plan"))
        connection = (await ctx.db.connection()).sync_connection
        bind_sizes = []

        def measure(_connection, _cursor, _statement, parameters, _context, _many):
            bind_sizes.append(sum(isinstance(v, UUID) for v in parameters))

        event.listen(connection, "before_cursor_execute", measure)
        try:
            snapshot = await status(ctx)
            assert snapshot["progress"]["done"] == 15 and len(bind_sizes) == 1
            full = await search.lookup(ctx, Search(q="阿茹"))
            assert full["total"] == 4
            counter = await search.lookup(ctx, Search(q="木牌"))
            assert all(hit["counter"] for hit in counter["results"])
            page = await chapter_panel(ctx, UUID(first["id"]))
            assert page["progress"]["done"] == 1
            assert max(bind_sizes) < 15
        finally:
            event.remove(connection, "before_cursor_execute", measure)

    limited = await book.client.post(
        book.path + "/memory/search",
        json={
            "q": "宁雪",
            "from": second["id"],
            "through": last["id"],
            "paragraph_id": last["paragraphs"][0]["id"],
            "offset": 6,
        },
    )
    assert limited.status_code == 200
    assert limited.json()["total"] == 1 and "阿茹" not in limited.text
    person = next(p for p in (await book.get("/memory"))["people"] if p["name"] == "宁雪")
    await apply(book, "person", "edit", id=person["id"], aliases=["阿白"])
    found = await book.client.post(book.path + "/memory/search", json={"q": "阿白"})
    assert found.status_code == 200 and found.json()["total"] == 4
    limited = await book.client.post(
        book.path + "/memory/search", json={"q": "阿白", "through": last["id"]}
    )
    assert limited.status_code == 200 and not limited.json()["results"]
