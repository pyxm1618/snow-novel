"""Distinguish a direct denial, a question about a claim, and a different subject."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import publish

from .test_attribution import agency, setup_cross_volume
from .test_lookup import search
from .test_panels import suffix
from .test_r2_panels import panel_states
from .test_r3_world import object_events


@pytest.mark.parametrize(
    ("reply", "mode"),
    [
        ("其实，这句话是假的。", "negated"),
        ("这话当然是谎话。", "negated"),
        ("然而，事实上，前述说法完全不属实。", "negated"),
        ("我收回刚才的话。", "negated"),
        ("上面那句话是他故意编造的。", "negated"),
        ("这话是真的吗？", "hypothesis"),
        ("其实，这话是假的？", "hypothesis"),
        ("这话也许是他编造的。", "hypothesis"),
        ("如果这句话是假的，谁该负责？", "hypothesis"),
        ("实际上，这话只是传言。", "claim"),
        ("这话当然不是谎话。", "fact"),
        ("事实上，这句话并非不属实。", "fact"),
        ("这话里的名字是假的。", "fact"),
        ("这封信是他编造的。", "fact"),
        ("这话属实，伪造的是别的信。", "fact"),
        ("船早就开了。其实，这句话是假的。", "fact"),
    ],
)
async def test_postscript_only_qualifies_its_own_assertion(book, reply, mode):
    first = await book.append("第一天，唯一的玄玉盘摔碎了。")
    claim = "第五天，唯一的玄玉盘完好无损。"
    end = await book.append(claim, "", reply)
    await book.work()
    full, cold, warm = await panel_states(book, end)
    for s in [full, cold, warm, await book.get(suffix(full, page=2))]:
        [item] = object_events(s, end["id"])
        assert item["modality"] == mode
        if mode == "fact":
            assert not item["counter"]
            [alert] = s["alerts"]
            assert alert["kind"] == "conflict"
            assert [q["chapter_id"] for q in alert["evidence"]] == [first["id"], end["id"]]
        else:
            assert item["state"] == "待核" and not s["alerts"]
            [against] = item["counter"]
            assert against["paragraph_id"] == end["paragraphs"][-1]["id"]
            assert reply[against["start"] : against["end"]] == against["quote"] == reply


@pytest.mark.parametrize(
    ("reply", "fact"),
    [
        ("其实，这句话是假的。", False),
        ("这话当然是谎话。", False),
        ("这话是真的吗？", False),
        ("事实上，刚才的话只是猜测。", False),
        ("这话当然不是谎话。", True),
        ("其实，这封信是假的。", True),
        ("这话是真的。", True),
    ],
)
async def test_retracted_perception_and_decision_never_reach_the_role_or_counter(
    book, offline, reply, fact
):
    await setup_cross_volume(book)
    witnessed = "第三天，宁洛亲眼看见通行证。"
    decision = "宁洛决定返航，于秋执行。"
    end = await book.append(witnessed, reply, decision, reply)
    await book.work()
    s = await book.get("/memory")
    [card] = s["knowledge"]
    assert (card["state"] == "witnessed") == fact
    assert bool(agency(s)["counter"]) == fact
    [event] = [e for e in s["events"] if e["kind"] == "choice" and e["chapter_id"] == end["id"]]
    assert bool(event["decider"]) == fact
    if not fact:
        assert card["counter"][0]["paragraph_id"] == end["paragraphs"][1]["id"]
        assert event["counter"][0]["paragraph_id"] == end["paragraphs"][3]["id"]
    person = next(r for r in s["people"] if r["name"] == "宁洛")
    scope = {"person_id": person["id"], "story_order": 4, "through": end["id"]}
    found = await search(book, "通行证", **scope)
    assert bool(found["results"]) == fact
    offline.response = {
        "answer": "通行证。",
        "evidence": [{"ref": "p1", "quote": "通行证"}],
        "counter": [],
        "gaps": [],
    }
    result = await book.post("ask", question="看见什么？", allow_model=True, **scope)
    if not fact:
        assert result.status_code == 404 and "没有可查原句" in result.json()["detail"]
        assert not offline.inputs
        return
    assert result.status_code == 202
    await book.work("memory.ask")
    assert [source["text"] for source in offline.inputs[0]["sources"]] == ["宁洛亲眼看见通行证"]


async def test_old_frames_and_model_excerpts_agree_on_denial_then_follow_the_new_edition(
    book, offline
):
    await book.append("第一天，唯一的碧玉盏摔碎了。")
    lines = ["第三天，唯一的碧玉盏完好。", "第四天，宁洛亲眼看见书信。", "宁洛决定离港，于秋执行。"]
    denial = "其实，这句话是假的。"
    chapter = await book.append(*(part for line in lines for part in (line, denial)))
    old = local_batch(chapter, uuid4())
    kinds = {"object", "knowledge", "choice"}
    for row in old.records:
        if row["kind"] in kinds:
            row["retraction_version"] = 2
            row.pop("counter", None)
            row.pop("retracted", None)
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "碧玉盏",
            "summary": "杯盏完好。",
            "state": "intact",
            "modality": "fact",
            "story_order": 3,
            "evidence": [{"ref": "p1", "quote": "碧玉盏完好"}],
        },
        {
            "kind": "knowledge",
            "name": "书信",
            "subject": "宁洛",
            "summary": "看见书信。",
            "state": "witnessed",
            "channel": "亲眼看见",
            "modality": "fact",
            "story_order": 4,
            "evidence": [{"ref": "p3", "quote": "宁洛亲眼看见书信"}],
        },
        {
            "kind": "choice",
            "name": "离港",
            "summary": "决定离港。",
            "decider": "宁洛",
            "executor": "于秋",
            "modality": "fact",
            "evidence": [{"ref": "p5", "quote": "宁洛决定离港"}],
        },
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, chapter):
        groups = [
            object_events(state, chapter["id"]),
            state["knowledge"],
            [e for e in state["events"] if e["kind"] == "choice"],
        ]
        for index, group in enumerate(groups):
            assert {r["source"] for r in group} == {"local", "model"}
            assert all(
                r["counter"][0]["paragraph_id"] == chapter["paragraphs"][2 * index + 1]["id"]
                for r in group
            )
        assert all(r["modality"] == "negated" for r in groups[0])
        assert all(r["state"] == "uncertain" for r in groups[1])
        assert all(not r["decider"] for r in groups[2])
        assert not state["alerts"]
    prior = await book.get(
        f"/memory?through={chapter['id']}&paragraph_id={chapter['paragraphs'][0]['id']}&offset={len(lines[0])}"
    )
    assert prior["alerts"][0]["kind"] == "conflict" and denial not in str(prior)
    changed = await book.save(chapter, lines[0], "这话当然不是谎话。")
    await book.work()
    for state in await panel_states(book, changed):
        assert state["alerts"][0]["kind"] == "conflict" and denial not in str(state)
