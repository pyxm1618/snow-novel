"""Only distinct, grounded proposals contribute to the first screen."""

from copy import deepcopy

import pytest
from test_adjudication import route_for
from test_revisions import edit, trigger
from test_worker import begin


@pytest.mark.parametrize("case", ["same_index", "same_passage", "same_fact", "two_sides"])
async def test_a_conflict_needs_two_distinct_facts_with_their_own_sources(
    manuscript, provider, case
):
    first = "正午，印蜡完整无损。"
    second = "同一时刻，这枚印蜡已经碎裂。"
    m = await edit(manuscript, first + second)
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft":
            c = reply["candidates"][0]
            left = {
                "subject": "印蜡",
                "predicate": "呈现",
                "object": "完好",
                "time": "正午",
                "channel": "objective",
                "source": 0,
                "positive": True,
            }
            right = {**left, "object": "碎裂", "source": 1}
            quotes = [first, second]
            if case == "same_index":
                right["source"] = 0
            elif case == "same_passage":
                quotes[1] = first.rstrip("。")
            elif case == "same_fact":
                right["object"] = left["object"]
            c.update(
                kind="conflict",
                judgment="印蜡在同一时刻既完好又碎裂。",
                direction="核对是否同一枚印蜡。",
                premises=[left, right],
                evidence=[{"ref": "p1", "quote": q} for q in quotes],
            )
        if name == "Checks":
            reply["checks"][0]["premises"] = [True, True]
        return reply

    provider.answer = answer
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    trace = (await m[0].get(route_for(m, report) + "/trace")).json()
    assert len(trace["decisions"]) == 1
    if case == "two_sides":
        assert report["status"] == "complete" and report["front"][0]["quote"] == first
        assert report["assessments"][0]["score"] == 7
    else:
        assert report["status"] == "partial" and not report["front"]
        assert report["assessments"][0]["score"] is None
        assert trace["decisions"][0]["status"] == "failed"
        assert not any(stage == "Grading" for stage, *_ in provider.calls)


@pytest.mark.parametrize(
    "case", ["copied", "contradiction", "explained", "local", "dispute", "unnominated", "merged"]
)
async def test_disposition_of_independent_keep_and_revisit_candidates(manuscript, provider, case):
    m = await edit(manuscript, "雨还在下。钟楼没有响。", "他推门，又推门，第三次推门。")
    original = provider.answer
    detail_reason = "推门时的重复只影响动作节奏，听觉落差更直接决定本次等待感。"

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft":
            second = deepcopy(reply["candidates"][0])
            if case != "merged":
                second.update(
                    kind="revisit",
                    judgment="推门的反复没有推进等待。",
                    evidence=[{"ref": "p2", "quote": "他推门，又推门，第三次推门。"}],
                    premises=[],
                    effect="三次推门没有新增回应。",
                    condition="若期待随动作逐次加深。",
                    direction="核对三次推门的区别。",
                    priority_reason=detail_reason if case == "explained" else "决定下一次推门是否仍有悬念。",
                    alternative="或是为了强调徒劳。",
                    cost="压缩可能削弱焦急感。",
                    impact="local" if case == "local" else "core",
                )
            if case == "copied":
                second["priority_reason"] = reply["candidates"][0]["priority_reason"]
            reply["candidates"].append(second)
        if name == "Checks" and case != "merged":
            reply["checks"][1]["premises"] = []
        if name == "Grading" and case != "unnominated":
            reply["nominations"] = [c["id"] for c in payload["verified"]]
        if name == "Selection":
            reply["first"] = reply["first"][:1]
            if case == "explained":
                reply["placements"][1]["reason"] = detail_reason
            if case == "contradiction":
                reply["placements"][0]["reason"] = "应当整段删去。"
            if case == "dispute":
                reply["disputes"] = [{"ids": [payload["entries"][1]["id"]], "reason": "目标待核"}]
        return reply

    provider.answer = answer
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    trace = (await m[0].get(route_for(m, report) + "/trace")).json()
    assert len(trace["decisions"]) == 2
    assert [item["id"] for item in report["front"]] == report["first_screen"]
    assert sum(name == "Selection" for name, *_ in provider.calls) == 1
    ids = [item["id"] for item in report["findings"]]
    if case == "contradiction":
        assert report["status"] == "partial" and report["first_screen"] == [ids[1]]
        assert report["assessments"][0]["score"] is None
    elif case == "copied":
        assert report["status"] == "complete" and report["first_screen"] == ids
    else:
        assert report["first_screen"] == ids[:1]
        assert report["assessments"][0]["score"] == 7
        if case == "explained":
            assert any(
                d["where"] == "detail" and d["reason"] == detail_reason for d in trace["decisions"]
            )
        if case == "merged":
            assert len(ids) == 1 and any(d["status"] == "merged" for d in trace["decisions"])
    if case in {"copied", "contradiction"}:
        assert report["front"][-1]["cost"] == "压缩可能削弱焦急感。"
        assert report["front"][-1]["quote"] == "他推门，又推门，第三次推门。"


@pytest.mark.parametrize("mode", ["verify", "feedback"])
@pytest.mark.parametrize("decision", ["uphold", "disagree"])
async def test_opposition_alone_cannot_ground_an_uphold_even_without_a_prior_hold(
    manuscript, provider, mode, decision
):
    initial = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    assert initial["status"] == "complete"
    provider.ruling = decision
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Grounding":
            assert len(reply["links"]) == 1
            reply["links"][0].update(
                relation="opposes", reason="唯一引文只支持另一种解释，未支持原判断。"
            )
        return reply

    provider.answer = answer
    options = {} if mode == "verify" else {"kind": "challenge", "message": "请核对原判断。"}
    result = await trigger(
        manuscript, initial, mode, target_id=initial["first_screen"][0], **options
    )
    assert any(stage == "Grounding" for stage, *_ in provider.calls)
    root = route_for(manuscript, initial)
    history = (await manuscript[0].get(root + "/history")).json()
    if decision == "disagree":
        assert result["status"] == "complete" and result["verdict"]["decision"] == "disagree"
        assert len(history) == 2 and history[0]["assessments"] == history[1]["assessments"]
        return
    assert result["status"] == "failed" and not result["verdict"]
    assert len(history) == 1 and history[0]["assessments"] == initial["assessments"]
    if mode == "verify":
        assert result["verification"] == "incomplete"


@pytest.mark.parametrize("separate_claims", [True, False])
async def test_support_cannot_transfer_between_claims_but_a_counterexample_can_coexist(
    manuscript, provider, separate_claims
):
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft":
            finding = reply["candidates"][0]
            finding["premises"] = []
            if separate_claims:
                another = deepcopy(finding)
                another["judgment"] = "雨一直下，等候的时间感可信。"
                reply["candidates"].append(another)
        if name == "Checks":
            for check in reply["checks"]:
                check["premises"] = []
        if name == "Grading":
            reply["assessments"][0]["finding_ids"] = [f["id"] for f in payload["verified"]]
        if name == "Draft" and not separate_claims:
            for candidate in reply["candidates"]:
                candidate["alternative"] = "雨声也可以理解成天气描写。"
        if name == "Ruling":
            reply["difference"] = "雨声也可以理解成天气描写。"
            if not separate_claims:
                reply["evidence"].append({"ref": "p1", "quote": "雨还在下。"})
        if name == "Grounding":
            assert len(reply["links"]) == 2
            reply["links"][1]["relation"] = "opposes"
        return reply

    provider.answer = answer
    initial = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    grade = initial["assessments"][0]
    assert len(grade["finding_ids"]) == (2 if separate_claims else 1)
    result = await trigger(
        manuscript, initial, target_id=grade["id"], kind="challenge", message="请对照两种声音。"
    )
    trace = (await manuscript[0].get(route_for(manuscript, result) + "/trace")).json()
    links = next(s["links"] for s in trace["seals"] if s["stage"] == "ruling_grounding")
    assert {link["relation"] for link in links} == {"supports", "opposes"}
    history = (await manuscript[0].get(route_for(manuscript, initial) + "/history")).json()
    if separate_claims:
        assert result["status"] == "failed" and len(history) == 1
    else:
        assert result["status"] == "complete" and len(history) == 2
        assert "天气描写" in result["verdict"]["difference"]
