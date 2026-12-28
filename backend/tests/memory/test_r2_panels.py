"""Chapter cards and paged cards share identities and the same comparison witnesses."""

from app.memory import panels

from .test_changes import apply
from .test_panels import suffix


async def panel_states(book, chapter):
    panels.cache.clear()
    path = "/memory?chapter_id=" + chapter["id"]
    cold = await book.get(path)
    full = await book.get("/memory")
    await book.get(suffix(full, size=2))
    warm = await book.get(path)
    assert cold["progress"]["total"] == warm["progress"]["total"] == 1
    return full, cold, warm


async def test_transitive_alias_and_incoming_relation_in_a_cold_or_warm_chapter(book):
    await book.append("乔岚又名飞星。", "谭禾信任乔岚。")
    await book.append("飞星别名秋叶。")
    await book.append("秋叶又名顾水。")
    current = await book.append("顾水看见明灯。")
    await book.append("方景听到涛声。")
    await book.work()
    full, cold, warm = await panel_states(book, current)
    actor = next(p for p in full["people"] if p["name"] == "乔岚")
    for local in (cold, warm):
        assert {p["name"] for p in local["people"]} == {"乔岚", "谭禾"}
        profile = next(p for p in local["people"] if p["id"] == actor["id"])
        assert profile["aliases"] == actor["aliases"]
        assert local["knowledge"][0]["person_id"] == actor["id"]
        assert local["relations"] == full["relations"]
        assert "方景" not in str(local)
    await apply(book, "person", "edit", id=actor["id"], faction="西岸")
    for state in await panel_states(book, current):
        assert next(p for p in state["people"] if p["id"] == actor["id"])["faction"] == "西岸"


async def test_full_counterevidence_in_cold_and_warm_chapters_and_after_edits(book):
    first = await book.append("第一天，唯一的明铜镜摔碎了。")
    rules = [await book.append(f"明铜镜有例外条件{i}，应先查验。") for i in range(5)]
    last = await book.append("第六天，唯一的明铜镜完好无损。")
    await book.work()
    for chapter in (first, rules[2], last):
        full, cold, warm = await panel_states(book, chapter)
        [alert] = full["alerts"]
        assert alert["kind"] == "doubt" and len(alert["counter"]) == 5
        assert cold["alerts"] == warm["alerts"] == full["alerts"]
    for chapter in rules:
        await book.save(chapter, "风停了。")
    await book.work()
    for state in await panel_states(book, last):
        assert state["alerts"][0]["kind"] == "conflict"
        assert not state["alerts"][0]["counter"]


async def test_known_story_order_is_independent_of_narrative_order_and_checks_repairs(book):
    future = await book.append("第八天，唯一的紫砂壶完好。")
    past = await book.append("第二天，唯一的紫砂壶摔碎了。")
    await book.work()
    for state in await panel_states(book, past):
        [alert] = state["alerts"]
        assert alert["kind"] == "conflict"
        assert [e["chapter_id"] for e in alert["evidence"]] == [past["id"], future["id"]]
    repair = await book.append("第四天，紫砂壶修好了。")
    await book.work()
    assert all(not state["alerts"] for state in await panel_states(book, past))
    await book.save(repair, "第四天，紫砂壶也许修好了。")
    await book.work()
    for state in await panel_states(book, past):
        [alert] = state["alerts"]
        assert alert["kind"] == "doubt" and alert["counter"]


async def test_corrected_line_ids_replay_across_chapters_after_merge_and_split(book):
    await book.append("章津开始主持祭典。")
    second = await book.append("宁怀开始清理旧庙。")
    await book.work()
    one, two = (await book.get("/memory"))["threads"]
    await apply(book, "thread", "merge", id=one["id"], ids=[two["id"]], title="重开仪式")
    for state in await panel_states(book, second):
        assert [(t["id"], t["title"]) for t in state["threads"]] == [(one["id"], "重开仪式")]
    await apply(
        book, "thread", "split", id=one["id"], event_ids=[two["events"][0]["id"]], title="清理旧庙"
    )
    full, cold, warm = await panel_states(book, second)
    rebuilt = next(t for t in full["threads"] if t["title"] == "清理旧庙")
    assert rebuilt["id"] != two["id"]
    assert cold["threads"] == warm["threads"] == [rebuilt]


async def test_relation_endpoint_uses_its_own_cross_chapter_name(book):
    await book.append("萧循又名南溪。")
    await book.append("南溪信任郭可。")
    here = await book.append("郭可看见雨幕。")
    await book.work()
    full, cold, warm = await panel_states(book, here)
    for local in (cold, warm):
        assert local["relations"] == full["relations"]
        assert {p["name"] for p in local["people"]} == {"萧循", "郭可"}


async def test_unindexed_exception_and_equal_days_cannot_establish_conflict(book):
    from uuid import uuid4

    from app.memory.local import local_batch
    from app.memory.store import publish

    one = await book.append("第三天，唯一的玉环摔碎了。")
    await book.append("玉环存在特殊例外。")
    last = await book.append("第九天，唯一的玉环完好。")
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [local_batch(one, uuid4()), local_batch(last, uuid4())])
    for state in await panel_states(book, last):
        assert state["alerts"][0]["kind"] == "doubt"
    await book.work()
    for state in await panel_states(book, last):
        assert state["alerts"][0]["kind"] == "doubt"
        assert state["alerts"][0]["counter"]
    await book.append("第八天，唯一的藤盒完好。", "第八天，唯一的藤盒摔碎了。")
    await book.work()
    alerts = (await book.get("/memory"))["alerts"]
    assert next(a for a in alerts if "藤盒" in a["title"])["kind"] == "doubt"
