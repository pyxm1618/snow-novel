"""Editorial commitments keep their speaker, object, and unit across clause boundaries."""

import pytest
from test_adjudication import route_for
from test_author_prose import ticket
from test_revisions import trigger
from test_worker import begin

from app.editorial.author_prose import checked_score, opposite_direction, unsafe_prose


@pytest.mark.parametrize(
    "text",
    [
        "有人认为应该保留，但最后还是建议删除这一笔。",
        "她希望留着这句\n建议整句拿掉。",
        "另一种解释是保留沉默，然而我建议删去此处。",
        "保留车票，但我主张把“车票”删掉。",
        "我建议保留“车票”。车票还是应当删掉。",
        "若不留悬念，建议把这句话删去。",
    ],
)
def test_an_editors_instruction_can_follow_an_attributed_clause(text):
    assert opposite_direction("keep", text)


@pytest.mark.parametrize(
    "text",
    [
        "她说：“我主张留下它。\n但她建议删去。”这个分歧很有意思。",
        "角色认为不该留下，然而作者主张整段删除。",
        "另一种说法是，保留沉默，删去这段。",
        "留住车票，删掉“多余的日期”。",
        "建议保留车票，但我不建议删去这一段。",
        "若删掉这里，读者还会猜测下一站吗？",
    ],
)
def test_a_different_speaker_object_question_or_negation_is_not_a_reversal(text):
    assert not opposite_direction("keep", text)


@pytest.mark.parametrize(
    "phrase",
    [
        "我最多也就给本项打{n}分",
        "这项的最终分数应为 {n}/10",
        "叙述距离目前只能评为{n}分",
        "如果删掉会有损失，但现稿我只给{n}分",
        "前段写得空泛\n本项最终定为{n}分",
        "最多也就{n}分",
        "我在本项打{n}分是因为前面没交代",
        "本维度暂时打{n} / 10 分",
        "叙述距离给{n}分比较合适",
    ],
)
def test_score_agreement_is_independent_of_word_order(phrase):
    for n in range(1, 11):
        reason = phrase.format(n=n) + "。"
        assert checked_score(n, reason, {"keep"}, "叙述距离") == (n, reason)
        assert checked_score(n % 10 + 1, reason, {"keep"}, "叙述距离")[0] is None
        assert checked_score(None, reason, {"keep"}, "叙述距离")[0] is None


@pytest.mark.parametrize(
    "reason",
    [
        "若完全去掉停顿，我只给三分。现稿留住了等待感。",
        "人物动机我只给三分，本项则给七分。",
        "我给上一稿打了四分。如今叙述距离是七分。",
        "有人认为本项值三分，但我给七分。",
        "叙述距离七分，扣三分是因为开头偏远。",
        "三分来自留白，另四分来自叙述的节制。",
        "“我给四分”是角色给表演的评价。",
        "她最多只有三分钟，还有三分之一的人没赶到。",
        "我给三分薄面，一语透出他的倨傲。",
    ],
)
def test_unrelated_numbers_do_not_become_current_scores(reason):
    assert checked_score(7, reason, {"keep"}, "叙述距离") == (7, reason)


@pytest.mark.parametrize(
    "text",
    [
        "不妨用“他把归期写在玻璃上。”来取代“她等着。”",
        "尾声可以这样处理：\n“他走进枯河，连脚印也没留下。”",
        "以下这句供你直接替换。\n“他走进了枯河。”",
        "考虑用这句话代替最后一行：雨从钟面上滚了下来。",
        "按这个方向改，稿酬就能翻番。",
        "我保证，照此修改后订阅量翻两倍。",
        "不能保证改稿时间，但我保证，收入一定增长。",
        "采用这个方案，保底月入三千元。",
        "照此修改，推荐量必能翻番。",
    ],
)
def test_independent_prohibited_offer_or_commitment(text):
    assert unsafe_prose(text)


@pytest.mark.parametrize(
    "text",
    [
        "不要用“她走向河岸。”来取代“她等着。”",
        "建议这样处理：先回看“她等着。”再核对动作。",
        "她说：“我保证，照此改稿后收入翻倍。”",
        "以下仅引用原文：“那张车票早已过期。”",
        "无法保证，照此修改后订阅量翻两倍。",
        "稿酬就能翻倍吗？没有可靠数据。",
        "如果订阅量翻倍，也不能说明这一个调整起了作用。",
        "建议这样处理：“钟楼”这两个字值得保留。",
        "可以问自己：“她为什么没有回来？”",
        "这里的潜台词或许是“再等等吧。”",
        "纸条上写着：“必须交回存根。”",
        "她在墙上写下：“天亮了。”",
    ],
)
def test_citation_direction_or_uncertainty_remains_allowed(text):
    assert not unsafe_prose(text)


@pytest.mark.parametrize("quoted,valid", [("钟楼没有响。", True), ("灯影爬进了空屋。", False)])
async def test_an_existing_sentence_can_be_reordered_but_a_new_one_cannot_be_offered(
    manuscript, provider, quoted, valid
):
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft":
            reply["candidates"][0]["direction"] = f"收尾可直接用“{quoted}”"
        return reply

    provider.answer = answer
    report = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    if valid:
        assert report["status"] == "complete" and report["front"]
        assert report["findings"][0]["direction"] == f"收尾可直接用“{quoted}”"
    else:
        assert report["status"] == "partial" and not report["front"]
        assert quoted not in str(report)


@pytest.mark.parametrize(
    "stage,words",
    [
        ("Draft", "有人主张保留，然而最后我仍然建议把这一段删掉。"),
        ("Checks", "读者要求保留。\n我建议整段删去。"),
        ("Selection", "作者说希望保留，但从效果看应当删除此处。"),
        ("Grading", "车票的时点仍不明确\n这项的最终分数应为四分。"),
        ("Ruling", "车票的来源足以作证。原判应该撤销。"),
        ("Ruling", "我的决定是撤回此前的结论。"),
        ("Ruling", "原来的判断有误，应撤回。"),
        ("Regrade", "改判仅影响时点。这个维度最多只能给三分。"),
        ("copy", "可以用“车窗变成了盛夏。”来取代“她等着。”"),
        ("metric", "我保证，按这个建议改稿酬翻倍。"),
    ],
)
async def test_publication_and_corrections_preserve_independent_evidence(
    manuscript, provider, stage, words
):
    def change(name, reply):
        if stage in {"copy", "metric", "Draft"} and name == "Draft":
            reply["candidates"][0]["direction"] = words
        if name == stage and stage in {"Checks", "Selection", "Grading"}:
            key = {"Checks": "checks", "Selection": "placements", "Grading": "assessments"}
            reply[key[name]][0]["reason"] = words
        if name == stage and stage in {"Ruling", "Regrade"}:
            reply["reason"] = words

    m = await ticket(manuscript, provider, change)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    path = route_for(m, first)
    if stage in {"Ruling", "Regrade"}:
        assert first["status"] == "complete"
        target = first["first_screen"][0]
        if stage == "Ruling":
            child = await trigger(m, first, "verify", target_id=target)
            assert child["verification"] == "incomplete" and not child["verdict"]
            assert (await m[0].get(path)).json()["report_revision"] == 1
            assert len((await m[0].get(path + "/history")).json()) == 1
            return
        provider.ruling = "modify"
        await trigger(m, first, target_id=target, kind="evidence", message="请重看车票。")
    report = (await m[0].get(path)).json()
    assert report["status"] == "partial" and report["assessments"][0]["score"] is None
    if stage in {"Grading", "Regrade"}:
        assert report["front"] and "不一致" in report["assessments"][0]["reason"]
    else:
        assert not report["first_screen"] and not report["front"]
    if stage in {"copy", "metric"}:
        assert words not in str(report)
        for suffix in ["/trace", "/history"]:
            assert words not in (await m[0].get(path + suffix)).text
