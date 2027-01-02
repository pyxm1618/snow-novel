"""Full in-memory public synthetic protocol, without model dispatch or database.

Every response is a newly generated deterministic OfflineEditor control; only
the optional candidate's source list varies. The current product pipeline and
current ReadReplay consume fresh exact requests/receipts, not an old tail.
"""
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from conftest import OfflineEditor
from test_first_review_policies_product import base_candidate, locator, normal_score

from app.editorial import first_read, gateway, publication
from app.editorial.author_prose import check_report
from app.editorial.contracts import ReviewRequest
from app.editorial.editions import effective_task, public_front
from app.editorial.first_review import first_review_lanes
from app.editorial.policy import REVIEW_TEMPLATE, Rate, digest, packed
from app.editorial.preflight import fixed_budget_report
from app.editorial.reading import assemble
from app.editorial.resource_planning import exact_requests, known_sequence_need, plan_record
from app.editorial.session import Session, admit_answer, instruction
from benchmarks.review.m2_read_replay import ReadReplay
from benchmarks.review.replay import same


def timestamp():
    return datetime.now(UTC).isoformat()


class ControlSession:
    window = Session.window

    def __init__(self, request, catalog, settings, case):
        self.request, self.catalog, self.case = request, catalog, case
        self.state = {"kind": "replay", "settings": settings}
        self.rate = Rate(alias="deepseek-flash", thinking=True, context_tokens=65536,
                         output_tokens=4096, tokenizer_bound_checked=False,
                         input_cny_per_million="1", output_cny_per_million="4")
        self.run_id = str(UUID(int=1300, version=4))
        self.policy = digest("public in-memory fixture")
        self.provider = OfflineEditor()
        original = self.provider.answer

        def answer(name, payload, system):
            if name == "OmissionProposal":
                free = [u for u in payload["source_hypotheses"] if u["route"] == "free"
                        and any(a["ref"] == "p3" for a in u["original_anchors"] + u["supporting_context"])]
                refs = [{"id": u["id"], "content_hash": u["content_hash"]} for u in free]
                assert len(refs) >= 13
                h = free[0]
                raw = dict(payload["original_catalog"][0]["original"])
                raw = base_candidate(raw, criterion_ids=[], evidence=[locator(payload["core"], 2)],
                                     kind="revisit", judgment="封套合并后位置线索变弱",
                                     effect="读者需重新识别封套", direction="核对新的识别线索")
                refs_for_case = {
                    "null": None, "integer": 1, "float": 1.5, "boolean": True,
                    "object": refs[0], "string": "effects.0", "empty": [], "bad_item": [None],
                    "duplicate": [refs[0], refs[0]],
                    "unknown": [{"id": refs[0]["id"], "content_hash": "f" * 64}],
                    "unselected": [refs[1]], "twelve": refs[:12], "thirteen": refs[:13],
                    "unknown_additional": [refs[0], {"id": refs[1]["id"], "content_hash": "f"*64}],
                }
                raw["source_units"] = refs_for_case.get(case, refs[:1])
                if case == "missing":
                    del raw["source_units"]
                if case == "wrong_item_field":
                    raw["source_units"] = [{"id": 12, "content_hash": refs[0]["content_hash"]}]
                if case == "wrong_source_evidence":
                    raw["evidence"] = [locator(payload["core"], 0)]
                return {"route": "free", "hypothesis": h["hypothesis"], "candidate": raw}
            if name == "OmissionDifference":
                return {"candidate_hash": payload["candidate_hash"],
                        "original_catalog_hash": payload["original_catalog_hash"],
                        "valuable": True, "complete": True,
                        "reviews": [{"origin": row["origin"], "relation": "distinct"}
                                    for row in payload["original_catalog"]]}
            reply = normal_score(name, original(name, payload, system))
            if name == "Read":
                source = locator(payload["core"], 2)
                reply.update(note="封套位置改变", note_sources=[source], queries=[],
                             effects=[{"source": source, "effect": f"辨认位置的受控观察{i}"}
                                      for i in range(13)])
            if name == "Draft":
                for row in reply["candidates"]:
                    core = payload["core"]
                    base_candidate(row, evidence=[locator(core, 0)])
                    if case == "original_raw_null" and "商业网文编辑。" not in system:
                        row["source_units"] = None
                    if "商业网文编辑。" in system:
                        row.update(evidence=[locator(core, 1)], judgment="图案后显值得保留",
                                   effect="顺序利于辨认")
            if name == "Checks":
                for item in reply["checks"]:
                    item["premises"] = []
            return reply

        self.provider.answer = answer
        self.calls, self.wire, self.events = [], [], []
        self.seals, self.decisions, self.dependencies = [], [], []
        self.plan = None
        self.stage = None
        self.seq = 2
        self.remaining = request.max_tokens

    def event(self, stage, **fields):
        if stage != self.stage:
            self.stage = stage
            self.seq += 1
            self.events.append({"stage": stage, "seq": self.seq, "at": timestamp(), **fields})

    async def record(self, kind, key, payload):
        if kind == "plan":
            self.plan = payload
        elif kind == "seal":
            self.seals.append({**payload, "recorded_at": timestamp()})
        elif kind == "decision":
            self.decisions.append(payload)
        elif kind == "dependency":
            self.dependencies.append(payload)
        elif kind != "read_projection":
            raise AssertionError((kind, key))

    async def progress(self, route, completed):
        assert completed == 1

    async def plan_resources(self, route, identity, requests):
        steps = exact_requests(self.rate, route, requests, instruction)
        await self.record("seal", f"resource.{route}.{identity}", plan_record(self.rate, route, steps))
        need, _, _ = known_sequence_need(self.rate, steps)
        assert self.remaining >= need

    async def invoke(self, route, stage, part, prompt, payload, schema):
        self.event(f"{route}.{stage}")
        start = timestamp()
        raw = gateway.serialize(self.rate, instruction(prompt, schema), payload)
        minimum = gateway.minimum_prompt_tokens(raw, self.rate)
        assert len(raw) + 1024 + self.rate.output_tokens <= self.remaining
        # Calling OfflineEditor.respond directly never opens a socket. This
        # freshly generates a real-shaped deterministic protocol-control body.
        response = await self.provider.respond(httpx.Request("POST", gateway.ENDPOINT, content=raw))
        body = response.json()
        body["choices"][0]["message"].pop("reasoning_content", None)
        original = {}
        meta, answer = gateway.parse_receipt(packed(body), self.rate, len(raw) + 1024, minimum, capture=original)
        assert answer is not None and meta["status"] == "received"
        validated = admit_answer(stage, schema, payload, answer)
        receipt = {
            **meta, "id": str(UUID(int=1500 + len(self.calls), version=4)),
            "route": route, "stage": stage, "key": f"{route}.{stage}.{part}",
            "purpose": "review", "template": REVIEW_TEMPLATE, "settings": self.policy,
            "attempt": 1, "started_at": start, "finished_at": timestamp(),
            "input_hash": digest(raw), "input_lower": minimum,
            "raw_wire_sha256": original["wire_sha256"],
        }
        self.calls.append(receipt)
        self.wire.append({"request": raw.decode(), "reply": body})
        self.remaining -= meta["input_tokens"] + meta["output_tokens"]
        return validated, receipt


@pytest.mark.parametrize("case", [
    "one", "twelve", "thirteen", "null", "integer", "float", "boolean",
    "object", "string", "empty", "missing", "bad_item", "wrong_item_field", "duplicate", "unknown", "unselected",
    "unknown_additional", "wrong_source_evidence", "original_raw_null",
])
async def test_entire_first_report_with_optional_shape_control(case):
    texts = ["顾禾把座签翻过来。", "小简才看到背面的图案。", "风把两只信封吹在一起。"]
    chapter = {"id": str(UUID(int=100, version=4)), "version": 3, "volume_id": None,
               "paragraphs": [{"id": str(UUID(int=101+i, version=4)), "text": t}
                              for i, t in enumerate(texts)]}
    catalog = {"chapters": [chapter], "profile": {}, "profile_version": 1}
    request, settings = effective_task(
        ReviewRequest(scope="chapter", chapter_id=chapter["id"], version=3, allow_model=True,
                      operation_id=str(UUID(int=111, version=4))), catalog,
    )
    scope = assemble(request, catalog, [chapter], {})
    session = ControlSession(request, catalog, settings, case)
    created = timestamp()
    batches, routes = await first_read.plan(session, scope)
    budget = fixed_budget_report(session, scope, batches, routes)
    readings = [await first_read.read_route(session, scope, batches, route) for route in routes]
    lanes = await first_review_lanes(session, scope, readings)
    result = await publication.publish(session, lanes, routes)
    session.event("published", report_revision=1)
    public_front(result)
    check_report(result)
    result |= {
        "source_run_id": session.run_id, "settings": settings,
        "source_permissions": [{"purpose": "review", "allow_pro": False, "policy_ref": session.policy}],
        "verification": "none",
    }
    allowed = case in {"one", "twelve", "original_raw_null"}
    proposals = [c for c in session.calls if c["stage"] == "omission"]
    assert len(proposals) == 1
    seal = next(s for s in session.seals if s.get("stage") == "first_omission" and s["status"] != "planned")
    assert seal["proposal_receipt"] == proposals[0]["id"]
    assert seal["proposal_hash"]
    assert seal["status"] == ("retained" if allowed else "invalid")
    assert seal["new_count"] == int(allowed) and seal["original_count"] == 2
    if not allowed:
        assert seal["reason"] == {
            "duplicate": "duplicate_source_units", "unknown": "selected_hypothesis_not_linked",
            "unselected": "selected_hypothesis_not_linked", "unknown_additional": "unbound_source_units",
            "wrong_source_evidence": "hypothesis_not_bound_to_evidence",
        }.get(case, "invalid_source_units")
    if case == "original_raw_null":
        # Ordinary originals intentionally retain raw lineage for measurement.
        original_draft = next(s for s in session.seals if s.get("stage") == "numbered" and s["route"] == "literary")
        assert original_draft["hypothesis_lineage"]["invalid_links"] == 1
        assert lanes[0].original_catalog[next(iter(lanes[0].original_catalog))]["source_units"] is None
    assert sum(s["count"] for s in session.seals if s.get("stage") == "numbered") == 2
    assert [g["score"] for g in result["assessments"]] == [7, 7]
    assert len(result["first_screen"]) == 2 + int(allowed)
    assert len(result["findings"]) == 2 + int(allowed)
    assert len([c for c in session.calls if c["stage"].startswith("omission_")]) == (2 if allowed else 0)
    original = [s for s in session.seals if s.get("stage") == "first_review_originals"]
    assert len(original) == 3 and sum(s["count"] for s in original) == 2
    trace = {"target": session.plan["target"], "budget": budget, "calls": session.calls,
             "seals": session.seals, "decisions": session.decisions, "events": session.events,
             "dependencies": session.dependencies, "reports": [result]}
    cap = {"report": {"run_id": session.run_id, "created_at": created, "kind": "review"},
           "trace": trace, "wire": session.wire}
    plan = type("Plan", (), {"model": session.rate.alias, "thinking": session.rate.thinking,
                            "input_cny_per_million": "1", "output_cny_per_million": "4",
                            "max_tokens": request.max_tokens})()
    verifier = ReadReplay(plan, cap, request, catalog)
    same(await verifier.rebuild_report(trace, scope), result, "synthetic new protocol report")
    assert not verifier.projections
    if leaf := os.environ.get("SNOW_OMISSION_SHAPE_EVIDENCE"):
        with (Path(leaf) / (case + ".json")).open("x") as out:
            json.dump({"only_in_memory_public_synthetic": True, "chapter": chapter,
                       "request": request.model_dump(mode="json"), **cap}, out, ensure_ascii=False)
