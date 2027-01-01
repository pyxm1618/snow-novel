"""The same words can be a citation, hypothetical or actual event."""

import pytest
from test_revisions import edit
from test_worker import begin

from app.editorial.publication import GRADE_INSUFFICIENT

EVENT = "沈清在傍晚点亮灯笼"
FACT = {
    "subject": "沈清",
    "predicate": "点亮",
    "object": "灯笼",
    "time": "傍晚",
    "channel": "objective",
    "positive": True,
}


@pytest.mark.parametrize(
    "arm",
    [
        "literal_hypothesis",
        "literal_denial",
        "quotation_and_false_fact",
        "quotation_and_true_fact",
        "quotation_without_mark",
        "quotation_wrong_slice",
        "quotation_double",
        "quotation_double_missing",
        "actual_paragraph",
        "multi_without_proof",
        "prior_frame",
        "later_denial",
        "clipped_context",
        "incomplete_statement",
    ],
)
async def test_grade_quotation_and_event_are_separate(manuscript, provider, arm):
    original = provider.answer
    hypothetical = "倘若" + EVENT + "，归人就能认出路口；可灯一直暗着。"
    denied = "“" + EVENT + "”只是一则传闻。灯还没有亮。"
    clipped = "倘若" + "远处漫长街巷的尽头还有另一户人家的身影，" * 20 + EVENT + "。"
    para = {
        "literal_hypothesis": hypothetical,
        "literal_denial": denied,
        "quotation_and_false_fact": hypothetical,
        "quotation_and_true_fact": EVENT + "。",
        "quotation_without_mark": hypothetical,
        "quotation_wrong_slice": denied,
        "quotation_double": hypothetical,
        "quotation_double_missing": hypothetical,
        "actual_paragraph": "钟门已关。" + EVENT + "。",
        "multi_without_proof": "钟门已关。" + EVENT + "。",
        "prior_frame": "那是一场虚构的梦。" + EVENT + "。",
        "later_denial": EVENT + "。那不过是一场虚构的梦。",
        "clipped_context": clipped,
        "incomplete_statement": EVENT + "，她的妹妹却无从判断结果。",
    }[arm]
    # For the clipped negative only the short original fragment is in the
    # candidate's actual source, not a fabricated new context.
    event_arms = {
        "actual_paragraph",
        "multi_without_proof",
        "prior_frame",
        "later_denial",
        "clipped_context",
        "incomplete_statement",
    }
    reason = (
        f"由于{EVENT}，读者的期待有了落点。"
        if arm in event_arms
        else f"原稿的“{EVENT}”让读者体会尚未实现的期待。"
    )
    if arm == "quotation_without_mark":
        reason = f"{EVENT}，读者的期待有了落点。"
    if arm in {"quotation_and_false_fact", "quotation_and_true_fact"}:
        reason += f"实际{EVENT}，灯光消除了不安。"
    if arm in {"quotation_double", "quotation_double_missing"}:
        reason += f"“{EVENT}”的重复加强了遗憾。"
    updated = await edit(manuscript, "雨还在下。钟楼没有响。", para)

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system:
            row = next(p for p in payload["core"] if p["text"] == para)
            selected = EVENT if arm == "clipped_context" else para
            candidate = result["candidates"][0]
            candidate["evidence"].append(
                {"ref": row["ref"], "start": row["start"] + para.index(selected), "quote": selected}
            )
            if arm == "actual_paragraph":
                candidate["premises"].append({**FACT, "source": len(candidate["evidence"]) - 1})
        if name == "Checks" and arm == "actual_paragraph":
            for candidate, check in zip(payload["candidates"], result["checks"], strict=True):
                check["premises"] = [True for _ in candidate["premises"]]
        if name == "Grading" and payload["dimensions"] == ["连载吸引力"]:
            result["assessments"][0]["reason"] = reason
        if name == "Selection":
            packets = {p["id"]: p for p in payload["entries"]}
            for review in result["score_reviews"]:
                if not review["grade_id"].startswith("commercial."):
                    continue
                row = next(
                    r
                    for r in packets[review["opinion_id"]]["reason_sources"]
                    if EVENT in r["quote"]
                )
                assert row["context"]
                witness = {
                    "source_id": row["source_id"],
                    "start": row["quote"].index(EVENT),
                    "quote": EVENT,
                }
                if arm == "actual_paragraph":
                    witness = {"source_id": row["source_id"], "start": 0, "quote": row["quote"]}
                audit = review["audit"]
                if arm not in event_arms:
                    audit["quotations"] = [{"text": EVENT, "sources": [witness]}]
                if arm == "quotation_double":
                    # The same source words in two displayed positions need
                    # two individually addressable proofs, not one global hit.
                    from app.editorial.intent import QUOTED
                    audit["quotations"] = [
                        {"text": EVENT, "start": m.start(), "sources": [witness]}
                        for m in QUOTED.finditer(reason) if m[0][1:-1] == EVENT
                    ]
                if arm == "quotation_wrong_slice":
                    audit["quotations"][0]["sources"] = [{**witness, "start": witness["start"] + 1}]
                if arm in event_arms or arm in {
                    "quotation_and_false_fact",
                    "quotation_and_true_fact",
                }:
                    audit["claims"] = [
                        {
                            "assertion": EVENT,
                            "fact": FACT,
                            "relation": "supported",
                            "sources": [witness],
                        }
                    ]
        return result

    provider.answer = answer
    report = await begin(updated)
    client, path, _ = updated
    trace = (
        (await client.get(path + "/reviews/" + report["run_id"] + "/trace"))
        .raise_for_status()
        .json()
    )
    grade = next(g for g in report["assessments"] if g["route"] == "commercial")
    assert len(report["first_screen"]) == 2 and all(
        f["status"] == "verified" for f in report["findings"]
    )
    assert all(g["score"] == 7 for g in report["assessments"] if g["route"] == "literary")
    if arm in {
        "literal_hypothesis",
        "literal_denial",
        "quotation_double",
        "actual_paragraph",
        "quotation_and_true_fact",
    }:
        assert (
            report["status"] == "complete" and grade["score"] == 7 and grade["reason"] == reason
        ), report
    else:
        assert report["status"] == "partial" and grade["score"] is None, report
        assert grade["reason"] == GRADE_INSUFFICIENT
        assert reason not in str(report) and reason not in str(trace)
