"""Challenge the assertion, not only the object and the state verb."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import publish

from .test_r2_panels import panel_states
from .test_r3_world import object_events


@pytest.mark.parametrize(
    ("line", "modality"),
    [
        ("唯一的海棠钗完整无缺么？", "hypothesis"),
        ("唯一的海棠钗完整无缺吗", "hypothesis"),
        ("假使唯一的海棠钗完整无缺，事情就好办了。", "hypothesis"),
        ("唯一的海棠钗完整无缺，这仅是猜想。", "hypothesis"),
        ("唯一的海棠钗完整无缺，纯属猜测罢了。", "hypothesis"),
        ("唯一的海棠钗完整无缺。那不过是推测。", "hypothesis"),
        ("唯一的海棠钗完整无缺的消息已被否认。", "negated"),
        ("唯一的海棠钗完整无缺的说法并不属实。", "negated"),
        ("据说唯一的海棠钗完整无缺。", "claim"),
        ("唯一的海棠钗完整无缺，那只是街头传言。", "claim"),
        ("唯一的海棠钗完整无缺。这只是传闻。", "claim"),
    ],
)
async def test_nonasserted_state_never_becomes_a_definite_conflict(book, line, modality):
    await book.append("第三天，唯一的海棠钗摔碎了。")
    chapter = await book.append("第九天，" + line)
    await book.work()
    for state in await panel_states(book, chapter):
        [card] = object_events(state, chapter["id"])
        assert (card["state"], card["modality"]) == ("待核", modality)
        assert card["evidence"][0]["quote"] in chapter["paragraphs"][0]["text"]
        assert not any(alert["kind"] == "conflict" for alert in state["alerts"])


async def test_uncertain_repair_and_unrelated_conjecture_have_distinct_scopes(book):
    await book.append("第二天，唯一的碧玉环砸碎了。")
    middle = await book.append("第三天，碧玉环修好了吗？")
    state = "第七天，唯一的碧玉环完好如初。"
    chapter = await book.append(state + "这并非谎言。客商猜测城门已开。")
    await book.work()
    overview = await book.get("/memory")
    [repair] = object_events(overview, middle["id"])
    assert repair["modality"] == "hypothesis"
    [alert] = overview["alerts"]
    assert alert["kind"] == "doubt" and alert["counter"]
    await book.save(middle, "第三天，城里下雪了。")
    await book.work()
    for view in await panel_states(book, chapter):
        [intact] = object_events(view, chapter["id"])
        assert intact["modality"] == "fact" and not intact["counter"]
        assert view["alerts"][0]["kind"] == "conflict"


async def test_same_sentence_independent_guess_does_not_withdraw_the_object_claim(book):
    await book.append("第三天，唯一的紫铜盘摔碎了。")
    fact = "第八天，唯一的紫铜盘完整无缺"
    chapter = await book.append(fact + "，裴兰猜测驿站会关门。")
    await book.work()
    for state in await panel_states(book, chapter):
        assert state["alerts"][0]["kind"] == "conflict"
    chapter = await book.save(chapter, fact + "。这并非事实。")
    await book.work()
    for state in await panel_states(book, chapter):
        [card] = object_events(state, chapter["id"])
        assert card["modality"] == "negated" and not state["alerts"]
        assert [q["quote"] for q in card["counter"]] == ["这并非事实。"]


async def test_old_fact_and_cropped_model_quote_must_recover_the_full_question(book, offline):
    await book.append("第一天，唯一的金铃摔碎了。")
    fact = "第四天，唯一的金铃完好无损"
    chapter = await book.append(fact + "？")
    old = local_batch(chapter, uuid4())
    for row in old.records:
        if row["kind"] == "object":
            row["modality"] = "fact"
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "金铃",
            "state": "intact",
            "summary": "金铃完好。",
            "modality": "fact",
            "story_order": 4,
            "evidence": [{"ref": "p1", "quote": "金铃完好无损"}],
        }
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, chapter):
        cards = object_events(state, chapter["id"])
        assert {card["source"] for card in cards} == {"local", "model"}
        assert all(card["modality"] == "hypothesis" for card in cards)
        assert not state["alerts"]
    prefix = await book.get(
        f"/memory?through={chapter['id']}&paragraph_id={chapter['paragraphs'][0]['id']}&offset={len(fact)}"
    )
    assert prefix["alerts"][0]["kind"] == "conflict"
    assert "？" not in str(prefix)
