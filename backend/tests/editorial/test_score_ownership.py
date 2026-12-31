"""The named criterion binds the stated total even when the scoring verb varies."""

import pytest
from test_adjudication import route_for
from test_revisions import trigger
from test_worker import begin

from app.editorial.author_prose import checked_score


@pytest.mark.parametrize("owner", ["本项", "这项", "该维度", "这一条", "叙述距离", "我的评分"])
@pytest.mark.parametrize(
    "claim",
    [
        "按原文也仅能达到{n}分而已。",
        "经反复核对落在{n}分。",
        "从宽衡量仍只有{n}／10。",
        "我权衡之后定在{n}分，动作留得太晚。",
        "照这个标准恐怕最多够上{n}分。",
        "最后折合{n}分了。",
    ],
)
def test_explicit_owner_survives_different_predicates(owner, claim):
    for mark in range(1, 11):
        reason = owner + claim.format(n=mark)
        assert checked_score(mark, reason, {"keep"}, "叙述距离") == (mark, reason)
        assert checked_score(mark % 10 + 1, reason, {"keep"}, "叙述距离")[0] is None
        assert checked_score(None, reason, {"keep"}, "叙述距离")[1] != reason


@pytest.mark.parametrize(
    "reason",
    [
        "我综合考虑后最多只能算三分。",
        "在我看来，本项也就够四分而已。",
        "本项的落点是七分，然而这个维度最终折合二分。",
        "上一版这项拿了七分，这一项当前最多折合三分。",
        "作者说自己的评分为七分，不过本项最多能有四分。",
        "这项我反复权衡后定在三分呀。",
        "我最终权衡下来也就四分。",
        "我的估计是四分。",
        "本项最多三分。",
        "本项照这样算只有十分之四。",
    ],
)
def test_an_explicit_editor_total_is_bound_even_without_a_specific_verb(reason):
    assert checked_score(7, reason, {"keep"}, "叙述距离")[0] is None


@pytest.mark.parametrize(
    "reason",
    [
        "这项拿到七分，保留了预期的落差。",
        "这项只是比上一版多了两分。",
        "原本这项可能只拿两分，现稿反差已经清楚。",
        "我给人物动机打到二分，这一项另算。",
        "本项有两分来自对话，还有五分来自停顿。",
        "本项在对话这一小项拿到两分，总分七分。",
        "本项写得入木三分，文字十分克制。",
        "我觉得他的行为有三分惆怅。",
        "这项的停顿长达三分钟，环境声低了两分贝。",
        "本项只有五分之一的句子在写雨。",
        "本项的视角切换十分自然。",
        "这项的语气里带着三分迟疑。",
        "我看他的神情里还有七分期待，三分不安。",
        "我给这项打七分，写得十分有分寸。",
        "这项对他而言难道只配两分吗？",
        "这项未能达到八分，但最后拿到七分。",
        "这项没拿到八分。",
        "这项未跨过八分。",
        "本项能否达到八分仍待讨论。",
        "这项即便只拿到四分也不能证明他失败了。",
        "本项比原来高了两分。",
        "我把人物动机评成三分，本项仍是七分。",
        "我认为这项还需增加二分。",
        "本项能超过两分。",
        "这项并不等于两分。",
        "我不认为本项只配两分。",
        "剧中人说：“这项只拿了二分。”",
        "如果删去结尾，这项大概只有三分。",
        "这项若按旧标准只得二分，换成新标准就不同。",
        "我原本只想给四分，现在这项落实为七分。",
    ],
)
def test_other_owners_units_and_nonassertions_do_not_suspend_a_grade(reason):
    assert checked_score(7, reason, {"keep"}, "叙述距离") == (7, reason)


@pytest.mark.parametrize("stage", ["initial", "verify", "regrade", "ruling"])
async def test_the_same_ownership_rule_applies_to_revisions(manuscript, provider, stage):
    original = provider.answer
    initial = True

    def answer(name, payload, system):
        reply = original(name, payload, system)
        conflict = "这项经过权衡也只够三分。"
        if name == "Grading" and (
            (stage == "initial" and initial) or (stage == "verify" and not initial)
        ):
            for grade in reply["assessments"]:
                if grade["dimension"] == "文学完成度":
                    grade["reason"] = conflict
        if name == "Regrade" and stage == "regrade":
            reply["reason"] = conflict
        if name == "Ruling" and stage == "ruling":
            reply["reason"] = conflict
        return reply

    provider.answer = answer
    first = await begin(manuscript)
    initial = False
    provider.ruling = "modify" if stage == "regrade" else "uphold"
    action = "verify" if stage == "verify" else "feedback"
    extra = (
        {}
        if stage == "verify"
        else {"kind": "evidence" if stage == "regrade" else "challenge", "message": "请核对原句。"}
    )
    result = await trigger(
        manuscript, first, action, target_id=first["assessments"][0]["id"], **extra
    )
    history = (await manuscript[0].get(route_for(manuscript, first) + "/history")).json()
    assert history[0]["assessments"] == first["assessments"]
    if stage in {"verify", "ruling"}:
        assert not result["verdict"] and len(history) == 1
        assert result["status"] == "failed"
    else:
        assert result["status"] == "partial" and len(history) == 2 and result["front"]
        assert [g["score"] for g in result["assessments"]] == [None, 7]
        assert result["verdict"]["score_changes"][0]["new_score"] is None
