"""Intersections of evidence scope, chronology and adjudication using synthetic manuscripts."""

from copy import deepcopy

import pytest
from test_adjudication import route_for
from test_boundaries import selection
from test_proofs import reveal
from test_revisions import edit, trigger
from test_worker import begin

from app.editorial.verification import additional_text, same_passage


def test_quote_novelty_uses_codepoint_intervals_in_one_edition():
    first = {
        "chapter_id": "c",
        "version": 1,
        "paragraph_id": "p",
        "start": 3,
        "end": 6,
        "quote": "会起风",
    }
    later = {**first, "start": 0, "end": 7, "quote": "山口不会起风。"}
    # Only the uncovered characters can establish an additional fact.
    assert same_passage(first, later) and additional_text(later, [first])
    assert not additional_text({**first, "quote": "会起风？！", "end": 8}, [first])
    assert not additional_text(later, [first, {**first, "quote": "山口不", "start": 0, "end": 3}])
    for field, value in (("chapter_id", "d"), ("version", 2), ("paragraph_id", "other")):
        assert additional_text({**first, field: value}, [first])
        assert not same_passage(first, {**first, field: value})
    assert not same_passage(first, {**first, "start": 17, "end": 20})


@pytest.mark.parametrize("kind", ["plan", "evidence"])
async def test_no_new_facts_from_widening_quote_punctuation(manuscript, provider, kind):
    initial = provider.answer

    def widen(name, payload, system):
        result = initial(name, payload, system)
        if name == "Draft" and result["candidates"]:
            result["candidates"][0]["evidence"] = [{"ref": "p1", "quote": "钟楼没有响"}]
        if name == "Ruling":
            result.update(decision="withdraw", basis="new_text")
        return result

    provider.answer = widen
    first = await begin(manuscript)
    result = await trigger(
        manuscript, first, kind=kind, target_id=first["first_screen"][0], message="请核对沉默的缘由"
    )
    assert result["verdict"]["decision"] == "unknown"
    assert result["assessments"] == first["assessments"] and result["findings"] == first["findings"]


@pytest.mark.parametrize("entry", ["new", "rereview"])
async def test_trimmed_quote_does_not_hide_a_reversal(manuscript, provider, entry):
    original = await begin(manuscript)
    base = provider.answer

    def narrow(name, payload, system):
        answer = base(name, payload, system)
        if name == "Draft" and answer["candidates"]:
            answer["candidates"][0]["evidence"][0]["quote"] = "钟楼没有响"
        return answer

    provider.answer = narrow
    provider.reverse = True
    current = (
        await begin(manuscript)
        if entry == "new"
        else await trigger(manuscript, original, "rereview")
    )
    assert current["status"] == "partial" and not current["first_screen"]
    assert all(g["score"] is None for g in current["assessments"])
    trace = (await manuscript[0].get(route_for(manuscript, current) + "/trace")).json()
    assert (
        len(next(d["reversals"] for d in trace["dependencies"] if d["stage"] == "stability")) == 2
    )


@pytest.mark.parametrize("fault", ["other_opinion", "unrelated_extra", "semantic", "omitted_link"])
async def test_each_independent_citation_must_support_the_question(manuscript, provider, fault):
    m = await edit(manuscript, "雨还在下。钟楼没有响。", "水闸重新开放了。")
    first = await begin(m)
    provider.calls.clear()
    base = provider.answer

    def vary(name, payload, system):
        answer = base(name, payload, system)
        remote = {"ref": "p2", "quote": "水闸重新开放了。"}
        if name == "Draft" and fault == "other_opinion":
            wrong = deepcopy(answer["candidates"][0])
            wrong.update(
                dimension="通航秩序", evidence=[remote], judgment="水闸开放缓和了紧张气氛。"
            )
            wrong["premises"][0].update(subject="水闸", predicate="开放", object="航道")
            answer["candidates"].append(wrong)
        if name == "Ruling":
            if fault == "other_opinion":
                answer["evidence"] = [remote]
            if fault == "unrelated_extra":
                answer["evidence"].append(remote)
            answer.update(decision="withdraw", basis="misreading")
        if name == "Grounding":
            if fault == "semantic":
                answer["links"][0]["relation"] = "unrelated"
            if fault == "omitted_link":
                answer["links"] = []
        return answer

    provider.answer = vary
    child = await trigger(m, first, "verify", target_id=first["assessments"][0]["id"])
    assert child["verification"] == "incomplete" and not child["verdict"], child
    assert any(name == "Ruling" for name, _, _ in provider.calls)
    assert (await m[0].get(route_for(m, first))).json()["report_revision"] == 1


@pytest.mark.parametrize("decision", ["uphold", "withdraw", "modify"])
async def test_a_later_witness_is_not_sent_as_a_basis_for_an_earlier_judgment(
    manuscript, provider, decision
):
    later = "修钟人随后说是自己卸下了钟摆。"
    m = await edit(manuscript, "雨还在下。钟楼没有响。" + later)
    reveal(provider, "valid")
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    assert first["status"] == "complete"
    base = provider.answer
    provider.calls.clear()

    def cite_late(name, payload, system):
        answer = base(name, payload, system)
        if name == "Ruling":
            answer.update(
                evidence=[{"ref": "p1", "quote": later}], basis="misreading", decision=decision
            )
        return answer

    provider.answer = cite_late
    chapter = m[2]
    evidence = {
        "chapter_id": chapter["id"],
        "version": chapter["version"],
        "paragraph_id": chapter["paragraphs"][0]["id"],
        "start": 11,
        "end": 11 + len(later),
        "quote": later,
    }
    child = await trigger(
        m,
        first,
        kind="evidence",
        target_id=first["first_screen"][0],
        message=later,
        evidence=[evidence],
    )
    assert child["status"] == "failed" and "截止" in child["error"]
    assert not any(later in str(p) for n, p, _ in provider.calls)
    root = (await m[0].get(route_for(m, first))).json()
    assert root["report_revision"] == 1 and root["findings"] == first["findings"]


@pytest.mark.parametrize("joined", [True, False])
async def test_first_claim_requires_a_matched_join_even_at_an_approved_cut(
    manuscript, provider, joined
):
    m = await edit(manuscript, "他问，雨还在下。钟楼没有响。")
    base = provider.answer

    def answer(name, payload, system):
        if name == "Earlier":
            return {
                "status": "not_established",
                "checked_aliases": True,
                "checked_reports": True,
                "reason": "逐项核过前文",
                "evidence": [],
            }
        result = base(name, payload, system)
        if name == "Draft" and result["candidates"]:
            result["candidates"][0].update(extent="first", perspective="reader", cut_id="selected")
        if name == "Checks" and not joined:
            result["checks"][0]["joins"] = []
        return result

    provider.answer = answer
    result = await selection(m, 3, 14)
    if joined:
        assert result["status"] == "complete" and len(result["first_screen"]) == 2, result
    else:
        assert result["status"] == "partial" and not result["first_screen"]
        assert all("接缝" in f["reason"] for f in result["findings"])


@pytest.mark.parametrize("role", ["evidence", "counter"])
async def test_irrelevant_individual_citation_is_not_hidden_by_an_overall_yes(
    manuscript, provider, role
):
    m = await edit(manuscript, "雨还在下。钟楼没有响。", "潮水退尽，远处的渡船不见了。")
    base = provider.answer

    def answer(name, payload, system):
        result = base(name, payload, system)
        if name == "Draft" and result["candidates"]:
            result["candidates"][0][role].append({"ref": "p2", "quote": "潮水退尽"})
        if name == "Checks":
            result["checks"][0][role + "_relevant"][-1] = False
        return result

    provider.answer = answer
    result = await begin(m)
    assert not result["first_screen"] and result["status"] == "partial"
    assert all(s["score"] is None for s in result["assessments"])


@pytest.mark.parametrize("linked_fact", [0, 1])
async def test_each_independent_citation_must_match_the_specific_premise(
    manuscript, provider, linked_fact
):
    """A second true fact in the same opinion cannot serve as proof for the first."""
    m = await edit(manuscript, "雨还在下。钟楼没有响。", "码头上的人提前离开了。")
    base = provider.answer

    def answer(name, payload, system):
        reply = base(name, payload, system)
        pier = {"ref": "p2", "quote": "码头上的人提前离开了。"}
        if name == "Draft" and reply["candidates"]:
            finding = reply["candidates"][0]
            finding["evidence"].append(pier)
            finding["premises"].append(
                {
                    "subject": "等船人",
                    "predicate": "离开",
                    "object": "码头",
                    "time": "此前",
                    "channel": "objective",
                    "positive": True,
                    "source": 1,
                }
            )
            finding["judgment"] = "无声钟楼与提前离船的等待者构成反差。"
        if name == "Checks":
            reply["checks"][0]["premises"] = [True, True]
        if name == "Ruling":
            reply.update(
                decision="withdraw",
                basis="misreading",
                evidence=[pier],
                reason="复核等船人离开的原文后撤回关于反差的判断。",
            )
        if name == "Grounding":
            reply["links"][0]["fact"] = linked_fact
        return reply

    provider.answer = answer
    first = await begin(m)
    assert first["status"] == "complete" and len(first["findings"][0]["evidence"]) == 2
    reviewed = await trigger(m, first, "verify", target_id=first["first_screen"][0])
    assert any(n == "Grounding" for n, _, _ in provider.calls)
    parent = (await m[0].get(route_for(m, first))).json()
    if linked_fact == 0:
        assert reviewed["verification"] == "incomplete" and parent["report_revision"] == 1
        assert parent["findings"] == first["findings"]
    else:
        assert reviewed["verification"] == "complete" and parent["report_revision"] == 2
        assert reviewed["verdict"]["decision"] == "withdraw"
