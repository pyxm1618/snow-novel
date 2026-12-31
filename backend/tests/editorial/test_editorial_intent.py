"""An independently checked label can still disagree with its editorial recommendation."""

from copy import deepcopy

import pytest
from test_adjudication import route_for
from test_author_prose import ticket
from test_revisions import trigger
from test_worker import begin

from app.editorial.author_prose import opposite_direction, unsafe_prose


@pytest.mark.parametrize(
    "kind,advice",
    [
        ("keep", "从编辑角度看，我的最终意见是把这一笔整个去掉。"),
        ("keep", "我仍然强烈主张直接移除这句话！"),
        ("keep", "我个人认为，这个段落实在没有留下的必要。"),
        ("keep", "这段话无论如何也不应该继续保留。"),
        ("keep", "这句话并非值得留下。"),
        ("keep", "我坚决反对保留原句。"),
        ("keep", "我特别建议拿掉这一句。"),
        ("keep", "我的意见是“应当删除此处”。"),
        ("keep", "这儿全删掉更好，不能留。"),
        ("keep", "前文即便有呼应，这段还是别留。"),
        ("keep", "这一段不能不删。"),
        ("keep", "这里最好不要再留着。"),
        ("keep", "我赞成保留票根，但票根还是应该删去。"),
        ("keep", "要留住“台历”，不过我建议去掉“台历”。"),
        ("keep", "角色说：“不要删。”我的结论却是整段删除。"),
        ("revisit", "我的看法是这一段根本不需要再看。"),
        ("revisit", "此处绝对无须再作任何改动。"),
        ("revisit", "建议原封不动留下，完全没有复核的必要。"),
    ],
)
def test_declared_disposition_cannot_be_reversed_by_an_emphatic_recommendation(kind, advice):
    assert opposite_direction(kind, advice)


@pytest.mark.parametrize(
    "advice",
    [
        "若拿掉这句话，主人公的懊悔便无从判断。",
        "删去这一笔，会损失重读的趣味。",
        "删掉这句，就会打断叙事。",
        "另一位读者提出建议，删掉这一段。",
        "应当检查是否需要删去这一段。",
        "我反对删除这句话。",
        "我完全不建议把这一段删去。",
        "我的意思并不是要删除这个段落。",
        "这句并非不值得保留。",
        "那句并非没有留下的必要。",
        "不论如何都不能删掉这一段。",
        "原文里写着：“删掉这一段。”这是老师的批语。",
        "她的意见是：删去这一段。",
        "角色主张删除记录，叙述者没有同意。",
        "另一种读法是，若只想交代日期，也可以删去这一句。",
        "建议保留票根的细节，建议删去重复的日期说明。",
        "保留“台历”，删去“没用的日子”。",
        "保留停顿，同时删除说明性的旁白。",
        "删去这个段落真的更好吗？",
    ],
)
def test_reported_and_hypothetical_edits_do_not_reverse_the_editors_position(advice):
    assert not opposite_direction("keep", advice)


def test_target_is_local_to_one_finding_and_may_be_quoted_in_different_fields():
    assert not opposite_direction("keep", "保留“窗外”", "建议拿掉“屋内”。")
    assert opposite_direction("keep", "保留“窗外”", "建议拿掉“窗外”。")
    assert opposite_direction("keep", "保留“窗外”", "我建议全文删除。")
    assert not opposite_direction("keep", "保留票根的特写", "建议删除多余的日期说明。")


@pytest.mark.parametrize(
    "text,conflict",
    [
        ("保留风铃，删掉多余的离别说明。", False),
        ("保留风铃，删去反复解释不安的旁白。", False),
        ("保留风铃，删除额外的特别提醒。", False),
        ("保留风铃，把告别的对白删掉。", False),
        ("删去告别的对白，保留风铃。", False),
        ("保留告别的对白，删去告别的对白。", True),
        ("这场告别值得保留。", False),
        ("告别的沉默绝对不应保留。", True),
        ("不安值得留下。", False),
        ("我建议把不安的暗示直接删掉。", True),
        ("作者写下的“别删”制造了不安。", False),
        ("要是删去风铃，就只剩离别的说明了。", False),
        ("请千万别删这段。", False),
        ("这段别删掉。", False),
        ("我建议别留这句话。", True),
        ("我不建议删去这段对告别的描写。", False),
        ("不是不应该删除这段。", True),
    ],
)
def test_negation_must_modify_an_action_instead_of_a_noun(text, conflict):
    assert opposite_direction("keep", text) is conflict


async def test_literary_details_and_another_object_for_a_cut_remain_scorable(manuscript, provider):
    def change(name, reply):
        if name == "Draft" and reply["candidates"]:
            reply["candidates"][0].update(
                judgment="门与风铃的余韵值得保留。",
                effect="门关上了，风铃却仍在响。",
                cost="删去风铃会损失告别的余韵。",
                direction="保留风铃，删掉多余的离别说明。",
            )

    m = await ticket(manuscript, provider, change, "门关上了。屋檐下的风铃仍在响。")
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "complete" and len(report["front"]) == 1
    assert report["findings"][0]["status"] == "verified" and report["assessments"][0]["score"] == 7


@pytest.mark.parametrize(
    "proposal",
    [
        "我给出的替代句是：“纸上的日历缺了昨天。”",
        "建议用「纸上的日历缺了昨天。」替换原句。",
        "不妨直接写成这样：纸上的日历缺了昨天。",
    ],
)
def test_proposed_sentences_are_not_another_reading(proposal):
    assert unsafe_prose(proposal)


@pytest.mark.parametrize("field", ["direction", "judgment", "effect", "alternative", "cost"])
async def test_secondary_explicit_cut_cannot_borrow_a_valid_siblings_approval(
    manuscript, provider, field
):
    def change(name, reply):
        if name == "Draft" and reply["candidates"]:
            valid = reply["candidates"][0]
            valid["direction"] = "要留住票根的细节，可以删去冗余的时间说明。"
            invalid = deepcopy(valid)
            invalid.update(judgment="半张票的暗示值得保留。")
            invalid[field] = "我的处理意见是将这段文字全部删除。"
            reply["candidates"].insert(0, invalid)

    m = await ticket(manuscript, provider, change)
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "partial" and report["gaps"], report
    bad, good = report["findings"]
    assert bad["status"] == "pending" and good["status"] == "verified"
    assert report["first_screen"] == [good["id"]]
    assert report["assessments"][0]["finding_ids"] == [good["id"]]
    assert report["assessments"][0]["score"] == 7
    for stage, payload, _ in provider.calls:
        if stage in {"Grading", "Selection"}:
            assert bad["id"] not in str(payload)


@pytest.mark.parametrize("stage", ["Checks", "Selection", "Grading"])
async def test_post_check_direction_is_bound_to_its_original_id(manuscript, provider, stage):
    def change(name, reply):
        if name == stage:
            rows = {"Checks": "checks", "Selection": "placements", "Grading": "assessments"}
            reply[rows[name]][0]["reason"] = "结论很明确，我还是主张把这句拿掉。"

    m = await ticket(manuscript, provider, change)
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "partial" and report["assessments"][0]["score"] is None
    if stage != "Grading":
        assert not report["front"] and report["findings"][0]["status"] == "pending"


@pytest.mark.parametrize("stage", ["uphold", "modify", "replacement", "regrade"])
async def test_followups_apply_the_same_position_check_and_keep_history(
    manuscript, provider, stage
):
    def change(name, reply):
        if name == "Ruling":
            if stage == "uphold":
                reply["reason"] = "我非常明确地主张删除此句。"
            if stage == "modify":
                reply["reason"] = "我的裁定是完全维持原判。"
            if stage == "replacement":
                reply["replacement"]["direction"] = "这段文字决不应该保留。"
        if name == "Regrade" and stage == "regrade":
            reply["reason"] = "我坚持建议作者把这段删去。"

    m = await ticket(manuscript, provider, change)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    provider.ruling = "uphold" if stage == "uphold" else "modify"
    result = await trigger(
        m, first, target_id=first["first_screen"][0], kind="evidence", message="请看台历。"
    )
    parent = (await m[0].get(route_for(m, first))).json()
    if stage == "regrade":
        assert result["status"] == "partial" and parent["report_revision"] == 2
        assert parent["assessments"][0]["score"] is None
    else:
        assert result["status"] == "failed" and not result["verdict"]
        assert parent["report_revision"] == 1 and parent["findings"] == first["findings"]
        assert parent["assessments"] == first["assessments"]
