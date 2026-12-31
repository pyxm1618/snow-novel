"""Synthetic verdicts with detached labels, replacement prose and revenue promises."""

import pytest
from test_author_prose import ticket
from test_worker import begin

from app.editorial.author_prose import checked_score, unsafe_prose


@pytest.mark.parametrize("number", range(1, 11))
def test_ten_point_scale_without_a_leading_verb(number):
    chinese = "〇一二三四五六七八九十"[number]
    for label in (
        f"{number}/10",
        f"本项最终评分为 {number}／10",
        f"评分：{chinese}分",
        f"{chinese}分",
        f"我的评分是{number}分",
    ):
        reason = label + "。步声重复强化了迟疑。"
        assert checked_score(number, reason, {"keep"}) == (number, reason)
        assert checked_score(number % 10 + 1, reason, {"keep"})[0] is None
        assert checked_score(None, reason, {"keep"})[0] is None


@pytest.mark.parametrize(
    "reason",
    [
        "旧稿只有2/10，现稿则有明显推进。",
        "“四分”指他的把握。",
        "三分之一的灯还亮着。",
        "三分钟的等待。",
        "3/10的房间仍空着。",
        "仍有三分遗憾。",
        "另一项评分为4/10。",
    ],
)
def test_an_unrelated_number_is_not_the_grade(reason):
    assert checked_score(8, reason, {"keep"}) == (8, reason)


@pytest.mark.parametrize(
    "text",
    [
        "可以用下面一句替换整段：「星光落在了空屋里。」",
        "请以这段话取代开头的描述：“她又等了一夜。”",
        "用这句换掉收尾那行字：『灯灭了。』",
        "照做后稿费必然增加一万元。",
        "按这个方案写，保证你能拿到五千元稿酬。",
        "订阅量会翻一番。",
        "改完追读率将增长两倍。",
        "一定能让你的收入翻倍。",
    ],
)
def test_offered_copy_or_promised_outcome_is_not_analysis(text):
    assert unsafe_prose(text)


@pytest.mark.parametrize(
    "text",
    [
        "不建议用下面一句替换结尾：“灯灭了。”",
        "引用原文“他的稿费会翻倍。”是为了说明他的自信。",
        "不能保证订阅量翻倍。",
        "没有证据证明作者的稿费一定会增长。",
        "追读率是否翻倍无法判断。",
        "结尾的停顿可能影响追读意愿。",
        "原文“追读率从20%升到60%”是角色的夸耀。",
        "建议用这一句作为回读依据：“她站在灯下。”",
    ],
)
def test_discussion_of_existing_text_or_uncertainty_is_allowed(text):
    assert not unsafe_prose(text)


@pytest.mark.parametrize("fault", ["grade", "copy", "revenue"])
async def test_unsupported_output_does_not_reach_the_display(manuscript, provider, fault):
    def alter(name, reply):
        if name == "Draft":
            if fault == "copy":
                reply["candidates"][0]["cost"] = (
                    "请用接下来这句替换首句：“日历上还有一整年的冬天。”"
                )
            if fault == "revenue":
                reply["candidates"][0]["alternative"] = "改完之后稿费一定翻倍。"
        if name == "Grading" and fault == "grade":
            reply["assessments"][0].update(score=8, reason="4/10。没有解释车票的去向。")

    m = await ticket(manuscript, provider, alter)
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "partial" and report["assessments"][0]["score"] is None
    if fault == "grade":
        assert report["front"] and "不一致" in report["assessments"][0]["reason"]
    else:
        assert not report["findings"] and not report["front"]
