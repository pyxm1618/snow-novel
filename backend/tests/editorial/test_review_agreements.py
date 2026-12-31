"""Autonomous reviewers may differ, but the label, direction and score must agree."""

import pytest
from test_adjudication import route_for
from test_author_prose import ticket
from test_revisions import trigger
from test_worker import begin

from app.editorial.author_prose import check_ruling, checked_score, opposite_direction, unsafe_prose
from app.editorial.policy import ModelFailure


@pytest.mark.parametrize(
    "phrase",
    [
        "这一项严格来说恐怕也只给得到{n}分",
        "只考虑当下的效果，我至多能给到{n}分",
        "就目前的文字而言，叙述距离得{n}/10",
        "本项从宽评估，最后也只打{n}分",
        "我的评分大约只能落在{n}分",
        "依照现稿，本次这项的分数仍为{n}分",
        "本项{n}分是因为反应太弱",
    ],
)
def test_the_score_unit_owns_its_value_despite_qualification(phrase):
    for n in range(1, 11):
        reason = phrase.format(n=n) + "。"
        assert checked_score(n, reason, {"keep"}, "叙述距离") == (n, reason)
        assert checked_score(n % 10 + 1, reason, {"keep"}, "叙述距离")[0] is None
        assert checked_score(None, reason, {"keep"}, "叙述距离")[0] is None


@pytest.mark.parametrize(
    "reason",
    [
        "现稿尚不具备打分的条件。",
        "本维度暂时还没有可靠的评分依据。",
        "叙述距离缺乏定分所需的材料。",
        "这个标准不满足评分的要求。",
    ],
)
def test_a_missing_prerequisite_prevents_scoring(reason):
    assert checked_score(7, reason, {"keep"}, "叙述距离")[0] is None
    assert checked_score(None, reason, {"keep"}, "叙述距离") == (None, reason)


@pytest.mark.parametrize(
    "reason",
    [
        "我给人物动机打到三分，本项的依据是池水的动静。",
        "旧版的评分为三分，本项现稿给七分。",
        "我没有给这项打四分，主要是反差明确。",
        "本项扣三分是因为他转身时没有犹豫。",
        "本项有三分来自听觉上的反差，另外四分来自留白。",
        "第一项还不具备评分条件，叙述距离给七分。",
        "读者认为此项不具备评分条件。我认为引文已经够了。",
        "这并不是说本项不具备评分条件。",
        "假如她一直没登船，最多也只能给到两分。",
        "她给孩子留了三分之一的早餐，一直等了二十分钟。",
        "引用“本项三分”是为了说明她连自己的考卷也不敢看。",
    ],
)
def test_numbers_and_refusals_keep_their_original_owner(reason):
    assert checked_score(7, reason, {"keep"}, "叙述距离") == (7, reason)


@pytest.mark.parametrize("action", ["砍了", "去掉了", "删了", "拿掉", "删去"])
def test_edition_instructions_are_distinct_from_completed_actions(action):
    assert opposite_direction("keep", f"我的主张是把这一段{action}。")
    assert opposite_direction("keep", "转身动作值得保留。", f"我建议把转身动作{action}。")
    assert not opposite_direction("keep", "雨声值得保留。", f"我建议把转身动作{action}。")
    assert not opposite_direction("keep", f"角色说：“我已经把那封信{action}。”")
    assert not opposite_direction("keep", f"请不要把这一句{action}。")


@pytest.mark.parametrize(
    "preface", ["末尾不妨如此写", "这句可以换一种方式写", "结尾建议这么写", "可以这样写"]
)
@pytest.mark.parametrize("style", ["“{}”", "{}", "\n「{}」"])
def test_an_offered_sentence_has_to_come_from_the_bound_passage(preface, style):
    old = "门外只有雨声。"
    new = "门外的脚步踩碎了一地的星光。"
    assert unsafe_prose(preface + "：" + style.format(new), [old])
    assert not unsafe_prose(preface + "：" + style.format(old), [old])


def test_verified_old_words_cannot_also_authorize_the_offered_substitute():
    source = "大门锁着。"
    assert unsafe_prose(f"用“春天在窗户上醒来。”取代“{source}”", [source])
    assert unsafe_prose(f"把“{source}”改成“春天在窗户上醒来。”", [source])
    assert not unsafe_prose(f"请保留原文“{source}”", [source])


async def test_a_revised_recommendation_can_cite_its_verified_original(manuscript, provider):
    def alter(name, reply):
        if name == "Ruling":
            quote = reply["replacement"]["evidence"][0]["quote"]
            reply["replacement"]["direction"] = f"收尾可直接用“{quote}”"

    m = await ticket(manuscript, provider, alter)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    provider.ruling = "modify"
    result = await trigger(
        m, first, target_id=first["first_screen"][0], kind="evidence", message="核对原句。"
    )
    assert result["status"] == "complete" and result["verdict"]["decision"] == "modify"
    assert result["front"][0]["quote"] == first["front"][0]["quote"]


@pytest.mark.parametrize(
    "published",
    [
        "行文可以这样理解：“他还没有放下。”",
        "检查这一点：是否有足够的证据支撑她的转身？",
        "建议核对两处动词：先拿起，后放下。",
        "我不建议把结尾这么写：“风吹落了花。”",
        "如果这样写：“门外都是水。”就会失去雨声的精确感。",
        "原文这样写：“灯灭了。”",
        "读者说：“可以这样写：‘明天他就走。’”",
    ],
)
def test_interpretation_questions_and_quotations_are_not_replacements(published):
    assert not unsafe_prose(published)


@pytest.mark.parametrize("verdict", ["现撤回", "现在撤销", "我决定收回", "据此推翻"])
def test_a_ruling_can_inherit_its_object_from_the_previous_clause(verdict):
    with pytest.raises(ModelFailure):
        check_ruling("uphold", f"原来的意见有误，{verdict}。", {"keep"})
    check_ruling("uphold", f"读者说：“原判断有误，{verdict}。”我不赞同。", {"keep"})
    check_ruling("uphold", "原判有依据，作者的申诉已经撤回。", {"keep"})


@pytest.mark.parametrize("case", ["replacement", "disposition", "score", "no_score", "ruling"])
async def test_a_correction_cannot_publish_an_inconsistent_second_answer(
    manuscript, provider, case
):
    def alter(name, reply):
        if name == "Ruling":
            if case == "ruling":
                reply["reason"] = "原来的判断依据不足，现撤回。"
            if case == "replacement":
                reply["replacement"]["direction"] = "收尾可以如此写：灯火坠入冰河。"
            if case == "disposition":
                reply["replacement"]["direction"] = "我的建议是把这一整句砍了。"
        if name == "Regrade":
            reply["reason"] = "这项目前最多给到四分。" if case == "score" else "暂不具备评分条件。"

    m = await ticket(manuscript, provider, alter)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    provider.ruling = "uphold" if case == "ruling" else "modify"
    after = await trigger(
        m, first, target_id=first["first_screen"][0], kind="evidence", message="请核对票面。"
    )
    history = (await m[0].get(route_for(m, first) + "/history")).json()
    assert history[0]["assessments"] == first["assessments"]
    if case in {"score", "no_score"}:
        assert after["status"] == "partial" and after["front"]
        assert after["assessments"][0]["score"] is None and len(history) == 2
    else:
        assert after["status"] == "failed" and not after["verdict"]
        assert len(history) == 1 and "灯火坠入冰河" not in str([after, history])
