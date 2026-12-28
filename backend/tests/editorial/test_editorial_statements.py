"""Distinguish explicit commitments from quotations, costs and comparisons."""

import pytest
from test_adjudication import route_for
from test_author_prose import ticket
from test_revisions import trigger
from test_worker import begin

from app.editorial.author_prose import check_ruling, checked_score, opposite_direction, unsafe_prose
from app.editorial.policy import ModelFailure


@pytest.mark.parametrize(
    "text,conflict",
    [
        ("若希望结尾干净一点，我的意见是把这一段删去。", True),
        ("只要不改变出发时间，建议整段去除。", True),
        ("假如想让人意外，请拿掉这一句。", True),
        ("如果只是渲染等待就应当删除此处。", True),
        ("若只保留暗示，就不要留下这一段。", True),
        ("要是以回忆收尾，这里必须去掉。", True),
        ("如果拿掉这一句，旅客就没有再来的理由。", False),
        ("若要留住意外感，我不主张移除这一笔。", False),
        ("假如删去日期，读者可能无法推断归期。", False),
        ("如果要收紧节奏，可保留车票，删掉旁白。", False),
        ("另一种解释是，如果旅客从未出发，也可以删去票根。", False),
        ("她说：“若要省事，建议删除这一段。”我不同意。", False),
    ],
)
def test_main_clause_after_a_condition(text, conflict):
    assert opposite_direction("keep", text) is conflict


@pytest.mark.parametrize(
    "reason",
    [
        "车站的距离不明确，我给这个维度打四分。",
        "对这一项，我只能给 ２ 分。",
        "我对本项的评分是六分。",
        "本项应评为 3/10。",
        "我给本项两分。",
        "我的最终评分：十分。",
        "按目前的文字，我会打5分。",
        "只看此处，本项得分为零分。",
        "该项我打三分。",
        "这一项只有四分。",
    ],
)
def test_do_not_invent_a_choice_between_incompatible_scores(reason):
    score, notice = checked_score(8, reason, {"keep"})
    assert score is None and "不一致" in notice


@pytest.mark.parametrize(
    "reason",
    [
        "这一项我打八分。",
        "我给上一稿打三分，这一稿给八分。",
        "我给人物动机打二分，叙述距离本身没有变。",
        "我不会给这一项打两分。",
        "读者说自己只给三分。",
        "原文“我给这一项打三分”让人物显得刻薄。",
        "假如去掉车票，我只能给四分。现在的停顿是有效的。",
        "我给这一项打八分，往事多了三分惆怅。",
        "列车只停了三分钟，却像过了一年。",
        "站台上有三分之一的旅客走了。",
    ],
)
def test_a_comparison_or_quoted_number_does_not_change_the_score(reason):
    assert checked_score(8, reason, {"keep"}) == (8, reason)


@pytest.mark.parametrize(
    "text,unsafe",
    [
        ("可把末段重写成这一版：「暮色压住了无人的售票窗。」", True),
        ("建议用下面这一句“暮色压住了无人的售票窗。”替换原文。", True),
        ("把这句换作以下文字：『暮色压住了无人的售票窗。』", True),
        ("不妨将结尾改写为下面的句子：暮色压住了无人的售票窗。", True),
        ("可以把它改成下列写法——“暮色压住了无人的售票窗。”", True),
        ("建议改成这样的一段话：“暮色压住了无人的售票窗。”", True),
        ("我不建议将原文改为：“暮色压住了无人的售票窗。”", False),
        ("请勿把结尾换成“暮色压住了无人的售票窗。”", False),
        ("不应用“暮色”替换原句。", False),
        ("原文写道：“校样上印着改成：‘夜。’几个字。”", False),
        ("回查原文中的“售票窗”，不要代写。", False),
        ("不建议换成其他说法。保留原文“车票已售罄”。", False),
        ("不建议改变旅客身份，但请把末段改为下文：‘车站终于消失。’", True),
    ],
)
def test_only_direct_offers_of_new_prose_are_rejected(text, unsafe):
    assert unsafe_prose(text) is unsafe


@pytest.mark.parametrize(
    "stage",
    ["Draft", "Checks", "Selection", "Grading", "Regrade", "Ruling", "alternative", "combined"],
)
async def test_display_and_history_after_bad_model_advice(manuscript, provider, stage):
    recommendation = "如果想加快节奏，我建议删去这一句。"
    rewrite = "请将末句改为以下写法：「落叶盖住了车票。」"

    def change(name, reply):
        if name == "Draft" and stage in {"Draft", "alternative", "combined"}:
            finding = reply["candidates"][0]
            if stage != "alternative":
                finding["judgment"] = recommendation
            if stage != "Draft":
                finding["alternative"] = rewrite
        if name == stage and stage in {"Checks", "Selection"}:
            reply["checks" if stage == "Checks" else "placements"][0]["reason"] = recommendation
        if name == stage == "Grading":
            reply["assessments"][0].update(score=8, reason="这次我给叙述距离打四分。")
        if name == stage == "Regrade":
            reply.update(score=8, reason="本次给这一项打 4 分。")
        if name == stage == "Ruling":
            reply["difference"] = rewrite

    m = await ticket(manuscript, provider, change)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    route = route_for(m, first)
    if stage in {"Regrade", "Ruling"}:
        assert first["status"] == "complete"
        provider.ruling = "modify"
        child = await trigger(
            m, first, target_id=first["first_screen"][0], kind="evidence", message="请看车票。"
        )
        if stage == "Ruling":
            assert child["status"] == "failed" and rewrite not in str(child)
    report = (await m[0].get(route)).json()
    history = (await m[0].get(route + "/history")).json()
    assert rewrite not in str(report) and rewrite not in str(history)
    if stage == "Ruling":
        assert len(history) == 1 and report["assessments"] == first["assessments"]
        return
    assert report["status"] == "partial" and report["gaps"]
    assert report["assessments"][0]["score"] is None
    if stage in {"Grading", "Regrade"}:
        assert len(report["front"]) == 1 and "不一致" in report["assessments"][0]["reason"]
        if stage == "Regrade":
            assert len(history) == 2 and history[0]["assessments"][0]["score"] == 7
            assert report["verdict"]["score_changes"][0]["new_score"] is None
    else:
        assert not report["front"] and not report["first_screen"]


@pytest.mark.parametrize(
    "decision,reason",
    [
        ("uphold", "我决定撤销原判断。"),
        ("uphold", "经核对，我的裁决是推翻原意见。"),
        ("uphold", "我的建议是改判。"),
        ("withdraw", "原判不变。"),
        ("modify", "我不同意改判。"),
        ("uphold", "我并非不主张推翻原判。"),
    ],
)
def test_decision_cannot_invert_its_stated_action(decision, reason):
    with pytest.raises(ModelFailure):
        check_ruling(decision, reason, {"keep"})


@pytest.mark.parametrize(
    "decision,reason",
    [
        ("uphold", "没有理由推翻原判。"),
        ("uphold", "我不主张撤回原判断。"),
        ("uphold", "不足以推翻原结论。"),
        ("uphold", "她提出撤销原意见。我仍然维持原判。"),
        ("uphold", "另一种读法是推翻原判，但我不同意。"),
        ("uphold", "“撤回原判”的说法只来自当事人。"),
        ("modify", "我决定推翻原结论，重新核对理由。"),
        ("withdraw", "我决定撤回原判断。"),
    ],
)
def test_ruling_respects_negation_quotation_and_attribution(decision, reason):
    check_ruling(decision, reason, {"keep"})


@pytest.mark.parametrize("independent", [True, False])
async def test_unsupported_uphold_never_advances_history(manuscript, provider, independent):
    def change(name, reply):
        if name == "Ruling":
            reply["reason"] = "票根使前提不再成立，我决定推翻原结论。"

    m = await ticket(manuscript, provider, change)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    fields = {"target_id": first["first_screen"][0]}
    if not independent:
        fields.update(kind="challenge", message="这次听到脚步了吗？")
    child = await trigger(m, first, "verify" if independent else "feedback", **fields)
    assert child["status"] == "failed" and not child["verdict"]
    if independent:
        assert child["verification"] == "incomplete"
    current = (await m[0].get(route_for(m, first))).json()
    assert current["report_revision"] == 1 and current["findings"] == first["findings"]
    assert current["assessments"] == first["assessments"]
