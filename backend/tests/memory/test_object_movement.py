"""A query may suggest a short-form physical witness without asserting an identity."""

import pytest

from .test_r2_panels import panel_states
from .test_r3_world import object_events

HIDDEN = "傍晚，孟柯把工坊唯一一支金笔锁入西楼的红木匣。"
RETRIEVED = (
    "暴雨过后，白芸独自走进西楼，撬开木匣。她摸到笔身凹槽，认出了师父的刻纹。她将笔收入袖中。"
)


async def search(book, **options):
    response = await book.client.post(book.path + "/memory/search", json={"q": "金笔", **options})
    assert response.status_code == 200
    return response.json()["results"]


async def test_movement_candidates_are_not_aliases_or_knowledge(book):
    first = await book.append(HIDDEN)
    await book.work()
    assert len(await search(book)) == 1
    later = await book.append(RETRIEVED)
    await book.work()
    for state in await panel_states(book, first):
        [entry] = object_events(state, first["id"])
        assert (entry["title"], entry["after"]) == ("金笔", "西楼的红木匣")
        assert entry["evidence"][0]["quote"] == HIDDEN
    for state in await panel_states(book, later):
        [entry] = object_events(state, later["id"])
        assert entry["title"] == "笔" and "白芸" in entry["after"] and "待核" in entry["reason"]
        assert entry["evidence"][-1]["quote"] == RETRIEVED
        assert "owner" not in entry
        assert not [a for a in state["events"] if a["kind"] == "别称"]
    hits = await search(book)
    assert hits == await search(book)
    assert [r["chapter_id"] for r in hits] == [first["id"], later["id"]]
    assert hits[0]["summary"] == "金笔"
    assert hits[1]["summary"] == RETRIEVED and "待核" in hits[1]["kind"]
    assert len(await search(book, through=first["id"])) == 1
    assert not await search(book, **{"from": later["id"]})
    assert (
        len(
            await search(
                book,
                through=later["id"],
                paragraph_id=later["paragraphs"][0]["id"],
                offset=RETRIEVED.index("她将"),
            )
        )
        == 1
    )
    await book.save(first, HIDDEN.replace("西楼", "北楼"))
    await book.work()
    assert len(await search(book)) == 1


@pytest.mark.parametrize(
    "change",
    [
        RETRIEVED.replace("木匣", "铁盒"),
        RETRIEVED.replace("西楼", "东楼"),
        RETRIEVED.replace("独自", "和苏黎一同"),
        RETRIEVED.replace("认出了", "没认出"),
        RETRIEVED.replace("认出了", "误认成"),
        RETRIEVED.replace("认出了师父的刻纹", "确认是仿品"),
        RETRIEVED.replace("笔身", "杯身"),
        RETRIEVED.replace("她将笔", "他将笔"),
        "据传" + RETRIEVED,
        "“" + RETRIEVED + "”",
        RETRIEVED + "这话是假的。",
    ],
)
async def test_an_unrelated_or_unverified_retrieval_does_not_match(book, change):
    await book.append(HIDDEN)
    await book.append(change)
    await book.work()
    assert len(await search(book)) == 1


async def test_multiple_objects_or_an_unscoped_object_cannot_supply_identity(book):
    first = await book.append(HIDDEN.replace("唯一一支", "一支"))
    await book.append(RETRIEVED)
    await book.work()
    assert len(await search(book)) == 1
    await book.save(first, HIDDEN, HIDDEN.replace("金笔", "银笔"))
    await book.work()
    assert len(await search(book)) == 1
