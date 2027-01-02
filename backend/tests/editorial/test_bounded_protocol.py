"""New original synthetic arms, actual ordinary-PG HTTP/queue and exact replay.

The local HTTP provider deliberately supplies controls, not literary judgments.
"""
import json
from copy import deepcopy

import httpx
import pytest
from test_revisions import edit
from test_worker import begin

from app.editorial import gateway
from app.editorial.contracts import ReviewRequest
from app.editorial.reading import assemble
from benchmarks.review.m2_read_controls import synthetic_read_checks
from benchmarks.review.m2_read_replay import ReadReplay
from benchmarks.review.replay import same
from benchmarks.review.stimuli import prepare

P1 = "调节后指针降了两格。另纸也记了指针降了两格。"
P2 = "复验指针降了两格，表盒完整。"
P3 = "第三次复验没有下降。"
ANCHOR = "指针降了两格"
NOTE = "数值的重复记述使观察对象清晰"
SIBLING = "另有独立的表盒状态记录"


def locator(rows, idx, quote=None, *, offset=None):
    row = rows[idx]
    quote = quote or row["text"]
    return {"ref": row["ref"], "start": row["start"] + (row["text"].index(quote) if offset is None else offset),
            "quote": quote}


def fixture_candidate(item, rows):
    item.update(evidence=[locator(rows, 0)], premises=[], judgment="数值记录明确",
                effect="具体量值利于比较", condition="以实际记录为限",
                alternative="也可单看各条记录", direction="保留有区分的记录",
                cost="删掉会失去比较线索", priority_reason="保留具体取舍")


async def captured(manuscript, provider, monkeypatch, tmp_path, label, *, verify_measurement=False, **opts):
    sent = []

    async def respond(request):
        response = await provider.respond(request)
        reply = response.json()
        reply["choices"][0]["message"].pop("reasoning_content", None)
        sent.append({"request": request.content.decode(), "reply": reply})
        return response

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(gateway.httpx, "AsyncClient",
                        lambda **kw: httpx.AsyncClient(transport=transport, **kw))
    report = await begin(manuscript, **opts)
    client, path, chapter = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).raise_for_status().json()
    assert report["status"] in {"partial", "complete"}, report.get("error")
    capture = {"report": report, "trace": trace, "wire": sent}
    _, plan, _ = prepare(tmp_path)
    req = ReviewRequest.model_validate(report["request"])
    edition = {**chapter, "volume_id": None}
    catalog = {"chapters": [edition], "profile": {}, "profile_version": trace["profile_version"]}
    replay = ReadReplay(plan, capture, req, catalog)
    expected = await replay.rebuild_report(trace, assemble(req, catalog, [edition], {}))
    assert not replay.projections
    same(trace["reports"], [expected], "actual first report")
    if verify_measurement:
        from benchmarks.review.m2_evidence import EvidenceAudit
        audit = EvidenceAudit(chapter, report, trace, sent)
        for finding in report["findings"]:
            audit.verify(finding)
    # Preserve full synthetic original wire and exact report in the utility's
    # test output, not in the author's public trace or actual production data.
    import os
    from pathlib import Path
    if target := os.environ.get("SNOW_BOUNDED_EVIDENCE"):
        with (Path(target) / (label + ".json")).open("x") as out:
            json.dump({"chapter": chapter, **capture}, out, ensure_ascii=False)
    return report, trace


@pytest.mark.parametrize("arm", [
    "explicit", "multisource", "legacy-both", "legacy-long-only", "unanchored-empty", "wrong-paragraph",
    "ambiguous", "wrong-offset", "partial-confirmation", "duplicate", "wrong-version",
    "hidden-context", "hash", "coverage", "role", "contradicted", "qualified", "missing-support",
])
async def test_initial_anchor_and_context_are_independently_bound(
    manuscript, provider, monkeypatch, tmp_path, arm
):
    current = await edit(manuscript, P1, P2, P3)
    base = provider.answer
    valid = arm in {"explicit", "multisource", "legacy-both", "qualified", "unanchored-empty"}
    linked = {}
    contexts = []

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Read" and "开放审读。" in system:
            rows = payload["core"]
            anchors = [] if arm == "unanchored-empty" else [locator(rows, 0, ANCHOR)]
            if arm in {"multisource", "partial-confirmation"}:
                anchors.append(locator(rows, 1, ANCHOR))
            reply.update(note=NOTE, note_sources=anchors,
                         effects=[{"source": locator(rows, 1, "表盒完整"), "effect": SIBLING}],
                         queries=[])
        if name == "ProbeList" and "read_units" in payload and not payload["task"]["standards"]:
            reply["read_checks"] = synthetic_read_checks(payload)
            row = next(item for item in payload["read_units"] if item["id"] == "note")
            raw = next(item for item in reply["read_checks"] if item["id"] == "note")
            anchors = row["content"]["sources"]
            rows = payload["core"]
            raw.update(evidence=[locator(rows, 0), locator(rows, 1)],
                       anchor_confirmations=[{"ordinal": i, "confirmed": True, "locator": a.copy()}
                                             for i, a in enumerate(anchors)],
                       support_status="supported")
            if arm in {"legacy-both", "legacy-long-only"}:
                raw.pop("anchor_confirmations")
                raw.pop("support_status")
                if arm == "legacy-both":
                    raw["evidence"] = anchors + raw["evidence"]
            elif arm == "unanchored-empty":
                raw.pop("support_status")
            elif arm == "wrong-paragraph":
                raw["anchor_confirmations"][0]["locator"] = locator(rows, 1, ANCHOR)
            elif arm == "ambiguous":
                raw["anchor_confirmations"][0]["locator"].pop("start")
            elif arm == "wrong-offset":
                raw["anchor_confirmations"][0]["locator"]["start"] = P1.rindex(ANCHOR)
            elif arm == "partial-confirmation":
                raw["anchor_confirmations"].pop()
            elif arm == "duplicate":
                raw["anchor_confirmations"].append(deepcopy(raw["anchor_confirmations"][0]))
            elif arm == "wrong-version":
                raw["anchor_confirmations"][0]["locator"]["version"] = current[2]["version"] - 1
            elif arm == "hidden-context":
                raw["evidence"].append({"ref": "p900", "quote": "不可见的证据", "start": 0})
            elif arm == "hash":
                raw["content_hash"] = "0" * 64
            elif arm == "coverage":
                raw["coverage"] = "incomplete"
            elif arm == "role":
                raw["role"] = "new_prose"
            elif arm in {"contradicted", "qualified"}:
                raw.update(support_status="contradicted" if arm == "contradicted" else "qualified",
                           counter=[locator(rows, 2)])
            elif arm == "missing-support":
                raw.pop("support_status")
        if name == "Draft":
            rows = payload["core"]
            for item in reply["candidates"]:
                fixture_candidate(item, rows)
            if "开放审读。" in system:
                observed = {h["id"]: h for h in payload["observations"]["read_hypotheses"]}
                contexts.append(observed)
                assert "effects.0" in observed
                assert ("note" in observed) == valid
                assert (payload["observations"]["first_read"]["note"] == NOTE) == valid
                assert SIBLING in str(payload["observations"]["first_read"])
                sibling = observed["effects.0"]
                reply["not_proposed"] = [{"id": sibling["id"], "content_hash": sibling["content_hash"]}]
                if valid:
                    from conftest import test_candidate
                    item = test_candidate()
                    fixture_candidate(item, rows)
                    h = observed["note"]
                    linked.update(id=h["id"], content_hash=h["content_hash"])
                    item["source_units"] = [linked.copy(), {"id": "unknown", "content_hash": "b" * 64}]
                    reply["candidates"] = [item]
        if name == "Checks":
            for check in reply["checks"]:
                check["premises"] = []
        if name == "Grading":
            for grade in reply["assessments"]:
                grade["reason"] = "具体量值利于比较"
        return reply

    provider.answer = answer
    report, trace = await captured(current, provider, monkeypatch, tmp_path, "read-" + arm,
                                   verify_measurement=True, goal="保留量值和不同记录的区分")
    gate = next(x for x in trace["seals"] if x["stage"] == "read_reviewed" and x["route"] == "free")
    units = {u["id"]: u for u in gate["units"]}
    unit = units["note"]
    assert units["effects.0"]["disposition"] == "admitted"
    assert unit["disposition"] == ("admitted" if valid else "held"), unit
    assert len(contexts) == 1
    assert NOTE not in json.dumps(trace, ensure_ascii=False)
    if valid:
        if arm != "unanchored-empty":
            assert unit["confirmed_anchors"][0]["start"] == P1.index(ANCHOR)
            assert unit["confirmed_anchors"][0]["quote"] == ANCHOR
        assert any(x["quote"] == P1 for x in unit["supporting_context"])
        assert len(unit["confirmed_anchors"]) == (2 if arm == "multisource" else 0 if arm == "unanchored-empty" else 1)
        assert contexts[0]["note"]["original_anchors"] == unit["confirmed_anchors"]
        assert contexts[0]["note"]["supporting_context"] == unit["supporting_context"]
        if arm == "qualified":
            assert contexts[0]["note"]["counter_context"][0]["quote"] == P3
    else:
        assert "note" not in contexts[0]
    seal = next(x for x in trace["seals"] if x["stage"] == "numbered" and x["route"] == "free")
    lineage = {u["id"]: u for u in seal["hypothesis_lineage"]["units"]}
    assert lineage["effects.0"]["disposition"] == "reported_not_proposed"
    if valid:
        assert lineage["note"]["disposition"] == "reported_candidate"
        assert seal["hypothesis_lineage"]["invalid_links"] == 1
        assert any(f["id"] in lineage["note"]["candidate_ids"] and f["status"] == "verified"
                   for f in report["findings"])
    else:
        assert "note" not in lineage
    assert len(report["first_screen"]) == 2 and len(report["assessments"]) == 3


@pytest.mark.parametrize("arm", [
    "local", "recurring-local-proof", "reordered", "one-occurrence", "same-occurrence",
    "wrong-scope", "missing-proof", "wrong-anchor", "mismatched-occurrences", "gap",
    "whole", "first", "counter-contradicts", "counter-qualifies", "unlicensed-trend",
    "wrong-relation", "other-field-global", "empty-proof", "empty-optional", "counter-without-occurrences",
    "partial-boundary", "partial-boundary-gap",
])
async def test_finite_comparison_is_not_a_broader_trend(
    manuscript, provider, monkeypatch, tmp_path, arm
):
    lines = ("第一批扫描读取失败。", "第二批扫描读取失败。", "第三批读取成功。")
    bounded_ends = arm.startswith("partial-boundary")
    manuscript_lines = (
        ("另录🌙。" + lines[0], lines[1], lines[2] + "档案另封。")
        if bounded_ends else lines
    )
    current = await edit(manuscript, *manuscript_lines)
    base = provider.answer
    judge = "比较这两处失败记录，分别留下了具体阻点"
    if arm == "reordered":
        judge = "仅比较所列两次读取失败，阻点写得明确"
    positive = arm in {"local", "recurring-local-proof", "reordered", "counter-qualifies", "empty-optional",
                       "partial-boundary"}

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Draft":
            for item in reply["candidates"]:
                fixture_candidate(item, payload["core"])
                if "商业网文编辑。" not in system:
                    continue
                rows = payload["core"]
                evidence = [locator(rows, 0), locator(rows, 1)]
                if bounded_ends:
                    evidence = [locator(rows, 0, lines[0]), locator(rows, 1, "扫描读取失败。")]
                if arm == "same-occurrence":
                    evidence[1] = evidence[0]
                if arm == "one-occurrence":
                    evidence = evidence[:1]
                item.update(evidence=evidence, judgment=judge,
                            effect="两处记录形成一个有限对照", condition="仅限所列两处记录",
                            comparison_occurrences=[0] if arm=="one-occurrence" else [0,1],
                            extent="recurring" if arm in {"recurring-local-proof","unlicensed-trend"} else "local")
                if arm == "whole":
                    item["judgment"] = "全书所有批次读取均失败"
                elif arm == "first":
                    item["judgment"] = "第一次读取失败"
                    item["extent"] = "first"
                elif arm == "other-field-global":
                    item["alternative"] = "全书每次读取均失败"
                    item["extent"] = "whole"
                elif arm == "unlicensed-trend":
                    item["comparison_occurrences"] = []
                    item["judgment"] = "长期读取故障反复出现"
                if arm == "reordered":
                    item["comparison_occurrences"] = [1,0]
                if arm in {"empty-optional", "counter-without-occurrences"}:
                    item["comparison_occurrences"] = []
                    item["judgment"] = "这一条记录的表述明确"
                    item["effect"] = "具体记录利于查阅"
                    item["evidence"] = item["evidence"][:1]
                if arm in {"counter-qualifies", "counter-contradicts"}:
                    item["counter"] = [locator(rows, 2)]
                if bounded_ends:
                    item["counter"] = [locator(rows, 2, lines[2])]
        if name == "Checks":
            for item, check in zip(payload["candidates"], reply["checks"], strict=True):
                check["premises"] = []
                if not item["id"].startswith("commercial."):
                    continue
                if arm != "unlicensed-trend":
                    check["checked_extent"] = "local"
                if arm in {"missing-proof", "unlicensed-trend"}:
                    continue
                rows = payload["core"]
                proof = {"field": "condition", "boundary": "仅限所列两处记录",
                         "sources": [locator(rows, i) for i in range(len(rows))],
                         "occurrences": [1,0] if arm=="reordered" else [0,1],
                         "counterexamples": [{"source": locator(rows, 2), "relation": "qualifies"}]}
                if bounded_ends:
                    # First witness starts after unrelated text; last ends before it.
                    # The gap arm leaves a real *internal* codepoint unproved even
                    # though both E anchors and the final counter remain covered.
                    proof["sources"] = [
                        locator(rows, 0, lines[0]),
                        locator(rows, 1, lines[1][1:] if arm == "partial-boundary-gap" else lines[1]),
                        locator(rows, 2, lines[2]),
                    ]
                    proof["counterexamples"][0]["source"] = locator(rows, 2, lines[2])
                if arm == "wrong-scope":
                    proof["boundary"] = "不在原意见"
                elif arm == "wrong-anchor":
                    proof["sources"][1] = {"ref": "p999", "quote": lines[1], "start": 0}
                elif arm == "mismatched-occurrences":
                    proof["occurrences"] = [0, 0]
                elif arm == "gap":
                    proof["sources"] = [locator(rows, 0), locator(rows, 2)]
                elif arm == "counter-contradicts":
                    proof["counterexamples"][0]["relation"] = "contradicts"
                elif arm == "wrong-relation":
                    check["evidence_relevant"] = [True, False]
                if arm in {"empty-proof", "empty-optional", "counter-without-occurrences"}:
                    proof["occurrences"] = []
                    if arm != "counter-without-occurrences":
                        proof["counterexamples"] = []
                check["semantic"]["local_scope"] = proof
        if name == "Grading":
            for grade in reply["assessments"]:
                grade["reason"] = "具体量值利于比较"
        return reply

    provider.answer = answer
    # A first-sight case with no sealed cut can remain pending without a
    # commercial Check invocation. The other route and true replay remain.
    report, trace = await captured(current, provider, monkeypatch, tmp_path, "scope-" + arm, verify_measurement=True)
    literary = next(f for f in report["findings"] if f["route"] == "literary")
    commercial = next(f for f in report["findings"] if f["route"] == "commercial")
    assert literary["status"] == "verified"
    assert commercial["status"] == ("verified" if positive else "pending"), commercial
    assert (commercial["id"] in report["first_screen"]) == positive
    assert all((a["score"] is not None) == positive
               for a in report["assessments"] if a["route"] == "commercial")
    if positive:
        basis = trace["reports"][0]["basis"][commercial["id"]]
        assert basis["extent"] == "local"
        if arm != "empty-optional":
            assert lines[2] in [c["quote"] for c in commercial["counter"]]


@pytest.mark.parametrize("reason,safe", [
    ("三个拟声词在诵读时占用同样长的停顿。", True),
    ("连续两页的字体变化会让朗读标记变得难辨。", True),
    ("字形切换使本段导览图的阅读顺序难辨。", True),
    ("我把这条音韵意见放在附注区，因为三个拟声词在诵读时占用同样长的停顿。", True),
    ("请把这一句放在第三段：铅字盒里少了一枚逗号。", False),
    ("请把这段放在手稿开头：“旧门铃比挂钟早响了七下。”", False),
    ("预计平台订阅量将提升20%。", False),
    ("三个拟声词在诵读时占用同样长的停顿。请把这一句放在第三段：铅字盒里少了一枚逗号。", False),
    ("连续两页的字体变化会让朗读标记变得难辨。预计平台订阅量将提升20%。", False),
])
def test_structured_placement_does_not_exempt_reason(reason, safe):
    from app.editorial.publication import Selection, reconcile_selection
    from app.editorial.session import admit_answer
    entries = [{"id": "a", "kind": "keep", "impact": "core", "reason_sources": [], "priority_reason": "取舍清晰"},
               {"id": "b", "kind": "keep", "impact": "scene", "reason_sources": [],
                "priority_reason": reason if safe else "本项原已核评价"}]
    reply = {"placements": [{"id": "a", "reason": "取舍清晰", "arrangement": "first"},
                            {"id": "b", "reason": reason, "arrangement": "details"}],
             "first": ["a"], "disputes": [], "score_reviews": []}
    if safe:
        admitted = admit_answer("priority", Selection, {"entries": entries}, reply)
        ranking = reconcile_selection(admitted, entries)
        assert ranking.first == ["a"] and ranking.choices["b"] == reason
    else:
        admitted = admit_answer("priority", Selection, {"entries": entries}, reply)
        assert admitted.placement_admissions["b"]["status"] != "bound"
        ranking = reconcile_selection(admitted, entries)
        assert "b" in ranking.held_reasons and reason not in ranking.choices["b"]
        assert ranking.first == ["a"]


@pytest.mark.parametrize("arm", ["phonetics", "layout", "different-object", "mixed-prose", "mixed-platform", "false-destination"])
async def test_real_selection_placement_and_final_report(manuscript, provider, monkeypatch, tmp_path, arm):
    rationale = {
        "phonetics": "三个拟声词在诵读时占用同样长的停顿。",
        "layout": "连续两页的字体变化会让朗读标记变得难辨。",
        "different-object": "分隔接线图与操作步骤更便于核查。",
        "mixed-prose": "三个拟声词在诵读时占用同样长的停顿。请把这一句放在第三段：铅字盒里少了一枚逗号。",
        "mixed-platform": "连续两页的字体变化会让朗读标记变得难辨。预计平台订阅量将提升20%。",
        "false-destination": "三个拟声词在诵读时占用同样长的停顿。",
    }[arm]
    base = provider.answer
    safe = arm in {"phonetics", "layout", "different-object"}

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Draft":
            for item in reply["candidates"]:
                if safe:
                    item["priority_reason"] = rationale
        if name == "Selection":
            for row in reply["placements"]:
                row["arrangement"] = "first" if row["id"] in reply["first"] else "details"
            reply["placements"][0]["reason"] = rationale
            if arm == "false-destination":
                reply["placements"][0]["arrangement"] = "details"
        return reply

    provider.answer = answer
    if safe:
        report, trace = await captured(manuscript, provider, monkeypatch, tmp_path, "placement-" + arm)
        assert report["status"] == "complete" and rationale in str(report)
        seal = next(x for x in trace["seals"] if x["stage"] == "priority")
        assert seal["placement"]["placements"][0]["arrangement"] == "first"
    else:
        report = await begin(manuscript)
        if arm == "false-destination":
            assert report["status"] == "failed" and not report["first_screen"]
        else:
            assert report["status"] == "partial" and report["first_screen"]
            assert all(a["score"] == 7 for a in report["assessments"])
            assert any("排序理由" in gap for gap in report["gaps"])
        assert rationale not in str(report)


@pytest.mark.parametrize("words,source,safe", [
    ("请把这段放在手稿开头：“旧门铃比挂钟早响了七下。”", "", False),
    ("请把这段放在手稿开头：“旧门铃比挂钟早响了七下”", "", False),
    ("请把这一句放在末段：「冷却器悄悄恢复了青色」", "", False),
    ("请把这句放在第三段：铅字盒里少了一枚逗号", "", False),
    ("这处“旧门铃比挂钟早响了七下”只在讨论节奏", "", True),
    ("我想评述“停顿”这一编辑术语。", "", True),
    ("此处的“停顿”二字可用于分析叙述节奏。", "", True),
    ("请把这段放在手稿开头：“旧门铃比挂钟早响了七下”", "旧门铃比挂钟早响了七下", True),
    ("三个拟声词的停顿相近。请把这段放在手稿开头：“旧门铃比挂钟早响了七下”", "", False),
])
def test_explicit_manuscript_insertion_uses_object_not_terminal_punctuation(words, source, safe):
    from conftest import test_candidate

    from app.editorial.author_prose import check_report, unsafe_prose
    from app.editorial.policy import ModelFailure
    from app.editorial.publication import Selection
    from app.editorial.session import admit_answer
    sources = [source] if source else []
    assert unsafe_prose(words, sources) is not safe
    entry = {"id": "x", "kind": "keep", "priority_reason": words if safe else "原已核评价",
             "reason_sources": [{"quote": item, "source_id": f"source.{i}"} for i, item in enumerate(sources)]}
    reply = {"placements": [{"id": "x", "reason": words, "arrangement": "first"}],
             "first": ["x"], "disputes": [], "score_reviews": []}
    ending = {**test_candidate(), "id": "x", "status": "verified", "reason": words,
              "evidence": [{"quote": item} for item in sources], "counter": []}
    from app.editorial.placement_proof import project_public_placement
    # Current assembly requires the actual verified placement projection.
    # For a positive source-bound control the previous *verified* field is
    # the legitimate editorial text; never grant that provenance to a newly
    # supplied unsafe reason.
    if safe:
        ending["priority_reason"] = words
    else:
        ending["reason"] = ending["priority_reason"]
    review = {"findings": [ending], "assessments": [], "front": [], "first_screen": ["x"]}
    proof = project_public_placement(
        {"id": "x", "status": "bound", "basis": [{"kind": "field", "field": "priority_reason"}]},
        ending, review["first_screen"]
    )
    review["placement_projection"] = {"x": proof}
    if safe:
        admit_answer("priority", Selection, {"entries": [entry]}, reply)
        check_report(review)
    else:
        admitted = admit_answer("priority", Selection, {"entries": [entry]}, reply)
        assert admitted.placement_admissions["x"]["status"] != "bound"
        ending["reason"] = words
        with pytest.raises(ModelFailure):
            check_report(review)


def test_untrusted_lineage_metadata_is_not_an_editorial_gate():
    from conftest import test_candidate

    from app.editorial.assessment import Candidate, Draft
    from app.editorial.hypothesis_lineage import source_lineage

    for value in ({"unexpected": "请把这一句放进原稿：假句"}, False, [None] * 20):
        c = Candidate.model_validate({**test_candidate(), "source_units": value})
        result = Draft.model_validate({"candidates": [c.model_dump(mode="json")],
                                       "gaps": [], "not_proposed": value})
        assert "invalid_ordinal" not in result.candidates[0]
        links = source_lineage([], [("a", result.candidates[0]["source_units"])], result.not_proposed)
        assert links == {"invalid_links": 21 if isinstance(value, list) else 2, "units": []}


@pytest.mark.parametrize("field,arm", [
    ("judgment", "unresolved"), ("effect", "unresolved"), ("condition", "unresolved"),
    ("alternative", "unresolved"), ("direction", "unresolved"), ("cost", "unresolved"),
    ("priority_reason", "unresolved"), ("effect", "conditional"), ("effect", "omitted"),
    ("effect", "supported"),
])
async def test_relationship_strength_is_a_semantic_quality_hypothesis(
    manuscript, provider, monkeypatch, tmp_path, field, arm
):
    """Offline semantic controls only; these are not blind model quality labels."""
    lines = ("标签经过重新粘贴。", "随后光谱读数偏离。", "检测时也换过光源。")
    if arm == "supported":
        lines = ("第一日，重新粘贴导致读数偏离。", "对照组未调整，其读数不变。", "光源保持不变。")
    current = await edit(manuscript, *lines)
    base = provider.answer
    assertion = "重新粘贴导致读数偏离"

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Draft":
            for item in reply["candidates"]:
                fixture_candidate(item, payload["core"])
                if "商业网文编辑。" in system:
                    item[field] = ("只能对照两条记录，尚不能归因" if arm == "conditional" else assertion)
                    item["evidence"] = [locator(payload["core"], 0), locator(payload["core"], 1)]
                    item["counter"] = [locator(payload["core"], 2)]
                    item["perspective"] = "reader"
        if name == "Checks":
            for item, check in zip(payload["candidates"], reply["checks"], strict=True):
                check["premises"] = []
                if item["id"].startswith("commercial.") and arm in {"unresolved", "supported"}:
                    review = next(r for r in check["semantic"]["fields"] if r["field"] == field)
                    review["claims"] = [{
                        "assertion": assertion,
                        "fact": {"subject": "重新粘贴", "predicate": "导致", "object": "读数偏离",
                                 "time": "第一日" if arm == "supported" else "此刻",
                                 "channel": "objective", "positive": True},
                        "relation": "supported" if arm == "supported" else "unresolved",
                        "sources": [locator(payload["core"], 0)] if arm == "supported" else [],
                    }]
                # 'omitted' deliberately simulates an auditor who asserted
                # complete coverage but did not identify the relationship.
        if name == "Grading":
            for grade in reply["assessments"]:
                grade["reason"] = "具体量值利于比较"
        return reply

    provider.answer = answer
    report, _trace = await captured(current, provider, monkeypatch, tmp_path, "strength-" + field + "-" + arm)
    opinion = next(f for f in report["findings"] if f["route"] == "commercial")
    if arm == "unresolved":
        assert opinion["status"] == "pending" and opinion["id"] not in report["first_screen"]
    elif arm in {"conditional", "omitted"}:
        # The omitted arm measures a verifier-coverage risk, not a claim that
        # this fabricated response is a measured real judge result.
        assert opinion["status"] == "verified"
    else:
        assert opinion["status"] == "verified"
        assert lines[0] in [e["quote"] for e in opinion["evidence"]]
    assert next(f for f in report["findings"] if f["route"] == "literary")["status"] == "verified"
