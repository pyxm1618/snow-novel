"""Check observable contradictions even when all semantic checks say supported."""

import pytest
from test_adjudication import route_for
from test_revisions import edit, trigger
from test_worker import begin

EXCERPT = "她把半张车票压在台历下。"
REWRITE = "可以改写为：「行李箱里的蝴蝶第一次展开翅膀。」"


async def ticket(manuscript, provider, change=None, excerpt=EXCERPT):
    m = await edit(manuscript, excerpt)
    original = provider.answer

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Draft" and result["candidates"]:
            result["candidates"][0].update(
                evidence=[{"ref": "p1", "quote": excerpt}],
                premises=[],
                judgment="票只剩半张，留下了去向的疑问。",
                effect="台历把离开的念头拖回了眼前。",
                direction="检查票根的去向。",
                condition="若想让人先猜测谁要离开。",
                priority_reason="影响读者对归期的期待。",
                alternative="也可能只是在收拾桌面。",
                cost="若删去会损失读者主动猜测的机会。",
            )
        if name == "Checks":
            for check in result["checks"]:
                check.update(premises=[], reason="已核对车票和台历。")
        if name == "Ruling":
            result.update(evidence=[{"ref": "p1", "quote": excerpt}])
            if result["replacement"]:
                result["replacement"].update(
                    evidence=result["evidence"],
                    premises=[],
                    judgment="半张票只留下了去向的疑问。",
                )
        if change:
            change(name, result)
        return result

    provider.answer = answer
    return m


@pytest.mark.parametrize(
    "field",
    [
        "dimension",
        "judgment",
        "direction",
        "effect",
        "alternative",
        "priority_reason",
        "condition",
        "cost",
    ],
)
async def test_a_replacement_sentence_is_removed_in_every_candidate_field(
    manuscript, provider, field
):
    def change(name, reply):
        if name == "Draft" and reply["candidates"]:
            reply["candidates"][0][field] = REWRITE

    m = await ticket(manuscript, provider, change)
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "partial" and not report["findings"] and not report["front"]
    assert report["assessments"][0]["score"] is None and REWRITE not in str(report)
    trace = (await m[0].get(route_for(m, report) + "/trace")).json()
    assert trace["decisions"][0]["status"] == "failed" and REWRITE not in str(trace)


@pytest.mark.parametrize(
    "stage,field,words",
    [
        ("Draft", "judgment", "这一笔完全没有保留的必要。"),
        ("Draft", "direction", "请把这段直接删掉。"),
        ("Draft", "priority_reason", "此句应该整句删除。"),
        ("Checks", "reason", "不建议留下这一段。"),
        ("Selection", "reason", "应删掉此处。"),
    ],
)
async def test_an_explicit_opposite_instruction_suspends_the_finding(
    manuscript, provider, stage, field, words
):
    def change(name, reply):
        if name == stage:
            key = {"Draft": "candidates", "Checks": "checks", "Selection": "placements"}[name]
            reply[key][0][field] = words

    m = await ticket(manuscript, provider, change)
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "partial" and not report["first_screen"] and not report["front"]
    assert report["findings"][0]["status"] == "pending" and report["gaps"]
    assert report["assessments"][0]["score"] is None


@pytest.mark.parametrize(
    "reason",
    ["没有足够的依据，暂时不能打分。", "本维度不适用。", "本项只给三分。", "此处不应保留。"],
)
async def test_an_unscorable_reason_holds_only_its_own_grade(manuscript, provider, reason):
    def change(name, reply):
        if name == "Grading" and reply["assessments"][0]["dimension"] == "文学完成度":
            reply["assessments"][0].update(score=9, reason=reason)

    m = await ticket(manuscript, provider, change)
    report = await begin(m)
    assert report["status"] == "partial" and report["gaps"]
    assert [s["score"] for s in report["assessments"]] == [None, 7]
    assert report["front"] and report["assessments"][0]["reason"]


async def test_regrading_cannot_restore_a_number_that_its_own_reason_denies(manuscript, provider):
    def change(name, reply):
        if name == "Regrade":
            reply.update(reason="这次暂不给分，另需回查前文。", score=8)

    m = await ticket(manuscript, provider, change)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    provider.ruling = "modify"
    result = await trigger(
        m, first, target_id=first["first_screen"][0], kind="evidence", message="请再看票根。"
    )
    parent = (await m[0].get(route_for(m, first))).json()
    assert result["status"] == "partial" and parent["report_revision"] == 2, result["error"]
    assert parent["assessments"][0]["score"] is None
    delta = parent["verdict"]["score_changes"][0]
    assert delta["previous_score"] == 7 and delta["new_score"] is None


@pytest.mark.parametrize(
    "fault", ["common", "difference", "reason", "replacement", "contradiction", "decision"]
)
async def test_invalid_ruling_keeps_the_original_history(manuscript, provider, fault):
    def change(name, reply):
        if name != "Ruling":
            return
        if fault == "replacement":
            reply["replacement"]["condition"] = REWRITE
        elif fault == "contradiction":
            reply["replacement"]["direction"] = "建议删除这一句。"
        elif fault == "decision":
            reply["reason"] = "维持原判，不作任何修改。"
        else:
            reply[fault] = REWRITE

    m = await ticket(manuscript, provider, change)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    provider.ruling = "modify"
    result = await trigger(
        m, first, target_id=first["first_screen"][0], kind="evidence", message="请再看票根。"
    )
    parent = (await m[0].get(route_for(m, first))).json()
    assert result["status"] == "failed" and not result["verdict"], result
    assert parent["report_revision"] == 1 and parent["findings"] == first["findings"]
    assert parent["assessments"] == first["assessments"]
    assert REWRITE not in str(result) and REWRITE not in str(parent)


@pytest.mark.parametrize(
    "stage", ["Checks", "Selection", "Grading", "inspections", "gaps", "Impression"]
)
async def test_model_cannot_publish_a_new_sentence_through_other_fields(
    manuscript, provider, stage
):
    def change(name, reply):
        if name == "Draft" and stage == "inspections" and reply["inspections"]:
            reply["inspections"][0]["reason"] = REWRITE
        if name == "Draft" and stage == "gaps":
            reply["gaps"] = [REWRITE]
        if name == stage == "Impression":
            reply["question"] = REWRITE
        if name == stage and stage in {"Checks", "Selection", "Grading"}:
            key = {"Checks": "checks", "Selection": "placements", "Grading": "assessments"}[stage]
            reply[key][0]["reason"] = REWRITE

    m = await ticket(manuscript, provider, change)
    options = {}
    if stage == "Impression":
        options.update(
            mode="reader", end={"paragraph_id": m[2]["paragraphs"][0]["id"], "offset": len(EXCERPT)}
        )
    report = await begin(m, **options)
    assert report["status"] in {"failed", "partial"} and REWRITE not in str(report)
    trace = (await m[0].get(route_for(m, report) + "/trace")).json()
    assert REWRITE not in str(trace)


async def quoted_words_review(manuscript, provider, proof):
    """The controlled editor must independently bind the actual cited words."""
    excerpt = "页边写着“应当删去”和“无法评分”，背面写着改成：「车票已失效。」"
    reason = "原文“无法评分”四字让读者掌握的证据不足以辨认笔迹，正好制造悬念。"
    quoted = "无法评分"

    def change(name, reply):
        if name == "Draft" and reply["candidates"]:
            reply["candidates"][0].update(
                judgment="“应当删去”几个字制造了悬念。",
                alternative="另一种读法是，若想突出背面的字，也可删去正面的批注。",
                cost="删去这段会损失反差。",
                direction="不建议删除批注，先核实谁写下了这句话。",
            )
        if name == "Grading":
            reply["assessments"][0].update(reason=reason)

    m = await ticket(manuscript, provider, change, excerpt)
    original = provider.answer
    reviewed = []

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name != "Selection":
            return result
        entries = {item["id"]: item for item in payload["entries"]}
        for review in result["score_reviews"]:
            if review["grade_id"] != "focused.score.0":
                continue
            audit = review["audit"]
            assert audit["text"] == reason and audit["score"] == 7
            assert not audit.get("quotations")
            sources = [
                source
                for source in entries[review["opinion_id"]]["reason_sources"]
                if source["quote"] == excerpt
            ]
            assert len(sources) == 1
            source = sources[0]
            assert source["quote"].count(quoted) == reason.count(quoted) == 1
            reviewed.append(review["grade_id"])
            if proof == "omitted":
                continue
            assert proof in {"correct", "shifted_source", "shifted_reason"}
            audit["quotations"] = [
                {
                    "start": reason.index("“" + quoted + "”") + (proof == "shifted_reason"),
                    "text": quoted,
                    "sources": [
                        {
                            "source_id": source["source_id"],
                            "start": source["quote"].index(quoted) + (proof == "shifted_source"),
                            "quote": quoted,
                        }
                    ],
                }
            ]
        return result

    provider.answer = answer
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert reviewed, "The actual score review must be reached"
    return m, report, excerpt, reason


async def test_quoted_words_conditional_loss_and_critical_readings_remain_eligible(
    manuscript, provider
):
    _, report, excerpt, _ = await quoted_words_review(manuscript, provider, "correct")
    assert report["status"] == "complete" and report["front"][0]["quote"] == excerpt, report
    assert report["assessments"][0]["score"] == 7


@pytest.mark.parametrize("proof", ["omitted", "shifted_source", "shifted_reason"])
async def test_quoted_words_without_exact_independent_binding_hold_only_the_score(
    manuscript, provider, proof
):
    from app.editorial.publication import GRADE_INSUFFICIENT

    m, report, excerpt, reason = await quoted_words_review(manuscript, provider, proof)
    assert report["status"] == "partial" and report["front"][0]["quote"] == excerpt, report
    assert report["findings"][0]["status"] == "verified"
    assert report["assessments"][0]["score"] is None
    assert report["assessments"][0]["reason"] == GRADE_INSUFFICIENT
    assert reason not in str(report)
    trace = (await m[0].get(route_for(m, report) + "/trace")).raise_for_status().json()
    assert reason not in str(trace)


async def test_a_supported_revisit_can_recommend_a_cut_without_writing_prose(manuscript, provider):
    def change(name, reply):
        if name == "Draft":
            reply["candidates"][0].update(
                kind="revisit",
                judgment="车票去向已有交代，这一笔重复。",
                direction="建议删去重复说明。",
            )

    m = await ticket(manuscript, provider, change)
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "complete" and report["front"]
    assert report["findings"][0]["kind"] == "revisit"
