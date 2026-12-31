"""A damaged quotation must not erase later independent decisions or proven corrections."""

from uuid import uuid4

import pytest

from app.memory.local import followup_status, local_batch
from app.memory.sources import source_index
from app.memory.store import publish

from .test_attribution import agency, setup_cross_volume
from .test_lookup import search
from .test_r2_panels import panel_states
from .test_r3_world import object_events

INTACT = "第五天，唯一的青瓷瓶完好无损。"
SEEN = "宁洛亲眼看见密信。"
DECISION = "宁洛决定返航，于秋执行。"


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["风吹起了。“雨还在。", DECISION], None),
        (["“风停了。", "夜色渐深。", "“无事。”", DECISION], None),
        (["“风停了。", "夜色渐深。", DECISION + "”"], "claim"),
        (["“风停了。", "夜色渐深。", DECISION, "潮退了。”"], "claim"),
        (["“风停了。", "「传言如下。", DECISION + "」", "潮退了。”"], "claim"),
        (["“风停了。", "「传言如下。", DECISION + "」"], "claim"),
        (["“风停了。", "「潮退了。」", DECISION], None),
        (["“风停了。" + DECISION], "claim"),
        (["假信中写道：“风停了。", "夜色渐深。", DECISION], "uncertain"),
        (["假信中写道：", "“风停了。", DECISION], "uncertain"),
        (["假信中写道：“风停了。", "“潮退了。”", DECISION], None),
    ],
)
def test_quotation_extent(lines, expected):
    source = source_index([{"text": line} for line in lines])
    position = next(i for i, s in enumerate(lines) if DECISION in s)
    assert source(position, lines[position].index(DECISION), "") == expected


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        ("这话一点也不是真的。", "negated"),
        ("上一句一点都不属实。", "negated"),
        ("上句话一点儿也不可信。", "negated"),
        ("刚刚这句话全是我编造的。", "negated"),
        ("我刚才在撒谎。", "negated"),
        ("我刚才说的是假话。", "negated"),
        ("刚才说的都是谎话。", "negated"),
        ("刚刚我说的完全不是真的。", "negated"),
        ("这话一点都不假。", "confirmed"),
        ("这话一点也不是真的？", "hypothesis"),
        ("如果这话一点也不是真的，怎么办？", "hypothesis"),
        ("我刚才没在撒谎。", "confirmed"),
        ("方才我说的并非假话。", "confirmed"),
        ("他刚才在撒谎。", None),
        ("刚刚他说的都是谎话。", None),
        ("我刚才说的名字一点也不是真的。", None),
        ("这话里的地名一点也不是真的。", None),
        ("这封信一点也不是真的。", None),
        ("“这话一点也不是真的。”", None),
        ("船已经靠岸了。刚才说的都是谎话。", None),
    ],
)
def test_immediate_speaker_and_polarity(reply, status):
    assert followup_status(reply) == status


@pytest.mark.parametrize(
    ("reply", "fact"),
    [
        ("这话一点也不是真的。", False),
        ("刚刚这句话全是我编造的。", False),
        ("我刚才在撒谎。", False),
        ("我刚才说的是假话。", False),
        ("刚才说的都是谎话。", False),
        ("这话一点也不假。", True),
        ("他说的都是谎话。", True),
        ("“这话一点也不是真的。”", True),
        ("这封信一点也不是真的。", True),
    ],
)
async def test_replay_scope_and_visible_correction(book, reply, fact):
    await setup_cross_volume(book)
    await book.append("第一天，唯一的青瓷瓶摔碎了。")
    last = await book.append("海边。“风还在。", INTACT, reply, SEEN, reply, DECISION, reply)
    old = local_batch(last, uuid4())
    for row in old.records:
        if row["kind"] in {"object", "knowledge", "choice"}:
            row.update(retraction_version=8, source_modality="claim")
            row.pop("retracted", None)
            row.pop("counter", None)
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    for state in await panel_states(book, last):
        [item] = object_events(state, last["id"])
        [seen] = [r for r in state["knowledge"] if r["evidence"][0]["quote"].startswith("宁洛")]
        [choice] = [
            e for e in state["events"] if e["kind"] == "choice" and e["chapter_id"] == last["id"]
        ]
        assert (item["state"] == "intact") == fact
        assert any(a["kind"] == "conflict" for a in state["alerts"]) == fact
        assert (seen["state"] == "witnessed") == fact
        assert (choice["decider"] == "宁洛") == fact
        if not fact:
            for i, card in enumerate((item, seen, choice)):
                assert card["modality"] == "negated"
                [anchor] = card["counter"]
                assert anchor["quote"] == reply
                assert anchor["paragraph_id"] == last["paragraphs"][2 * i + 2]["id"]
    full = await book.get("/memory")
    assert bool(agency(full)["counter"]) == fact
    hits = await search(book, "密信", person_id=seen["person_id"])
    assert bool(hits["results"]) == fact


async def test_cut_before_closing_quote_does_not_promote_embedded_event(book):
    await book.append("第一天，唯一的青瓷瓶摔碎了。")
    chapter = await book.append("“昨日无风。", "潮退了。", INTACT, "夜深了。”")
    cut = await book.get(
        f"/memory?through={chapter['id']}&paragraph_id={chapter['paragraphs'][2]['id']}"
        f"&offset={len(INTACT)}"
    )
    [item] = object_events(cut, chapter["id"])
    assert item["modality"] == "uncertain" and item["reason"]
    assert not cut["alerts"] and "夜深了" not in str(cut)
    await book.work()
    [full] = object_events(await book.get("/memory"), chapter["id"])
    assert full["modality"] == "claim"
