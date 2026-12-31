"""A correction must identify the actual occurrence, even in a compound sentence."""

import pytest
from test_bound_evidence import ACT, FACT, WHEN, claim
from test_boundaries import add_chapter
from test_dated_counterevidence import commercial_check
from test_revisions import edit
from test_worker import begin

CORRECTION = "上一章所写的钟远取出账簿是假的。"
DENIAL = "第9天黄昏，屋外静悄悄的，钟远并没有取出账簿，天还没黑。"


@pytest.mark.parametrize(
    "body,reply,expected",
    [
        ("钟远取出了账簿，风吹过屋顶。", CORRECTION, True),
        ("风停了，钟远取出了账簿。", CORRECTION, True),
        ("何莉收起钥匙，钟远取出了账簿，月亮升起。", CORRECTION, True),
        ("钟远取出了账簿，风停了。", "上一章所写的风停了是假的。", False),
        ("钟远取出了账簿，何莉收到钥匙。", "上一章所写的何莉收到钥匙是假的。", False),
        ("钟远取出了账簿，何莉递来一支笔。", CORRECTION + "上一句是假的。", False),
        ("钟远取出了账簿，钟远取出账簿。", CORRECTION, False),
        ("钟远取出了账簿。", DENIAL, True),
        ("钟远取出了账簿。", DENIAL.replace("第9天", "第10日"), False),
        ("钟远取出了账簿。", DENIAL.replace("并没有", "还没有"), False),
        ("钟远取出了账簿。", DENIAL.replace("屋外静悄悄的", "随后"), False),
        ("钟远取出了账簿。", DENIAL.replace("屋外静悄悄的", "次日"), False),
        ("钟远取出了账簿。", DENIAL.replace("钟远", "钟远的师兄"), False),
        ("钟远取出了账簿。", "假如" + DENIAL, False),
        ("钟远取出了账簿。", "何莉认为，" + DENIAL, False),
        ("钟远取出了账簿。", "何莉说：“" + DENIAL + "”", False),
        ("钟远取出了账簿。", DENIAL + "上一句有误。", False),
    ],
)
async def test_only_the_addressed_event_can_be_retracted(
    manuscript, provider, body, reply, expected
):
    line = WHEN + "，" + body
    current = await edit(manuscript, line)
    later = await add_chapter(current, "🌙入夜了。" + reply)
    claim(provider, [line])
    report = await begin(current, context="book")
    assert reply in str(commercial_check(provider)["sources"])
    valid, item = report["findings"]
    assert item["status"] == ("pending" if expected else "verified")
    assert valid["id"] in report["first_screen"]
    assert (item["id"] in report["first_screen"]) != expected
    assert [a["score"] for a in report["assessments"]] == [7, None if expected else 7]
    if expected:
        (counter,) = item["counter"]
        (para,) = later[2]["paragraphs"]
        assert counter["chapter_id"] == later[2]["id"]
        assert counter["paragraph_id"] == para["id"]
        assert counter["version"] == later[2]["version"]
        assert para["text"][counter["start"] : counter["end"]] == counter["quote"] == reply
    else:
        assert not item["counter"]


@pytest.mark.parametrize("resolved", [True, False])
async def test_same_dated_dispute_across_different_citations(manuscript, provider, resolved):
    lines = [ACT if resolved else "钟远翻着一沓单据。", "柜台上留着账簿。"]
    current = await edit(manuscript, *lines)
    claim(provider, lines, statement="动作承接前文的迟疑。")
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft" and "文学编辑。" in system:
            item = reply["candidates"][0]
            item.update(
                evidence=[{"ref": "p2", "quote": lines[1]}],
                premises=[FACT | {"time": "第9天黄昏", "positive": False}],
                judgment="这一处停顿和上文相呼应。",
            )
        return reply

    provider.answer = answer
    report = await begin(current)
    left, right = report["findings"]
    assert left["status"] == "pending"
    assert right["status"] == ("verified" if resolved else "pending")
    assert report["first_screen"] == ([right["id"]] if resolved else [])
    assert [a["score"] for a in report["assessments"]] == [None, 7 if resolved else None]


async def test_only_checker_visible_compound_sentence_can_supply_support(manuscript, provider):
    source = "第9天黄昏，守卫走远，钟远取出账簿，电灯灭了。"
    current = await edit(manuscript, "钟远推开木门。", source)
    claim(provider, ["钟远推开木门。"])
    report = await begin(current)
    item = report["findings"][1]
    assert item["status"] == "verified"
    assert item["checked_support"]["quote"] == source
    assert item["checked_support"]["paragraph_id"] == current[2]["paragraphs"][1]["id"]
