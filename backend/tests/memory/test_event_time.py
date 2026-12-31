"""A date modifies one action. Its spelling must never change the evidence coordinates."""

import pytest

from .conftest import op
from .test_linked_claims import replay
from .test_lookup import search
from .test_perspective import people


@pytest.mark.parametrize(
    "stamp,number",
    [
        ("第五天早晨", 5),
        ("第５日", 5),
        ("第十二日午后", 12),
        ("第二百零三天", 203),
        ("二月初三申时", None),
        ("2024年8月13日黄昏", None),
    ],
)
@pytest.mark.parametrize(
    "action,state",
    [
        ("听到号角", "heard"),
        ("读到手札", "read"),
        ("收到回信", "received"),
        ("没有看到白鹭", "missed"),
    ],
)
def test_event_date_does_not_change_the_holder_or_action(stamp, number, action, state):
    for line in (f"{stamp}，江由", f"江由在{stamp}", f"江由于{stamp}", f"江由{stamp}"):
        original = line + action
        [row] = replay(original + "。", "")
        assert (row["subject"], row["state"]) == ("江由", state)
        assert (row["story_time"], row.get("story_order")) == (stamp, number)
        e = row["evidence"][0]
        assert original[e["start"] : e["end"]] == e["quote"]
        [changed] = replay(original + "。", f"上一章所写的江由于{stamp}{action}是假的。")
        assert changed["state"] == "uncertain" and changed["counter"]


@pytest.mark.parametrize("verb", ["计划", "打算", "否认", "可能", "将会"])
def test_uncertain_action_with_a_date_is_not_a_reception(verb):
    records = replay(f"方淼{verb}在第六天看见信号。", "")
    assert records and all(r["state"] == "uncertain" for r in records)
    assert {r["subject"] for r in records} == {"方淼"}


def test_only_personal_event_date_matches_a_target_and_not_the_contents():
    records = replay(
        "第十日，方淼第六日早晨听到号角，周列读到手札。江由听到第七天出发的通知。",
        "上一章写的方淼第十天听到号角是假的。",
    )
    assert [(r["subject"], r.get("story_order"), r["state"]) for r in records] == [
        ("方淼", 6, "heard"),
        ("周列", 10, "read"),
        ("江由", None, "heard"),
    ]


async def test_reception_denial_date_and_restore_respect_role_scope(book, offline):
    first = await book.append("方淼在第六天早晨听到号角，江由第八日晚上知道口令。")
    last = await book.append("第九日，上一章所写的方淼于第6日清晨听到号角是假的。")
    await book.work()
    [actor] = await people(book, story_order=7)
    assert actor["name"] == "方淼"
    role = {"person_id": actor["id"]}
    assert await people(book, story_order=6) == []
    for scope in ({"story_order": 9}, {"through": first["id"]}):
        hits = await search(book, "号角", **scope, **role)
        assert hits["total"] == 1 and "口令" not in str(hits)
    assert not (await search(book, "号角", story_order=10, **role))["results"]
    assert (await book.post("ask", question="号角", allow_model=True, **role)).status_code == 404
    assert not offline.inputs
    changed = await book.save(last, "第九日，上一章所写的方淼于第6日傍晚听到号角是假的。")
    await book.work()
    assert (await search(book, "号角", story_order=10, **role))["total"] == 1
    restored = await book.client.post(
        book.path + "/chapters/" + last["id"] + "/restore",
        json=op(base_version=changed["version"], version=last["version"]),
    )
    assert restored.status_code == 200
    await book.work()
    assert not (await search(book, "号角", story_order=10, **role))["results"]


def test_later_standalone_date_updates_the_following_reception_only():
    rows = replay(
        "第六日，林鹭看见流星，第三天清晨，曾静听到钟声。",
        "上一章写的曾静于第3日清晨听到钟声是假的。",
    )
    assert [(r["subject"], r.get("story_order"), r["state"]) for r in rows] == [
        ("林鹭", 6, "witnessed"),
        ("曾静", 3, "uncertain"),
    ]


def test_intent_is_not_taken_from_the_actors_name():
    [wish, plan, seen] = replay(
        "曾静第三日清晨想听到钟声。曾静想在第四日看见落日。高想第三日清晨看见落日。", ""
    )
    assert wish["state"] == plan["state"] == "uncertain"
    assert plan["subject"] == "曾静"
    assert seen["state"] == "witnessed" and seen["subject"] == "高想"


@pytest.mark.parametrize("pause", ["，", ", "])
@pytest.mark.parametrize(
    "action,state", [("听见鼓声", "heard"), ("接到通知", "received"), ("没有接到通知", "missed")]
)
def test_only_a_pause_between_the_personal_date_and_predicate_is_transparent(pause, action, state):
    statement = f"顾敏在第三天早晨{pause}{action}"
    [row] = replay(statement + "。", "")
    assert (row["subject"], row["story_order"], row["state"]) == ("顾敏", 3, state)
    assert row["evidence"][0]["quote"] == statement
    [referenced] = replay("第3日清晨，顾敏" + action + "。", f"上一章所说的{statement}是假的。")
    assert referenced["state"] == "uncertain" and referenced["counter"]
    [changed] = replay(statement + "。", f"上一章写的第三日早晨顾敏{action}是假的。")
    assert changed["state"] == "uncertain" and changed["counter"]


@pytest.mark.parametrize(
    "claim", ["计划听见鼓声", "打算接到通知", "声称听见鼓声", "否认接到通知", "可能接到通知"]
)
def test_a_pause_does_not_drop_a_qualifier(claim):
    rows = replay("顾敏第三日早晨，" + claim + "。", "")
    assert rows and all(r["state"] not in {"heard", "received"} for r in rows)


async def test_pause_does_not_override_a_new_subject_or_grant_access_to_a_notice(book, offline):
    first = await book.append("顾敏第三日清晨，听见鼓声，季沐听到口令。")
    await book.append(
        "顾敏第四日清晨，季沐听到暗号。", "顾敏第五日清晨，接到通知。通知写道：守卫已撤离。"
    )
    await book.work()
    state = await book.get("/memory")
    people_by_name = {p["name"]: p["id"] for p in state["people"]}
    role = {"person_id": people_by_name["顾敏"]}
    rows = [r for r in state["knowledge"] if r["person_id"] == role["person_id"]]
    assert [(r["story_order"], r["state"]) for r in rows] == [(3, "heard"), (5, "received")]
    early = await search(book, "鼓声", story_order=4, **role)
    assert [r["summary"] for r in early["results"]] == ["顾敏第三日清晨，听见鼓声"]
    other = await search(book, "暗号", person_id=people_by_name["季沐"])
    assert any("暗号" in r["summary"] for r in other["results"])
    offline.response = {
        "answer": "顾敏听见鼓声。",
        "evidence": [{"ref": "p1", "quote": "鼓声"}],
        "counter": [],
        "gaps": [],
    }
    job = await book.post("ask", allow_model=True, question="听见什么", **role)
    assert job.status_code == 202
    await book.work("memory.ask")
    assert [s["text"] for s in offline.inputs[0]["sources"]] == ["顾敏第三日清晨，听见鼓声"]
    response = await book.get("/memory/ask/" + job.json()["job_id"])
    assert response["results"][0]["evidence"][0]["chapter_id"] == first["id"]


@pytest.mark.parametrize(
    "when",
    [
        "三月初四一早",
        "初一一早",
        "九月十一早晨",
        "九月二十一早晨",
        "九月二十一日",
        "九月二十一早上",
        "四月初一早晨",
        "三月初四辰时",
        "第五天一早",
    ],
)
def test_day_number_ends_before_the_morning_period(when):
    letter = "杜月收到一封假信。信里写着：药材藏在南山。"
    reply = "她深信信中的话。立即赶往南山。"
    for line in (when + "，" + letter, letter.replace("杜月", "杜月在" + when)):
        receipt, belief = replay(line + "\n" + reply, "")
        assert receipt["state"] == "received"
        assert belief["state"] == "uncertain" and belief["channel"] == "疑似误信"
        assert receipt["story_time"] == belief["story_time"] == when
        assert belief["evidence"][1]["quote"] == "药材藏在南山"
        for item in (receipt, belief):
            e = item["evidence"][0]
            assert line[e["start"] : e["end"]] == e["quote"]


async def test_calendar_receipt_without_a_reaction_does_not_reveal_the_letter(book, offline):
    await book.append("九月初六一早，陆湛收到一封假信。信里写着：药材藏在南山。")
    await book.work()
    [receipt] = (await book.get("/memory"))["knowledge"]
    assert receipt["state"] == "received" and receipt["story_time"] == "九月初六一早"
    assert receipt.get("story_order") is None
    role = {"person_id": receipt["person_id"]}
    assert not (await search(book, "药材", **role))["results"]
    assert (await book.post("ask", allow_model=True, question="药材", **role)).status_code == 404
    assert not offline.inputs
