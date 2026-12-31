"""A reply alone is not an identity, and a reveal is not retroactive evidence."""

from uuid import uuid4

import pytest

from app.memory.local import extract

from .test_changes import apply
from .test_lookup import search
from .test_perspective import people


def local_observations(line):
    paragraph = {"id": str(uuid4()), "text": line}
    return list(extract({"id": str(uuid4()), "version": 1, "paragraphs": [paragraph]}))


@pytest.mark.parametrize(
    "line",
    [
        "巷外有人唤“阿葵”。温月应了一声。",
        "院里有人喊“阿葵”。旁人应了一声。这是她的乳名。",
        "有人喊“阿葵”。温月替她应了一声。这是她的乳名。",
        "有人喊“阿葵”。另一个人回了一声。这是她的乳名。",
        "有人喊“阿葵”。那少年应了一声。这是他的乳名。",
        "有人喊“阿葵”。温月抢着应了一声。这是她的乳名。",
        "有人喊“阿葵”。温月应了一声，替阿婆喊来兰英。这是她的乳名。",
        "有人喊“阿葵”。温月应了一声。这是她的乳名。上一句只是猜测。",
        "温月的乳名是个谜。",
        "温月的乳名是阿葵吧。",
        "温月说小名是阿葵。",
        "有人喊“阿葵”。温月代答了一声。这是她的乳名。",
        "有人喊“阿葵”。温月和桑玉应了一声。这是她的乳名。",
        "有人喊“阿葵”。温月回了一声，桑玉也应了一声。这是她的乳名。",
        "有人喊“阿葵”。温月回了一声。也许这是她的小名。",
        "传闻有人喊“阿葵”。温月回了一声。她从小就叫这个乳名。",
        "有人喊“阿葵”。温月回了一声。她从小就叫这个乳名吗？",
        "有人喊“阿葵”。温月回了一声。她从小就叫这个乳名的主人姐姐。",
        "温月自称小名阿葵。",
        "据说，温月的乳名是阿葵。",
        "温月冒用小名阿葵。",
        "温月的乳名尚未公开。",
        "温月的乳名不是阿葵。",
        "温月说：“桑玉的小名是阿葵。”",
        "温月猜，桑玉的乳名是阿葵。",
        "温月低声说：“这一段是杜撰的。桑玉的乳名是阿葵。别当真。”",
    ],
)
def test_weak_or_contested_nicknames_are_not_merged(line):
    assert not any(
        r["kind"] == "alias" and r["state"] == "explicit" for r in local_observations(line)
    )


@pytest.mark.parametrize(
    "line",
    [
        "温月的乳名是阿葵。",
        "天井里有人唤“阿葵”。温月回了一声，替邻居挂好春联。她从小就叫这个乳名。",
        "温月小名叫阿葵。",
        "祖母唤了一声「阿葵」。温月答应了一声。这正是她的小名。",
        "窗外有人叫“阿葵”，温月应了一声。她自小就叫这个乳名。",
    ],
)
def test_childhood_name_has_its_entire_basis_in_the_quote(line):
    rows = local_observations(line)
    [link] = [r for r in rows if r["kind"] == "alias"]
    assert (link["name"], link["target"], link["state"]) == ("温月", "阿葵", "explicit")
    assert link["evidence"][0]["quote"] == line
    assert {r["name"] for r in rows if r["kind"] == "person"} <= {"温月"}


async def test_reveal_search_both_ways_and_replay_after_changes(book):
    first = await book.append("林夏就把花篮挂了起来。", "提起阿菊。")
    call = "院外有人唤“阿菊”。林夏应了一声，转身收好雨伞。"
    line = call + "这是她的小名。"
    reveal = await book.append(line, "名单里另有一位林下，是邻村的工匠。")
    await book.work()
    cards = {p["name"]: p for p in (await book.get("/memory"))["people"]}
    assert set(cards) == {"林夏", "林下"}
    assert cards["林夏"]["aliases"] == ["阿菊"] and not cards["林下"]["aliases"]
    assert any(e["quote"] == line for e in cards["林夏"]["evidence"])
    scope = {
        "through": reveal["id"],
        "paragraph_id": reveal["paragraphs"][0]["id"],
        "offset": len(call),
    }
    initial = await people(book, **scope)
    assert all(not p["aliases"] for p in initial)
    assert (await search(book, "阿菊", through=first["id"]))["total"] == 1
    assert (await search(book, "阿菊", **scope))["total"] == 2
    for q, other in (("阿菊", "林夏"), ("林夏", "阿菊")):
        found = await search(book, q)
        assert found["total"] == 3
        assert "林下" not in str(found["results"])
        [hit] = [r for r in found["results"] if r["chapter_id"] == reveal["id"]]
        assert [e["quote"] for e in hit["evidence"]] == [q, other]
        for anchor in hit["evidence"]:
            assert line[anchor["start"] : anchor["end"]] == anchor["quote"]
    assert (await search(book, "林下"))["total"] == 1
    alias_id = cards["林夏"]["merged_from"][0]["id"]
    await apply(book, "person", "split", id=cards["林夏"]["id"], ids=[alias_id])
    assert (await search(book, "阿菊"))["total"] == 2
    await apply(book, "person", "merge", id=cards["林夏"]["id"], ids=[alias_id])
    assert (await search(book, "阿菊"))["total"] == 3
    assert await people(book, **scope) == initial
    removed = await book.save(reveal, call)
    await book.work()
    assert (await search(book, "阿菊", through=removed["id"]))["total"] == 2
    restored = await book.save(removed, "雨停了。" + line)
    await book.work()
    found = await search(book, "阿菊", through=restored["id"])
    assert found["total"] == 3
    [current] = [r for r in found["results"] if r["chapter_id"] == restored["id"]]
    assert current["evidence"][0]["start"] == ("雨停了。" + line).index("阿菊")
    assert all(e["version"] == restored["version"] for e in current["evidence"])


async def test_retraction_or_two_bearers_do_not_pool_evidence(book):
    line = "罗星的小名是圆圆。"
    first = await book.append(line + "上句话是谎言。", "罗星看见了木桥。")
    await book.work()
    assert (await search(book, "圆圆"))["total"] == 1
    await book.save(first, line, "罗星看见了木桥。")
    await book.append("丁蓝的乳名是圆圆。", "丁蓝听到虫鸣。")
    await book.work()
    cards = {p["name"]: p for p in await people(book)}
    assert cards["圆圆"]["ambiguous"]
    assert (await search(book, "圆圆"))["total"] == 2
    assert all(len(hit["evidence"]) == 1 for hit in (await search(book, "圆圆"))["results"])


async def test_weak_verb_prefixes_are_not_additional_people(book):
    await book.append(
        "昨天你就听过这首曲子。",
        "明早我去拿书。",
        "楼上有人喊了一声。",
        "伙计走后，专门把桌面擦亮。",
        "云岚就把毯子铺开，举手指向院落。",
        "落叶让秋风吹走了。",
        "隔着墙问起近况，缓缓推开窗。",
        "只剩两把木椅。",
    )
    await book.work()
    state = await book.get("/memory")
    assert [p["name"] for p in state["people"]] == ["云岚"]
    assert not state["knowledge"]


@pytest.mark.parametrize("continuous", [True, False])
async def test_unindexed_intervening_save_respects_bound_alias_paragraph(book, continuous):
    reveal = "外面有人唤“云儿”。宁霜应了一声。这是她的乳名。"
    original = await book.append(reveal)
    await book.work()
    [person] = (await book.get("/memory"))["people"]
    await apply(book, "person", "split", id=person["id"], ids=[person["merged_from"][0]["id"]])
    # Same words elsewhere in the intervening edition are not continuity.
    middle = await book.save(original, "下雪了。" + reveal if continuous else "下雪了。", reveal)
    await book.save(middle, "黄昏了。" + reveal)
    await book.work()
    state = await book.get("/memory")
    history = await book.get("/memory/history")
    if continuous:
        assert {p["name"] for p in state["people"]} == {"宁霜", "云儿"}
        assert not history["inactive"]
    else:
        assert [p["aliases"] for p in state["people"]] == [["云儿"]]
        assert not history["active"]


async def test_nickname_qualification_is_local_to_its_own_followup(book):
    first = await book.append("任早的小名叫花儿。", "上句话只是一种猜测。")
    await book.work()
    assert not any(p["aliases"] for p in await people(book))
    assert (
        await people(
            book,
            through=first["id"],
            paragraph_id=first["paragraphs"][0]["id"],
            offset=len(first["paragraphs"][0]["text"]),
        )
    )[0]["aliases"] == ["花儿"]
    await book.save(first, "任早的小名叫花儿。", "有人猜测今晚有雨。")
    await book.work()
    assert [p["aliases"] for p in await people(book) if p["name"] == "任早"] == [["花儿"]]
