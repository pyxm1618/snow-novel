"""Match each name to its own action without promoting locations or particles."""

import pytest

from app.memory.actors import recheck_local_actor
from app.memory.local import names

from .test_dispatch import messages
from .test_lookup import search
from .test_perspective import people


@pytest.mark.parametrize(
    "modifier",
    [
        "却已经",
        "却早已",
        "却仍然",
        "转而",
        "于是",
        "随后",
        "却也",
        "却偏偏",
        "竟又",
        "连忙",
        "仍旧",
    ],
)
def test_modifier_is_neither_a_person_nor_part_of_the_name(modifier):
    action = modifier + "把手按在桌上。"
    assert not names("她没点头，" + action)
    for who in ("唐九", "陆子明", "欧阳长风", "老方", "阿霜"):
        assert names(who + action) == [who]


@pytest.mark.parametrize(
    ("line", "who", "state"),
    [
        ("随后唐九已经收到军令。", "唐九", "received"),
        ("转而徐岑准备收到军令。", "徐岑", "uncertain"),
        ("徐岑计划收到军令。", "徐岑", "uncertain"),
        ("徐岑却已经收到军令。", "徐岑", "received"),
        ("徐岑并没有收到军令。", "徐岑", "missed"),
        ("徐岑却早已看见灯火。", "徐岑", "witnessed"),
        ("曾经纬已经收到军令。", "曾经纬", "received"),
        ("杜若已经听见脚步声。", "杜若", "heard"),
    ],
)
def test_one_name_across_subject_and_knowledge(line, who, state):
    assert names(line) == [who]
    assert messages(line) == [(who, state)]


@pytest.mark.parametrize(
    "line",
    [
        "桥头站着一个人。",
        "城南码头坐着两位茶商。",
        "楼顶静静地站着一名哨兵。",
        "客栈门口又走出来几个孩子。",
        "石阶尽头站着三个人。",
        "庭院站着一个姑娘。",
        "大堂走进来一队护卫。",
        "山脚坐着一位老人。",
        "长廊站着几个行人。",
        "巷尾站着个陌生人。",
        "甲板站着两名水手。",
    ],
)
def test_location_requires_a_postposed_participant(line):
    assert not names(line)


@pytest.mark.parametrize(
    ("who", "action"),
    [
        ("小石头", "站着等他。"),
        ("赵岚", "站着一个人发呆。"),
        ("周南", "已经走了三步。"),
        ("白露", "站着对他说。"),
        ("唐九", "站着排队。"),
        ("江中", "一个人站着。"),
        ("柳巷", "坐了一整天。"),
        ("方头", "站着看船。"),
        ("桥头", "随后把纸条送出了。"),
    ],
)
def test_address_and_direction_are_not_name_blacklists(who, action):
    assert names(who + action) == [who]


@pytest.mark.parametrize(
    ("who", "action"),
    [
        ("林舟", "送出了一封家书"),
        ("钟衍", "把那两封家书寄出了"),
        ("欧阳长风", "将三封亲笔信送出"),
        ("杨临", "已经发出十封邀请信"),
        ("周一鸣", "转而把两封手书寄出了"),
        ("柳青萝", "随后寄出一封写给母亲的信"),
        ("苏棠", "寄出了一封报平安的家书"),
        ("韩书远", "送出了回函"),
        ("姜沅", "派人传了一道军令"),
        ("曾杨", "寄出一封告别信"),
        ("阿禾", "已经把那封邀请函寄出"),
        ("老方", "将一道命令送出"),
        ("杨思", "把请柬送出了"),
    ],
)
def test_dispatch_requires_a_communication_object(who, action):
    line = who + action + "，陈岚收到信，方贺读完了信。"
    assert messages(line) == [(who, "sent"), ("陈岚", "received"), ("方贺", "read")]


@pytest.mark.parametrize(
    "action",
    [
        "送出了两本书",
        "请他把一封邀请函寄出",
        "命令她把一道命令送出",
        "没有将邀请函送出",
        "计划把一封邀请函送出",
        "把一本家书选集送出",
        "发出一阵响声",
        "发出了信号弹",
        "送出一个信封",
        "送出信物",
        "寄出一封信的复印件",
        "把一件信物寄出",
        "派人去打听消息",
        "派人传送货物",
        "发出一声警报声",
        "送出了话筒",
        "计划把密信寄出",
        "否认把一封家信寄出了",
        "没有送出家书",
        "准备发出家书",
        "说自己寄出了家书",
        "把家书写好了",
        "已经收到家书",
        "读完了家书",
        "写信给母亲",
        "打算送出两封家书",
    ],
)
def test_not_a_dispatch(action):
    assert all(state != "sent" for _, state in messages("林珊" + action + "。"))


@pytest.mark.parametrize(
    ("label", "line", "expected"),
    [
        ("唐九已经", "唐九已经把灯熄了。", "唐九"),
        ("徐岑计划", "徐岑计划收到军令。", "徐岑"),
        ("却早", "她没点头，却早已把灯熄了。", None),
        ("随后", "随后把酒杯交给唐九。", None),
        ("桥头", "桥头走来一位客人。", None),
        ("唐九已经", "唐九已经本名林珊。", "唐九已经"),
    ],
)
def test_old_local_spans_are_rechecked_at_the_original_position(label, line, expected):
    row = {"source": "local", "kind": "person", "name": label, "evidence": [{"quote": line}]}
    checked = recheck_local_actor(row)
    assert (checked and checked["name"]) == expected
    assert row["name"] == label and recheck_local_actor(dict(row, source="model"))["name"] == label


async def test_location_alias_and_modifiers_through_each_reveal(book):
    first = await book.append(
        "桥头站着一个人。",
        "她没点头，却已经把指腹压在裂口上。",
        "转而把灯点上。",
        "随后把酒杯交给唐九。",
        "唐九已经把灯熄了。",
    )
    second = await book.append("唐九别名桥头。", "桥头听见了脚步声。", "唐九信任陈岚。")
    await book.work()
    [early] = await people(book, through=first["id"])
    assert early["name"] == "唐九" and not early["aliases"]
    assert (await search(book, "桥头", through=first["id"]))["results"]
    assert not (await search(book, "脚步声", through=first["id"]))["results"]
    visible = {p["name"]: p for p in await people(book, through=second["id"])}
    assert set(visible) == {"唐九", "陈岚"} and visible["唐九"]["aliases"] == ["桥头"]
    [heard] = (await search(book, "脚步声", person_id=visible["唐九"]["id"]))["results"]
    assert heard["summary"] == "桥头听见了脚步声"


@pytest.mark.parametrize(
    "action",
    [
        "希望寄出家书",
        "预计送出家书",
        "预定把两封家书送出",
        "想把家书寄出",
        "将送出家书",
        "或许寄出家书",
        "也许会把家书送出",
        "可能会把家书送出",
        "愿意把家书寄出",
        "否认曾把家书送出",
    ],
)
def test_wishes_and_plans_are_not_delivery(action):
    assert names("唐九" + action + "。") == ["唐九"]
    assert messages("唐九" + action + "。") == [("唐九", "uncertain")]


def test_transitions_do_not_supply_a_subject_or_move_a_denial_to_another_clause():
    assert not messages("老虎发出警报。")
    assert not messages("随后把家书送出。")
    assert not messages("转而寄出两封家书。")
    assert messages("徐岑转而准备送出家书，孟星随后把两封家书送出了。") == [
        ("徐岑", "uncertain"),
        ("孟星", "sent"),
    ]
    assert messages("唐九否认把一封家信寄出了，孟星随后把两封家书送出了。") == [
        ("唐九", "uncertain"),
        ("孟星", "sent"),
    ]
    assert messages("唐九计划送出家书，后来唐九已经送出了家书。") == [
        ("唐九", "uncertain"),
        ("唐九", "sent"),
    ]
    assert messages("徐岑送出家书随后孟星收到军令。") == [("徐岑", "sent"), ("孟星", "received")]
    assert messages("唐九却已经收到军令，而徐岑准备收到军令。") == [
        ("唐九", "received"),
        ("徐岑", "uncertain"),
    ]
    assert all(state != "sent" for _, state in messages("“唐九送出家书。”"))
    assert all(state != "sent" for _, state in messages("如果唐九送出家书呢？"))


@pytest.mark.parametrize("route", ["daily", "import"])
async def test_author_and_role_have_different_evidence_for_one_letter(book, offline, route):
    from tests.test_transfer import start

    line = "第二天，白静随后寄出了两封家书。"
    later = "第三天，宋鸣收到家书。"
    last = "第四天，宋鸣读到家书中的口令。"
    if route == "daily":
        chapter = await book.append(line, later, last)
    else:
        raw = f"第一章 送信\n{line}\n{later}\n{last}".encode()
        url, _ = await start(book.client, book.path, raw)
        (await book.client.put(url + "/chunks/0", content=raw)).raise_for_status()
        result = await book.client.post(url + "/publish", json={"catalog_version": 0})
        assert result.status_code == 200 and result.json()["chapter_count"] == 1
        assert (await book.client.get(url + "/original")).content == raw
        chapter = await book.get("/chapters/" + (await book.get())["chapters"][0]["id"])
    await book.work()
    full = await book.get("/memory")
    assert [m["state"] for m in full["knowledge"]] == ["sent", "received", "read"]
    ids = {p["name"]: p["id"] for p in full["people"]}
    assert set(ids) == {"白静", "宋鸣"}
    sent = full["knowledge"][0]
    [e] = sent["evidence"]
    para = next(p for p in chapter["paragraphs"] if p["text"] == line)
    assert e["paragraph_id"] == para["id"] and e["version"] == chapter["version"]
    assert e["chapter_id"] == chapter["id"] and sent["person_id"] == ids["白静"]
    assert line[e["start"] : e["end"]] == e["quote"] == "白静随后寄出了两封家书"
    cut = {"through": chapter["id"], "paragraph_id": para["id"], "offset": len(line)}
    assert not (await search(book, "家书", **dict(cut, offset=line.index("寄"))))["results"]
    assert {p["name"] for p in await people(book, **cut)} == {"白静"}
    assert (await search(book, "家书", **cut))["results"]
    for scope in [dict(cut, person_id=ids["白静"]), {"story_order": 4, "person_id": ids["宋鸣"]}]:
        assert not (await search(book, "家书", **scope))["results"]
        refused = await book.post("ask", question="家书", allow_model=True, **scope)
        assert refused.status_code == 404 and not offline.inputs
    [hit] = (await search(book, "家书", person_id=ids["宋鸣"]))["results"]
    assert hit["state"] == "read" and "白静" not in str(hit)
    offline.response = {
        "answer": "白静寄出了两封家书。",
        "evidence": [{"ref": "p1", "quote": e["quote"]}],
        "counter": [],
        "gaps": [],
    }
    job = await book.post("ask", question="家书", allow_model=True, **cut)
    assert job.status_code == 202
    await book.work("memory.ask")
    answer = await book.get("/memory/ask/" + job.json()["job_id"])
    [payload] = offline.inputs
    assert answer["answer"] == offline.response["answer"]
    assert line in str(payload) and "宋鸣" not in str(payload) and "口令" not in str(answer)
