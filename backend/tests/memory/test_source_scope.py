"""Writing, reading or inventing a report does not prove the reported event."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import publish

from .test_attribution import agency, setup_cross_volume
from .test_lookup import search
from .test_r2_panels import panel_states
from .test_r3_world import object_events

FACT = "唯一的青玉盘完好无损。"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("小童在假信中写道：" + FACT, "claim"),
        ("小童随口编了一个故事：" + FACT, "claim"),
        ("纸条上只有一行字：" + FACT, "claim"),
        ("信里写着" + FACT, "claim"),
        ("信里写着青玉盘完好无损。", "claim"),
        ("关于青玉盘的故事：" + FACT, "claim"),
        ("小童读到“今日无雨”，" + FACT, "fact"),
        ("他的计划是：" + FACT, "hypothesis"),
        ("篆文如下：" + FACT, "uncertain"),
        ("假信上写道：\n" + FACT, "claim"),
        ("小童打开日记。纸里夹着干花。" + FACT, "fact"),
        ("小童写信：『空山无声。』" + FACT, "fact"),
        ("小童读到信里的消息：“昨夜又下雨了。”" + FACT, "fact"),
        (FACT + "上面那句话是我故意写错的。", "negated"),
        (FACT + "其实我刚才撒了谎。", "negated"),
        (FACT + "上面那句话并非我写错的。", "fact"),
        (FACT + "我刚才没有撒谎。", "fact"),
        (FACT + "这封信是我写错的。", "fact"),
        (FACT + "城门关了。上一句话是我写错的。", "fact"),
        (FACT + "我刚才写错了他的名字。", "fact"),
    ],
)
async def test_scope_of_an_introduction_and_direct_correction(book, text, expected):
    await book.append("第一天，唯一的青玉盘被摔碎。")
    chapter = await book.append(*("第二天，" + text).splitlines())
    await book.work()
    state = await book.get("/memory")
    [card] = object_events(state, chapter["id"])
    assert card["title"] == "青玉盘" and card["modality"] == expected
    assert (card["state"] == "intact") == (expected == "fact")
    if expected != "fact":
        assert not state["alerts"] and card["reason"]
    if expected == "negated":
        assert [e["quote"] for e in card["counter"]] == [text.removeprefix(FACT)]
    if expected == "fact":
        assert not card["counter"]


async def test_distinguish_receipt_from_content_and_cross_volume_agency(book):
    await setup_cross_volume(book)
    chapter = await book.append(
        "宁洛写信：" + FACT,
        "宁洛读到假信中的一句话：" + FACT,
        "小童编了一个故事：宁洛决定返航，于秋执行。",
        "纸条上写道：宁洛看见白帆。",
        "宁洛听见溪水。",
    )
    await book.work()
    full = await book.get("/memory")
    assert [r["modality"] for r in object_events(full, chapter["id"])] == ["claim", "claim"]
    assert [r["state"] for r in full["knowledge"]] == ["sent", "read", "uncertain", "heard"]
    assert not agency(full)["counter"]
    actor = next(p for p in full["people"] if p["name"] == "宁洛")
    hits = await search(book, "知道什么", person_id=actor["id"])
    assert {r["summary"] for r in hits["results"]} == {
        "宁洛读到假信中的一句话：" + FACT[:-1],
        "宁洛听见溪水",
    }


async def test_nested_source_spans_survive_legacy_replay_and_cropped_model_quote(book, offline):
    await book.append("第一天，唯一的青玉盘摔碎了。")
    second = "第四天，" + FACT
    chapter = await book.append("说书人念道：“信里还有一句：『昨夜有雨。", second + "』”")
    previous = local_batch(chapter, uuid4())
    for row in previous.records:
        if row["kind"] == "object":
            row.pop("source_modality", None)
            row.update(modality="fact", retraction_version=7)
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [previous])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "青玉盘",
            "state": "intact",
            "modality": "fact",
            "summary": "盘子是好的。",
            "story_order": 4,
            "evidence": [{"ref": "p2", "quote": "青玉盘完好无损"}],
        }
    ]
    await book.work("memory.extract")
    for view in await panel_states(book, chapter):
        rows = object_events(view, chapter["id"])
        assert {r["source"] for r in rows} == {"local", "model"}
        assert all(r["modality"] == "claim" and r["state"] == "待核" for r in rows)
        assert not view["alerts"]
    cut = await book.get(
        f"/memory?through={chapter['id']}&paragraph_id={chapter['paragraphs'][1]['id']}&offset={len(second)}"
    )
    assert not cut["alerts"] and "』" not in str(cut)
    revised = await book.save(chapter, second)
    await book.work()
    for view in await panel_states(book, revised):
        assert view["alerts"][0]["kind"] == "conflict"


async def test_return_to_actual_events_after_a_closed_quote(book):
    await setup_cross_volume(book)
    await book.append(
        "原文：“雨停了”，宁洛看见白帆。", "信上写着“雨停了”，宁洛决定返航，于秋执行。"
    )
    await book.work()
    state = await book.get("/memory")
    [record] = state["knowledge"]
    assert record["state"] == "witnessed"
    assert len(agency(state)["counter"]) == 1
