"""A model-approved sentence is still new prose when supplied as a rewrite."""

import pytest
from test_adjudication import route_for
from test_author_prose import EXCERPT, ticket
from test_revisions import trigger
from test_worker import begin

from app.editorial.author_prose import unsafe_prose

OFFER = "开篇不妨写作：「汽笛惊起一群白鸟。」"


@pytest.mark.parametrize(
    "text",
    [
        OFFER,
        "把这句写作“她数着远去的车厢。”",
        "末段可 以 写 作 ： \n她数着远去的车厢。",
        "建议写作以下这句话：『她数着远去的车厢。』",
        "结尾建议写作 “她数着远去的车厢” 。",
        "第一句写作：她数着远去的车厢。",
        "新稿如下：她数着远去的车厢。",
        "我给一个示范版本：“她数着远去的车厢。”",
        "我来示范一句：“她数着远去的车厢。”",
        "试写一段：她数着远去的车厢。",
        "末句可以写作“她数着远去的车厢”",
        "开头重写为：“她数着远去的车厢。”",
        "建议将末句换为下面这句：她数着远去的车厢。",
        "如果想强调等待，末句可写作“她数着远去的车厢。”，让时间更具体。",
    ],
)
def test_offered_sentence(text):
    assert unsafe_prose(text, [EXCERPT])


@pytest.mark.parametrize(
    "text",
    [
        f"末句建议写作：“{EXCERPT}”",
        f"开头写作： {EXCERPT}",
        "建议写作时保留车票的细节。",
        "谈谈写作：“省略有时更有力量。”",
        "这里可以写作“留白”吗？",
        "作者建议写作：“车厢空了。”",
        "如果末句写作“车厢空了。”，等待的意味就淡了。",
        "不能确定末句是否写作“车厢空了。”",
        "末句是否可以写作“车厢空了。”",
        "我无法确定结尾写作“车厢空了。”",
        "这种手法可以写作“留白”。",
        "不建议把它写作“车厢空了。”",
        "建议分析这句话：“她为何没有登车？”",
        "可从写作手法入手：注意车票和台历的关系。",
    ],
)
def test_evidence_craft_and_uncertainty(text):
    assert not unsafe_prose(text, [EXCERPT])


@pytest.mark.parametrize(
    "field", ["judgment", "effect", "priority_reason", "condition", "direction"]
)
async def test_only_the_offending_critique_is_held(manuscript, provider, field):
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if (
            name == "Draft"
            and reply["candidates"]
            and any(item["dimension"] == "文学完成度" for item in payload["task"]["standards"])
        ):
            reply["candidates"][0][field] = OFFER
        return reply

    provider.answer = answer
    first = await begin(manuscript)
    route = route_for(manuscript, first)
    current = (await manuscript[0].get(route)).raise_for_status().json()
    assert current["status"] == "partial" and len(current["front"]) == 1
    assert [g["score"] for g in current["assessments"]] == [None, 7]
    assert OFFER not in str(current)
    assert OFFER not in (await manuscript[0].get(route + "/trace")).raise_for_status().text


@pytest.mark.parametrize("stage", ["Checks", "Ruling"])
async def test_review_and_feedback_cannot_introduce_a_draft(manuscript, provider, stage):
    def change(name, reply):
        if name == stage == "Checks":
            reply["checks"][0]["reason"] = OFFER
        if name == stage == "Ruling":
            reply["replacement"]["direction"] = OFFER

    m = await ticket(manuscript, provider, change)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    route = route_for(m, first)
    if stage == "Checks":
        assert first["status"] in {"failed", "partial"} and not first["front"]
    else:
        assert first["status"] == "complete"
        provider.ruling = "modify"
        child = await trigger(
            m, first, target_id=first["first_screen"][0], kind="evidence", message="请再看车票。"
        )
        assert child["status"] == "failed" and not child["verdict"] and OFFER not in str(child)
        history = (await m[0].get(route + "/history")).raise_for_status().json()
        assert len(history) == 1 and history[0]["findings"] == first["findings"]
        assert history[0]["assessments"] == first["assessments"]
    assert OFFER not in (await m[0].get(route)).raise_for_status().text
    assert OFFER not in (await m[0].get(route + "/trace")).raise_for_status().text


async def test_bound_sentence_and_craft_advice_still_publish(manuscript, provider):
    direction = f"末句可以写作“{EXCERPT}”，保留原有的停顿。"

    def change(name, reply):
        if name == "Draft" and reply["candidates"]:
            reply["candidates"][0].update(
                direction=direction, judgment="写作上，半张车票留下去向的疑问。"
            )

    m = await ticket(manuscript, provider, change)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    current = (await m[0].get(route_for(m, first))).raise_for_status().json()
    assert current["status"] == "complete" and current["front"][0]["quote"] == EXCERPT
    assert current["findings"][0]["direction"] == direction
    assert current["assessments"][0]["score"] == 7
