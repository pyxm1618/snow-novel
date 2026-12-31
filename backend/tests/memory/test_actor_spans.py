"""The same action cannot supply two overlapping subject names."""

from uuid import uuid4

import pytest

from app.memory.local import anchor, local_batch
from app.memory.store import publish

from .test_changes import apply
from .test_panels import suffix
from .test_perspective import people
from .test_r2_panels import panel_states


@pytest.mark.parametrize("actor", ["宋平", "柳青萝", "欧阳长风"])
@pytest.mark.parametrize("adverb", ["公开", "暗中", "当众", "私下", "表面上"])
async def test_relationship_subject_span_is_shared_by_people_and_graph(book, actor, adverb):
    line = f"后来{actor}仍{adverb}信任孙莉。"
    reverse = f"孙莉私下提防{actor}。"
    chapter = await book.append(line, reverse)
    await book.work()
    for state in await panel_states(book, chapter):
        lookup = {p["id"]: p["name"] for p in state["people"]}
        assert set(lookup.values()) == {actor, "孙莉"}
        assert [
            (
                lookup[r["source"]],
                lookup[r["target"]],
                r["visibility"],
                r["label"],
                r["evidence"][0]["quote"],
            )
            for r in state["relations"]
        ] == [(actor, "孙莉", adverb, "信任", line), ("孙莉", actor, "私下", "提防", reverse)]


async def test_grammatical_fragments_are_not_characters(book):
    chapter = await book.append(
        "林屿递来通缉令。",
        "画像看了三遍，终于认出了逃犯。",
        "捕快们扑向城门口。",
        "卫兵们冲向人群。",
        "忽然听到了钟声。",
        "季风扑向木门。",
        "秦月终于认出了林屿。",
        "宋平公开信任孙莉。",
        "宋平公开坐在树下。",
    )
    await book.work()
    for state in await panel_states(book, chapter):
        by_name = {p["name"]: p for p in state["people"]}
        assert set(by_name) == {"林屿", "季风", "秦月", "宋平", "孙莉"}
        assert "宋平公开坐在树下。" in [e["quote"] for e in by_name["宋平"]["evidence"]]
        assert not state["knowledge"]


async def test_legacy_names_are_rechecked_at_their_original_span_without_rewriting_profiles(book):
    chapter = await book.append("宋平公开怀疑孙莉。", "终于认出了逃犯。", "捕快们扑向城门口。")
    old = local_batch(chapter, uuid4())
    for item in old.records:
        if item["kind"] == "person" and item["name"] == "宋平":
            item["name"] = "宋平公开"
        if item["kind"] == "knowledge":
            item.update(name="宋平公开·怀疑", subject="宋平公开")
    for index, name in [(1, "终于"), (2, "捕快们扑")]:
        para = chapter["paragraphs"][index]
        old.records.append(
            {
                "kind": "person",
                "position": index,
                "name": name,
                "state": "appearance",
                "evidence": [anchor(chapter, para, 0, len(para["text"]))],
            }
        )
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    later = await book.append("宋平本名沈舟。", "宋平私下提防孙莉。")
    await book.work()
    prefix = await people(book, through=chapter["id"])
    assert {p["name"] for p in prefix} == {"宋平", "孙莉"}
    actors = {p["name"]: p for p in await people(book)}
    assert set(actors) == {"沈舟", "孙莉"} and actors["沈舟"]["aliases"] == ["宋平"]
    actor = actors["沈舟"]["id"]
    await apply(book, "person", "edit", id=actor, faction="渡船队")
    await apply(book, "person", "create", name="林枫", summary="幕后人")
    for state in await panel_states(book, chapter):
        assert next(p for p in state["people"] if p["id"] == actor)["faction"] == "渡船队"
        assert {r["person_id"] for r in state["knowledge"]} == {actor}
        assert {r["source"] for r in state["relations"]} == {actor}
    full = await book.get("/memory")
    assert {p["name"] for p in full["people"]} == {"沈舟", "孙莉", "林枫"}
    pages = [await book.get(suffix(full, page=page, size=1)) for page in (1, 2)]
    assert {p["name"] for part in pages for p in part["people"]} == {"沈舟", "孙莉", "林枫"}
    assert all({p["name"] for p in part["people"]} >= {"沈舟", "孙莉"} for part in pages)
    assert {p["name"] for p in await people(book, through=later["id"])} == {"沈舟", "孙莉"}


async def test_visibility_without_an_edge_keeps_one_subject_and_explicit_names(book):
    first = await book.append("周朗走进大堂。")
    chapter = await book.append(
        "周朗公开说要出发。",
        "周朗公开相信明日会下雨。",
        "周朗公开宣布休市。",
        "周朗暗中听到风声。",
        "周朗公开决定返航，叶真暗中执行。",
    )
    await book.work()
    for state in await panel_states(book, chapter):
        by_name = {p["name"]: p for p in state["people"]}
        assert set(by_name) == {"周朗", "叶真"}
        assert not state["relations"]
        assert {r["person_id"] for r in state["knowledge"]} == {by_name["周朗"]["id"]}
        assert "周朗公开宣布休市。" in [q["quote"] for q in by_name["周朗"]["evidence"]]
        [choice] = [e for e in state["events"] if e["kind"] == "choice"]
        assert (choice["decider"], choice["executor"]) == ("周朗", "叶真")
        assert set(choice["people"]) == {"周朗", "叶真"}
    assert {p["name"] for p in await people(book, through=first["id"])} == {"周朗"}
    await book.append("周朗公开本名陆久。")
    await book.work()
    current = {p["name"]: p for p in await people(book)}
    assert set(current) == {"周朗", "叶真", "陆久"}
    assert current["陆久"]["aliases"] == ["周朗公开"]
    assert {p["name"] for p in await people(book, through=chapter["id"])} == {"周朗", "叶真"}


@pytest.mark.parametrize("title", ["画像看了三遍，终于认出了逃犯", "遗书读了三遍，才懂父亲的用意"])
async def test_chapter_headings_do_not_contribute_body_actors(book, title):
    first = await book.append("林屿递来通缉令。")
    draft = await book.append("捕快们扑向城门口。")
    second = await book.save({**draft, "title": title}, "捕快们扑向城门口。")
    assert second["title"] == title
    await book.work()
    full, cold, warm = await panel_states(book, second)
    assert not cold["people"] and not warm["people"]
    [actor] = full["people"]
    assert actor["name"] == "林屿" and actor["evidence"][0]["chapter_id"] == first["id"]
    assert [p["name"] for p in await people(book, through=second["id"])] == ["林屿"]
