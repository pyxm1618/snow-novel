"""Only the narrator's complete verdict can retract a quoted earlier assertion."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import publish

from .test_cross_chapter import numbered, verify
from .test_r2_panels import panel_states
from .test_r3_world import object_events

ORIGINAL = "第六天，唯一的紫砂壶完好无损。"
DENIAL = f"第二章所说的“{ORIGINAL}”是假的。"


@pytest.mark.parametrize("legacy", [False, True])
async def test_quoted_fact_needs_the_complete_outer_sentence_even_on_old_receipts(book, legacy):
    await numbered(book, "第一章 误认", "第一天，唯一的紫砂壶摔碎了。")
    original = await numbered(book, "第二章 重见", ORIGINAL)
    await numbered(book, "第三章 过客", "一只燕子飞过屋檐。")
    last = await numbered(book, "第四章 更正", DENIAL, "河灯飘到了下游。")
    if legacy:
        batch = local_batch(last, uuid4())
        boundary = batch.coverage["boundary"]
        boundary["named"] = []
        boundary.pop("quoted_version", None)
        async with book.context() as ctx:
            await ctx.lock()
            await publish(ctx, [batch])
    await book.work()
    for chapter in (original, last):
        for state in await panel_states(book, chapter):
            [item] = object_events(state, original["id"])
            verify(item, original, last, DENIAL)
            assert item["state"] == "待核" and not state["alerts"]
    for end in [DENIAL.index("。") + 1, DENIAL.index("”") + 1, len(DENIAL) - 1, len(DENIAL)]:
        view = await book.get(
            f"/memory?through={last['id']}&paragraph_id={last['paragraphs'][0]['id']}&offset={end}"
        )
        assert "河灯" not in str(view)
        [item] = object_events(view, original["id"])
        if end == len(DENIAL):
            verify(item, original, last, DENIAL)
        else:
            assert item["state"] == "intact" and not item["counter"]
    changed = await book.save(last, DENIAL.replace("是假的", "不是假的"))
    await book.work()
    [item] = object_events(await book.get("/memory"), original["id"])
    assert item["state"] == "intact" and not item["counter"]
    restored = await book.save(changed, "天明。" + DENIAL + "另有隐情。")
    for indexed in (False, True):
        if indexed:
            await book.work()
        [item] = object_events(await book.get("/memory"), original["id"])
        verify(item, original, restored, DENIAL)
        assert item["counter"][0]["start"] == 3


@pytest.mark.parametrize(
    "reply",
    [
        "第二章所说的“紫砂壶完好无损。”是假的。",
        "第二章所说的：「第六天，唯一的紫砂壶完好无损！」，纯属捏造。",
        "第二章所说的 『紫砂壶完好无损。』 与事实不符。",
        '第二章所说的"紫砂壶完好无损。"是假的。',
        "第二章所说的‘紫砂壶完好无损。’是假的！",
        "第二章所说的“紫砂壶完好无损”是假的。",
    ],
)
async def test_quote_delimiters_preserve_the_actual_witness(book, reply):
    original = await numbered(book, "第２章 重见", ORIGINAL)
    last = await book.append(reply)
    await book.work()
    [item] = object_events(await book.get("/memory"), original["id"])
    verify(item, original, last, reply)


@pytest.mark.parametrize(
    "reply",
    [
        "第二章所说的“紫砂壶完好无损。”是假的？",
        "第二章所说的“紫砂壶完好无损？”是假的。",
        "第二章所说的“紫砂壶完好无损是假的。”",
        "第二章所说的“紫砂壶完好无损。”并非谎言。",
        "第二章所说的“紫砂壶完好无损。”才是真相。",
        "第二章所说的“紫砂壶完好无损。有人作证。”是假的。",
        "第二章所说的“紫砂壶完好无损。”。是假的。",
        "第二章所说的“紫砂壶完好无损。是假的。",
        "第二章所说的“紫砂壶完好无损。”也许是假的。",
        "第二章所说的“紫砂壶完好无损。”是假的，才怪。",
        "如果" + DENIAL + "就报官。",
        "有人说：「" + DENIAL + "」",
        "“他声称。\n第二章所说的‘紫砂壶完好无损。’是假的。\n我不信。”",
        "计划如下：\n" + DENIAL,
        "第二章所说的“紫砂壶完好无损。\n”是假的。",
    ],
)
async def test_quoted_verdict_requires_one_match_and_direct_narration(book, reply):
    original = await numbered(book, "第二章 重见", ORIGINAL)
    await book.append(*reply.splitlines())
    await book.work()
    records = object_events(await book.get("/memory"), original["id"])
    assert len(records) == 1
    assert all(row["state"] == "intact" and not row["counter"] for row in records)


async def test_quoted_denial_cannot_erase_two_matching_facts(book):
    original = await numbered(book, "第二章 重见", ORIGINAL, ORIGINAL)
    await book.append(DENIAL)
    await book.work()
    records = object_events(await book.get("/memory"), original["id"])
    assert len(records) == 2
    assert all(row["state"] == "intact" and not row["counter"] for row in records)


async def test_short_legacy_preview_does_not_certify_an_unread_reference(book):
    original = await numbered(book, "第二章 重见", ORIGINAL)
    # The scene preview ends before the reference and no event witness covers it.
    last = await book.append("山高水远。" * 15 + "第二章所说的“码头荒废。”是假的。")
    batch = local_batch(last, uuid4())
    boundary = batch.coverage["boundary"]
    boundary.pop("quoted_version")
    boundary["named"] = []
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [batch])
    await book.work()
    state = await book.get("/memory")
    assert any("旧索引" in gap and "第 2 章" in gap for gap in state["progress"]["gaps"])
    prefix = await book.get("/memory?through=" + original["id"])
    assert not any("旧索引" in gap for gap in prefix["progress"]["gaps"])
