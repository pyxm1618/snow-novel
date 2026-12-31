"""A delivered message, a suspicion and a speaker's public words have different readers."""

from uuid import uuid4

import pytest

from app.memory.local import extract

from .test_lookup import search
from .test_perspective import people


def local(*lines):
    chapter = {
        "id": str(uuid4()),
        "version": 1,
        "paragraphs": [{"id": str(uuid4()), "text": line} for line in lines],
    }
    return [item for item in extract(chapter) if item["kind"] == "knowledge"]


async def test_only_the_spoken_words_cross_to_the_listener_and_offline_question(book, offline):
    initial = await book.append("江霜站在岸边。", "云岚站在岸边。")
    words = "灯就在那座塔里。日出前把火熄了。"
    statement = f"明晓伸手指向山腰，“{words}”"
    heard = "江霜听得清清楚楚。"
    meeting = await book.append(statement, heard + "此时真正的灯已经运走。")
    await book.work()
    actor = {p["name"]: p["id"] for p in await people(book)}
    state = await book.get("/memory")
    [receipt] = [r for r in state["knowledge"] if r["state"] == "heard"]
    assert receipt["person_id"] == actor["江霜"]
    assert [e["quote"] for e in receipt["evidence"]] == [heard, words, statement]
    assert "明晓" in receipt["summary"]
    assert not (await search(book, "什么灯", person_id=actor["云岚"]))["results"]
    scope = {"person_id": actor["江霜"]}
    assert not (await search(book, "什么灯", through=initial["id"], **scope))["results"]
    cut = {"through": meeting["id"], "paragraph_id": meeting["paragraphs"][1]["id"]}
    assert not (await search(book, "灯", **scope, **cut, offset=3))["results"]
    early = await search(book, "灯", **scope, **cut, offset=len(heard))
    [hit] = early["results"]
    assert hit["summary"] == words and hit["state"] == "heard"
    [anchor] = hit["evidence"]
    assert anchor["paragraph_id"] == meeting["paragraphs"][0]["id"]
    assert statement[anchor["start"] : anchor["end"]] == words and not anchor["context"]
    await book.append("云岚独自走进山谷，带走了灯。")
    await book.work()
    assert (await search(book, "灯", **scope))["results"] == [hit]
    queued = await book.post("ask", question="她听到了什么？", allow_model=True, **scope)
    assert queued.status_code == 202
    offline.response = {
        "answer": "听到了熄灯的嘱咐。",
        "evidence": [{"ref": "p1", "quote": words}],
        "counter": [],
        "gaps": [],
    }
    await book.work("memory.ask")
    [sent] = offline.inputs[-1]["sources"]
    assert sent["text"] == words and sent["state"] == "heard"
    assert not any(word in str(offline.inputs) for word in ("山腰", "运走", "山谷", "云岚"))
    for revised in (heard + "这句话是谎言。", "江霜没听清。", heard):
        meeting = await book.save(meeting, statement, revised)
        await book.work()
        hits = (await search(book, "灯", **scope))["results"]
        assert [h["summary"] for h in hits] == ([words] if revised == heard else [])
        assert all(h["evidence"][0]["version"] == meeting["version"] for h in hits)


LETTER = "第四天，丁泉收到一封假信。信中写道：灵药藏在南宫。"
REACTION = "他从未怀疑过祖父的字迹。于是赶往南宫。"


async def test_receiving_a_letter_is_not_reading_it_or_knowing_its_origin(book):
    earlier = await book.append("第一天，丁泉站在走廊里。")
    chapter = await book.append(LETTER, REACTION)
    await book.work()
    key = next(p["id"] for p in await people(book) if p["name"] == "丁泉")
    state = await book.get("/memory")
    rows = [r for r in state["knowledge"] if r["person_id"] == key]
    assert {r["state"] for r in rows} == {"received", "uncertain"}
    [candidate] = [r for r in rows if r["state"] == "uncertain"]
    assert "疑似误信" in candidate["title"] and "伪造" in candidate["reason"]
    assert [e["quote"] for e in candidate["evidence"]] == [LETTER[4:], "灵药藏在南宫", REACTION]
    assert not any(r.get("modality") == "fact" and "灵药" in r["title"] for r in state["world"])
    scope = {"person_id": key}
    assert not (await search(book, "灵药", through=earlier["id"], **scope))["results"]
    assert not (await search(book, "灵药", **scope, story_order=4))["results"]
    cut = {"through": chapter["id"], "paragraph_id": chapter["paragraphs"][1]["id"]}
    assert not (await search(book, "灵药", **scope, **cut, offset=REACTION.index("于是")))[
        "results"
    ]
    hits = await search(book, "灵药", **scope, story_order=5)
    [hit] = hits["results"]
    assert hit["summary"] == "灵药藏在南宫" and hit["state"] == "uncertain"
    assert "可能采信" in hit["channel"]
    assert all(word not in str(hits) for word in ("假信", "祖父", "误信", "伪造"))
    revised = await book.save(chapter, LETTER, "他一直怀疑这封信。于是赶往南宫。")
    await book.work()
    assert not (await search(book, "灵药", **scope))["results"]
    await book.save(revised, LETTER, REACTION)
    await book.work()
    assert (await search(book, "灵药", **scope))["results"][0]["summary"] == hit["summary"]


async def test_retrospective_does_not_grant_knowledge_to_the_speaker_or_a_bystander(book):
    first = await book.append(
        "清晨，林卓把陆宁拦住。", "“令牌在荒村。前晚我已知道了。”", "他望着陆宁。"
    )
    await book.work()
    initial = await book.get("/memory?through=" + first["id"])
    [claim] = initial["knowledge"]
    assert claim["state"] == "claim" and claim["modality"] == "uncertain"
    assert claim["title"].startswith("林卓") and len(claim["evidence"]) == 3
    later = await book.append(
        "林卓那句其实是猜的。村里没找到人，他便选了一处地方，准备试探她一下。",
        "陆宁摇头。",
        "“我不知道令牌的下落。”她决意保守这个秘密。",
    )
    await book.work()
    assert (await book.get("/memory?through=" + first["id"]))["knowledge"] == initial["knowledge"]
    state = await book.get("/memory")
    rows = [r for r in state["knowledge"] if r["chapter_id"] == later["id"]]
    assert {r["channel"] for r in rows} == {"回述猜测", "试探意图", "否认与隐瞒"}
    scope = {"person_id": claim["person_id"]}
    assert not (await search(book, "令牌", through=first["id"], **scope))["results"]
    [guess] = (await search(book, "令牌", **scope))["results"]
    assert guess["state"] == "guess" and guess["summary"] == "林卓那句其实是猜的。"


@pytest.mark.parametrize(
    "line",
    [
        "她听得分明。",
        "若是梅笙听得清楚。",
        "梅笙可能听得清楚。",
        "梅笙听得清楚吗？",
        "梅笙没听见。",
        "梅笙站在旁边。",
        "据说梅笙听得分明。",
        "梅笙听得分明。这话是假的。",
        "梅笙听得分明。这只是传言。",
        "梅笙和韩秋听得分明。",
        "次日梅笙听得分明。",
        "梅笙听得清楚。其实她只听见最后一句。",
        "梅笙听得清楚。但梅笙听错了。",
        "“梅笙听得清楚。”",
    ],
)
def test_missing_or_unverified_recipients_do_not_inherit_speech(line):
    assert not any(r.get("delivery") for r in local("沈昭说：“宝箱在库房。”", line))


@pytest.mark.parametrize(
    "line",
    [
        "假如沈昭说：“书信在门后。”",
        "有人错传，沈昭说：“书信在门后。”",
        "“沈昭说：‘书信在门后。’”",
        "沈昭说：“书信在门后。",
        "他指向书架，“书信在门后。”",
        "沈昭想象着说：“书信在门后。”",
    ],
)
def test_uncertain_speaker_or_nested_message_is_not_delivered(line):
    assert not any(r.get("delivery") for r in local(line, "梅笙听得分明。"))


@pytest.mark.parametrize(
    "line",
    [
        "他从未怀疑过祖父的字迹。于是赶往北宫。",
        "他从未怀疑过祖父的字迹。于是并未赶往南宫。",
        "他从未怀疑过祖父的字迹。易安赶往南宫。",
        "他从未怀疑过祖父的字迹。或许会赶往南宫。",
        "他从未怀疑过祖父的字迹。大家决定让他前往南宫。",
        "他没读信。于是赶往南宫。",
        REACTION + "实际上他早就识破了骗局。",
    ],
)
def test_do_not_infer_belief_from_another_destination_or_traveller(line):
    assert not any(r.get("delivery") for r in local(LETTER, line))


async def test_confirmation_requires_the_observers_own_visual_evidence(book):
    initial = await book.append("第一天，柳遥站在树林里。", "第一天，方荣站在阁楼上。")
    arrival = "第三天，柳遥单独来到阁楼，打开铁箱。"
    viewed = "她看清了扇面上的图案，认出了旧物。"
    chapter = await book.append(arrival + viewed + "她将扇放进口袋。")
    await book.work()
    roles = {p["name"]: p["id"] for p in await people(book)}
    scope = {"person_id": roles["柳遥"]}
    assert not (await search(book, "扇", person_id=roles["方荣"]))["results"]
    assert not (await search(book, "扇", through=initial["id"], **scope))["results"]
    assert not (await search(book, "扇", story_order=3, **scope))["results"]
    [hit] = (await search(book, "扇", story_order=4, **scope))["results"]
    assert hit["state"] == "witnessed" and hit["summary"] == viewed
    assert not hit["evidence"][0]["context"] and "口袋" not in str(hit)
    for changed in (
        arrival.replace("单独", "和方荣一起") + viewed,
        arrival + "她将扇放进口袋。",
        arrival + viewed.replace("认出", "没有认出"),
        arrival + viewed + "这话是谎言。",
        "据说" + arrival + viewed,
        "“" + arrival + viewed + "”",
    ):
        chapter = await book.save(chapter, changed)
        await book.work()
        assert not (await search(book, "扇", **scope))["results"], changed


@pytest.mark.parametrize(
    "statement",
    ["灵药不在南宫", "灵药或许在南宫", "听说灵药在南宫", "灵药从没在南宫", "灵药应该在南宫"],
)
def test_travel_does_not_resolve_negative_or_conditional_letter_text(statement):
    records = local(LETTER.replace("灵药藏在南宫", statement), REACTION)
    assert any(r["state"] == "received" for r in records)
    assert not any(r.get("delivery") for r in records)


@pytest.mark.parametrize("barrier", ["", "　", " " * 1200, "雪" * 901])
def test_separate_passages_do_not_share_a_message(barrier):
    assert not any(r.get("delivery") for r in local(LETTER, barrier, REACTION))
    assert not any(
        r.get("delivery") for r in local("岳麟说：“桥上有埋伏。”", barrier, "易安听得分明。")
    )
