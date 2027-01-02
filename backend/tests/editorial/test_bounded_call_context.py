"""Sparse cross-scene and correction inputs cannot replace the frozen target.

Independent reviewer public synthesis; only earlier Read and model replies are
offline fixtures. Real compare_scenes, evaluate, judge_batch, Check dispatch,
binding, retention and verify_replacements run without a database/model.
"""
from types import SimpleNamespace

import pytest
from conftest import OfflineEditor

from app.editorial import assessment
from app.editorial.assessment import Candidate
from app.editorial.bounded_scope import BOUNDED_HOLD
from app.editorial.contracts import ReviewRequest
from app.editorial.discovery import compare_scenes
from app.editorial.discussion import verify_replacements
from app.editorial.first_read import Read, ReadPass, Scene
from app.editorial.grounding import restrict_to_cut
from app.editorial.policy import ModelFailure, digest
from app.editorial.reading import Scope, Span


def frozen_sample(sparse):
    chapter1 = "33e7e4a5-728d-4068-aac1-758b77706988"
    chapter2 = "b6424d40-ad66-408b-b03d-0daa8cf8ce81"
    rows = [
        Span(f"p{i + 1}", chapter, 1, f"row-{i}", None, i, 0, text)
        for i, (chapter, text) in enumerate([
            (chapter1, "附注。登记甲项。"),
            (chapter1, "核读另外事项。"),
            (chapter2, "登记乙项。附注。"),
        ])
    ]
    scope = Scope(rows, rows, [], [], {x.ref: x for x in rows}, {}, {})

    def scene(row, topic, last=None):
        return Scene(first=row.ref, last=(last or row).ref, topic=topic, involved=[],
                     actor="未知", decider="未知", cost="待核", change="待核",
                     opportunity="changed")

    def note(scenes):
        return Read(note="记录", effects=[], queries=[], turns=[], seam="", scenes=scenes)

    reading = ReadPass(
        "free", [rows[:2], rows[2:]],
        [note([scene(rows[0], "登记"), scene(rows[1], "另外")] if sparse
              else [scene(rows[0], "登记", rows[1])]),
         note([scene(rows[2], "登记")])], [], {},
        {i: {"hypothesis_ledger": [], "receipt": f"read-{i}",
             "review_receipt": f"review-{i}"} for i in range(2)},
    )
    selected = next(c for c in compare_scenes(scope, reading, 4096) if "登记" in c.subjects)
    assert selected.missing == 0
    assert [r.ref for r in selected.rows] == (["p1", "p3"] if sparse else ["p1", "p2", "p3"])
    return scope, reading, selected.rows


class SyntheticDispatch:
    request = ReviewRequest(scope="book", context="book",
                            operation_id="f278af9a-8ebe-4a13-b3a9-d2ee0e48519a")
    rate = SimpleNamespace(input_limit=100000, output_tokens=16000,
                           alias="synthetic", thinking=False, bytes_per_token=3)
    window = 4096

    def __init__(self):
        self.state = {"settings": {"goal_source": "default"}}
        self.catalog = {"profile": {}, "profile_version": 1}
        self.mock = OfflineEditor()
        self.calls = []
        self.records = []
        self.checked = []
        self.check_core = []

    @staticmethod
    def candidate():
        return Candidate.model_validate({
            "kind": "keep", "dimension": "记录的对照", "perspective": "text", "extent": "local",
            "evidence": [
                {"ref": "p1", "start": 3, "quote": "登记甲项。"},
                {"ref": "p3", "start": 0, "quote": "登记乙项。"},
            ],
            "counter": [], "premises": [], "comparison_occurrences": [0, 1],
            "judgment": "只比较这两处记录", "effect": "各处对象具体",
            "condition": "仅限所列两处", "alternative": "也可逐条观察",
            "direction": "保留不同记录的区分", "cost": "合并会失去区分",
            "impact": "core", "priority_reason": "保留具体取舍",
        })

    async def invoke(self, route, stage, part, prompt, payload, schema):
        self.calls.append((stage, part))
        if schema.__name__ == "Draft":
            answer = {"candidates": [self.candidate().model_dump(mode="json")]
                      if stage == "cross_draft" else [], "gaps": []}
        elif schema.__name__ == "Checks":
            answer = self.mock.answer("Checks", payload, prompt)
            assert len(answer["checks"]) == 1
            unit = answer["checks"][0]
            unit["premises"] = []
            visible = payload["core"]
            rows = {r["ref"]: r for r in visible}
            assert set(rows) in ({"p1", "p3"}, {"p1", "p2", "p3"})
            self.checked.append([r["ref"] for r in visible])
            self.check_core.append(visible)
            sources = [payload["candidates"][0]["evidence"][0]]
            if "p2" in rows:
                sources.append({"ref": "p2", "start": rows["p2"]["start"], "quote": rows["p2"]["text"]})
            sources.append(payload["candidates"][0]["evidence"][1])
            unit["semantic"]["local_scope"] = {
                "field": "judgment", "boundary": "这两处记录",
                "occurrences": payload["candidates"][0]["evidence_ids"],
                "sources": sources, "counterexamples": [],
            }
        else:
            raise AssertionError(f"Unexpected call {route} {stage} {schema.__name__}")
        return schema.model_validate(answer), {
            "id": f"synthetic-{len(self.calls)}", "answer_hash": digest(answer),
        }

    async def record(self, kind, key, value):
        self.records.append((kind, key, value))

    async def progress(self, *args):
        pass


@pytest.mark.parametrize("sparse", [True, False])
async def test_real_cross_scene_retention_does_not_omit_middle_scope(monkeypatch, sparse):
    scope, reading, chosen = frozen_sample(sparse)
    session = SyntheticDispatch()

    async def presupposed_read(*args):
        return {0: [], 1: []}

    # Only fixture the already-completed independent Read; actual discovery,
    # model-bound draft/check and release gates are not patched.
    monkeypatch.setattr(assessment, "certify_readings", presupposed_read)
    lane = await assessment.evaluate(session, scope, reading)
    assert not lane.failures and len(lane.opinions) == 1
    assert session.checked == [[r.ref for r in chosen]]
    assert lane.opinions[0].finding.status == ("pending" if sparse else "verified")
    if sparse:
        assert lane.opinions[0].finding.reason == BOUNDED_HOLD


@pytest.mark.parametrize("sparse", [True, False])
async def test_real_correction_retention_does_not_omit_middle_scope(sparse):
    scope, _, chosen = frozen_sample(sparse)
    session = SyntheticDispatch()
    inputs = {"task": {"scope": "book", "standards": [], "reread_turns": []}}
    ruling = SimpleNamespace(replacement=session.candidate(), additional_replacements=[])
    args = (session, scope, ruling, inputs, chosen, {"id": "revision"}, {"route": "free"}, {})
    if sparse:
        with pytest.raises(ModelFailure, match="旧结论未更改"):
            await verify_replacements(*args)
    else:
        result = await verify_replacements(*args)
        assert len(result) == 1 and result[0].finding.status == "verified"
    assert session.checked == [[r.ref for r in chosen]]


async def test_correction_uses_the_existing_cut_not_the_uncut_target():
    scope, _, _ = frozen_sample(False)
    old = {"basis": {"old": {"extent": "first",
                             "cut": {"ref": "p3", "start": 0, "offset": len("登记乙项。")}}}}
    clipped = restrict_to_cut(scope, old, [{"id": "old"}])
    assert clipped.target[-1].text == "登记乙项。"
    assert scope.target[-1].text != clipped.target[-1].text
    session = SyntheticDispatch()
    ruling = SimpleNamespace(replacement=session.candidate(), additional_replacements=[])
    result = await verify_replacements(
        session, clipped, ruling, {"task": {"scope": "book", "standards": [], "reread_turns": []}},
        clipped.target, {"id": "revision"}, {"route": "free"}, old,
    )
    assert result[0].finding.status == "verified"
    assert session.check_core[0][-1]["text"] == clipped.target[-1].text


class PlainDispatch(SyntheticDispatch):
    """Reviewer's actual unstructured recovery control; not a new policy."""

    @staticmethod
    def candidate():
        value = SyntheticDispatch.candidate().model_dump(mode="json")
        value.update(extent="whole", comparison_occurrences=[])
        return Candidate.model_validate(value)

    async def invoke(self, route, stage, part, prompt, payload, schema):
        if schema.__name__ == "Opportunity":
            self.calls.append((stage, part))
            answer = {"status": "unknown", "evidence": [], "reason": "本观察机会尚未核全"}
            return schema.model_validate(answer), {
                "id": f"synthetic-{len(self.calls)}", "answer_hash": digest(answer),
            }
        if schema.__name__ != "Checks":
            return await super().invoke(route, stage, part, prompt, payload, schema)
        self.calls.append((stage, part))
        answer = self.mock.answer("Checks", payload, prompt)
        unit = answer["checks"][0]
        unit["premises"] = []
        unit["checked_extent"] = "local"
        visible = payload["core"]
        self.checked.append([r["ref"] for r in visible])
        unit["semantic"]["local_scope"] = {
            "field": "judgment", "boundary": "这两处记录",
            "sources": [{"ref": r["ref"], "start": r["start"], "quote": r["text"]}
                        for r in visible],
        }
        return schema.model_validate(answer), {
            "id": f"synthetic-{len(self.calls)}", "answer_hash": digest(answer),
        }


async def test_cross_scene_does_not_enable_unstructured_scope_recovery(monkeypatch):
    scope, reading, chosen = frozen_sample(True)
    scope.gaps.append("尚有未核的场景")
    session = PlainDispatch()

    async def presupposed_read(*args):
        return {0: [], 1: []}

    monkeypatch.setattr(assessment, "certify_readings", presupposed_read)
    lane = await assessment.evaluate(session, scope, reading)
    assert not lane.failures and len(lane.opinions) == 1
    assert session.checked == [[r.ref for r in chosen]]
    assert lane.opinions[0].finding.status == "pending"
    assert lane.opinions[0].extent == "whole"


async def test_correction_does_not_enable_unstructured_scope_recovery():
    scope, _, chosen = frozen_sample(True)
    scope.gaps.append("尚有未核的场景")
    session = PlainDispatch()
    ruling = SimpleNamespace(replacement=session.candidate(), additional_replacements=[])
    with pytest.raises(ModelFailure, match="旧结论未更改"):
        await verify_replacements(
            session, scope, ruling, {"task": {"scope": "book", "standards": [], "reread_turns": []}},
            chosen, {"id": "revision"}, {"route": "free"}, {},
        )
    assert session.checked == [[r.ref for r in chosen]]
