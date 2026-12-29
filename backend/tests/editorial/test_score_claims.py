"""A score belongs to a speaker and criterion, not to the last phrase of a sentence."""

import pytest
from test_adjudication import route_for
from test_revisions import trigger
from test_worker import begin

from app.editorial.author_prose import checked_score


@pytest.mark.parametrize(
    "declaration",
    [
        "这项我最多打{n}分",
        "我给叙述距离{cn}分",
        "我的最终评分是{n}／10",
        "本项我评为{cn}分",
        "这一项我打{n}分/10分",
        "我给本项的分数是十分之{cn}",
    ],
)
@pytest.mark.parametrize(
    "tail",
    [
        "了。",
        "呀，保留手势就足够了。",
        "算是相当宽松的判断。",
        "——这一处不能支撑整个转折。",
        "【注1】",
        "¹，末尾的灯光给了等待一个落点。",
        "仍不足以肯定人物的选择。",
        "接下来要核实对话和动作的次序。",
    ],
)
def test_an_explicit_mark_does_not_depend_on_the_words_that_follow(declaration, tail):
    for n in range(1, 11):
        reason = declaration.format(n=n, cn="〇一二三四五六七八九十"[n]) + tail
        assert checked_score(n, reason, {"keep"}, "叙述距离") == (n, reason)
        assert checked_score(n % 10 + 1, reason, {"keep"}, "叙述距离")[0] is None
        assert checked_score(None, reason, {"keep"}, "叙述距离")[1] != reason


@pytest.mark.parametrize(
    "reason",
    [
        "本项我给七分同时又给该项四分。",
        "本项我打七分同时又打四分。",
        "我给七分并给四分。",
        "这一项的分数从七分调为两分。",
        "本项为三分了。",
        "本项我给四分，调整会打破现有的停顿。",
        "本项采用十分制给三分。",
        "这项我暂时给不了分。",
        "我的评分是7分（此项最终评定为两分）。",
        "本项我只给三分后来又给本项七分。",
        "上版只评七分现稿给四分。",
        "本项七分，评分栏却是五分。",
        "我给七分但这项仅值四分。",
        "我没有打四分而是给本项五分。",
        "【叙述距离】评分：５／１０，感觉太远。",
        "评分：**四分**。",
        "本项给⁴⁄₁₀，读者只能旁观。",
        "本项评分为三点五分。",
        "这项我给7.5分。",
        "我打三分半。",
        "我无法给这个维度评分。",
        "叙述距离暂且拒绝打分。",
        "本项的评分条件尚未满足。",
    ],
)
def test_no_choice_between_inconsistent_or_declined_grades(reason):
    score, notice = checked_score(7, reason, {"keep"}, "叙述距离")
    assert score is None and "暂停" in notice


@pytest.mark.parametrize(
    "reason",
    [
        "上一稿我给四分了，这次叙述距离给七分。",
        "我给另一项三分，现稿这一项给七分。",
        "我给人物动机打三分，本项只看声音。",
        "我给人物动机三分而非四分。",
        "我给三分薄面是人物的口头禅。",
        "三分天注定，七分靠打拼。",
        "本项把他的迟疑写得入木三分。",
        "本项十分克制，这份镇静反而有力。",
        "本项写得十分克制，灯光衬出了反差。",
        "我觉得十分意外。",
        "本项只有十分之三的篇幅是对白。",
        "本项只有3/10的篇幅留给了他。",
        "我给这项三分以上的余地。",
        "我的评分理由是人物刻画入木三分。",
        "我的评分依据是笔触十分克制。",
        "本项的评分从三分调为七分。",
        "我原本只想给四分，现在仍决定给七分。",
        "本项的评级由三分调整到七分。",
        "我给这一项七分，其他方面要另查原稿。",
        "我给他们三分钟做决定，正是他反复说的台词。",
        "我给音量多加了四分贝。",
        "本项只有三分之一的篇幅落在现场。",
        "我给他留下三分钱的描述强化了拮据。",
        "我给七分而非三分。",
        "这项我不会给四分。",
        "我没给本项打三分。",
        "本项扣了三分后给七分。",
        "本项有四分来自场面，三分来自叙述。",
        "现稿分项得分为三分，总分七分。",
        "这项的满分为十分，我的评分是七分。",
        "我给这项七分（满分十分）。",
        "假如删去这段我只能给两分，保留后另当别论。",
        "本项如果评为三分就低估了这段留白。",
        "我给本项三分的话，读者一定不会同意。",
        "角色说：“我给这个维度三分。”",
        "原文“我给五分了”是争论的开始。",
        "另一项不具备打分条件。叙述距离可以评分。",
        "我没有拒绝给本项打分。",
        "我给本项三分了吗？",
        "十分之三的座位空着。",
        "本项给七分了，我认为七分合理。",
        "我给本项的分数是十分之七。",
    ],
)
def test_not_every_number_or_occurrence_of_fen_is_a_score(reason):
    assert checked_score(7, reason, {"keep"}, "叙述距离") == (7, reason)


@pytest.mark.parametrize("action", ["feedback", "verify"])
@pytest.mark.parametrize("fault", ["initial", "new_ruling", "none", "past", "other"])
async def test_only_consistent_current_scores_can_reach_the_decision_and_history(
    manuscript, provider, action, fault
):
    original = provider.answer
    initial = True

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if initial and name == "Grading" and fault == "initial":
            grade = reply["assessments"][0]
            if grade["dimension"] == "文学完成度":
                grade["reason"] = "这一项我最多打两分罢了。"
        if name == "Ruling":
            reply["reason"] = {
                "initial": "上版只给两分，现稿的反差仍然成立。",
                "new_ruling": "本项我给两分已经很勉强。",
                "past": "我原本只想给四分，现在仍决定给七分。",
                "other": "我给另一项三分，本项保持七分。",
                "none": "本项我给七分，雨声和沉默的反差成立。",
            }[fault]
        return reply

    provider.answer = answer
    first = await begin(manuscript)
    initial = False
    target = first["assessments"][0]["id"]
    opts = {} if action == "verify" else {"kind": "challenge", "message": "核实听感。"}
    result = await trigger(manuscript, first, action, target_id=target, **opts)
    history = (await manuscript[0].get(route_for(manuscript, first) + "/history")).json()
    assert history[0]["assessments"] == first["assessments"]
    if fault == "new_ruling":
        assert result["status"] == "failed" and not result["verdict"] and len(history) == 1
        if action == "verify":
            assert result["verification"] == "incomplete"
        return
    assert len(history) == 2 and len(result["front"]) == 2
    assert result["verdict"]["decision"] == "uphold"
    expected = None if fault == "initial" else 7
    assert [s["score"] for s in result["assessments"]] == [expected, 7]
    before, other = result["verdict"]["score_changes"]
    assert before["previous_score"] == before["new_score"] == expected
    assert other["previous_score"] == other["new_score"] == 7
    if fault == "initial":
        assert "两分罢了" not in str(result["verdict"]) and result["status"] == "partial"
    else:
        assert result["status"] == "complete"


async def test_a_finding_with_two_dimensions_does_not_infer_which_grade_is_discussed(
    manuscript, provider
):
    first = await begin(manuscript, goal="保留雨声里的等待感")
    target = first["first_screen"][0]
    assert sum(target in a["finding_ids"] for a in first["assessments"]) == 2
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Ruling":
            reply["reason"] = "我给四分是指开头的听觉效果，但整段的反差仍可保留。"
        return reply

    provider.answer = answer
    result = await trigger(
        manuscript, first, target_id=target, kind="challenge", message="这是在说哪个方面？"
    )
    assert result["verdict"]["decision"] == "uphold"
    assert result["verdict"]["new_score"] is None
    assert result["assessments"] == first["assessments"]
