"""A question or a withdrawn claim is still evidence of the wording, not of the event."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import publish

from .conftest import op
from .test_attribution import agency, setup_cross_volume
from .test_lookup import search
from .test_r2_panels import panel_states
from .test_r3_world import object_events

CLAIMS = [
    "第五天，唯一的铜镜完好无损",
    "宁洛看见白帆",
    "宁洛决定返航，于秋执行",
    "宁洛暂停打捞沉船",
]


def groups(state, chapter):
    cid = chapter["id"]
    return [
        object_events(state, cid),
        state["knowledge"],
        [e for e in state["events"] if e["kind"] == "choice" and e["chapter_id"] == cid],
        next(t["events"] for t in state["threads"] if t["title"] == "打捞沉船"),
    ]


@pytest.mark.parametrize(
    ("suffix", "accepted"),
    [
        ("。", True),
        ("，这话并非事实。", False),
        ("？", False),
        ("，这话只是猜测。", False),
        ("，纯属猜测。", False),
        ("，我收回刚才的话。", False),
        ("，这话只是传闻。", False),
        ("，这话当然不是谎言。", True),
        ("，这封信是假的。", True),
        ("。这话只是猜测。", False),
    ],
)
async def test_shared_assertion_scope(book, suffix, accepted):
    await setup_cross_volume(book)
    await book.append("第一天，唯一的铜镜摔碎了。")
    chapter = await book.append(*(claim + suffix for claim in CLAIMS))
    await book.work()
    state = await book.get("/memory")
    [[obj], [seen], [decision], [pause]] = groups(state, chapter)
    for p, row in zip(chapter["paragraphs"], [obj, seen, decision, pause], strict=True):
        [e] = row["evidence"]
        assert e["paragraph_id"] == p["id"] and e["quote"] == p["text"][e["start"] : e["end"]]
    assert [
        obj["modality"] == "fact",
        seen["state"] == "witnessed",
        decision.get("decider") == "宁洛",
        pause["kind"] == "pause",
        any(a["kind"] == "conflict" for a in state["alerts"]),
        bool(agency(state)["counter"]),
        bool((await search(book, "白帆", person_id=seen["person_id"]))["results"]),
    ] == [accepted] * 7
    if not accepted and suffix != "？":
        for row in (obj, seen, decision, pause):
            assert [e["quote"] for e in row["counter"]] == [suffix[1:]]


async def test_reception_is_not_independent_evidence_for_the_reported_event(book, offline):
    await book.append("第一天，唯一的铜镜摔碎了。")
    chapter = await book.append(
        "第五天，宁洛听到唯一的铜镜完好无损。",
        "宁洛听见于秋决定返航。",
        "宁洛听到雨声？",
        "宁洛看见粮船，这话只是猜测。",
        "宁洛看见青松。",
    )
    await book.work()
    state = await book.get("/memory")
    [obj] = object_events(state, chapter["id"])
    [choice] = [e for e in state["events"] if e["kind"] == "choice"]
    role = next(p for p in state["people"] if p["name"] == "宁洛")
    expected = {"宁洛听到唯一的铜镜完好无损", "宁洛听见于秋决定返航", "宁洛看见青松"}
    hits = await search(book, "知道什么", person_id=role["id"])
    assert {r["summary"] for r in hits["results"]} == expected
    assert obj["modality"] == "claim" and not choice.get("decider")
    offline.response = {
        "answer": "听说铜镜完好。",
        "evidence": [{"ref": "p1", "quote": "宁洛"}],
        "counter": [],
        "gaps": [],
    }
    result = await book.post("ask", question="知道什么", person_id=role["id"], allow_model=True)
    assert result.status_code == 202
    await book.work("memory.ask")
    assert {s["text"] for s in offline.inputs[0]["sources"]} == expected


async def test_legacy_and_short_model_quotes_respect_question_mark_versions_and_cutoff(
    book, offline
):
    original = await book.append(*(claim + "？" for claim in CLAIMS))
    old = local_batch(original, uuid4())
    for row in old.records:
        if row["kind"] in {"knowledge", "choice", "thread", "object"}:
            row.update(retraction_version=4, modality="fact")
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    rows = [
        {"kind": "object", "name": "铜镜", "state": "intact"},
        {
            "kind": "knowledge",
            "name": "白帆",
            "state": "witnessed",
            "subject": "宁洛",
            "channel": "看见",
        },
        {"kind": "choice", "name": "返航", "decider": "宁洛", "executor": "于秋"},
        {"kind": "thread", "name": "打捞沉船", "state": "pause"},
    ]
    offline.response["observations"] = [
        dict(
            row, summary="此事属实。", modality="fact", evidence=[{"ref": f"p{i}", "quote": quote}]
        )
        for i, (row, quote) in enumerate(zip(rows, CLAIMS, strict=True), start=1)
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, original):
        for group in groups(state, original):
            assert {r["source"] for r in group} == {"local", "model"}
            assert all(r["state"] in {"uncertain", "待核", "mention"} for r in group)
            assert all(
                r["modality"] == "hypothesis" and r["summary"] != "此事属实。" for r in group
            )
    for i, claim in enumerate(CLAIMS):
        para = original["paragraphs"][i]
        prefix = await book.get(
            f"/memory?through={original['id']}&paragraph_id={para['id']}&offset={len(claim)}"
        )
        assert not any(e["source"] == "model" for e in prefix["events"])
        if i == 0:
            assert prefix["world"][0]["modality"] == "fact"
        elif i == 1:
            assert prefix["knowledge"][0]["state"] == "witnessed"
        elif i == 2:
            assert next(e for e in prefix["events"] if e["kind"] == "choice")["decider"] == "宁洛"
        else:
            assert prefix["threads"][0]["state"] == "暂停"
    edited = await book.save(original, *(claim + "。" for claim in CLAIMS))
    await book.work()
    positive = await book.get("/memory")
    [[obj], [seen], [decision], [pause]] = groups(positive, edited)
    assert obj["modality"] == "fact" and seen["state"] == "witnessed"
    assert decision["decider"] == "宁洛" and pause["kind"] == "pause"
    response = await book.client.post(
        book.path + "/chapters/" + edited["id"] + "/restore",
        json=op(base_version=edited["version"], version=original["version"]),
    )
    assert response.status_code == 200
    restored = response.json()
    await book.work()
    for state in await panel_states(book, restored):
        for [row] in groups(state, restored):
            assert row["state"] in {"uncertain", "待核", "mention"}
            assert row["evidence"][0]["version"] == restored["version"]


async def test_other_clause_does_not_cancel_receipt_or_report_an_unrelated_choice(book):
    chapter = await book.append(
        "宁洛听到鸟鸣，于秋看见青松了吗？",
        "宁洛听见脚步，于秋决定返航。",
        "宁洛听到雨声，唯一的铜镜完好无损。",
        "宁洛听见犬吠，于秋暂停打捞沉船。",
    )
    await book.work()
    state = await book.get("/memory")
    [[obj], perceptions, [choice], [pause]] = groups(state, chapter)
    assert [e["state"] for e in perceptions[:2]] == ["heard", "uncertain"]
    assert obj["modality"] == "fact" and choice["decider"] == "于秋"
    assert pause["kind"] == "pause"


async def test_reported_short_noun_keeps_its_name_and_channel(book):
    chapter = await book.append(
        "宁洛听闻铜镜完好。",
        "宁洛说铜镜完好。",
        "宁洛看见铜镜完好。",
        "宁洛猜测铜镜完好。",
    )
    await book.work()
    state = await book.get("/memory")
    assert [(e["title"], e["modality"]) for e in object_events(state, chapter["id"])] == [
        ("铜镜", "claim"),
        ("铜镜", "claim"),
        ("铜镜", "fact"),
        ("铜镜", "hypothesis"),
    ]
    assert [e["state"] for e in state["knowledge"]] == ["heard", "claim", "witnessed", "guess"]
