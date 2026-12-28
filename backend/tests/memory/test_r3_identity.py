"""A mention must resolve to the same participant in intervening editions."""

import pytest

from .test_changes import apply
from .test_r2_panels import panel_states


@pytest.mark.parametrize(
    ("replacement", "index_middle"),
    [
        ("陶灯青看见石阶。", True),
        ("陆陶灯看见石阶。", False),
        ("顾陶灯青看见石阶。", False),
        ("提起陶灯青。", True),
    ],
)
async def test_name_inside_another_actor_is_not_continuous(book, replacement, index_middle):
    first = await book.append("陶灯看见石阶。")
    await book.work()
    [person] = (await book.get("/memory"))["people"]
    await apply(book, "person", "edit", id=person["id"], faction="乐社", aliases=["长笛"])
    next_version = await book.save(first, replacement)
    if index_middle:
        await book.work()
        assert len((await book.get("/memory/history"))["inactive"]) == 1
    last = await book.save(next_version, "陶灯听见鸦声。")
    assert first["paragraphs"][0]["id"] == last["paragraphs"][0]["id"]
    await book.work()
    for state in await panel_states(book, last):
        [new] = state["people"]
        assert not new["faction"] and not new["aliases"]
    history = await book.get("/memory/history")
    assert len(history["inactive"]) == 1 and not history["active"]


async def test_original_actor_in_a_longer_namesake_scene_survives_consecutive_saves(book):
    first = await book.append("林墨看见老屋。")
    await book.work()
    [person] = (await book.get("/memory"))["people"]
    await apply(book, "person", "edit", id=person["id"], faction="竹坊")
    middle = await book.save(first, "林墨霜听见溪水。林墨仍看见那间老屋。")
    middle = await book.save(middle, "兰妍信任林墨。")
    current = await book.save(middle, "林墨走到老屋前。")
    await book.work()
    for state in await panel_states(book, current):
        assert next(p for p in state["people"] if p["name"] == "林墨")["faction"] == "竹坊"
    assert not (await book.get("/memory/history"))["inactive"]


async def test_explicit_namesake_disavowal_in_the_same_paragraph_requires_review(book):
    first = await book.append("蒲松看见梅花。")
    await book.work()
    [person] = (await book.get("/memory"))["people"]
    await apply(book, "person", "edit", id=person["id"], summary="果园园丁")
    current = await book.save(first, "蒲松看见一树红梅。")
    await book.work()
    assert (await book.get("/memory"))["people"][0]["summary"] == "果园园丁"
    await book.save(current, "以下换为另一位同名船员，和前文的人无关。蒲松听见渔歌。")
    await book.work()
    assert not (await book.get("/memory/history"))["active"]
    assert "果园园丁" not in str(await book.get("/memory"))


@pytest.mark.parametrize("middle_identity", ["匠人", "舞者"])
async def test_model_identity_requires_the_same_distinguished_participant(
    book, offline, middle_identity
):
    texts = ["沈枫编织花结。", "沈枫编织鱼篓。", "沈枫编织彩带。"]
    chapter = await book.append(texts[0])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    for i, identity in enumerate(("匠人", middle_identity, "匠人")):
        if i:
            chapter = await book.save(chapter, texts[i])
            await book.work()
        offline.response["observations"] = [
            {
                "kind": "person",
                "name": "沈枫",
                "identity": identity,
                "summary": "编织。",
                "state": "appearance",
                "modality": "fact",
                "evidence": [{"ref": "p1", "quote": texts[i]}],
            }
        ]
        await book.work("memory.extract")
        if not i:
            [person] = (await book.get("/memory"))["people"]
            await apply(book, "person", "follow", id=person["id"], followed=True)
    [current] = (await book.get("/memory"))["people"]
    assert current["followed"] == (middle_identity == "匠人")
