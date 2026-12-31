"""Retracting a non-receipt never grants access to the message."""

from uuid import uuid4

import pytest

from app.memory.boundaries import direct_denial
from app.memory.local import local_batch
from app.memory.store import publish

from .conftest import op
from .test_cross_chapter import verify
from .test_lookup import search
from .test_r2_panels import panel_states

LINE = "第四日清晨，乔岚没有收到急信。"


@pytest.mark.parametrize(
    "claim",
    ["没有收到急信", "未收到急信", "并未看到密文", "不知道暗号", "从未听见钟声"],
)
async def test_negative_citation_is_challenged_only_in_its_visible_edition(book, offline, claim):
    text = f"第四日清晨，乔岚{claim}。"
    denial = f"第六天，上一章写的“{text}”是假的。"
    first = await book.append(text)
    later = await book.append(denial)
    await book.work()
    before = await book.get("/memory?through=" + first["id"])
    [previous] = before["knowledge"]
    assert previous["state"] == "missed" and not previous["counter"]
    for panel in await panel_states(book, first):
        [row] = panel["knowledge"]
        assert row["state"] == "uncertain"
        verify(row, first, later, denial)
    for day in (5, 6, 7):
        result = await search(book, claim, story_order=day)
        [entry] = result["results"]
        assert [c["quote"] for c in entry["counter"]] == ([denial] if day == 7 else [])
        role = {"person_id": previous["person_id"], "story_order": day}
        assert not (await search(book, claim, **role))["results"]
        blocked = await book.post("ask", allow_model=True, question=claim, **role)
        assert blocked.status_code == 404 and not offline.inputs
    changed = await book.save(later, denial.replace("是假的", "并不是假的"))
    await book.work()
    [unchanged] = (await book.get("/memory"))["knowledge"]
    assert unchanged["state"] == "missed" and not unchanged["counter"]
    restore = await book.client.post(
        book.path + "/chapters/" + later["id"] + "/restore",
        json=op(base_version=changed["version"], version=later["version"]),
    )
    assert restore.status_code == 200
    await book.work()
    [row] = (await book.get("/memory"))["knowledge"]
    verify(row, first, restore.json(), denial)


@pytest.mark.parametrize(
    "revision,states",
    [
        ("上一章写的乔岚没有收到急信是假的。", ["uncertain", "received"]),
        ("上一章写的梁羽没有收到急信是假的。", ["missed", "received"]),
        ("上一章写的乔岚收到急信是假的。", ["missed", "received"]),
        ("上一章写的梁羽收到急信是假的。", ["missed", "uncertain"]),
        ("上一章写的乔岚没有收到急信并非谎言。", ["missed", "received"]),
        ("上一章写的乔岚没有收到急信是假的。上一句是假的。", ["missed", "received"]),
    ],
)
async def test_a_negative_receipt_and_its_neighbor_have_separate_owners(book, revision, states):
    first = await book.append("第四日清晨，乔岚没有收到急信，梁羽收到了急信。")
    await book.append(revision)
    await book.work()
    rows = (await book.get("/memory"))["knowledge"]
    assert [r["state"] for r in rows] == states
    assert all(r["chapter_id"] == first["id"] for r in rows)
    if revision.endswith("。上一句是假的。"):
        assert "".join(c["quote"] for c in rows[0]["counter"]) == revision


@pytest.mark.parametrize("legacy", [False, True])
async def test_a_cut_cannot_make_a_repeated_nonreceipt_unique(book, legacy):
    first = await book.append(LINE, LINE.replace("第四日", "第八日"))
    if legacy:
        batch = local_batch(first, uuid4())
        batch.coverage["boundary"].update(quoted_version=2, repeated=[])
        async with book.context() as ctx:
            await ctx.lock()
            await publish(ctx, [batch])
    await book.append("第六日，上一章写的乔岚没有收到急信是假的。")
    await book.work()
    result = await search(book, "急信", story_order=7)
    [hit] = result["results"]
    assert not hit["counter"] and "第八日" not in str(result)


@pytest.mark.parametrize(
    "text",
    [
        "据说，乔岚没有收到急信。",
        "“乔岚没有收到急信。”",
        "如果乔岚没有收到急信呢？",
        "乔岚并非没有收到急信。",
        "乔岚没有收到急信？",
    ],
)
def test_a_narrated_absence_cannot_be_identified_from_a_report_or_question(text):
    assert not direct_denial(text, "上一章写的乔岚没有收到急信是假的。")


async def test_retracting_the_negative_clause_does_not_retract_its_positive_neighbor(book, offline):
    first = await book.append("乔岚没有收到急信，乔岚收到了急信。")
    revision = "上一章写的乔岚没有收到急信是假的。"
    later = await book.append(revision)
    await book.work()
    negative, positive = (await book.get("/memory"))["knowledge"]
    verify(negative, first, later, revision)
    assert (
        negative["state"] == "uncertain"
        and positive["state"] == "received"
        and not positive["counter"]
    )
    # The second receipt does not prove that the contents were read.
    assert not (await search(book, "急信", person_id=positive["person_id"]))["results"]
    offline.response = {
        "answer": "没有收到。",
        "evidence": [{"ref": "p1", "quote": "乔岚没有收到急信"}],
        "counter": [],
        "gaps": [],
    }
    requested = await book.post("ask", question="急信", allow_model=True)
    assert requested.status_code == 202
    await book.work("memory.ask")
    reply = await book.get("/memory/ask/" + requested.json()["job_id"])
    assert reply["answer"] != offline.response["answer"]
    assert reply["results"][0]["counter"][0]["quote"] == revision
