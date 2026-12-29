"""A truth judgement about a statement must reach every consumer of that statement."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import publish

from .test_attribution import agency, setup_cross_volume
from .test_lookup import search
from .test_panels import suffix
from .test_r2_panels import panel_states
from .test_r3_world import object_events

INTACT = "第五天，唯一的蓝瓷盏完整无缺。"
SEEN = "宁洛亲眼看见密信。"
DECISION = "宁洛决定返航，于秋执行。"


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("这句话是个谎言。", "negated"),
        ("这话是他撒的谎。", "negated"),
        ("这句话与事实相反。", "negated"),
        ("这句话是我编的。", "negated"),
        ("这话是骗人的。", "negated"),
        ("前一句只是个船夫捏造的谎言。", "negated"),
        ("这个说法跟真相并不相符。", "negated"),
        ("上句话并非实话。", "negated"),
        ("那句话不过是句假话。", "negated"),
        ("这番话只是个猜测。", "hypothesis"),
        ("这话只不过是他自己的推测。", "hypothesis"),
        ("这话是他听来的消息。", "claim"),
        ("这话是一个善意的谎言。", "negated"),
        ("这句话和事实截然相反。", "negated"),
        ("这话不是她在码头说的那句谎话。", "fact"),
        ("前述说法的真实性还有待核实。", "hypothesis"),
        ("这句话未必是他编的。", "hypothesis"),
        ("这话是我撒的谎吗？", "hypothesis"),
        ("这句话是真的还是假的？", "hypothesis"),
        ("这话尚未核实。", "hypothesis"),
        ("此话的真伪尚未可知。", "hypothesis"),
        ("这句话已确认。", "fact"),
        ("这话已经核实。", "fact"),
        ("这话是他编的曲子。", "fact"),
        ("", "fact"),
        ("这句话并不是个谎言。", "fact"),
        ("这话绝非说书人编的。", "fact"),
        ("这句话与事实并不相反。", "fact"),
        ("那是真话。", "fact"),
        ("这句话里提到的消息是假的。", "fact"),
        ("这封信是我编的。", "fact"),
        ("那人撒了个谎。", "fact"),
        ("这话让他想起自己撒的谎。", "fact"),
        ("潮水退了。这句话是谎言。", "fact"),
    ],
)
async def test_same_scope_for_timeline_receipt_and_cross_volume_counter(
    book, offline, reply, expected
):
    await setup_cross_volume(book)
    await book.append("第一天，唯一的蓝瓷盏摔碎了。")
    last = await book.append(INTACT, reply, SEEN, reply, DECISION, reply)
    await book.work()
    state = await book.get("/memory")
    [obj] = object_events(state, last["id"])
    [seen] = [
        r
        for r in state["knowledge"]
        if r["evidence"][0]["paragraph_id"] == last["paragraphs"][2]["id"]
    ]
    [choice] = [
        r for r in state["events"] if r["kind"] == "choice" and r["chapter_id"] == last["id"]
    ]
    assert obj["modality"] == expected
    fact = expected == "fact"
    assert (obj["state"] == "intact") == fact
    assert any(a["kind"] == "conflict" for a in state["alerts"]) == fact
    assert (seen["state"] == "witnessed") == fact
    assert bool((await search(book, "密信", person_id=seen["person_id"]))["results"]) == fact
    assert bool(agency(state)["counter"]) == fact
    assert (choice.get("decider") == "宁洛") == fact
    offline.response = {
        "answer": "看见密信。",
        "evidence": [{"ref": "p1", "quote": "密信"}],
        "counter": [],
        "gaps": [],
    }
    response = await book.post(
        "ask", question="看见什么？", person_id=seen["person_id"], allow_model=True
    )
    if fact:
        assert response.status_code == 202
        await book.work("memory.ask")
        assert [e["text"] for e in offline.inputs[0]["sources"]] == [SEEN[:-1]]
    else:
        assert response.status_code == 404 and not offline.inputs
    for i, item in enumerate([obj, seen, choice]):
        assert item["evidence"][0]["paragraph_id"] == last["paragraphs"][2 * i]["id"]
        if fact:
            assert not item["counter"]
        else:
            assert item["reason"] and item["modality"] == expected
            [counter] = item["counter"]
            assert counter["paragraph_id"] == last["paragraphs"][2 * i + 1]["id"]
            assert counter["quote"] == reply[counter["start"] : counter["end"]] == reply


async def test_replay_and_cutoff_recover_only_visible_corrections(book, offline):
    await book.append("第一天，唯一的蓝瓷盏摔碎了。")
    correction = "这话其实是她编的。"
    last = await book.append(INTACT, correction, SEEN, correction)
    old = local_batch(last, uuid4())
    for item in old.records:
        if item["kind"] in {"knowledge", "object"}:
            item.update(retraction_version=5, modality="fact")
            item.pop("retracted", None)
            item.pop("counter", None)
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "蓝瓷盏",
            "summary": "瓷盏完好。",
            "state": "intact",
            "modality": "fact",
            "story_order": 5,
            "evidence": [{"ref": "p1", "quote": "蓝瓷盏完整无缺"}],
        },
        {
            "kind": "knowledge",
            "name": "密信",
            "subject": "宁洛",
            "channel": "亲眼看见",
            "summary": "看见密信。",
            "state": "witnessed",
            "modality": "fact",
            "evidence": [{"ref": "p3", "quote": SEEN[:-1]}],
        },
    ]
    await book.work("memory.extract")
    full, cold, warm = await panel_states(book, last)
    for view in [full, cold, warm, await book.get(suffix(full, page=2))]:
        for group in [object_events(view, last["id"]), view["knowledge"]]:
            assert {item["source"] for item in group} == {"local", "model"}
            for item in group:
                assert item["modality"] == "negated"
                assert [e["quote"] for e in item["counter"]] == [correction]
        assert not view["alerts"]
    prefix = await book.get(
        f"/memory?through={last['id']}&paragraph_id={last['paragraphs'][0]['id']}&offset={len(INTACT)}"
    )
    assert prefix["alerts"][0]["kind"] == "conflict" and correction not in str(prefix)
    requests = len(offline.inputs)
    reply = await book.post(
        "ask", question="看见什么？", person_id=full["knowledge"][0]["person_id"], allow_model=True
    )
    assert reply.status_code == 404 and "没有可查原句" in reply.json()["detail"]
    assert len(offline.inputs) == requests
