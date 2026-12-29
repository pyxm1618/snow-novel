"""Qualify the stated predicate in its own clause, not a neighbouring event."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import publish

from .test_attribution import agency, setup_cross_volume
from .test_lookup import search
from .test_r2_panels import panel_states
from .test_r3_world import object_events


@pytest.mark.parametrize(
    ("line", "mode"),
    [
        ("宋平多么希望铜镜完好无损。", "hypothesis"),
        ("宋平想起铜镜完好无损的样子。", "uncertain"),
        ("铜镜并非完好无损。", "negated"),
        ("宋平梦见铜镜完好无损。", "hypothesis"),
        ("铜镜完好无损该多好啊！", "hypothesis"),
        ("铜镜完好无损的话，客商会买下它。", "hypothesis"),
        ("铜镜完好无损才怪！", "negated"),
        ("铜镜完好无损。这只是一场梦。", "hypothesis"),
        ("铜镜完好无损。这可不是梦。", "fact"),
        ("铜镜完好无损。昨夜的相会只是个梦。", "fact"),
        ("铜镜完好无损，如果门没锁便能取来。", "fact"),
        ("铜镜完好无损，瓷瓶完整无缺就好了。", "fact"),
        ("宋平听说铜镜完好无损。", "claim"),
        ("铜镜完好无损不过是他的奢望。", "uncertain"),
        ("铜镜完好无损地摆在台上。", "fact"),
        ("铜镜依然完好无损啊！", "fact"),
    ],
)
async def test_statement_preserves_the_named_object_and_its_evidence(book, line, mode):
    await book.append("第一天，唯一的铜镜被摔碎。")
    chapter = await book.append("第三天，" + line)
    await book.work()
    state = await book.get("/memory")
    rows = object_events(state, chapter["id"])
    [item] = [r for r in rows if r["title"] == "铜镜"]
    assert item["modality"] == mode
    assert item["state"] == ("intact" if mode == "fact" else "待核")
    assert any(a["kind"] == "conflict" for a in state["alerts"]) == (mode == "fact")
    [e] = item["evidence"]
    assert e["quote"] == chapter["paragraphs"][0]["text"][e["start"] : e["end"]]
    if mode != "fact":
        assert item["reason"]
    if "瓷瓶" in line:
        [other] = [r for r in rows if r["title"] == "瓷瓶"]
        assert other["modality"] == "hypothesis"
    if mode == "claim":
        [heard] = state["knowledge"]
        assert heard["state"] == "heard"
        assert (await search(book, "铜镜", person_id=heard["person_id"]))["results"]


@pytest.mark.parametrize("tail", ["就好了。", "的话，大家会安心。", "才怪。", "。这只是个梦。"])
async def test_qualified_reception_and_choice_are_not_used_as_role_evidence(book, tail):
    await setup_cross_volume(book)
    chapter = await book.append("宁洛看见白帆" + tail, "宁洛决定返航" + tail)
    await book.work()
    state = await book.get("/memory")
    [seen] = state["knowledge"]
    assert seen["state"] == "uncertain" and seen["reason"]
    assert not (await search(book, "白帆", person_id=seen["person_id"]))["results"]
    assert not agency(state)["counter"]
    [choice] = [
        e for e in state["events"] if e["chapter_id"] == chapter["id"] and e["kind"] == "choice"
    ]
    assert not choice.get("decider") and choice["reason"]


@pytest.mark.parametrize("tail", ["就好了。", "。这只是个梦。"])
async def test_recheck_old_and_short_model_evidence_and_restore_positive_assertion(
    book, offline, tail
):
    await book.append("第一天，唯一的玉盘摔碎了。")
    line = "第四天，玉盘完整无缺"
    chapter = await book.append(line + tail)
    old = local_batch(chapter, uuid4())
    for row in old.records:
        if row["kind"] == "object":
            row.update(retraction_version=6, modality="fact")
            row.pop("counter", None)
            row.pop("qualification", None)
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "玉盘",
            "state": "intact",
            "summary": "玉盘完好。",
            "story_order": 4,
            "modality": "fact",
            "evidence": [{"ref": "p1", "quote": "玉盘完整无缺"}],
        }
    ]
    await book.work("memory.extract")
    for view in await panel_states(book, chapter):
        cards = object_events(view, chapter["id"])
        assert {r["source"] for r in cards} == {"local", "model"}
        assert all(r["modality"] == "hypothesis" for r in cards) and not view["alerts"]
        if "梦" in tail:
            assert all([e["quote"] for e in r["counter"]] == [tail[1:]] for r in cards)
    prefix = await book.get(
        f"/memory?through={chapter['id']}&paragraph_id={chapter['paragraphs'][0]['id']}&offset={len(line)}"
    )
    assert prefix["alerts"][0]["kind"] == "conflict" and tail not in str(prefix)
    revised = await book.save(chapter, line + "。")
    await book.work()
    for view in await panel_states(book, revised):
        assert view["alerts"][0]["kind"] == "conflict"
