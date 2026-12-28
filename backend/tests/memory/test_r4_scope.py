"""A correction must contradict the claim or identify the person it replaces."""

from uuid import uuid4

import pytest

from app.memory.local import anchor, local_batch
from app.memory.store import observations, publish, window

from .test_changes import apply
from .test_r2_panels import panel_states
from .test_r3_world import object_events


@pytest.mark.parametrize(
    ("separator", "comment"),
    [
        ("。", "这番话绝非假话。"),
        ("，", "那并不是说书人杜撰的故事。"),
        ("\n", "前述说法并非他编造的谎言。"),
        ("。", "这个消息并未被辟谣。"),
    ],
)
async def test_denial_of_a_falsehood_keeps_both_original_witnesses(book, separator, comment):
    first = await book.append("第一天，唯一的墨玉扣摔碎了。")
    intact = "第五天，唯一的墨玉扣完整无缺"
    last = await book.append(*(intact + separator + comment).splitlines())
    await book.work()
    for state in await panel_states(book, last):
        [event] = object_events(state, last["id"])
        assert (event["state"], event["modality"], event["counter"]) == ("intact", "fact", [])
        [alert] = state["alerts"]
        assert alert["kind"] == "conflict"
        assert [q["chapter_id"] for q in alert["evidence"]] == [first["id"], last["id"]]
    last = await book.save(last, intact + "。这个消息已被辟谣。")
    await book.work()
    for state in await panel_states(book, last):
        [event] = object_events(state, last["id"])
        assert event["modality"] == "negated"
        assert [q["quote"] for q in event["counter"]] == ["这个消息已被辟谣。"]
        assert not state["alerts"]
    prefix = await book.get(
        f"/memory?through={last['id']}&paragraph_id={last['paragraphs'][0]['id']}&offset={len(intact)}"
    )
    assert prefix["alerts"][0]["kind"] == "conflict"
    assert "辟谣" not in str(prefix)


async def test_replay_rechecks_an_old_retraction_without_changing_saved_observations(book, offline):
    await book.append("第二天，唯一的云纹砚摔碎了。")
    line = "第四天，唯一的云纹砚完好无损。"
    comment = "这句话并非谎话。"
    chapter = await book.append(line + comment)
    old = local_batch(chapter, uuid4())
    para = chapter["paragraphs"][0]
    for row in old.records:
        if row["kind"] == "object":
            row.update(
                retracted=True, counter=[anchor(chapter, para, len(line), len(para["text"]))]
            )
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "云纹砚",
            "state": "intact",
            "summary": "云纹砚完好。",
            "modality": "fact",
            "story_order": 4,
            "evidence": [{"ref": "p1", "quote": "云纹砚完好无损"}],
        }
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, chapter):
        records = object_events(state, chapter["id"])
        assert {r["source"] for r in records} == {"local", "model"}
        assert all(r["modality"] == "fact" and not r["counter"] for r in records)
        assert state["alerts"][0]["kind"] == "conflict"
    async with book.context() as ctx:
        rows = [r async for r in observations(ctx, await window(ctx, first=chapter["id"]))]
    [stored] = [r for r in rows if r["kind"] == "object" and r["source"] == "local"]
    assert stored["retracted"] and stored["counter"][0]["quote"] == comment


async def test_unrelated_namesakes_do_not_interrupt_the_original_participant(book):
    line = "方溪听见芦笛。"
    chapter = await book.append(line)
    await book.work()
    [person] = (await book.get("/memory"))["people"]
    await apply(book, "person", "edit", id=person["id"], summary="训鹰人", faction="猎场")
    for text in (
        line + "两条小河虽同名却毫无关系。",
        "两家店铺重名，彼此无关。" + line,
        "方溪听见芦笛，两条小河同名却毫无关系。",
        line + "这里的方溪亭是另一座同名亭，和以前的毫无关系。",
        line,
    ):
        chapter = await book.save(chapter, text)
        await book.work()
        for state in await panel_states(book, chapter):
            [current] = state["people"]
            assert (current["summary"], current["faction"]) == ("训鹰人", "猎场")
        history = await book.get("/memory/history")
        assert len(history["active"]) == 1 and not history["inactive"]


async def test_unrelated_homonyms_at_edit_time_cannot_hide_a_later_identity_break(book):
    chapter = await book.append("曾蓝看见山谷。两首旧曲同名却毫无关系。")
    await book.work()
    [person] = (await book.get("/memory"))["people"]
    await apply(book, "person", "edit", id=person["id"], faction="乐坊")
    chapter = await book.save(chapter, "曾蓝听见钟响。这里的曾蓝是另一位同名旅人，与原来那人无关。")
    await book.work()
    assert not (await book.get("/memory/history"))["active"]
    await book.save(chapter, "曾蓝听见钟响。")
    await book.work()
    assert not (await book.get("/memory/history"))["active"]


@pytest.mark.parametrize(
    "passage",
    [
        "朱成看见落叶。下文换成另一位同名旅人，与此前那人毫无关系。郭纱听见泉水。",
        "朱成看见落叶。郭纱听见泉水。她是另一位同名旅人，和前一个人无关。",
    ],
)
async def test_namesake_replacement_names_just_one_of_two_people(book, passage):
    chapter = await book.append("朱成看见落叶。郭纱听见鸟鸣。")
    await book.work()
    for person in (await book.get("/memory"))["people"]:
        await apply(book, "person", "follow", id=person["id"], followed=True)
    chapter = await book.save(chapter, passage)
    await book.work()
    for state in await panel_states(book, chapter):
        assert {p["name"]: p["followed"] for p in state["people"]} == {"朱成": True, "郭纱": False}
    await book.save(chapter, "朱成看见落叶。郭纱听见泉水。")
    await book.work()
    history = await book.get("/memory/history")
    assert len(history["active"]) == len(history["inactive"]) == 1
