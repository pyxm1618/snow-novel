"""An action can place two people on stage without giving either a message."""

import pytest

from app.memory.local import extract

from .test_lookup import search
from .test_perspective import people


def appearances(line):
    chapter = {"id": "c", "version": 1, "paragraphs": [{"id": "p", "text": line}]}
    return [r["name"] for r in extract(chapter) if r["kind"] == "person"]


@pytest.mark.parametrize(
    "line",
    [
        "风起时，魏央就把陆珂拦在了茶楼外。",
        "魏央便将陆珂堵在巷尾。",
        "魏央把陆珂叫住。",
        "魏央将陆珂挡住。",
    ],
)
def test_named_target_is_a_separate_appearance(line):
    assert appearances(line) == ["魏央", "陆珂"]


@pytest.mark.parametrize(
    "line, target",
    [
        ("魏央把孩子叫住。", "孩子"),
        ("魏央把张医生叫住。", "张医生"),
        ("魏央把石块堵在井口。", "石块"),
        ("魏央把王叔叫住。", "王叔"),
        ("魏央说：“雨停了。魏央把陆珂拦住。没人回头。”", "陆珂"),
        ("魏央将大门堵住。", "大门"),
        ("魏央把马车拦在院外。", "马车"),
        ("魏央把小路堵住。", "小路"),
        ("魏央将周师傅叫住。", "周师傅"),
        ("魏央把林小姐挡在屋外。", "林小姐"),
        ("魏央将王大夫拦住。", "王大夫"),
        ("魏央把石桥堵住。", "石桥"),
        ("魏央把洪水挡在坡下。", "洪水"),
        ("魏央把西门堵住。", "西门"),
        ("魏央把有人拦住。", "有人"),
        ("如果魏央把陆珂拦住。", "陆珂"),
        ("魏央并没有将陆珂拦住。", "陆珂"),
        ("魏央想把陆珂拦住。", "陆珂"),
        ("魏央可能把陆珂叫住。", "陆珂"),
        ("据说魏央把陆珂拦住。", "陆珂"),
        ("有人把陆珂拦住。", "陆珂"),
        ("魏央把陆珂的车拦住。", "陆珂"),
        ("魏央把陆珂的伞留在走廊。", "陆珂"),
        ("魏央把陆珂的名片递过去。", "陆珂"),
        ("魏央把陆珂放在心上。", "陆珂"),
    ],
)
def test_an_object_title_or_hypothesis_does_not_introduce_the_target(line, target):
    assert not any(target in n for n in appearances(line))


async def test_first_meeting_is_searchable_before_a_later_name_or_reception(book):
    meeting = "雨丝落了下来，陈璇就把杜子文拦在了街角。"
    first = await book.append(meeting, "“账本在书柜。我早就知道了。”", "她看着杜子文。")
    await book.work()
    scope = {"through": first["id"]}
    before = await people(book, **scope)
    roles = {p["name"]: p for p in before}
    assert set(roles) == {"陈璇", "杜子文"}
    other = roles["杜子文"]
    detail = await book.get("/memory?through=" + first["id"])
    [e] = next(p["evidence"] for p in detail["people"] if p["id"] == other["id"])
    assert not any(row["person_id"] == other["id"] for row in detail["knowledge"])
    assert e["quote"] == meeting[e["start"] : e["end"]] == "陈璇就把杜子文拦在了街角。"
    assert e["paragraph_id"] == first["paragraphs"][0]["id"]
    assert not other["aliases"]
    for person in roles.values():
        result = await search(book, "账本", person_id=person["id"], **scope)
        assert not result["results"] and any("不能据此断言" in gap for gap in result["gaps"])
    cut = dict(scope, paragraph_id=e["paragraph_id"])
    assert not any(
        p["name"] == other["name"] for p in await people(book, **cut, offset=meeting.index("拦"))
    )
    assert {p["name"] for p in await people(book, **cut, offset=len(meeting))} == set(roles)
    await book.append("杜子文的乳名是冬冬。", "杜子文听见账本掉在地上。")
    await book.work()
    assert await people(book, **scope) == before
    assert not (await search(book, "冬冬", **scope))["results"]
    assert not (await search(book, "账本", person_id=other["id"], **scope))["results"]
    assert (await search(book, "账本", person_id=other["id"]))["results"]
    changed = await book.save(first, "陈璇把小门堵住。")
    await book.work()
    assert [p["name"] for p in await people(book, **scope)] == ["陈璇"]
    await book.save(changed, meeting)
    await book.work()
    assert {p["name"] for p in await people(book, **scope)} == set(roles)
