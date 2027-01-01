"""Actual author flow and structural score fact controls; no paid model."""

from copy import deepcopy

import pytest
from test_revisions import edit
from test_worker import begin

from app.editorial.assessment import ObservedFact
from app.editorial.publication import (
    GRADE_FACT_CONFLICT,
    GRADE_INSUFFICIENT,
    GradeFacts,
    Selection,
    reconcile_selection,
)


def fact(subject, predicate, obj, time, positive, channel="objective"):
    return {
        "subject": subject,
        "predicate": predicate,
        "object": obj,
        "time": time,
        "positive": positive,
        "channel": channel,
    }


def claim(assertion, observed, row):
    return {
        "assertion": assertion,
        "fact": observed,
        "relation": "supported",
        "sources": [{"source_id": row["source_id"], "start": 0, "quote": row["quote"]}],
    }


POSITIVE = "林舟在正午收起书信。"
NEGATIVE = "林舟在正午没有收起书信。"
OTHER_TIME = "林舟在夜里没有收起书信。"
OTHER_CHANNEL = "林舟自认没有收起书信。"
OTHER_OBJECT = "林舟在正午没有收起地图。"
EVENT = fact("林舟", "收起", "书信", "正午", True)
OPPOSITE = {**EVENT, "positive": False}


@pytest.mark.parametrize(
    "arm",
    [
        "known",
        "known_opposite",
        "direct",
        "direct_opposite",
        "unrelated",
        "pair",
        "scoped",
        "aesthetic",
        "cross_opinions",
        "explicit_insufficient",
    ],
)
async def test_grade_facts_author_http(manuscript, provider, arm):
    original = provider.answer
    source_lines = [POSITIVE, OTHER_TIME, OTHER_CHANNEL, OTHER_OBJECT]
    if arm == "cross_opinions":
        source_lines.append(NEGATIVE)
    updated = await edit(manuscript, "雨还在下。钟楼没有响。", *source_lines)
    old_fact = fact("钟楼", "响", "钟声", "此刻", False)
    reasons = {
        "known": "钟声的缺席延长等待。",
        "known_opposite": "钟楼发声使等待结束。",
        "direct": "午间书信已被收存，节奏转入下一幕。",
        "direct_opposite": "午间书信未被收存，这段等待仍未完成。",
        "unrelated": "装船已经结束，到站带来安定。",
        "pair": "午间书信的收存及悬念推动了节奏。",
        "scoped": "；".join(source_lines),
        "aesthetic": "节奏较为克制，层次清楚。",
        "cross_opinions": POSITIVE + NEGATIVE,
        "explicit_insufficient": "午间书信的收存改变了节奏。",
    }

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system:
            item = result["candidates"][0]
            for text in source_lines:
                row = next(p for p in payload["core"] if p["text"] == text)
                item["evidence"].append({"ref": row["ref"], "quote": text, "start": row["start"]})
            if arm == "scoped":
                # The distinct belief is an actually verified premise of the
                # opinion, rather than a new factual claim justified by
                # textual equality alone.
                item["premises"].append({
                    **OPPOSITE, "channel": "belief", "source": 3,
                })
            if arm == "cross_opinions":
                second = deepcopy(item)
                second["judgment"] = "留住句末的停顿"
                second["effect"] = "给段尾留下阅读余地"
                second["kind"] = "keep"
                second["premises"] = []
                second["evidence"] = [item["evidence"][-1]]
                item["premises"] = []
                item["evidence"] = [item["evidence"][1]]
                result["candidates"].append(second)
        if name == "Checks" and arm in {"cross_opinions", "scoped"}:
            for candidate, check in zip(payload["candidates"], result["checks"], strict=True):
                check["premises"] = [True for _ in candidate["premises"]]
        if name == "Grading" and payload["dimensions"] == ["连载吸引力"]:
            grade = result["assessments"][0]
            grade["reason"] = reasons[arm]
            if arm == "cross_opinions":
                grade["finding_ids"] = [x["id"] for x in payload["verified"]]
                assert len(grade["finding_ids"]) == 2
        if name == "Selection":
            entries = {p["id"]: p for p in payload["entries"]}
            for review in result["score_reviews"]:
                if not review["grade_id"].startswith("commercial."):
                    continue
                packet = entries[review["opinion_id"]]
                by_quote = {v["quote"]: v for v in packet["reason_sources"]}
                audit = review["audit"]
                reason = reasons[arm]
                assert audit["text"] == reason
                if arm == "cross_opinions":
                    text = next(iter(by_quote))
                    audit["claims"] = [
                        claim(text, EVENT if text == POSITIVE else OPPOSITE, by_quote[text])
                    ]
                    continue
                literal = by_quote[POSITIVE]
                if arm == "known":
                    audit["claims"] = [claim(reason, old_fact, by_quote["雨还在下。钟楼没有响。"])]
                elif arm == "known_opposite":
                    audit["claims"] = [
                        claim(
                            reason,
                            {**old_fact, "positive": True},
                            by_quote["雨还在下。钟楼没有响。"],
                        )
                    ]
                elif arm == "direct":
                    audit["claims"] = [claim(reason, EVENT, literal)]
                elif arm == "direct_opposite":
                    audit["claims"] = [claim(reason, OPPOSITE, literal)]
                elif arm == "unrelated":
                    audit["claims"] = [
                        claim(reason, fact("林舟", "完成", "装船", "正午", True), literal)
                    ]
                elif arm == "pair":
                    audit["claims"] = [claim(reason, f, literal) for f in (EVENT, OPPOSITE)]
                elif arm == "scoped":
                    audit["claims"] = [
                        claim(POSITIVE, EVENT, literal),
                        claim(OTHER_TIME, {**OPPOSITE, "time": "夜里"}, by_quote[OTHER_TIME]),
                        claim(
                            OTHER_CHANNEL,
                            {**OPPOSITE, "channel": "belief"},
                            by_quote[OTHER_CHANNEL],
                        ),
                        claim(OTHER_OBJECT, {**OPPOSITE, "object": "地图"}, by_quote[OTHER_OBJECT]),
                    ]
                elif arm == "explicit_insufficient":
                    audit["claims"] = [claim(reason, EVENT, literal)]
                    review["verdict"] = "insufficient"
        return result

    provider.answer = answer
    report = await begin(updated)
    client, path, _ = updated
    trace = (
        (await client.get(path + "/reviews/" + report["run_id"] + "/trace"))
        .raise_for_status()
        .json()
    )
    commercial = next(x for x in report["assessments"] if x["route"] == "commercial")
    literary = [x for x in report["assessments"] if x["route"] == "literary"]
    assert all(x["score"] == 7 for x in literary)
    assert len(report["first_screen"]) >= 2, (
        report["status"],
        report["error"],
        report["gaps"],
        report["findings"],
        report["assessments"],
    )
    assert all(f["status"] == "verified" for f in report["findings"])
    if arm in {"known", "direct", "scoped", "aesthetic"}:
        assert report["status"] == "complete" and commercial["score"] == 7, report
        assert commercial["reason"] == reasons[arm]
    else:
        assert report["status"] == "partial" and commercial["score"] is None, report
        if arm in {"known_opposite", "direct_opposite", "pair", "cross_opinions"}:
            assert commercial["reason"] == GRADE_FACT_CONFLICT
        elif arm == "unrelated":
            assert commercial["reason"] == GRADE_INSUFFICIENT
        assert reasons[arm] not in str(report) and reasons[arm] not in str(trace)
    final = next(s for s in trace["seals"] if s["stage"] == "reconciled")
    assert final["score_holds"].get(commercial["id"]) == (
        commercial["reason"] if commercial["score"] is None else None
    )


def test_grade_ledger_retains_facts_across_reconciled_chunks():
    # Simulate separate rank chunks with the same grade on two distinct
    # addressable verified opinions. The real rank uses this same ledger.
    ledger = GradeFacts()
    grade = {"id": "commercial.score.0", "reason": POSITIVE + NEGATIVE, "score": 7}
    for i, (text, observed) in enumerate(((POSITIVE, EVENT), (NEGATIVE, OPPOSITE))):
        row = {
            "source_id": "source.0",
            "quote": text,
            "context": text,
            "chapter_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            "version": 1,
            "paragraph_id": str(i),
            "start": 0,
            "end": len(text),
        }
        identity = str(i)
        packet = {
            "id": identity,
            "impact": "core",
            "kind": "keep",
            "priority_reason": "取舍依据",
            "grades": [grade],
            "facts": [],
            "reason_sources": [row],
        }
        answer = Selection.model_validate(
            {
                "first": [identity],
                "placements": [{"id": identity, "reason": "取舍依据"}],
                "disputes": [],
                "score_reviews": [
                    {
                        "grade_id": grade["id"],
                        "opinion_id": identity,
                        "verdict": "compatible",
                        "reason": "独立核对",
                        "audit": {
                            "text": grade["reason"],
                            "score": 7,
                            "coverage": "complete",
                            "claims": [claim(text, observed, row)],
                        },
                    }
                ],
            }
        )
        ranked = reconcile_selection(answer, [packet], grade_facts=ledger)
        assert ranked.first == [identity]
        assert ranked.held_scores == ({grade["id"]: GRADE_FACT_CONFLICT} if i else {})


def test_structured_scope_differences_do_not_create_conflict():
    ledger = GradeFacts()
    for value in (
        EVENT,
        {**OPPOSITE, "time": "夜里"},
        {**OPPOSITE, "channel": "belief"},
        {**OPPOSITE, "object": "地图"},
        {**OPPOSITE, "subject": "顾沉"},
        {**OPPOSITE, "predicate": "交付"},
    ):
        ledger.add("grade", ObservedFact.model_validate(value), None)
    assert not ledger.conflicts
    ledger.add("grade", ObservedFact.model_validate(OPPOSITE), None)
    assert ledger.conflicts == {"grade"}
