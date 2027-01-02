"""Candidate-only replay of privately collected read receipts and public gate proofs.

The old M1 replay is unchanged. This verifier uses the same exact wire/time/
policy/budget checks, and the candidate's actual deterministic read projector.
"""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError

from app.editorial.contracts import Assessment, Review
from app.editorial.evidence_projection import grade_submission
from app.editorial.gateway import UnknownUsage, parse_receipt, serialize
from app.editorial.policy import (
    REVIEW_TEMPLATE,
    AnswerContentRejected,
    ModelBlocked,
    ModelFailure,
    ReturnedAnswerRejected,
    digest,
    once_step,
    packed,
)
from app.editorial.preflight import fixed_budget_report
from app.editorial.resource_planning import exact_requests, known_sequence_need, plan_record
from app.editorial.session import admit_answer, instruction
from benchmarks.exercise import require
from benchmarks.review.m2_task_identity import _inspect_task_metadata
from benchmarks.review.replay import Replay, held_task, same, task


class ReadReplay(Replay):
    def __init__(self, plan, capture, request, catalog):
        super().__init__(plan, capture, request, catalog)
        self.projections = {}

    def fixed_resource_budget(self, scope, batches, routes):
        return fixed_budget_report(self, scope, batches, routes)

    async def plan_resources(self, route, identity, requests):
        steps = exact_requests(self.rate, route, requests, instruction)
        await self.record("seal", f"resource.{route}.{identity}", plan_record(self.rate, route, steps))
        need, _, _ = known_sequence_need(self.rate, steps)
        require(self.remaining >= need, "Known mandatory resource plan exceeded")

    async def invoke(self, route, stage, part, prompt, payload, schema):
        # Candidate replay uses the actual Session admission at every stage.
        # The frozen M1 replayer remains unchanged at its own commit.
        self.event(f"{route}.{stage}")
        pair = next(self.calls, None)
        require(pair is not None, "Missing product call")
        call, item = pair
        self.advance(call["started_at"])
        self.advance(call["finished_at"])
        key = f"{route}.{stage}.{part}"
        require(
            call["key"] == key
            and call["route"] == route
            and call["stage"] == stage
            and call["template"] == REVIEW_TEMPLATE
            and call["purpose"] == "review"
            and call["settings"] == self.policy
            and type(call["attempt"]) is int
            and call["attempt"] == 1
            and isinstance(call["id"], str)
            and str(UUID(call["id"])) == call["id"],
            "Wrong step, policy or repeated product attempt",
        )
        raw = serialize(self.rate, instruction(prompt, schema), payload)
        require(raw == item["request"].encode(), "Wire input differs from protocol replay")
        size = sum(len(m["content"].encode()) for m in json.loads(raw)["messages"])
        minimum = call["input_lower"]
        require(type(minimum) is int and minimum >= 2, "Missing tokenizer bound")
        self.lower = max(self.lower, (size + minimum - 1) // minimum)
        if minimum > 2:
            self.upper = min(self.upper, (size - 1) // (minimum - 1))
        require(self.lower <= self.upper, "Impossible tokenizer bound")
        require(len(raw) + 1024 + self.rate.output_tokens <= self.remaining, "Over token reserve")
        original = {}
        meta, answer = parse_receipt(
            packed(item["reply"]), self.rate, len(raw) + 1024, minimum, capture=original
        )
        # Reproduce the gateway's final schema gate, not an assumed valid
        # answer. A returned optional failure consumes its actual budget and
        # remains a real immutable receipt; an unbound/unknown call never does.
        if answer is not None:
            try:
                schema.model_validate(answer)
            except ValidationError:
                answer = None
                meta["status"] = "invalid"
        require(
            call["status"] == meta["status"] and call["stop"] == meta["stop"]
            and call["answer_hash"] == meta["answer_hash"]
            and call.get("raw_wire_sha256") == original.get("wire_sha256")
            and call["input_tokens"] == meta["input_tokens"]
            and call["output_tokens"] == meta["output_tokens"],
            "Invalid or unbound original reply",
        )
        self.remaining -= meta["input_tokens"] + meta["output_tokens"]
        if answer is None:
            raise ReturnedAnswerRejected(call, "invalid_return", "无有效答卷")
        try:
            return admit_answer(stage, schema, payload, answer), call
        except (ValidationError, AnswerContentRejected):
            if once_step(key):
                raise ReturnedAnswerRejected(call, "admission_rejected", "无有效答卷") from None
            raise

    async def record(self, kind, key, payload):
        if kind == "read_projection":
            require(
                key not in self.projections
                and digest(payload["note"]) == payload["projection_hash"],
                "Unbound read projection",
            )
            self.projections[key] = {k: v for k, v in payload.items() if k != "note"}
            return
        if kind == "seal" and payload.get("stage") == "read_reviewed":
            identity = f"{payload['route']}.{payload['index']}"
            require(identity in self.projections, "Missing private projection")
            same(payload, self.projections.pop(identity), "public read projection proof")
        await super().record(kind, key, payload)

    def check_history(self, dependencies, assessments):
        # The candidate stability proof binds the pending score submission
        # without disclosing an as-yet-unapproved number or rationale.
        if dependencies and dependencies[-1]["stage"] == "stability":
            prior = dependencies[-1]
            previous = prior["previous_run"]
            require(isinstance(previous, str) and str(UUID(previous)) == previous
                    and previous != self.run_id, "Invalid prior run")
            expected = []
            for row, grade in zip(prior["scores"], assessments, strict=True):
                old = row["old"]
                require(old is None or (type(old) is int and 1 <= old <= 10), "Invalid prior score")
                expected.append({
                    "old": old, "id": grade["id"],
                    "current_submission": grade_submission(Assessment.model_validate(grade)),
                })
            self.dependencies.append({
                "stage": "stability", "previous_run": previous,
                "scores": expected, "reversals": [],
            })
        same(dependencies, self.dependencies, "dependencies")

    async def replay(self, trace, scope):
        expected = await super().replay(trace, scope)
        require(not self.projections, "Unconsumed read projection")
        return expected


def verify_product(plan, capture, chapter):
    return _verify_first_report(plan, capture, chapter, diagnostic=False, require_assignment=True)


def verify_diagnostic_product(plan, capture, chapter, *, require_assignment=False):
    """Rebuild a real first report, including its honest local holds.

    Only diagnostic measurement may take this path. Full anonymous intake
    still uses verify_product() and its complete first-report requirements.
    """
    return _verify_first_report(plan, capture, chapter, diagnostic=True, require_assignment=require_assignment)


def _verify_first_report(plan, capture, chapter, *, diagnostic, require_assignment):
    try:
        identity = _inspect_task_metadata(plan, capture, chapter, require_assignment=require_assignment)
        require(isinstance(capture["trace"].get("seals"), list), "Missing actual stage seals for full replay")
        partial = diagnostic and capture["report"]["status"] == "partial"
        req, catalog, scope = (held_task if partial else task)(plan, capture, chapter)
        trace = capture["trace"]
        session = ReadReplay(plan, capture, req, catalog)
        with ThreadPoolExecutor(max_workers=1) as executor:
            rebuild = session.rebuild_report if partial else session.replay
            expected = executor.submit(asyncio.run, rebuild(trace, scope)).result()
        require(not session.projections, "Unconsumed read projection")
        same(trace["reports"], [expected], "published report")
        public = capture["report"]
        same(
            {k: public[k] for k in expected if k in Review.model_fields},
            {k: v for k, v in expected.items() if k in Review.model_fields},
            "public output",
        )
        # No earlier metadata inspection can claim that assignment. Every
        # actual serialized request, raw receipt, seal and public result has
        # now been reconstructed without dispatching a new model request.
        identity["scope"] = "assigned_task" if identity["assignment_fields_complete"] else "internal_consistency_only"
        identity["verification"] = "exact_request_receipt_replay"
        if "book_id" in identity["assignment"]:
            identity["book_scope"] = "assigned"
        identity["replay_inputs"] = {
            "wire_sha256": digest(capture["wire"]),
            "report_sha256": digest(public),
            "trace_sha256": digest(trace),
        }
        return identity
    except (ModelBlocked, ModelFailure, UnknownUsage, HTTPException) as exc:
        raise RuntimeError(f"Product replay rejected ({type(exc).__name__})") from None
