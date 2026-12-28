from uuid import uuid4

import pytest

from app.memory.editorial import sources
from app.memory.local import local_batch
from app.memory.store import publish
from app.platform import Stale

from .conftest import op
from .test_changes import apply
from .test_lookup import search


async def volume(book, title):
    catalog = await book.get()
    response = await book.client.post(
        book.path + "/volumes", json=op(title=title, catalog_version=catalog["catalog_version"])
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


async def test_cross_volume_decision_counter_and_visibility(book):
    await book.append(
        "江岑决定北上，卓晖执行。",
        "卓晖向江岑行礼，喊一声大人。",
        volume=await volume(book, "初见"),
    )
    middle = await book.append(
        "江岑决定转西，卓晖出手。", "卓晖向江岑行礼。", volume=await volume(book, "再逢")
    )
    last = await book.append(
        "江岑决定进城，卓晖执行。", "卓晖向江岑行礼，仍喊大人。", volume=await volume(book, "重见")
    )
    await book.work()
    report = await book.get("/memory")

    def alert(report, title):
        return next(row for row in report["alerts"] if title in row["title"])

    agency = alert(report, "卓晖 · 跨卷选择")
    assert len(agency["evidence"]) == 3 and not agency["counter"]
    address = alert(report, "称呼变化")
    assert len(address["evidence"]) == 2 and address["counter"][0]["chapter_id"] == last["id"]
    edited = await book.save(last, "江岑决定进城，卓晖执行。", "原来是卓晖定计，江岑出手。")
    await book.work()
    fresh = await book.get("/memory")
    agency = alert(fresh, "卓晖 · 跨卷选择")
    assert "不能概括成一直被动" in agency["summary"]
    assert [e["quote"] for e in agency["counter"]] == ["原来是卓晖定计，江岑出手。"]
    historical = await book.get("/memory?through=" + middle["id"])
    assert not alert(historical, "卓晖 · 跨卷选择")["counter"]
    assert all(e["version"] == edited["version"] for e in agency["counter"])


async def test_late_alias_rebuilds_an_empty_match_and_excludes_rejected_link(book):
    first = await book.append("雪客决定留下，何宁执行。")
    later = await book.append("韩冰决定退兵，何宁执行。")
    revealed = await book.append("雪客本名林岑。")
    # Simulate a complete earlier batch with the alias installment still outstanding.
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [local_batch(first, uuid4()), local_batch(later, uuid4())])
    before = await search(book, "林岑")
    assert before["total"] == 1
    assert any("待整理" in g for g in before["gaps"])
    old = await book.start()
    # Same revision; a completion invalidates the memory version, even without another save.
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [local_batch(revealed, uuid4())])
    with pytest.raises(Stale):
        async with old.context(publish=True):
            pytest.fail("obsolete eligibility retained")
    await book.perform(old)
    after = await search(book, "林岑")
    assert after["total"] == 2 and after["revision"] == before["revision"]
    assert after["memory_version"] == before["memory_version"] + 1
    merged = next(p for p in (await book.get("/memory"))["people"] if p["name"] == "林岑")
    await apply(book, "person", "split", id=merged["id"], ids=[merged["merged_from"][0]["id"]])
    assert (await search(book, "林岑"))["total"] == 1
    async with book.context() as ctx:
        items = (await sources(ctx))["items"]
    assert not any("雪客" in it["aliases"] for it in items if it["name"] == "林岑")


async def test_date_filter_does_not_include_adjacent_future_sentence(book):
    await book.append("第二天，江岑相信来信。第五天，江岑发现伪造的印章。")
    await book.work()
    result = await search(book, "江岑", story_order=3)
    assert result["results"] and "伪造" not in str(result)


async def test_world_negation_recall_repair_restore_and_transfer_counts(book):
    await book.append("第二天，城里唯一的铜锁被砸碎。", "江白把两盏青灯交给陈旭。")
    current = await book.append("第三天，铜锁仍然完好如初。")
    await book.work()
    state = await book.get("/memory")
    clash = next(x for x in state["alerts"] if x["kind"] == "conflict")
    assert len(clash["evidence"]) == 2
    transfer = next(x for x in state["world"] if x["state"] == "transferred")
    assert transfer["owner"] == "陈旭" and transfer["quantity"] == 2
    original = current["version"]
    for line in [
        "罗伊回忆：铜锁完好。",
        "罗伊谎称铜锁完好。",
        "铜锁并非完好。",
        "铜锁已修好。第三天，铜锁完好。",
    ]:
        current = await book.save(current, line)
        assert not (await book.get("/memory"))["alerts"]
        await book.work()
        assert not (await book.get("/memory"))["alerts"]
    restored = await book.client.post(
        book.path + "/chapters/" + current["id"] + "/restore",
        json=op(base_version=current["version"], version=original),
    )
    assert restored.status_code == 200
    await book.work()
    fresh = await book.get("/memory")
    assert fresh["alerts"][0]["evidence"][-1]["version"] == restored.json()["version"]
