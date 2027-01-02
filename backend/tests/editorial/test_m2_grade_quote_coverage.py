"""Whole reason coverage, not self-reported quotation coverage."""

import pytest
from test_worker import begin

from app.editorial.grade_quotes import (
    EditorialMention,
    prepare_grade_reason,
    reason_spans,
)

TRUE = "钟楼没有响"
FALSE = "月光照在铜钥匙上"
TERM = "留白"


def role(kind="term", text=TERM):
    return {"slot": 0, "kind": kind, "text": text}


def test_quote_shapes_and_non_source_slot_are_distinct():
    plain = "这处停顿值得保留。"
    assert reason_spans(plain) == []
    mixed = f"读到“{TRUE}”，这里有停顿。\n[[EDITOR:0]]"
    ready = prepare_grade_reason(mixed, [EditorialMention.model_validate(role())])
    assert ready is not None
    spans = reason_spans(ready.text)
    assert [(s.kind, s.text) for s in spans] == [(None, TRUE), ("term", TERM)]
    assert ready.text == f"读到“{TRUE}”，这里有停顿。\n⟦编辑术语（非原文引语）：{TERM}⟧"
    assert f"“{TERM}”" in ready.safety_text
    multi = prepare_grade_reason(
        "停顿值得保留。\n[[EDITOR:0]]\n[[EDITOR:1]]",
        [
            EditorialMention.model_validate(role()),
            EditorialMention(slot=1, kind="title", text="门闩"),
        ],
    )
    assert multi is not None and [span.kind for span in reason_spans(multi.text)] == [
        "term",
        "title",
    ]


def test_alias_values_have_a_round_trip_independent_of_source_spans():
    raw = f"读到“{TRUE}”，这里有停顿。\n[[EDITOR:0]]"
    mention = EditorialMention(slot=0, kind="term", text="留白", aliases=["延宕", "dramatic pause"])
    ready = prepare_grade_reason(raw, [mention])
    assert ready is not None
    spans = reason_spans(ready.text)
    assert [(s.kind, s.text) for s in spans] == [
        (None, TRUE),
        ("term", "留白（同义称谓：延宕、dramatic pause）"),
    ]
    assert "“延宕”" in ready.safety_text


@pytest.mark.parametrize(
    "value,aliases",
    [
        (f"原稿写的是“{FALSE}”，这处细节延长等待。", []),
        ("留白", [f"原稿写下：{FALSE}。"]),
        ("留白（也称“延宕”）", []),
        ("留白", ["延宕（同义称谓：等待）"]),
    ],
)
def test_editor_values_are_not_free_explanations(value, aliases):
    mention = EditorialMention(slot=0, kind="term", text=value, aliases=aliases)
    assert prepare_grade_reason("停顿值得保留。\n[[EDITOR:0]]", [mention]) is None


@pytest.mark.parametrize(
    "raw,roles",
    [
        (f"原稿写的是“{FALSE}”。", [role(text=FALSE)]),
        ("原稿写的是[[EDITOR:0]]。", [role(text=FALSE)]),
        (f"⟦编辑术语（非原文引语）：{FALSE}⟧", []),
        ("[[EDITOR:0]]\n[[EDITOR:0]]", [role()]),
        ("原稿写的是：\n[[EDITOR:0]]", [role(text=FALSE)]),
        ("[[EDITOR:0]]\n原稿的这句话形成呼应。", [role(text=FALSE)]),
        ("[[EDITOR:0]]", [role()]),
        ("[[EDITOR:1]]", [role()]),
        (f"原稿写的是“{FALSE}。", []),
    ],
)
def test_reserved_slots_cannot_relabel_raw_source_claims(raw, roles):
    assert prepare_grade_reason(raw, [EditorialMention.model_validate(x) for x in roles]) is None


@pytest.mark.parametrize(
    "arm",
    [
        "plain",
        "source",
        "omitted",
        "partial",
        "wrong_source",
        "editor_term",
        "legacy_editor_term",
        "title",
        "example",
        "editor_missing_review",
        "editor_wrong_kind",
        "editor_mislabel",
        "inline_slot",
        "colon_editor_slot",
        "leading_editor_slot",
        "editor_only",
        "editor_two_notes",
        "editor_aliases",
        "editor_nested_quote",
        "editor_bad_alias",
        "forged_note",
        "mixed",
        "repeated_missing",
        "repeated_complete",
        "bare_true",
        "bare_false",
        "unbalanced",
    ],
)
async def test_all_reason_spans_are_independently_bound(manuscript, provider, arm):
    original = provider.answer
    one = f"原稿写的是“{TRUE}”，这处停顿值得保留。"
    bad = f"原稿写的是“{FALSE}”，这个细节提高了期待。"
    two = f"原稿先写“{TRUE}”，又写下“{FALSE}”，两处形成呼应。"
    reasons = {
        "plain": "节奏克制，停顿值得保留。",
        "source": one,
        "omitted": bad,
        "partial": two,
        "wrong_source": bad,
        "editor_term": "停顿值得保留。\n[[EDITOR:0]]",
        "legacy_editor_term": "我把这种读感称为“留白”，停顿值得保留。",
        "title": "标题给等待留下余韵。\n[[EDITOR:0]]",
        "example": "可以比较同一节奏的抽象类型。\n[[EDITOR:0]]",
        "editor_missing_review": "停顿值得保留。\n[[EDITOR:0]]",
        "editor_wrong_kind": "停顿值得保留。\n[[EDITOR:0]]",
        "editor_mislabel": bad,
        "inline_slot": "原稿写的是[[EDITOR:0]]。",
        "colon_editor_slot": "原稿写的是：\n[[EDITOR:0]]",
        "leading_editor_slot": "[[EDITOR:0]]\n原稿的这句话形成呼应。",
        "editor_only": "[[EDITOR:0]]",
        "editor_two_notes": "停顿值得保留。\n[[EDITOR:0]]\n[[EDITOR:1]]",
        "editor_aliases": "停顿值得保留。\n[[EDITOR:0]]",
        "editor_nested_quote": "停顿值得保留。\n[[EDITOR:0]]",
        "editor_bad_alias": "停顿值得保留。\n[[EDITOR:0]]",
        "forged_note": f"⟦编辑术语（非原文引语）：{FALSE}⟧",
        "mixed": one + "\n[[EDITOR:0]]",
        "repeated_missing": f"两处讨论都指向“{TRUE}”，“{TRUE}”使停顿有意义。",
        "repeated_complete": f"两处讨论都指向“{TRUE}”，“{TRUE}”使停顿有意义。",
        "bare_true": f"原稿逐字写下：{TRUE}。这处停顿值得保留。",
        "bare_false": f"原稿逐字写下：{FALSE}。这个细节延长等待。",
        "unbalanced": f"原稿写的是“{FALSE}。",
    }
    editorial = {
        "editor_term": role(),
        "title": role("title", "门闩"),
        "example": role("example", "先声后静的节奏类型"),
        "editor_missing_review": role(),
        "editor_wrong_kind": role(),
        "editor_mislabel": role(text=FALSE),
        "inline_slot": role(text=FALSE),
        "colon_editor_slot": role(text=FALSE),
        "leading_editor_slot": role(text=FALSE),
        "editor_only": role(),
        "editor_two_notes": [role(), {"slot": 1, "kind": "title", "text": "门闩"}],
        "editor_aliases": {**role(), "aliases": ["延宕", "dramatic pause"]},
        "editor_nested_quote": role("term", f"原稿写的是“{FALSE}”，这处细节延长等待。"),
        "editor_bad_alias": {**role(), "aliases": [f"原稿写下：{FALSE}。"]},
        "mixed": role(),
    }
    reason = reasons[arm]

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Grading" and payload["dimensions"] == ["连载吸引力"]:
            grade = result["assessments"][0]
            grade["reason"] = reason
            if arm in editorial:
                declaration = editorial[arm]
                grade["editorial_mentions"] = (
                    declaration if isinstance(declaration, list) else [declaration]
                )
        if name == "Selection":
            packets = {p["id"]: p for p in payload["entries"]}
            for review in result["score_reviews"]:
                if not review["grade_id"].startswith("commercial."):
                    continue
                source = packets[review["opinion_id"]]["reason_sources"][0]
                audit = review["audit"]
                spans = reason_spans(audit["text"])
                assert spans is not None
                declared = []
                for span in spans:
                    if span.kind is not None:
                        if arm != "editor_missing_review":
                            audit.setdefault("editorial_mentions", []).append(
                                {
                                    "start": span.start,
                                    "kind": "title" if arm == "editor_wrong_kind" else span.kind,
                                    "text": span.text,
                                }
                            )
                        continue
                    if arm in {"omitted", "bare_false", "legacy_editor_term"} or (
                        arm == "partial" and span.text == FALSE
                    ):
                        continue
                    if arm == "repeated_missing" and declared:
                        continue
                    at = source["quote"].index(span.text) if span.text in source["quote"] else 0
                    declared.append(
                        {
                            "start": span.start,
                            "text": span.text,
                            "sources": [
                                {"source_id": source["source_id"], "start": at, "quote": span.text}
                            ],
                        }
                    )
                audit["quotations"] = declared
        return result

    provider.answer = answer
    report = await begin(manuscript)
    client, book, _ = manuscript
    trace = (
        (await client.get(book + "/reviews/" + report["run_id"] + "/trace"))
        .raise_for_status()
        .json()
    )
    com = next(s for s in report["assessments"] if s["route"] == "commercial")
    assert len(report["first_screen"]) == 2 and all(
        f["status"] == "verified" for f in report["findings"]
    )
    assert all(s["score"] == 7 for s in report["assessments"] if s["route"] == "literary")
    good = {
        "plain",
        "source",
        "editor_term",
        "title",
        "example",
        "editor_two_notes",
        "editor_aliases",
        "mixed",
        "repeated_complete",
        "bare_true",
    }
    if arm in good:
        assert report["status"] == "complete" and com["score"] == 7, report
        if arm in {
            "editor_term",
            "title",
            "example",
            "mixed",
            "editor_two_notes",
            "editor_aliases",
        }:
            declaration = editorial[arm]
            for mention in declaration if isinstance(declaration, list) else [declaration]:
                assert mention["text"] in com["reason"]
                assert all(alias in com["reason"] for alias in mention.get("aliases", []))
            assert "非原文引语" in com["reason"]
            assert "[[EDITOR:" not in com["reason"]
        else:
            assert com["reason"] == reason
    else:
        assert report["status"] == "partial" and com["score"] is None, (arm, report)
        assert FALSE not in com["reason"] and reason not in str(report) and reason not in str(trace)
