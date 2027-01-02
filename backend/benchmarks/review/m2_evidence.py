"""Candidate-only audit of the new independently checked source additions.

This is bounded to the M1/M2 single clipped chapter comparison. Original M1
audit and anonymous replay are unchanged; only the candidate may add evidence.
"""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace

from app.editorial.assessment import (
    Candidate,
    Check,
    Checks,
    Draft,
    ReviewLane,
    admit_checks,
    bind,
    retain_checked,
)
from app.editorial.check_identity import packet_identity
from app.editorial.contracts import ReviewRequest
from app.editorial.evidence_projection import checked_projection
from app.editorial.policy import digest
from app.editorial.proofs import check_prefix, cut_inputs
from app.editorial.reading import assemble
from app.editorial.session import Session, instruction
from benchmarks.exercise import check_quotes, require
from benchmarks.review import blind
from benchmarks.review.m2_read_replay import verify_product
from benchmarks.review.trace import audit_front as m1_audit_front
from benchmarks.review.trace import check_original, exchanges

_BASE_PRODUCT_TEXT = blind.product_text


class EvidenceAudit:
    def __init__(self, chapter, report, trace, wire):
        self.chapter = chapter
        self.report = report
        self.request = ReviewRequest.model_validate(report["request"])
        require(
            self.request.scope == "chapter"
            and self.request.context in {"prefix", "target"}
            and str(self.request.chapter_id) == chapter["id"]
            and self.request.version == chapter["version"],
            "Candidate source replay requires the assigned single chapter",
        )
        edition = {**chapter, "volume_id": None}
        self.scope = assemble(self.request, {"chapters": [edition]}, [edition], {})
        require(
            not self.scope.lead and [row.anchor() for row in self.scope.target] == trace["target"],
            "Candidate replay source range differs from frozen target",
        )
        self.trace = trace
        self.drafts = {}
        self.checks = {}
        self.exchanges = exchanges(report, trace, wire)
        for call, item in zip(trace["calls"], wire, strict=True):
            content = item["reply"]["choices"][0]["message"]["content"]
            require(call["raw_wire_sha256"] == digest(content.encode()), "Unbound raw reply bytes")
        self.systems = {
            item["reply"]["id"]: json.loads(item["request"])["messages"][0]["content"]
            for item in wire
        }
        for call, inputs, answer in self.exchanges:
            if call["stage"] in {"draft", "cross_draft"}:
                for n, row in enumerate(answer["candidates"], 1):
                    identity = f"{call['route']}.{call['id']}.{n}"
                    require(identity not in self.drafts, "Duplicate draft identity")
                    draft = Draft.model_validate(answer)
                    self.drafts[identity] = (call, inputs, row, [*draft.gaps, *draft.gap_requests])
            elif call["stage"] in {"check", "cut_check"}:
                audit = Checks.model_validate(answer)
                visible = [*self.spans(inputs["core"], core=True), *self.spans(inputs["sources"])]
                accepted, ledger = admit_checks(audit, inputs["candidates"], visible)
                checks = [check.model_dump(mode="json") for check in accepted.values()]
                proof = checked_projection(audit, inputs["candidates"], visible)
                seals = [
                    s
                    for s in trace["seals"]
                    if s.get("receipt") == call["id"]
                    and s.get("stage") in {"checked", "cut_checked"}
                ]
                require(
                    len(seals) == 1
                    and seals[0]["route"] == call["route"]
                    and seals[0]["checks"] == proof
                    and seals[0]["raw_answer_hash"] == call["answer_hash"],
                    "Semantic receipt/seal mismatch",
                )
                packets = {p["id"]: p for p in inputs["candidates"]}
                require(
                    len(packets) == len(inputs["candidates"]) == len(checks)
                    and set(packets) == {c["id"] for c in checks}
                    and not any(row["disposition"] == "held" for row in ledger),
                    "Semantic candidate identity mismatch",
                )
                for check in checks:
                    ident = check["id"]
                    require(ident not in self.checks, "Duplicate semantic receipt")
                    self.checks[ident] = (call, inputs, packets[ident], check)

    def spans(self, rows, *, core=False):
        # Match the actual transmitted ref, text and extent against the
        # frozen chapter; report evidence never supplies a source identity.
        allowed = {s.ref: s for s in (self.scope.target if core else self.scope.context)}
        spans = []
        for raw in rows:
            row = allowed.get(raw["ref"])
            start, end = raw["start"], raw["start"] + len(raw["text"])
            require(
                row is not None and row.start <= start <= end <= row.end,
                "Source outside assigned chapter",
            )
            visible = row.trim(start, end)
            require(
                visible.visible() == raw, "Source bytes or coordinates differ from actual chapter"
            )
            spans.append(visible)
        return spans

    def reconstruct(self, identity):
        """Re-run the exact candidate deterministic bind/check mutation in wire order.

        No report evidence, fact index, reported extent, or disposition can
        feed the reconstruction. In particular, any prefix mutation already
        performed when a later locator fails is kept exactly as in production.
        """
        call, inputs, raw, draft_gaps = self.drafts[identity]
        candidate = Candidate.model_validate(raw)
        core = self.spans(inputs["core"], core=True)
        sources = self.spans(inputs["sources"])
        route = call["route"]
        opinion = bind(
            identity,
            route,
            candidate,
            core,
            sources,
            [*inputs["gaps"], *draft_gaps],
            self.request,
        )
        first = opinion.finding.model_dump(mode="json")
        expected_packet = {
            "id": identity,
            **candidate.model_dump(mode="json"),
            "extent": opinion.extent,
        }
        expected_packet.update(packet_identity(expected_packet))
        checked_inputs = inputs
        visible = [*core, *sources]
        stage = "check"
        if opinion.extent == "first":
            limited = cut_inputs(
                opinion, candidate, core, sources, inputs["observations"], inputs["task"]
            )
            if limited is None:
                require(identity not in self.checks, "Unexpected receipt for unestablished cutoff")
                return first, opinion
            checked_inputs, visible = limited
            stage = "cut_check"
        audited = self.checks.get(identity)
        require(audited is not None, "Missing actual candidate check receipt")
        checked_call, actual, packet, check = audited
        require(
            checked_call["route"] == route
            and checked_call["stage"] == stage
            and checked_call["started_at"] >= call["finished_at"]
            and packet == expected_packet
            and {k: v for k, v in actual.items() if k != "candidates"} == checked_inputs,
            "Semantic request differs from reconstructed candidate and source task",
        )
        lane = ReviewLane(route, [])
        retain_checked(
            lane,
            opinion,
            Check.model_validate(check),
            checked_inputs["task"],
            checked_inputs["observations"],
            visible,
            self.request.mode == "focused",
            core if stage == "check" else (),
            self.scope.target if stage == "check" else (),
        )
        require(
            lane.opinions == [opinion] and not lane.failures,
            "Candidate did not survive actual check",
        )
        if opinion.extent == "first" and opinion.finding.status == "verified":
            self.replay_prefix(opinion)
        return first, opinion

    def replay_prefix(self, opinion):
        """Replay any later prefix proof from recorded actual calls, never dispatch."""
        audit = self
        route = opinion.finding.route
        identity = opinion.finding.id
        remaining = {
            c["id"]: (c, payload, answer)
            for c, payload, answer in self.exchanges
            if c["stage"] == "earlier"
            and c["route"] == route
            and c["key"].startswith(f"{route}.earlier.{identity}.")
        }
        proof = [
            d
            for d in self.trace["dependencies"]
            if d.get("stage") == "first_proof" and d.get("id") == identity
        ]

        class PrefixReplay:
            window = Session.window

            def __init__(self):
                self.request = audit.request
                self.catalog = {"chapters": [audit.chapter]}
                self.rate = SimpleNamespace(input_limit=audit.trace["budget"]["input_limit"])

            async def invoke(self, route, stage, part, prompt, payload, schema):
                matches = [
                    (c, answer)
                    for c, actual, answer in remaining.values()
                    if c["key"] == f"{route}.{stage}.{part}"
                    and actual == payload
                    and audit.systems[c["provider_id"]]
                    == instruction(prompt, schema) + "\n只返回一个 JSON 对象。"
                ]
                require(len(matches) == 1, "Missing or unbound first-proof receipt")
                call, answer = matches[0]
                del remaining[call["id"]]
                return schema.model_validate(answer), call

            async def record(self, kind, key, payload):
                require(
                    kind == "dependency" and proof == [payload],
                    "Missing or inconsistent first-proof dependency",
                )
                proof.clear()

        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(asyncio.run, check_prefix(PrefixReplay(), self.scope, opinion)).result()
        require(not remaining and not proof, "Unconsumed first-proof evidence")

    def verify(self, finding, item=None):
        identity = finding["id"]
        call, _, raw, _ = self.drafts[identity]
        require(item is None or item == raw, "Wrong original draft")
        require(finding["route"] == call["route"], "Wrong draft route")
        # Preserve the existing M1 content and original-prefix checks. The
        # candidate's exact deterministic check then verifies every final bound
        # support/counter/fact, including already-admitted evidence on partial
        # failure. A malformed input is not an excuse to add arbitrary material.
        prefix = deepcopy(finding)
        prefix["evidence"] = finding["evidence"][: len(raw["evidence"])]
        check_original(prefix, raw)
        original, opinion = self.reconstruct(identity)
        expected = opinion.finding.model_dump(mode="json")
        basis = self.trace["reports"][0]["basis"][identity]
        require(
            finding["status"] != "verified" or expected["status"] == "verified",
            "Verified finding lacks complete supported semantic check",
        )
        require(
            finding["status"] == expected["status"]
            or (expected["status"] == "verified" and finding["status"] == "pending"),
            "Check disposition differs from actual deterministic replay",
        )

        # Cut replay can clip context (but not the original source identity or
        # coordinates). Compare exact final evidence, and original coordinate
        # prefix independently of that context.
        def coordinates(rows):
            return [{k: v for k, v in row.items() if k != "context"} for row in rows]

        for field in ("evidence", "counter"):
            require(
                coordinates(finding[field][: len(original[field])]) == coordinates(original[field])
                and finding[field] == expected[field],
                "Unwitnessed evidence addition, deletion, or fact binding",
            )
        require(
            basis["facts"] == [f.model_dump(mode="json") for f in opinion.facts]
            and basis["extent"] == opinion.extent
            and basis["perspective"] == opinion.perspective
            and basis["criterion_ids"] == opinion.criterion_ids
            and basis["cut"] == opinion.cut
            and finding.get("checked_support") == expected.get("checked_support"),
            "Unwitnessed evidence addition, deletion, or fact binding",
        )
        require(
            check_quotes([finding], {self.chapter["id"]: self.chapter}) > 0,
            "Wrong chapter/edition/paragraph coordinates",
        )


def product_text(plan, capture):
    """Preserve all M1 intake + full exact-build product replay; augment source audit."""
    report, trace = capture["report"], capture["trace"]
    chapter = {
        "id": report["request"]["chapter_id"],
        "version": report["request"]["version"],
        "paragraphs": [
            {"id": t["paragraph_id"], "text": v}
            for t, v in zip(trace["target"], plan.visible, strict=True)
        ],
    }
    audit = EvidenceAudit(chapter, report, trace, capture["wire"])
    # blind.product_text invokes full product replay first, then verifies the
    # source/finding and exact answer fields. Replace only this scoped callback.
    original = blind.check_original
    prior_replay = blind.verify_product
    blind.check_original = audit.verify
    blind.verify_product = verify_product
    try:
        text = _BASE_PRODUCT_TEXT(plan, capture)
    finally:
        blind.check_original = original
        blind.verify_product = prior_replay
    for finding in report["findings"]:
        audit.verify(finding)
    return text


def independent(plan, capture, arm, ticket, used):
    original = blind.product_text
    blind.product_text = product_text
    try:
        return blind.independent(plan, capture, arm, ticket, used)
    finally:
        blind.product_text = original


def audit_front(chapter, report, trace, wire, assigned):
    """First independently bind all additions, then apply unchanged M1 audit to the original projection."""
    audit = EvidenceAudit(chapter, report, trace, wire)
    projected = deepcopy(report)
    for finding in projected["findings"]:
        _, _, original, _ = audit.drafts[finding["id"]]
        # The old audit skipped held findings. On the candidate, check all
        # retained items independently, so an appended counter cannot bypass.
        audit.verify(finding, original)
        finding["evidence"] = finding["evidence"][: len(original["evidence"])]
        finding["counter"] = finding["counter"][: len(original["counter"])]
    return m1_audit_front(chapter, projected, trace, wire, assigned)
