"""A letter leaving its sender does not establish another person's knowledge."""

from uuid import uuid4

import pytest

from app.memory.boundaries import reconcile
from app.memory.local import local_batch, names

from .test_lookup import search
from .test_perspective import people


def messages(line):
    chapter = {
        "id": str(uuid4()),
        "paragraphs": [{"id": str(uuid4()), "text": line}],
        "version": 1,
    }
    rows = local_batch(chapter, uuid4()).records
    return [
        (r["subject"], r["state"])
        for r in reconcile([dict(r, source="local") for r in rows], {})
        if r["kind"] == "knowledge"
    ]


@pytest.mark.parametrize(
    "action",
    ["寄出了一封家信", "发出求救信号", "送出了回信", "派人传话", "已经寄出信件", "把这封信寄出"],
)
def test_message_and_subject(action):
    assert messages(f"沈岚{action}，方景收到信，林越误信谣言。") == [
        ("沈岚", "sent"),
        ("方景", "received"),
        ("林越", "misbelief"),
    ]


@pytest.mark.parametrize(
    "line",
    [
        "沈岚没有寄出家信。",
        "沈岚想寄出信件。",
        "沈岚称已寄出家信。",
        "沈岚写信，却没有寄出。",
        "沈岚写信。",
        "沈岚寄出信。上一句话是假的。",
        "据说沈岚寄出了信。",
        "沈岚寄出家信了吗？",
        "方景让沈岚寄出信。",
        "沈岚说自己寄出了信。",
        "信中说沈岚寄出了信。",
        "沈岚相信方景寄出了信。",
    ],
)
def test_sending_requires_an_asserted_dispatch(line):
    assert all(state != "sent" for _, state in messages(line))
    assert set(names(line)) <= {"沈岚", "方景"}


@pytest.mark.parametrize(
    "line",
    [
        "山谷发出巨响。",
        "金钟发出了一声长鸣。",
        "江风送出一缕清香。",
        "石桥发出警报。",
        "风雨发出回声。",
        "信中说门锁已开。",
        "邮差寄出了家信。",
    ],
)
def test_no_invented_sender(line):
    assert not names(line)
    assert not messages(line)


async def test_dispatch_and_reading_are_independent(book):
    first = await book.append("第一天，沈岚寄出了一封家信。", "方景站在树下。")
    await book.append("第二天，方景收到家信。")
    await book.append("第三天，方景读到家信中的暗号。")
    await book.work()
    state = await book.get("/memory")
    sent, received, read = state["knowledge"]
    assert [sent["state"], received["state"], read["state"]] == ["sent", "received", "read"]
    [e] = sent["evidence"]
    assert e["chapter_id"] == first["id"]
    assert (
        first["paragraphs"][0]["text"][e["start"] : e["end"]] == e["quote"] == "沈岚寄出了一封家信"
    )
    ids = {p["name"]: p["id"] for p in await people(book)}
    assert not (await search(book, "家信", person_id=ids["沈岚"]))["results"]
    assert not (await search(book, "家信", person_id=ids["方景"], story_order=3))["results"]
    [hit] = (await search(book, "家信", person_id=ids["方景"], story_order=4))["results"]
    assert hit["state"] == "read"


async def test_sender_denial_needs_visible_matching_action(book):
    early = await book.append("第二天，宋棠寄出了家信。")
    await book.append("前章所说的第二天宋棠寄出了家信是假的。")
    await book.work()
    [original] = (await book.get("/memory?through=" + early["id"]))["knowledge"]
    assert original["state"] == "sent" and not original["counter"]
    [later] = (await book.get("/memory"))["knowledge"]
    assert later["state"] == "uncertain" and later["counter"]
