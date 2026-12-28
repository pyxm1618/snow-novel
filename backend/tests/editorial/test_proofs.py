"""Controlled responses exercise coverage boundaries, including positive cases."""

from copy import deepcopy

import pytest
from test_adjudication import route_for
from test_boundaries import add_chapter, selection
from test_revisions import edit
from test_worker import begin, command, run_queue

from app.editorial.reading import Span, windows


async def trace(manuscript, report):
    result = await manuscript[0].get(route_for(manuscript, report) + "/trace")
    assert result.status_code == 200
    return result.json()


async def test_same_paragraph_prefix_and_multiple_sources_are_not_lost(manuscript, provider):
    m = await edit(manuscript, "他声称，雨还在下。钟楼没有响。并非亲眼所见。")
    initial = provider.answer

    def answer(name, payload, system):
        if name == "ProbeList":
            return {"queries": [{"terms": ["声称"], "question": "话是谁说的？"}]}
        return initial(name, payload, system)

    provider.answer = answer
    report = await selection(m, 4, 15)
    assert report["status"] == "complete", report
    for name, payload, _ in provider.calls:
        if name in {"Draft", "Checks"}:
            assert [s["text"] for s in payload["sources"]] == ["他声称，"]
            assert [s["text"] for s in payload["core"]] == ["雨还在下。钟楼没有响。"]
        assert "亲眼所见" not in str(payload)
    dependency = (await trace(m, report))["dependencies"][0]
    assert not dependency["empty"] and not dependency["omitted"]
    assert [(s["start"], s["end"]) for s in dependency["selected"]] == [(0, 4)]
    assert report["findings"][0]["evidence"][0]["context"].startswith("他声称，")


async def test_unfinished_long_clause_cannot_confirm_a_detached_predicate(manuscript, provider):
    row = Span("p1", "unused", 1, "unused", None, 0, 0, "甲" * 20000)
    n = len(windows([row], (65536 - 4096 - 1024) * 3 // 5)[0][0].text)
    text = "风" * (n - 4) + "他并没有" + "点头。渡口空空。"
    m = await edit(manuscript, text)
    initial = provider.answer

    def answer(name, payload, system):
        if name == "ProbeList":
            return {"queries": [{"terms": ["并没有"], "question": "核对是否同意"}]}
        result = initial(name, payload, system)
        if name == "Draft":
            if not payload["core"][0]["start"]:
                result["candidates"] = []
            else:
                result["candidates"][0].update(
                    evidence=[{"ref": "p1", "quote": "点头。"}], judgment="他同意了。"
                )
        return result

    provider.answer = answer
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "partial" and not report["first_screen"], report
    assert report["coverage"][0]["completed"] == report["coverage"][0]["total"] == 2
    assert (
        report["assessments"][0]["score"] is None and report["findings"][0]["status"] == "pending"
    )
    assert "并没有点头。" in report["findings"][0]["evidence"][0]["context"]
    assert "接缝" in report["findings"][0]["reason"]
    reads = [p for n, p, _ in provider.calls if n == "Read"]
    assert reads[-1]["carry"][-1]["text"].endswith("并没有")
    for name, payload, _ in provider.calls:
        if name in {"Draft", "Checks"} and payload["core"][0]["start"]:
            assert payload["sources"][-1]["text"].endswith("并没有")


def reveal(provider, case):
    provider.revelation = case != "explicit"
    initial = provider.answer

    def answer(name, payload, system):
        if name == "Earlier":
            return {
                "status": "earlier" if case == "earlier" else "not_established",
                "checked_aliases": case != "alias",
                "checked_reports": True,
                "evidence": [{"ref": "p1", "quote": "雨还在下。"}] if case == "earlier" else [],
                "reason": "已逐项回查早先叙述和说话渠道",
            }
        result = initial(name, payload, system)
        if name == "Draft":
            candidate = result["candidates"][0]
            candidate.update(
                perspective="reader",
                extent="first",
                judgment="读者第一次获知钟楼无声。",
                cut_id={"explicit": "selected", "missing": None}.get(case, "turn.1"),
                evidence=[{"ref": "p1", "quote": "钟楼没有响。"}],
            )
            if case in {"future", "counter"}:
                candidate["evidence" if case == "future" else "counter"].append(
                    {"ref": "p1", "quote": "钟摆已拆下。"}
                )
        return result

    provider.answer = answer


@pytest.mark.parametrize(
    "case", ["future", "counter", "missing", "earlier", "alias", "valid", "explicit"]
)
async def test_first_claim_must_match_cut_and_earlier_opportunities(manuscript, provider, case):
    m = await edit(manuscript, "雨还在下。钟楼没有响。钟摆已拆下。")
    reveal(provider, case)
    opts = (
        {"end": {"paragraph_id": m[2]["paragraphs"][0]["id"], "offset": 11}}
        if case == "explicit"
        else {}
    )
    result = await begin(m, mode="focused", criteria=["叙述距离"], **opts)
    if case in {"valid", "explicit"}:
        assert result["status"] == "complete" and result["first_screen"], result
        assert result["findings"][0]["evidence"][0]["context"] == "雨还在下。钟楼没有响。"
        proof = next(
            d for d in (await trace(m, result))["dependencies"] if d["stage"] == "first_proof"
        )
        assert proof["verified"] and proof["cut"]["offset"] == 11 and len(proof["windows"]) == 1
    else:
        assert result["status"] == "partial" and not result["first_screen"], result
        assert (
            result["findings"][0]["status"] == "pending"
            and result["assessments"][0]["score"] is None
        )
    for name, payload, _ in provider.calls:
        if name in {"AtCut", "Checks", "Earlier"} or case == "explicit":
            assert "钟摆已拆下" not in str(payload)
        if name == "Earlier":
            assert "钟楼没有响" not in str(payload["core"])


@pytest.mark.parametrize("case", ["unknown", "none", "counter", "complete", "coincident"])
async def test_whole_claim_is_decided_against_every_later_scene(manuscript, provider, case):
    m = await add_chapter(manuscript, "第二夜。钟楼没有响。")
    m = await add_chapter(
        m, "第三夜。" + ("终于有了钟声。" if case == "counter" else "小城没有钟声。")
    )
    initial = provider.answer

    def answer(name, payload, system):
        if name == "ProbeList":
            return {"queries": []}
        if name == "Opportunity":
            row = payload["core"][0]
            state = case if row["ref"] == "p3" and case in {"counter", "none"} else "supports"
            return {
                "status": state,
                "reason": "逐段核对本次机会",
                "evidence": [{"ref": row["ref"], "quote": row["text"]}],
            }
        result = initial(name, payload, system)
        if name == "Read":
            scene = result["scenes"][0]
            scene["opportunity"] = (
                case if scene["first"] == "p3" and case in {"unknown", "none"} else "unchanged"
            )
            if case == "coincident" and scene["first"] == "p3":
                result["scenes"].append(
                    {**deepcopy(scene), "topic": "最后的约定", "opportunity": "unknown"}
                )
        if name == "Draft":
            if "comparison" not in payload["observations"] or len(payload["core"]) != 2:
                result["candidates"] = []
            else:
                result["candidates"][0].update(
                    extent="whole",
                    judgment="每个约定的夜晚，钟楼始终沉默。",
                    evidence=[{"ref": ref, "quote": "钟楼没有响。"} for ref in ["p1", "p2"]],
                )
        return result

    provider.answer = answer
    client, path, _ = m
    queued = await client.post(
        path + "/reviews",
        json=command(scope="book", context="target", mode="focused", criteria=["叙述距离"]),
    )
    assert queued.status_code == 200
    result = await run_queue(client, path, queued.json())
    proof = next(d for d in (await trace(m, result))["dependencies"] if d["stage"] == "whole_proof")
    assert len(proof["opportunities"]) == (4 if case == "coincident" else 3)
    if case in {"complete", "none"}:
        assert result["status"] == "complete" and result["first_screen"] and proof["verified"], (
            result
        )
        assert proof["counts"]["none"] == (1 if case == "none" else 0)
        if case == "complete":
            from test_revisions import trigger

            provider.ruling = "modify"
            base = provider.answer

            def amend(name, payload, system):
                response = base(name, payload, system)
                if name == "Ruling":
                    response["replacement"].update(
                        extent="whole",
                        evidence=[{"ref": ref, "quote": "钟楼没有响。"} for ref in ("p1", "p2")],
                    )
                return response

            provider.calls.clear()
            provider.answer = amend
            revised = await trigger(
                m,
                result,
                kind="evidence",
                target_id=result["first_screen"][0],
                message="再核对各夜",
            )
            assert revised["status"] == "complete", revised
            assert len([n for n, _, _ in provider.calls if n == "Opportunity"]) == 3
    else:
        assert result["status"] == "partial" and not result["first_screen"], result
        assert result["assessments"][0]["score"] is None and not proof["verified"]
        if case == "counter":
            assert proof["counts"]["counter"] == 1 and result["findings"][0]["counter"]
        else:
            assert proof["counts"]["unknown"] == 1


async def test_revised_first_claim_revalidates_saved_cut_and_prefix(manuscript, provider):
    from test_revisions import trigger

    m = await edit(manuscript, "雨还在下。钟楼没有响。钟摆已拆下。")
    reveal(provider, "valid")
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    provider.calls.clear()
    provider.ruling = "modify"
    base = provider.answer

    def amend(name, payload, system):
        answer = base(name, payload, system)
        if name == "Ruling":
            cut = payload["task"]["reread_turns"][0]
            answer["replacement"].update(perspective="reader", extent="first", cut_id=cut["cut_id"])
        return answer

    provider.answer = amend
    revised = await trigger(
        m, first, kind="evidence", target_id=first["first_screen"][0], message="再核对揭晓处"
    )
    assert revised["status"] == "complete" and revised["assessments"][0]["score"] == 6, revised
    assert any(name == "Earlier" for name, _, _ in provider.calls)
    assert all(
        "钟摆已拆下" not in str(p) for n, p, _ in provider.calls if n in {"Checks", "Earlier"}
    )
