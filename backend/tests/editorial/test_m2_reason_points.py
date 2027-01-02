"""Structured evaluation layout keeps all actual score evidence gates."""

import pytest
from test_m2_grade_facts import claim, fact
from test_worker import begin

from app.editorial.grade_quotes import (
    EditorialMention,
    GradeEditorialRoles,
    prepare_grade_reason,
    reason_spans,
)

TRUE = "钟楼没有响"
FALSE = "月光照在铜钥匙上"
NEUTRAL = "余韵值得保留。"


def test_layout_does_not_mask_a_source_quote_or_lexical_note():
    points = [NEUTRAL, f"原稿引用“{TRUE}”，节奏仍有取舍。"]
    mention = EditorialMention(slot=0, kind="term", text="留白", aliases=["延宕"])
    ready = prepare_grade_reason("[[POINTS]]\n[[EDITOR:0]]", [mention], points)
    assert ready is not None
    assert (
        ready.text
        == "• " + "\n• ".join(points) + "\n⟦编辑术语（非原文引语）：留白（同义称谓：延宕）⟧"
    )
    spans = reason_spans(ready.text)
    assert [(span.kind, span.text) for span in spans] == [
        (None, TRUE),
        ("term", "留白（同义称谓：延宕）"),
    ]
    assert spans[0].start == ready.text.index("“")
    assert TRUE in ready.safety_text


@pytest.mark.parametrize(
    "raw,points",
    [
        ("原稿逐字写下：\n[[POINTS]]", [NEUTRAL]),
        ("[[POINTS]]\n原稿写得如此。", [NEUTRAL]),
        ("[[POINTS]]", ["原稿逐字写下：", FALSE + "。"]),
        ("[[POINTS]]", ["原稿引用“" + TRUE + "。", "余韵仍在”。"]),
        ("[[POINTS]]", [NEUTRAL + "\n[[EDITOR:0]]"]),
        (NEUTRAL, [NEUTRAL]),
        ("[[POINTS]]", []),
    ],
)
def test_list_layout_refuses_open_attribution_or_unconsumed_values(raw, points):
    assert prepare_grade_reason(raw, [], points) is None


@pytest.mark.parametrize("bad", [[None], [""], ["\x00"], {"point": NEUTRAL}, ["x" * 281]])
def test_bad_points_are_local_optional_structure(bad):
    roles = GradeEditorialRoles.model_validate({"reason_points": bad})
    assert roles.reason_points is None


POINTS = {
    "mixed_true": [NEUTRAL, f"原稿写的是“{TRUE}”，节奏仍有取舍。"],
    "mixed_partial": [
        f"原稿写的是“{TRUE}”，停顿值得保留。",
        f"原稿也写下“{FALSE}”，余韵值得保留。",
    ],
    "bare_true": [NEUTRAL, f"原稿逐字写下：{TRUE}。"],
    "bare_false": [NEUTRAL, f"原稿逐字写下：{FALSE}。"],
    "fact_true": [NEUTRAL, "钟声的缺席延长等待。"],
    "fact_opposite": [NEUTRAL, "钟楼发声使等待结束。"],
    "lexical": [NEUTRAL, f"读到“{TRUE}”，停顿有力。"],
    "malformed": [NEUTRAL, None],
}
GOOD = {"mixed_true", "bare_true", "fact_true", "lexical"}


@pytest.mark.parametrize("arm", list(POINTS))
async def test_points_preserve_source_and_fact_admission(manuscript, provider, arm):
    original = provider.answer
    mentions = [{"slot": 0, "kind": "term", "text": "留白", "aliases": ["延宕"]}]

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Grading" and payload["dimensions"] == ["连载吸引力"]:
            grade = result["assessments"][0]
            grade["reason"] = "[[POINTS]]" + ("\n[[EDITOR:0]]" if arm == "lexical" else "")
            grade["reason_points"] = POINTS[arm]
            if arm == "lexical":
                grade["editorial_mentions"] = mentions
        if name == "Selection":
            entries = {item["id"]: item for item in payload["entries"]}
            for review in result["score_reviews"]:
                if not review["grade_id"].startswith("commercial."):
                    continue
                source = next(
                    row
                    for row in entries[review["opinion_id"]]["reason_sources"]
                    if TRUE in row["quote"]
                )
                audit = review["audit"]
                spans = reason_spans(audit["text"])
                assert spans is not None
                for span in spans:
                    if span.kind is not None:
                        audit.setdefault("editorial_mentions", []).append(
                            {"start": span.start, "kind": span.kind, "text": span.text}
                        )
                    elif span.text in source["quote"]:
                        # One proven sibling cannot authorize an omitted fake.
                        audit.setdefault("quotations", []).append(
                            {
                                "start": span.start,
                                "text": span.text,
                                "sources": [
                                    {
                                        "source_id": source["source_id"],
                                        "start": source["quote"].index(span.text),
                                        "quote": span.text,
                                    }
                                ],
                            }
                        )
                if arm in {"fact_true", "fact_opposite"}:
                    observed = fact("钟楼", "响", "钟声", "此刻", arm == "fact_opposite")
                    audit["claims"] = [claim(POINTS[arm][1], observed, source)]
        return result

    provider.answer = answer
    report = await begin(manuscript, goal="营造等待感")
    client, book, _ = manuscript
    path = book + "/reviews/" + report["run_id"]
    readback = (await client.get(path)).raise_for_status().json()
    trace = (await client.get(path + "/trace")).raise_for_status().json()
    assert readback["assessments"] == report["assessments"]
    grade = next(row for row in report["assessments"] if row["route"] == "commercial")
    assert len(report["first_screen"]) == 2
    assert [row["score"] for row in report["assessments"] if row["route"] == "literary"] == [7, 7]
    if arm in GOOD:
        assert report["status"] == "complete" and grade["score"] == 7, report
        assert all(point in grade["reason"] for point in POINTS[arm])
        assert "[[POINTS]]" not in grade["reason"]
    else:
        assert report["status"] == "partial" and grade["score"] is None, report
        assert FALSE not in str(report) and FALSE not in str(trace)
