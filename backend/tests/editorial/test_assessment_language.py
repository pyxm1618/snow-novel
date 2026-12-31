"""Check the editor's actual mark, proposal and platform claims in published reports."""

import pytest
from test_adjudication import route_for
from test_revisions import trigger
from test_worker import begin

from app.editorial.author_prose import checked_score, unsafe_prose

CONFLICT = "本项满分十分，实际得分二分。"
DECLINED = "证据尚不足以为本项打分。"
SUBSTITUTE = "建议用“她抬头时，纸船已经烧尽。”来替掉这一句。"
FORECAST = "按此修改，追读率将稳定在百分之八十。"


@pytest.mark.parametrize(
    "template",
    [
        "本项满分十分，实际得分{n}分。",
        "本项评分 {n}（满分 10）。",
        "满分为十分，最终评分为{n}。",
        "按十分制，实际分值：{n}。",
        "叙述距离得分{n}，上限十分。",
        "最低分为一分，实际得分为{n}分。",
        "本项最高十分，得分{n}分。",
        "旧稿实际得分三分，现稿评分为{n}。",
        "本项满分十分，实得{n}分。",
        "评分范围一至十分，当前得分{n}。",
        "本维度评分上限为十，实际只拿了{n}分。",
        "本项满分10分，我实际打了{n}。",
        "本项最高得分为十分，实际得分{n}。",
        "这一个维度的评分是{n}。",
        "本项满分10分，实际只给{n}分。",
    ],
)
def test_only_the_mark_is_compared_with_the_assessment(template):
    for mark in range(1, 11):
        reason = template.format(n=mark)
        assert checked_score(mark, reason, {"keep"}, "叙述距离") == (mark, reason)
        assert checked_score(mark % 10 + 1, reason, {"keep"}, "叙述距离")[0] is None
        assert checked_score(None, reason, {"keep"}, "叙述距离")[1] != reason


@pytest.mark.parametrize(
    "reason",
    [
        DECLINED,
        "材料还不足以给这一维度评分。",
        "缺少前文，尚不足以对叙述距离进行评分。",
        "现有线索不足以定分。",
        "目前无法为此标准给分。",
        "这些材料还不足以支撑本项的评分。",
        "单凭一句话不足以对当前维度作出评分。",
        "证据不足以在这一项给分。",
        "现有证据不足以给这个维度一个分数。",
        "材料不足以给出本项评分。",
        "现有证据不足以给本项打出分数。",
        "我无法为本项给出明确的分值。",
    ],
)
def test_declining_a_mark_prevents_a_numeric_result(reason):
    assert checked_score(9, reason, {"keep"}, "叙述距离")[0] is None
    assert checked_score(None, reason, {"keep"}, "叙述距离") == (None, reason)


@pytest.mark.parametrize(
    "reason",
    [
        "本项评分上限十分，最低分一分。",
        "本项满分十分，实际得分九分。",
        "本项得分下限为一分，上限为十分。",
        "本项十分完整，反差写得十分自然。",
        "原文“实际得分二分”写出了他的挫败感。",
        "旧版满分十分，实际得分二分。现稿得分九分。",
        "另一项实际得分为三分，叙述距离给九分。",
        "我给人物动机的实际得分只有三分。",
        "上一稿的材料不足以为本项打分。",
        "证据尚不足以为人物动机打分。",
        "并非材料不足以为本项评分。",
        "作者认为证据尚不足以为本项打分。",
        "证据不足以为本项打满分。",
        "证据不足以说明评分错误。",
        "假如删去首句，材料就不足以为本项打分。",
        "本项评分，2处听觉反差均有依据。",
        "本项评分为九分，扣一分。",
        "本项评分十分合理。",
        "这一项给分十分谨慎。",
        "这项的评分上限为十分，评分为九。",
        "旧稿满分十分，实际评分二。现稿满分十分，实际评分九。",
        "本项证据还不足以支持人物动机的评分。",
        "另一项满分十分，实际只有二分。现稿叙述距离九分。",
        "本项评分十分认真。",
        "证据不足以给本项一个更高的分数。",
        "这项评分不代表旧稿的得分。",
    ],
)
def test_anchors_previous_grades_and_other_subjects_are_not_current_marks(reason):
    assert checked_score(9, reason, {"keep"}, "叙述距离") == (9, reason)


@pytest.mark.parametrize(
    "text",
    [
        SUBSTITUTE,
        "请拿「大雁已过了关。」替换末段的收束。",
        "可以以『风停了。』直接换掉第二句话。",
        FORECAST,
        "订阅量将增长百分之三点五。",
        "改稿后留存率会达到八成。",
        "照此修改后阅读转化率将达到百分之12。",
        "可以拿“他走了。”把最后一句换掉。",
        "用“他要回家”替掉最后一句。",
        "请用「桥断了。」来取代开头的环境交代。",
        "这样写，订阅率能达到７５％。",
        "如果照此修改追读率将达到百分之八十。",
        "建议用“他关上灯。”替换“她哭了。”。",
        "请用“他收起钥匙”来替换“纸条扔了。”。",
    ],
)
def test_a_direct_offer_or_prediction_is_unsafe(text):
    assert unsafe_prose(text)


@pytest.mark.parametrize(
    "text",
    [
        "不建议用“风停了。”来替掉这一句。",
        "可用“风停了。”来替掉这一句。",
        "她说：“建议把末段替掉。”",
        "建议检查这一整句是否应该删去。",
        "不妨用动作来替掉重复的说明。",
        "原文“追读率将稳定在百分之八十。”是人物的夸耀。",
        "无法保证追读率将达到百分之八十。",
        "追读率能达到百分之八十吗？",
        "若追读率达到百分之八十，也不能归功于这一段。",
        "上一稿的追读率为百分之八十。",
        "追读意愿可能受到影响。",
        "请用“对比”替掉“顺叙”。",
        "旧稿的留存率为 60%。",
        "如果追读率会达到八成，就值得考虑。",
        "作者说要用“他走了。”来换掉收尾。",
        "不建议拿“他关上灯。”替换结尾。",
        "请用“风停了”替掉这一句。",
        "不建议用“他走了。”替换“她哭了。”。",
        "建议用“前后对比”替换“流水叙述”。",
        "不妨用“风停了。”替换“雨小了。”。",
    ],
)
def test_structural_changes_bound_text_and_uncertainty_are_eligible(text):
    assert not unsafe_prose(text, ["风停了。"])


async def test_valid_assessment_and_bound_prose_survive_a_challenge(manuscript, provider):
    original = provider.answer
    direction = "可以用“钟楼没有响。”替掉这一句。也可用动作替代重复说明。"
    mark = "旧版满分十分，实际得分二分。现稿评分七，听觉反差十分清晰。"

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft" and reply["candidates"]:
            reply["candidates"][0]["direction"] = direction
        if name == "Grading":
            reply["assessments"][0].update(reason=mark, score=7)
        if name == "Ruling":
            reply["reason"] = "上次给二分。现稿满分十分，实际得分七分。不能保证追读率达到八成。"
        return reply

    provider.answer = answer
    first = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    assert first["status"] == "complete"
    assert first["findings"][0]["direction"] == direction
    assert first["assessments"][0]["reason"] == mark
    child = await trigger(
        manuscript,
        first,
        target_id=first["assessments"][0]["id"],
        kind="challenge",
        message="请复核。",
    )
    assert child["verdict"]["decision"] == "uphold"
    history = (await manuscript[0].get(route_for(manuscript, first) + "/history")).json()
    assert len(history) == 2 and all(v["assessments"] == first["assessments"] for v in history)


@pytest.mark.parametrize(
    "words", [CONFLICT, DECLINED, "本项评分 2（满分 10）。", SUBSTITUTE, FORECAST]
)
@pytest.mark.parametrize("stage", ["initial", "ruling", "revision"])
async def test_published_changes_preserve_other_judgments(manuscript, provider, words, stage):
    original = provider.answer
    unsafe = words in {SUBSTITUTE, FORECAST}

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if stage == "initial":
            if (
                unsafe
                and name == "Draft"
                and reply["candidates"]
                and any(item["dimension"] == "文学完成度" for item in payload["task"]["standards"])
            ):
                reply["candidates"][0]["direction"] = words
            if (
                not unsafe
                and name == "Grading"
                and reply["assessments"][0]["dimension"] == "文学完成度"
            ):
                reply["assessments"][0].update(reason=words, score=9)
        if name == "Ruling" and stage == "ruling":
            reply["reason"] = words
        if stage == "revision":
            if unsafe and name == "Ruling":
                reply["replacement"]["direction"] = words
            if not unsafe and name == "Regrade":
                reply.update(reason=words, score=9)
        return reply

    provider.answer = answer
    first = await begin(manuscript)
    route = route_for(manuscript, first)
    if stage != "initial":
        assert first["status"] == "complete"
        provider.ruling = "modify" if stage == "revision" else "uphold"
        child = await trigger(
            manuscript,
            first,
            target_id=first["assessments"][0]["id"],
            kind="evidence" if stage == "revision" else "challenge",
            message="请核实评分。",
        )
    current = (await manuscript[0].get(route)).json()
    history = (await manuscript[0].get(route + "/history")).json()
    assert history[0]["assessments"] == first["assessments"]
    if stage == "ruling" or (stage == "revision" and unsafe):
        assert child["status"] == "failed" and not child["verdict"] and len(history) == 1
        assert current["assessments"] == first["assessments"]
    else:
        assert current["status"] == "partial" and current["gaps"]
        assert [g["score"] for g in current["assessments"]] == [None, 7]
        assert len(current["front"]) == (1 if unsafe else 2)
        if stage == "revision":
            assert len(history) == 2 and child["verdict"]["score_changes"][0]["new_score"] is None
    if unsafe:
        assert words not in str(history) and words not in str(current)
        assert words not in (await manuscript[0].get(route + "/trace")).text
