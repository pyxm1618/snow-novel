"""The reviewer accepts everything. Require one actual witness per literal assertion."""

import pytest
from test_adjudication import route_for
from test_dated_counterevidence import commercial_check, install
from test_revisions import edit
from test_worker import begin

WHEN = "第九日傍晚"
ACT = WHEN + "，钟远取出了账簿。"
FACT = {
    "subject": "钟远",
    "predicate": "取出",
    "object": "账簿",
    "time": WHEN,
    "positive": True,
    "channel": "objective",
    "source": 0,
}


def claim(provider, lines, *, facts=None, statement=ACT):
    refs = [{"ref": f"p{i}", "quote": line} for i, line in enumerate(lines, 1)]
    install(provider, refs[0], positive=True, time=WHEN, judgment=statement)
    original = provider.answer

    def answer(name, payload, system):
        if name == "ProbeList":
            return {
                "queries": [
                    {"terms": ["钟远", "取出", "账簿", "上一章"], "question": "查清取出账簿的时间"}
                ]
            }
        reply = original(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system:
            reply["candidates"][0].update(premises=facts or [FACT], evidence=refs)
        return reply

    provider.answer = answer


@pytest.mark.parametrize(
    "body,expected",
    [
        ("钟远在门边，何莉取出账簿。", False),
        ("钟远取出手帕，何莉取出账簿。", False),
        ("何莉取出账簿，钟远取出手帕。", False),
        ("钟远取出手帕。何莉取出了账簿。", False),
        ("钟远的堂兄钟青取出账簿。", False),
        ("钟远明取出账簿。", False),
        ("何莉替钟远取出账簿。", False),
        ("钟远打开了抽屉。", False),
        ("钟远取出账簿复印件。", False),
        ("何莉取出手帕，钟远取出账簿。", True),
        ("钟远取出账簿，何莉取出手帕。", True),
        ("钟远取出手帕，钟远又取出了账簿。", True),
        ("钟远的堂兄钟青离开，钟远取出账簿。", True),
        ("钟远取出手帕，又取出账簿。", True),
    ],
)
async def test_actor_and_object_belong_to_one_clause(manuscript, provider, body, expected):
    line = WHEN + "，" + body
    claim(provider, [line])
    current = await edit(manuscript, line)
    report = await begin(current)
    valid, item = report["findings"]
    assert [r["text"] for r in commercial_check(provider)["core"]] == [line]
    assert item["evidence"][0]["quote"] == line and not item["counter"]
    assert valid["status"] == "verified" and valid["id"] in report["first_screen"]
    assert item["status"] == ("verified" if expected else "pending")
    assert (item["id"] in report["first_screen"]) == expected
    assert [a["score"] for a in report["assessments"]] == [7, 7 if expected else None]
    trace = (await current[0].get(route_for(current, report) + "/trace")).raise_for_status().json()
    assert len(trace["calls"]) == len(provider.calls)
    assert trace["reports"][0]["findings"] == report["findings"]


@pytest.mark.parametrize("valid", [False, True])
async def test_second_premise_needs_its_own_source(manuscript, provider, valid):
    lines = [ACT, "第九日傍晚，何莉归还印章。" if valid else "第九日傍晚，何莉推开窗户。"]
    second = FACT | {"subject": "何莉", "predicate": "归还", "object": "印章", "source": 1}
    claim(provider, lines, facts=[FACT, second], statement=ACT + "何莉归还印章。")
    report = await begin(await edit(manuscript, *lines))
    item = report["findings"][1]
    assert [r["quote"] for r in item["evidence"]] == lines
    assert item["status"] == ("verified" if valid else "pending")
    assert [a["score"] for a in report["assessments"]] == [7, 7 if valid else None]


async def test_multiple_unrelated_sources_never_pool_action_parts(manuscript, provider):
    lines = ["第九日傍晚，钟远没有开口。", "何莉取出钥匙。", "账簿还在桌上。"]
    claim(provider, lines)
    report = await begin(await edit(manuscript, *lines))
    valid, item = report["findings"]
    assert item["status"] == "pending" and not item["counter"]
    assert report["first_screen"] == [valid["id"]]
    assert [a["score"] for a in report["assessments"]] == [7, None]


@pytest.mark.parametrize(
    "identity,name,expected",
    [
        ("钟远又名东平。", "东平", True),
        ("钟远与钟青是不同的两个人。", "钟青", False),
        ("钟远和阿远是不同的两个人。", "阿远", False),
        ("钟远又名东平。何莉也叫东平。", "东平", False),
        ("钟远又名东平。两位东平只是同名，并非同一人。", "东平", False),
        ("有人以为钟远又名东平。", "东平", False),
        ("“钟远又名东平。”", "东平", False),
        ("钟远又名东平。上一句有误。", "东平", False),
        ("钟远与钟青是不同的两个人。", "钟远", True),
    ],
)
async def test_only_an_unambiguous_visible_declaration_can_supply_a_new_name(
    manuscript, provider, identity, name, expected
):
    line = f"{WHEN}，{name}取出了账簿。"
    claim(provider, [identity, line], facts=[FACT | {"source": 1}])
    report = await begin(await edit(manuscript, identity, line))
    assert [row["text"] for row in commercial_check(provider)["core"]] == [identity, line]
    item = report["findings"][1]
    assert item["status"] == ("verified" if expected else "pending")
    assert not item["counter"] and "checked_support" not in item
    assert [a["score"] for a in report["assessments"]] == [7, 7 if expected else None]
