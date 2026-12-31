"""Synthetic failure injection. No book excerpt or actual model response is used."""

from uuid import uuid4

import pytest

from app.editorial.assessment import Candidate, bind
from app.editorial.contracts import ReviewRequest
from app.editorial.discovery import compare_scenes, find_sources, form_checks
from app.editorial.discussion import Difference, checked_changes
from app.editorial.first_read import Probe, Read, ReadPass, Scene
from app.editorial.policy import ModelFailure
from app.editorial.publication import Selection, reconcile_selection
from app.editorial.reading import ScopeError, assemble, windows


def fixture():
    text = [
        ["卢星负责签字。卢青提议撤展。", "玻璃罩是信号。"],
        ["小卢命人收起玻璃罩。", "门口那人只是站着。"],
        ["卢青这次自己签了字。", "他问：“等等，，先看清楚。"],
    ]
    editions = [
        {
            "id": str(uuid4()),
            "version": 1,
            "volume_id": str(uuid4()),
            "paragraphs": [{"id": str(uuid4()), "text": line} for line in chapter],
        }
        for chapter in text
    ]
    req = ReviewRequest(scope="book", context="book", operation_id=uuid4())
    memory = {
        "items": [
            {
                "name": "卢青",
                "aliases": ["小卢"],
                "paragraphs": [
                    {
                        "chapter_id": editions[0]["id"],
                        "version": 1,
                        "paragraph_id": editions[0]["paragraphs"][0]["id"],
                    }
                ],
            }
        ]
    }
    scope = assemble(req, {"chapters": editions}, editions, memory)
    batches = windows(scope.target, 5000)
    notes = []
    for i, (decider, actor) in enumerate([("卢青", "卢星"), ("小卢", "他人"), ("卢青", "卢青")]):
        scene = Scene(
            first=batches[i][0].ref,
            last=batches[i][-1].ref,
            topic="签字",
            involved=[decider, actor],
            decider=decider,
            actor=actor,
            cost="展览可能取消",
            change="签字人变化",
            opportunity=["unchanged", "none", "changed"][i],
        )
        notes.append(
            Read(note="观察展览", effects=[], queries=[], turns=[], seam="", scenes=[scene])
        )
    return scope, req, ReadPass("literary", batches, notes, [], {})


def test_cross_volume_opportunities_exist_without_chapter_findings():
    scope, _, reading = fixture()
    candidates = list(compare_scenes(scope, reading, 12000))
    comparison = next(c for c in candidates if "签字" in c.subjects and len(c.scenes) == 3)
    assert [s["decider"] for s in comparison.scenes] == ["卢青", "小卢", "卢青"]
    assert [s["actor"] for s in comparison.scenes] == ["卢星", "他人", "卢青"]
    assert [s["opportunity"] for s in comparison.scenes] == ["unchanged", "none", "changed"]
    assert len({row.volume for row in comparison.rows}) == 3
    assert comparison.missing == 0
    reading.notes[1].scenes = []
    assert any(c.missing for c in compare_scenes(scope, reading, 12000))


def test_alias_and_literal_retrieval_and_unknown_limits():
    scope, _, reading = fixture()
    query = Probe(question="谁提出决定", terms=["小卢"])
    selected, dependency = find_sources(scope, [query], reading.batches[2], 8000)
    assert {s.ref for s in selected} == {"p1", "p2", "p3", "p4"}
    assert set(dependency["terms"]) == {"卢青", "小卢"}
    assert scope.literal("。玻璃") == []
    _, short = find_sources(scope, [query], reading.batches[2], 1)
    assert short["omitted"] and not short["empty"]
    _, empty = find_sources(scope, [Probe(question="物件", terms=["不存在的词"])], [], 50)
    assert empty["empty"]
    suggestions = form_checks(scope, reading)
    assert any("专名" in hint[2] for hint in suggestions["p1"])
    assert any("成对" in hint[2] for hint in suggestions["p6"])
    assert any("重复" in hint[2] for hint in suggestions["p6"])


def statement(**updates):
    return Candidate.model_validate(
        {
            "evidence": [{"ref": "p1", "quote": "卢星负责签字。"}],
            "counter": [],
            "premises": [],
            "perspective": "reader",
            "extent": "local",
            "kind": "revisit",
            "dimension": "选择",
            "effect": "区分决定与执行",
            "condition": "就本段而言",
            "alternative": "签字可能仅为仪式",
            "direction": "回查决策的来源",
            "cost": "会失去迟疑",
            "impact": "core",
            "priority_reason": "影响主动性",
            "judgment": "执行和决定不是同一件事",
            **updates,
        }
    )


def test_later_evidence_cannot_establish_early_reader_knowledge():
    scope, req, reading = fixture()
    candidate = statement(
        extent="first",
        evidence=[
            {"ref": "p1", "quote": "卢星负责签字。"},
            {"ref": "p5", "quote": "卢青这次自己签了字。"},
        ],
    )
    item = bind("example", "literary", candidate, reading.batches[0], reading.batches[-1], [], req)
    assert item.finding.status == "pending" and "截止点" in item.finding.reason
    with pytest.raises(ScopeError):
        bind("example", "commercial", statement(kind="conflict"), scope.target, [], [], req)
    with pytest.raises(ScopeError):
        bind(
            "example",
            "commercial",
            statement(evidence=[{"ref": "p5", "quote": "卢青"}]),
            reading.batches[0],
            reading.batches[-1],
            [],
            req,
        )


def test_ranker_cannot_hide_core_or_invent_an_id():
    choices = [{"id": "A", "impact": "core"}, {"id": "B", "impact": "local"}]
    for first in [["nonexistent"], ["B"], [], ["A", "A"]]:
        verdict = Selection(
            first=first,
            disputes=[],
            placements=[{"id": "A", "reason": "核心"}, {"id": "B", "reason": "详情"}],
        )
        with pytest.raises(ModelFailure):
            reconcile_selection(verdict, choices)
    with pytest.raises(ModelFailure):
        reconcile_selection(
            Selection(first=["A"], disputes=[], placements=[{"id": "A", "reason": "核心"}]), choices
        )


def test_missing_current_proof_never_means_resolved_or_recurred():
    scope, _, _ = fixture()

    def delta(old, new, status, evidence):
        return Difference(
            previous_id=old, current_id=new, status=status, evidence=evidence, reason="原文有变化"
        )

    absent = delta("a", None, "resolved", [])
    assert (
        checked_changes(scope.target, {"a"}, set(), set(), [absent], False)[0]["status"]
        == "unverified"
    )
    present = delta("a", None, "resolved", [{"ref": "p1", "quote": "卢星"}])
    assert (
        checked_changes(scope.target, {"a"}, set(), set(), [present], True)[0]["status"]
        == "unverified"
    )
    assert (
        checked_changes(scope.target, {"a"}, set(), set(), [present], False)[0]["status"]
        == "resolved"
    )
    recurred = delta("a", "b", "recurred", [])
    assert (
        checked_changes(scope.target, set(), {"b"}, {"a"}, [recurred], False)[0]["status"]
        == "recurred"
    )
    with pytest.raises(ModelFailure):
        checked_changes(scope.target, {"a", "b"}, set(), set(), [present], False)


def test_comparison_nominations_share_one_interval_and_rotate_volumes():
    editions = []
    notes = []
    volumes = [str(uuid4()) for _ in range(3)]
    for i in range(6):
        editions.append(
            {
                "id": str(uuid4()),
                "version": 1,
                "volume_id": volumes[i // 2],
                "paragraphs": [{"id": str(uuid4()), "text": "苏梅提出方案，徐雁执行。"}],
            }
        )
        scene = Scene(
            first=f"p{i + 1}",
            last=f"p{i + 1}",
            topic="交接",
            involved=["苏梅", "徐雁"],
            decider="苏梅",
            actor="徐雁",
            cost="须签名",
            change="提议权未变",
            opportunity="unchanged",
        )
        notes.append(
            Read(note="交接方式", effects=[], queries=[], turns=[], seam="", scenes=[scene])
        )
    req = ReviewRequest(operation_id=uuid4(), scope="book", context="book")
    memory = {
        "items": [
            {
                "name": "临时负责人",
                "aliases": [],
                "paragraphs": [
                    {"chapter_id": e["id"], "version": 1, "paragraph_id": e["paragraphs"][0]["id"]}
                    for e in editions
                ],
            }
        ]
    }
    memory["items"].append(
        {
            "kind": "scene",
            "name": "场景原文",
            "aliases": [],
            "paragraphs": memory["items"][0]["paragraphs"],
        }
    )
    scope = assemble(req, {"chapters": editions}, editions, memory)
    assert len(scope.indexed_scenes) == 6 and "场景原文" not in scope.anchors
    reads = ReadPass("free", windows(scope.target, 5000), notes, [], {})
    planned = list(compare_scenes(scope, reads, 5000))
    assert len(planned) == 5
    assert all(set(c.subjects) == {"交接", "苏梅", "徐雁", "临时负责人"} for c in planned)
    assert len({c.pointer()["id"] for c in planned}) == 5
    assert [c.volume for c in planned] == [volumes[i] for i in (0, 1, 2, 1, 2)]
    assert [c.pointer() for c in planned] == [
        c.pointer() for c in compare_scenes(scope, reads, 5000)
    ]


def test_empty_or_missing_chapters_never_count_as_whole():
    current = {
        "id": str(uuid4()),
        "version": 1,
        "volume_id": None,
        "paragraphs": [{"id": str(uuid4()), "text": "非空"}],
    }
    empty = {**current, "id": str(uuid4()), "paragraphs": [{"id": str(uuid4()), "text": ""}]}
    req = ReviewRequest(operation_id=uuid4(), scope="book")
    catalogue = {"chapters": [current, empty], "import_gaps": ["编号不连续"]}
    scope = assemble(req, catalogue, catalogue["chapters"], {})
    assert len(scope.gaps) == 2 and "为空" in scope.gaps[-1]
    with pytest.raises(ScopeError):
        assemble(req, catalogue, [current], {})
