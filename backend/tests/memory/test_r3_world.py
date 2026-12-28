"""An explicit correction reverses the assertion, not the reading history."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import observations, publish, window

from .test_r2_panels import panel_states


def object_events(state, cid):
    return [row for row in state["world"] if row["kind"] == "object" and row["chapter_id"] == cid]


@pytest.mark.parametrize("separate", [True, False])
async def test_world_timeline_requires_a_still_valid_claim_and_keeps_the_counter(book, separate):
    await book.append("第一天，唯一的青花碟摔碎了。")
    positive = "第五天，唯一的青花碟完好无损。"
    correction = "以上说法完全是伙计编造的。"
    lines = [positive, correction] if separate else [positive + correction]
    current = await book.append(*lines)
    await book.work()
    for state in await panel_states(book, current):
        [card] = object_events(state, current["id"])
        assert card["state"] != "intact" and card["modality"] != "fact"
        assert card["reason"] and card["evidence"][0]["quote"] == positive
        [against] = card["counter"]
        assert against["quote"] == correction
        assert against["paragraph_id"] == current["paragraphs"][-1]["id"]
        assert current["paragraphs"][-1]["text"][against["start"] : against["end"]] == correction
        assert not any(a["kind"] == "conflict" for a in state["alerts"])
    # The same prefix still establishes a discrepancy; the later correction
    # and even its context must stay out of that earlier view.
    prefix = await book.get(
        f"/memory?through={current['id']}&paragraph_id={current['paragraphs'][0]['id']}&offset={len(positive)}"
    )
    [event] = object_events(prefix, current["id"])
    assert event["state"] == "intact" and event["modality"] == "fact"
    assert prefix["alerts"][0]["kind"] == "conflict" and "编造" not in str(prefix)
    current = await book.save(current, positive, "邻家的伙计却撒谎说丢了金簪。")
    await book.work()
    for state in await panel_states(book, current):
        assert state["alerts"][0]["kind"] == "conflict"


async def test_legacy_object_and_model_excerpt_share_next_paragraph_correction(book, offline):
    await book.append("第二天，唯一的银针被烧毁。")
    line = "第四天，唯一的银针完整无缺。"
    correction = "这番话纯属虚构。"
    bookend = await book.append(line, correction)
    old = local_batch(bookend, uuid4())
    for row in old.records:
        if row["kind"] == "object":
            original = {k: row[k] for k in ("kind", "name", "state", "position", "evidence")}
            row.clear()
            row.update(original, modality="fact")
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "银针",
            "state": "intact",
            "summary": "银针完好。",
            "modality": "fact",
            "story_order": 4,
            "evidence": [{"ref": "p1", "quote": "银针完整无缺"}],
        }
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, bookend):
        records = object_events(state, bookend["id"])
        assert {r["source"] for r in records} == {"local", "model"}
        assert all(r["modality"] != "fact" and r["state"] != "intact" for r in records)
        assert all(r["counter"][0]["quote"] == correction for r in records)
        assert not any(a["kind"] == "conflict" for a in state["alerts"])
    async with book.context() as ctx:
        rows = [r async for r in observations(ctx, await window(ctx, first=bookend["id"]))]
    assert all(r["evidence"][0]["quote"] in line for r in rows if r["kind"] == "object")


async def test_withdrawn_repair_does_not_resolve_later_discrepancy(book):
    await book.append("第一天，唯一的虎纹印摔碎了。")
    repair = await book.append("第三天，虎纹印已修好。那只是一句谎话。")
    await book.append("第七天，虎纹印完好无损。")
    await book.work()
    state = await book.get("/memory")
    [card] = object_events(state, repair["id"])
    assert card["modality"] != "fact" and card["counter"]
    [alert] = state["alerts"]
    assert alert["kind"] == "doubt" and alert["counter"]
