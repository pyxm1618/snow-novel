"""An editor's corrections must remain tied to the original person."""

from .test_changes import apply
from .test_lookup import search


async def test_person_edits_survive_typing_but_not_a_gap_and_a_namesake(book):
    chapter = await book.append("莫星看见驳船。")
    await book.work()
    [actor] = (await book.get("/memory"))["people"]
    await apply(
        book, "person", "edit", id=actor["id"], aliases=["墨主"], faction="茶社", summary="制茶人"
    )
    await apply(book, "person", "follow", id=actor["id"], followed=True)
    chapter = await book.save(chapter, "莫星看见驳船靠岸。")
    await book.work()
    [same] = (await book.get("/memory"))["people"]
    assert (same["id"], same["followed"], same["faction"]) == (actor["id"], True, "茶社")
    chapter = await book.save(chapter, "原先的制茶人已离去。")
    await book.work()
    assert len((await book.get("/memory/history"))["inactive"]) == 2
    later = await book.append("另一位同名的少年独立经营裁缝铺。", "莫星看见绸布。")
    await book.work()
    for route in ("/memory", "/memory?chapter_id=" + later["id"]):
        [new] = (await book.get(route))["people"]
        assert not new["aliases"] and not new["followed"] and not new["faction"]
    assert not (await search(book, "墨主"))["results"]
    # Reusing the same stable paragraph ID after an intervening deletion
    # is not proof that a past character came back.
    await book.save(chapter, "莫星看见绸缎。")
    await book.work()
    assert not (await book.get("/memory/history"))["active"]
    assert "茶社" not in str(await book.get("/memory"))


async def test_partial_loss_preserves_another_original_anchor_and_manual_creation(book):
    first = await book.append("洛远看见桥。")
    second = await book.append("洛远听见雨声。")
    await book.work()
    [person] = (await book.get("/memory"))["people"]
    await apply(book, "person", "edit", id=person["id"], name="洛远", faction="渡船队")
    state = await apply(book, "person", "create", name="庄梅", summary="尚未出场")
    manual = next(p for p in state["people"] if p["name"] == "庄梅")
    await apply(book, "person", "follow", id=manual["id"], followed=True)
    await book.save(first, "桥上再无行人。")
    await book.work()
    state = await book.get("/memory?chapter_id=" + second["id"])
    assert next(p for p in state["people"] if p["name"] == "洛远")["faction"] == "渡船队"
    await book.save(second, "雨停了。")
    await book.work()
    [autonomous] = (await book.get("/memory"))["people"]
    assert autonomous["followed"] and autonomous["id"] == manual["id"]


async def test_replaced_actor_does_not_inherit_link_or_manual_knowledge(book):
    chapter = await book.append("卫焕看见牌坊。")
    await book.append("鱼安听见笑声。")
    await book.work()
    actors = {p["name"]: p["id"] for p in (await book.get("/memory"))["people"]}
    await apply(
        book, "relation", "create", source=actors["卫焕"], target=actors["鱼安"], label="同学"
    )
    await apply(book, "knowledge", "create", title="听见雨声", person_id=actors["卫焕"])
    await book.save(chapter, "街道沉寂。")
    await book.append("卫焕看到小船。")
    await book.work()
    state = await book.get("/memory")
    assert not state["relations"] and not any(k["title"] == "听见雨声" for k in state["knowledge"])
    assert len((await book.get("/memory/history"))["inactive"]) == 2


async def test_correction_from_an_older_reader_requires_contemporaneous_support(book):
    from uuid import uuid4

    from app.memory.store import add_entry
    from app.platform import invalidate_memory

    origin = await book.append("青亭读到告示。")
    await book.work()
    [person] = (await book.get("/memory"))["people"]
    async with book.context() as ctx:
        await invalidate_memory(ctx)
        operation = uuid4()
        add_entry(
            ctx,
            "correct",
            operation,
            {
                "kind": "person",
                "action": "edit",
                "id": person["id"],
                "fields": {"faction": "山民"},
                "dependencies": [],
                "operation_id": str(operation),
                "bindings": {person["id"]: person["name"]},
            },
        )
    await book.append("别处已经放晴。")
    await book.work()
    assert (await book.get("/memory"))["people"][0]["faction"] == "山民"
    await book.save(origin, "墙上空无一物。")
    await book.append("青亭听到曲子。")
    await book.work()
    assert not (await book.get("/memory"))["people"][0]["faction"]
    assert len((await book.get("/memory/history"))["inactive"]) == 1
