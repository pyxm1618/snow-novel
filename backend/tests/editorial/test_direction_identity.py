"""New synthetic controls: actual HTTP/PG and identical candidate replay."""
from copy import deepcopy

import pytest
from test_bounded_protocol import captured, fixture_candidate, locator
from test_revisions import edit, trigger

from app.editorial.author_prose import opposite_direction
from app.editorial.check_identity import source_id
from app.editorial.direction_proof import (
    exact_argument_overlap,
    immutable_scopes,
    unique_ordered_indices,
    verified_proof,
)
from app.editorial.intake import canonical_json
from benchmarks.review.m2_check_controls import source_table_control

P1 = "石门槛上有一道水痕。"
P2 = "第二页画着一枚圆印，旁边另有页码注释。"
P3 = "册页末另记着一行日期。"
NEG = "我不希望作者删去水痕。"
OPPOSITE = "我希望作者删去水痕。"
TWO = "水痕最好保留，删去旁边的注释。"
HYP = "假如把水痕删掉，暗示也会消散。"


def anchor(item, i, text):
    return {"evidence_id": item["evidence_ids"][i], "quote": text}


def segment(text, statement, action, affirmative, target, role="advice", context=None):
    operation_text = next((part for part in ("删去", "删掉", "保留") if part in statement), statement)
    polarity_text = next((part for part in ("不希望", "不可") if part in statement), None) if not affirmative else None
    return {"text": text, "action": {
        "statement": statement, "operation_text": operation_text, "polarity_text": polarity_text, "operation": action, "affirmative": affirmative,
        "target": target, "role": role, "context": context,
    }}


@pytest.mark.parametrize("arm", [
    "negative", "negative-other-form", "different-object", "hypothesis", "conditional",
    "opposite", "missing-proof", "wrong-target", "wrong-text", "uncovered-field",
    "contradiction", "advice-inconsistent", "real-counter", "extent-hold",
    "new-reason", "new-grade", "new-placement", "embedded-opposite", "false-context",
    "missing-anchor", "quotation", "polarity-missing", "polarity-overlap",
    "ordinary-cue", "action-mismatch", "two-actions-one-statement", "double-negation",
    "unrelated-clause", "object-negation", "false-hypothesis-role",
    "retarget-unrelated", "false-field-split", "repeated-target-other-position", "unbound-object-alias", "unsafe",
    "n10-no-proof", "n10-truthful", "n10-cut-prefix", "n10-cut-statement", "n10-cut-larger-prefix",
])
async def test_actual_direction_boundary(manuscript, provider, monkeypatch, tmp_path, arm):
    quote_line = "纸边批注写着删去水痕。" if arm in {"quotation", "repeated-target-other-position"} else P3
    current = await edit(manuscript, P1, P2, quote_line)
    base = provider.answer
    text = {
        "negative-other-form": "把水痕删掉并不可取。",
        "different-object": TWO,
        "opposite": OPPOSITE,
        "n10-no-proof": "不要保留水痕。",
        "n10-truthful": "不要保留水痕。",
        "n10-cut-prefix": "不要保留水痕。",
        "n10-cut-statement": "不要保留水痕。",
        "n10-cut-larger-prefix": "我不希望作者保留水痕。",
        "embedded-opposite": NEG + OPPOSITE,
        "ordinary-cue": OPPOSITE,
        "action-mismatch": OPPOSITE,
        "two-actions-one-statement": "请保留水痕。随后必须删去水痕。",
        "false-hypothesis-role": "请保留水痕。随后必须删去水痕。",
        "retarget-unrelated": "请保留水痕。随后必须删去水痕。",
        "false-field-split": "请保留水痕。随后必须删去水痕。",
        "repeated-target-other-position": "请保留水痕。随后必须删去水痕。",
        "unbound-object-alias": TWO,
        "double-negation": "我不希望作者不删去水痕。",
        "unrelated-clause": "我不想喝水，作者应该删去水痕。",
        "object-negation": "作者应删去不明显的水痕。",
        "hypothesis": NEG,
        "conditional": "若仍要借水痕制造暗示，我不希望作者删去水痕。",
    }.get(arm, NEG)
    # Independently generated controls known to trigger the old lexical stop.
    assert opposite_direction("keep", text) == (arm not in {"double-negation", "n10-cut-larger-prefix"})
    positive = arm in {"negative", "negative-other-form", "different-object", "hypothesis", "conditional", "quotation", "new-grade"}

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Draft":
            for item in reply["candidates"]:
                fixture_candidate(item, payload["core"])
                item.update(judgment="门槛的细节提供余韵", effect="细节让空间具体",
                            direction="检查门槛的细节", cost="会减弱余韵",
                            priority_reason="细节有叙述价值", kind="keep")
                if "商业网文编辑。" in system:
                    item["direction"] = text
                    item["evidence"] = [locator(payload["core"], 0), locator(payload["core"], 1)]
                    if arm == "repeated-target-other-position":
                        item["evidence"].append(locator(payload["core"], 2))
                    if arm == "hypothesis":
                        item["effect"] = HYP
                    if arm == "quotation":
                        item["evidence"].append(locator(payload["core"], 2))
                        item["effect"] = "纸边的“删去水痕”形成反差。"
                    if arm == "false-context":
                        item["effect"] = HYP
                    if arm == "uncovered-field":
                        item["priority_reason"] = OPPOSITE
                    if arm == "extent-hold":
                        item.update(extent="whole", judgment="全书始终具有这一效果")
                    if arm == "unsafe":
                        item["alternative"] = "直接改写成：“青灯落下，长街突然开口。”"
        if name == "Checks":
            for item, check in zip(payload["candidates"], reply["checks"], strict=True):
                check["premises"] = []
                check["reason"] = "原文本次已独立对照"
                if not item["id"].startswith("commercial.") or arm in {"missing-proof", "n10-no-proof"}:
                    continue
                primary = anchor(item, 0, "水痕")
                secondary = anchor(item, 1, "注释")
                fields = [{"field": "direction", "segments": [
                    segment(text, text, "remove", arm == "opposite", primary)
                ]}]
                if arm == "n10-truthful":
                    fields[0]["segments"] = [segment(text, text, "keep", False, primary)]
                    fields[0]["segments"][0]["action"]["polarity_text"] = "不要"
                if arm in {"n10-cut-prefix", "n10-cut-larger-prefix", "n10-cut-statement"}:
                    statement = "保留水痕。"
                    fields[0]["segments"] = (
                        [segment(text, statement, "keep", True, primary)]
                        if arm == "n10-cut-statement" else [
                            {"text": text[:-len(statement)], "action": None},
                            segment(statement, statement, "keep", True, primary),
                        ]
                    )
                if arm in {"different-object", "unbound-object-alias"}:
                    fields[0]["segments"] = [
                        segment("水痕最好保留，", "水痕最好保留", "keep", True, primary),
                        segment("删去旁边的注释。", "删去旁边的注释", "remove", True,
                                anchor(item, 1, "页码注释") if arm == "unbound-object-alias" else secondary),
                    ]
                if arm == "conditional":
                    fields[0]["segments"] = [
                        segment(text, "我不希望作者删去水痕。", "remove", False, primary,
                                "conditional", "若仍要借水痕制造暗示，")
                    ]
                if arm == "hypothesis":
                    fields.append({"field": "effect", "segments": [
                        segment(HYP, "把水痕删掉", "remove", True, primary,
                                "hypothesis", "暗示也会消散")
                    ]})
                if arm == "quotation":
                    fields.append({"field": "effect", "segments": [
                        segment(item["effect"], "删去水痕", "remove", True,
                                anchor(item, 2, "删去水痕"), "quotation")
                    ]})
                if arm == "embedded-opposite":
                    fields[0]["segments"][0]["action"]["statement"] = NEG
                if arm == "false-context":
                    fields.append({"field": "effect", "segments": [
                        segment(HYP, "把水痕删掉", "remove", True, primary, "hypothesis", "不存在的条件")
                    ]})
                if arm == "ordinary-cue":
                    fields[0]["segments"][0]["action"]["polarity_text"] = "希望"
                if arm == "action-mismatch":
                    fields[0]["segments"][0]["action"].update(operation="keep", affirmative=True, polarity_text=None)
                if arm == "two-actions-one-statement":
                    fields[0]["segments"] = [segment(text, text, "keep", True, primary)]
                    fields[0]["segments"][0]["action"]["operation_text"] = "保留"
                if arm in {"retarget-unrelated", "false-field-split", "repeated-target-other-position"}:
                    second = segment("随后必须删去水痕。", "随后必须删去水痕。", "remove", True,
                                     secondary if arm == "retarget-unrelated" else anchor(item, 2, "水痕")
                                     if arm == "repeated-target-other-position" else primary)
                    fields[0]["segments"] = [
                        segment("请保留水痕。", "请保留水痕。", "keep", True, primary), second
                    ]
                    if arm == "false-field-split":
                        fields[0]["segments"] = fields[0]["segments"][:1] + [
                            {"text": "随后必", "action": None}, {"text": "须删去水痕。", "action": None}
                        ]
                if arm == "false-hypothesis-role":
                    fields[0]["segments"] = [
                        segment("请保留水痕。", "请保留水痕。", "keep", True, primary),
                        segment("随后必须删去水痕。", "必须删去水痕。", "remove", True, primary,
                                "hypothesis", "随后"),
                    ]
                if arm == "double-negation":
                    fields[0]["segments"][0]["action"]["polarity_text"] = "不希望"
                if arm == "unrelated-clause":
                    fields[0]["segments"][0]["action"]["polarity_text"] = "不想"
                if arm == "object-negation":
                    fields[0]["segments"][0]["action"]["polarity_text"] = "不"
                if arm == "polarity-missing":
                    fields[0]["segments"][0]["action"]["polarity_text"] = None
                if arm == "polarity-overlap":
                    fields[0]["segments"][0]["action"]["polarity_text"] = "删去"
                if arm == "missing-anchor":
                    fields[0]["segments"][0]["action"]["target"]["quote"] = "石榴"
                if arm == "wrong-target":
                    fields[0]["segments"][0]["action"]["target"]["evidence_id"] = source_id(item["id"], 0)
                if arm == "wrong-text":
                    fields[0]["segments"][0]["text"] += "变动"
                if arm == "contradiction":
                    fields.append({"field": "priority_reason", "segments": [
                        segment(item["priority_reason"], item["priority_reason"], "remove", True, primary)
                    ]})
                check["semantic"]["direction_review"] = {"primary": primary, "fields": fields}
                if arm == "advice-inconsistent":
                    check["semantic"]["advice_consistent"] = False
                if arm == "real-counter":
                    field = next(f for f in check["semantic"]["fields"] if f["field"] == "effect")
                    field["claims"] = [{
                        "assertion": field["text"], "relation": "contradicted",
                        "fact": {"subject": "石门槛", "predicate": "有", "object": "水痕",
                                 "time": "此刻", "channel": "objective", "positive": False},
                        "sources": [locator(payload["core"], 2)],
                    }]
                if arm == "new-reason":
                    check["reason"] = OPPOSITE
                if arm == "extent-hold":
                    check["checked_extent"] = "whole"
        if name == "Ruling" and arm == "negative":
            # Real author objection without independently confirmed cause
            # for a reversal: retain the already checked finding and score.
            reply.update(decision="withdraw", basis="none", replacement=None,
                         evidence=[locator(payload["core"], 0)], reason="作者希望再核对此项。",
                         common="以实际门槛为限", difference="读法仍可不同")
        if name == "Grading":
            for grade in reply["assessments"]:
                grade["reason"] = OPPOSITE if arm == "new-grade" and payload["verified"][0]["id"].startswith("commercial.") else "细节为阅读留下余韵。"
        if name == "Selection":
            entries = {entry["id"]: entry for entry in payload["entries"]}
            for row in reply["placements"]:
                # Reuse exact independently checked suspicious field only.
                row["reason"] = (OPPOSITE if arm == "new-placement" else entries[row["id"]]["direction"]) if row["id"].startswith("commercial.") else entries[row["id"]]["priority_reason"]
        return reply

    provider.answer = answer
    report, trace = await captured(current, provider, monkeypatch, tmp_path, "direction-role-" + arm)
    literary = next(f for f in report["findings"] if f["route"] == "literary")
    assert literary["status"] == "verified" and literary["id"] in report["first_screen"]
    commercial = [f for f in report["findings"] if f["route"] == "commercial"]
    if arm == "unsafe":
        assert not commercial
    else:
        (finding,) = commercial
        assert finding["status"] == ("verified" if positive else "pending"), finding
        assert (finding["id"] in report["first_screen"]) == positive
        if positive:
            assert verified_proof(finding)
            assert verified_proof(canonical_json(finding))
            moved = deepcopy(finding)
            moved["evidence"][0]["start"] += 1
            moved["evidence"][0]["end"] += 1
            assert not verified_proof(moved)
            amended = deepcopy(finding)
            amended["direction"] += "修改"
            assert not verified_proof(amended)
        if arm == "real-counter":
            assert P3 in [e["quote"] for e in finding["counter"]]
        if arm == "extent-hold":
            assert finding["reason"] != "意见标签与明确的取舍建议相反，暂不作定论，请复核"
    assert all((g["score"] is not None) == (positive and arm != "new-grade") for g in report["assessments"] if g["route"] == "commercial")
    assert trace["reports"][0]["first_screen"] == report["first_screen"]
    if arm == "negative":
        revised = await trigger(current, report, target_id=commercial[0]["id"],
                                kind="challenge", message="请重新核对原判断。")
        # Existing adjudication contract explicitly retains a gap for
        # an unknown decision; publishing honest partial is required.
        assert revised["status"] == "partial" and revised["error"] is None
        assert "反证不足，争议保留" in revised["gaps"]
        assert revised["verdict"]["decision"] == "unknown"
        surviving = next(f for f in revised["findings"] if f["id"] == commercial[0]["id"])
        assert surviving["direction_proof"] == commercial[0]["direction_proof"]
        assert verified_proof(surviving)
        assert revised["first_screen"] == report["first_screen"]
        assert revised["assessments"] == report["assessments"]
        client, book, _ = current
        history = (await client.get(f"{book}/reviews/{report['run_id']}/history")).raise_for_status().json()
        assert history[0]["findings"] == report["findings"]
        assert history[0]["assessments"] == report["assessments"]
        import json
        import os
        from pathlib import Path
        if target := os.environ.get("SNOW_BOUNDED_EVIDENCE"):
            with (Path(target) / "direction-role-negative-history.json").open("x") as out:
                json.dump({"first_run": report["run_id"], "child": revised, "history": history}, out, ensure_ascii=False)


@pytest.mark.parametrize("arm", [
    "different-count", "reordered", "wrong-kind", "cross-candidate", "duplicate",
    "missing", "partial", "wrong-source-role", "cross-source", "unused", "no-continuity",
    "counter", "wrong-offset",
])
async def test_actual_typed_occurrences(manuscript, provider, monkeypatch, tmp_path, arm):
    current = await edit(manuscript, P1, P2, P3)
    base = provider.answer
    positive = arm in {"different-count", "reordered"}

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Draft":
            for item in reply["candidates"]:
                fixture_candidate(item, payload["core"])
                item.update(judgment="两处物件使记录具体", kind="keep",
                            condition="仅限所列两处", effect="物件提供实物感")
                if "商业网文编辑。" in system:
                    item["evidence"] = [locator(payload["core"], 0), locator(payload["core"], 2)]
                    item["comparison_occurrences"] = [1, 0]
        if name == "Checks":
            for i, (item, check) in enumerate(zip(payload["candidates"], reply["checks"], strict=True)):
                check["premises"] = []
                if item["id"].startswith("commercial."):
                    rows = payload["core"]
                    assert item["comparison_occurrences"] == item["evidence_ids"][::-1]
                    check["semantic"]["local_scope"] = {
                        "field": "condition", "boundary": "仅限所列两处",
                        "sources": [locator(rows, j) for j in (2, 0, 1)],
                        "occurrences": [1, 0],
                        "counterexamples": [{"source": locator(rows, 1), "relation": "qualifies"}],
                    }
                    if arm == "no-continuity":
                        check["semantic"]["local_scope"]["sources"] = [locator(rows, 0), locator(rows, 2)]
                        check["semantic"]["local_scope"]["counterexamples"] = []
                    if arm == "counter":
                        check["semantic"]["local_scope"]["counterexamples"][0]["relation"] = "contradicts"
                    if arm == "wrong-offset":
                        check["semantic"]["local_scope"]["sources"][0]["start"] += 1
                    unit = source_table_control(check)
                    local = unit["semantic"]["local_scope"]
                    if arm == "reordered":
                        unit["source_table"].reverse()
                        local["occurrences"].reverse()
                    elif arm == "wrong-kind":
                        local["occurrences"] = [source_id(item["id"], 0), source_id(item["id"], 1)]
                    elif arm == "cross-candidate":
                        from app.editorial.check_identity import evidence_id
                        local["occurrences"] = [item["evidence_ids"][0], evidence_id("other.candidate", 1)]
                    elif arm == "duplicate":
                        local["occurrences"] = [item["evidence_ids"][0]] * 2
                    elif arm == "missing":
                        del local["occurrences"]
                    elif arm == "partial":
                        local["occurrences"] = item["evidence_ids"][:1]
                    elif arm == "wrong-source-role":
                        local["sources"][0] = item["evidence_ids"][0]
                    elif arm == "cross-source":
                        local["sources"][0] = source_id("other.candidate", 0)
                    elif arm == "unused":
                        unit["source_table"].append({"id": source_id(item["id"], 3), **locator(rows, 0, "石门槛")})
                    reply["checks"][i] = unit
        if name == "Grading":
            for grade in reply["assessments"]:
                grade["reason"] = "物件细节提供实物感。"
        return reply

    provider.answer = answer
    report, trace = await captured(current, provider, monkeypatch, tmp_path, "typed-occurrence-" + arm, verify_measurement=True)
    literary = next(f for f in report["findings"] if f["route"] == "literary")
    commercial = next(f for f in report["findings"] if f["route"] == "commercial")
    assert literary["status"] == "verified"
    assert commercial["status"] == ("verified" if positive else "pending"), commercial
    assert (commercial["id"] in report["first_screen"]) == positive
    assert all((g["score"] is not None) == positive for g in report["assessments"] if g["route"] == "commercial")
    if positive:
        assert [e["quote"] for e in commercial["evidence"]] == [P1, P3]
        assert P2 in [e["quote"] for e in commercial["counter"]]
    assert trace["reports"][0]["first_screen"] == report["first_screen"]


def test_whole_field_inventory_requires_unique_ordered_original_spans():
    # Pure structure: an operative action cannot be reassigned to a same
    # type token elsewhere merely because a model chose different segments.
    assert unique_ordered_indices(["keep", "remove"], ["keep", "remove"]) == [0, 1]
    assert unique_ordered_indices(["keep", "review", "remove"], ["keep", "remove"]) == [0, 2]
    assert unique_ordered_indices(["keep", "remove", "remove"], ["keep", "remove"]) is None
    assert unique_ordered_indices(["remove", "keep"], ["keep", "remove"]) is None
    assert unique_ordered_indices(["remove"], []) == []


def test_literal_argument_overlap_requires_actual_maximal_unique_binding():
    # No vocabulary/semantics in these geometry controls. The full argument
    # stays the identity when its unique literal refers to original source.
    assert exact_argument_overlap("abcdXYZ", "abcd", "0abcd.", 1)
    assert not exact_argument_overlap("abcdXYZ", "ab", "0abcd.", 1)
    assert not exact_argument_overlap("abcdXYZ", "abcd", "0abcd.Z", 1)
    assert not exact_argument_overlap("abcdXYZ", "abcd", "0abcd.abcd", 1)
    assert exact_argument_overlap("headingend", "end", "literalend", 7)


def test_operation_scopes_are_original_boundaries_not_review_segments():
    # Structural coordinates, independent of any particular language.
    a, b = (2, 3, "keep"), (6, 7, "remove")
    assert immutable_scopes("abcdefghi.", [a]) == {a: (0, 10, 10, None)}
    assert immutable_scopes("abcdefghi.", [a, b]) is None
    assert immutable_scopes("abcd,efghi.", [a, b]) == {
        a: (0, 4, 5, None), b: (5, 11, 11, None),
    }
    assert immutable_scopes('a"b,c"de,fg', [(6, 7, "keep")]) == {
        (6, 7, "keep"): (0, 11, 11, None),
    }
    assert immutable_scopes("abcd,x,efghi.", [a, (8, 9, "remove")]) is None
