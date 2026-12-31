"""A correction's narrative date cannot select or backdate the event it cites."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import publish

from .conftest import op
from .test_comparisons import volume
from .test_cross_chapter import verify
from .test_lookup import search
from .test_panels import suffix
from .test_r2_panels import panel_states

ORIGINAL = "第三日清晨，徐岑知道船期。"
DENIAL = "第 五 天　傍晚，上一章所写的“第三日清晨，徐岑知道船期。”是假的。"


@pytest.mark.parametrize("legacy", [False, True])
async def test_narrator_and_event_dates_survive_cut_paging_and_revisions(book, offline, legacy):
    first = await book.append(ORIGINAL, volume=await volume(book, "春"))
    lead = "风渐渐停了。" * 12
    last = await book.append(lead + DENIAL + "新口令。", volume=await volume(book, "冬"))
    if legacy:
        batch = local_batch(last, uuid4())
        batch.coverage["boundary"].update(quoted_version=2, named=[])
        async with book.context() as ctx:
            await ctx.lock()
            await publish(ctx, [batch])
    await book.work()
    scope = {"through": last["id"], "paragraph_id": last["paragraphs"][0]["id"]}
    before = await book.get("/memory?through=" + first["id"])
    actor = before["knowledge"][0]["person_id"]
    role = {"person_id": actor}
    full, cold, warm = await panel_states(book, first)
    for panel in [full, cold, warm, await book.get(suffix(full, page=1))]:
        [row] = panel["knowledge"]
        verify(row, first, last, DENIAL)
        assert row["counter"][0]["start"] == len(lead)
    for limit in (4, 5):
        for perspective in ({}, role):
            early = await search(book, "船期", story_order=limit, **perspective)
            assert len(early["results"]) == 1 and not early["results"][0]["counter"]
            assert "假的" not in str(early)
    for trim in (1, 0):
        cut = dict(**scope, offset=len(lead + DENIAL) - trim, story_order=6)
        result = await search(book, "船期", **cut)
        [hit] = result["results"]
        assert "新口令" not in str(result)
        assert [e["quote"] for e in hit["counter"]] == ([] if trim else [DENIAL])
        assert len((await search(book, "船期", **cut, **role))["results"]) == trim
    denied = await book.post("ask", allow_model=True, question="船期", story_order=6, **role)
    assert denied.status_code == 404 and not offline.inputs
    offline.response = {
        "answer": "徐岑知道船期。",
        "evidence": [{"ref": "p1", "quote": "徐岑知道船期"}],
        "counter": [],
        "gaps": [],
    }
    job = await book.post("ask", allow_model=True, question="船期", story_order=6)
    assert job.status_code == 202
    await book.work("memory.ask")
    [payload] = offline.inputs
    assert [s["text"] for s in payload["sources"]] == [ORIGINAL, DENIAL]
    reply = await book.get("/memory/ask/" + job.json()["job_id"])
    assert reply["answer"] != offline.response["answer"]
    assert reply["results"][0]["counter"][0]["quote"] == DENIAL

    changed = await book.save(last, "天黑了。")
    assert (await book.client.get(book.path + suffix(full))).status_code == 409
    await book.work()
    assert len((await search(book, "船期", story_order=6, **role))["results"]) == 1
    restored = await book.client.post(
        book.path + "/chapters/" + last["id"] + "/restore",
        json=op(base_version=changed["version"], version=last["version"]),
    )
    assert restored.status_code == 200
    for done in (False, True):
        if done:
            await book.work()
        [row] = (await book.get("/memory"))["knowledge"]
        verify(row, first, restored.json(), DENIAL)


@pytest.mark.parametrize(
    "text",
    [
        "第五天，据说上一章所写的徐岑知道船期是假的。",
        "第五天，上一章所写的徐岑知道船期或许是假的。",
        "第五天，上一章所写的徐岑知道船期并不是假的。",
        "第五天，上一章所写的徐岑知道船期是假的？",
        "第五天，上一章所写的徐岑知道船期是假的吧。",
        "第五天，上一章所写的第五天徐岑知道船期是假的。",
        "第五天，上一章所写的第三日夜里徐岑知道船期是假的。",
        "第五天，上一章所写的徐岑知道船期是真的。",
        "明月说：“第五天，上一章所写的徐岑知道船期是假的。”",
        "信上写着：\n" + DENIAL,
        "如果" + DENIAL,
    ],
)
async def test_dated_reference_must_be_a_direct_denial(book, text):
    first = await book.append(ORIGINAL)
    await book.append(*text.splitlines())
    await book.work()
    [claim] = [
        k for k in (await book.get("/memory"))["knowledge"] if k["chapter_id"] == first["id"]
    ]
    assert claim["state"] == "knows" and not claim["counter"]


async def test_dating_the_correction_cannot_resolve_a_repeated_event(book):
    first = await book.append(ORIGINAL, ORIGINAL.replace("第三", "第五"))
    await book.append("第三日，上一章所写的徐岑知道船期是假的。")
    await book.work()
    previous = await search(book, "船期", through=first["id"], story_order=4)
    current = await search(book, "船期", story_order=4)
    assert previous["results"] == current["results"] and len(current["results"]) == 1
    assert "第五" not in str(current)
