"""Candidate-only audit of the new independently checked source additions.

This is bounded to the M1/M2 single clipped chapter comparison. Original M1
audit and anonymous replay are unchanged; only the candidate may add evidence.
"""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace

from pydantic import ValidationError

from app.editorial.anchors import adjoining_text
from app.editorial.assessment import (
    Candidate,
    Check,
    Checks,
    Draft,
    ReviewLane,
    admit_checks,
    bind,
    retain_checked,
    retain_unchecked,
)
from app.editorial.check_identity import typed_packet
from app.editorial.contracts import ReviewRequest
from app.editorial.evidence_projection import checked_projection
from app.editorial.first_read import ReadIntake
from app.editorial.first_revision import RepairDifference, difference_approved, eligible_revision
from app.editorial.hypothesis_lineage import draft_hypotheses, source_lineage
from app.editorial.policy import digest
from app.editorial.proofs import check_prefix, cut_inputs, first_proof_ready
from app.editorial.read_guard import ReadDiscovery, project_read, read_units
from app.editorial.reading import ScopeError, assemble
from app.editorial.session import Session, instruction
from benchmarks.exercise import check_quotes, require
from benchmarks.review import blind
from benchmarks.review.m2_read_replay import verify_diagnostic_product, verify_product
from benchmarks.review.m2_task_identity import _inspect_task_metadata, internal_diagnostic_plan
from benchmarks.review.trace import audit_front as m1_audit_front
from benchmarks.review.trace import check_original, exchanges, optional_rejections, response_content

_BASE_PRODUCT_TEXT = blind.product_text


def expected_check_packet(identity, route, candidate, extent):
    """Reconstruct exactly the public-to-check projection of the private draft.

    Source-unit lineage is a private declaration, not independent evidence.
    The independent route's topic label is likewise private metadata. The
    actual packet is compared with every remaining field, including all
    source identities, below; extra leaked private fields never compare equal.
    """
    hidden = {"source_units"}
    if route == "independent":
        hidden.add("dimension")
    return typed_packet({"id": identity, **candidate.model_dump(mode="json", exclude=hidden), "extent": extent})


class EvidenceAudit:
    def __init__(self, chapter, report, trace, wire):
        _inspect_task_metadata(None, {"report": report, "trace": trace, "wire": wire}, chapter)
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
        self.check_ledgers = {}
        self.revision_checks = {}
        self.revision_ledgers = {}
        self.effective_revisions = {}
        self.omission_ids = set()
        self.exchanges = exchanges(report, trace, wire, allow_optional_rejections=True)
        self.rejected = optional_rejections(trace)
        for call, item in zip(trace["calls"], wire, strict=True):
            content = response_content(item["reply"])
            require(call.get("raw_wire_sha256") == (digest(content.encode()) if content is not None else None),
                    "Unbound raw reply bytes")
        self.systems = {
            item["reply"]["id"]: json.loads(item["request"])["messages"][0]["content"]
            for item in wire
        }
        receipts = {call["id"]: (call, inputs, answer) for call, inputs, answer in self.exchanges}
        for call, inputs, answer in self.exchanges:
            if call["id"] in self.rejected:
                continue
            if call["stage"] in {"draft", "cross_draft"}:
                draft = Draft.model_validate(answer)
                self.verify_draft_lineage(call, inputs, draft, receipts)
                for n, row in enumerate(answer["candidates"], 1):
                    identity = f"{call['route']}.{call['id']}.{n}"
                    require(identity not in self.drafts, "Duplicate draft identity")
                    self.drafts[identity] = (call, inputs, row, [*draft.gaps, *draft.gap_requests])
            elif call["stage"] == "omission":
                results = [s for s in trace["seals"] if s.get("stage") == "first_omission"
                           and s.get("proposal_receipt") == call["id"]]
                require(len(results) == 1, "Missing omission disposition")
                result = results[0]
                identity = result.get("candidate_id")
                actual_checks = [c for c, packet, _ in self.exchanges
                                 if c["stage"] in {"omission_check", "omission_cut_check"}
                                 and c["id"] not in self.rejected
                                 and any(row["id"] == identity for row in packet["candidates"])]
                if actual_checks:
                    require(len(actual_checks) == 1 and isinstance(answer.get("candidate"), dict)
                            and answer.get("route") in {"literary", "commercial", "free"}
                            and identity == f"{answer['route']}.{call['id']}.1",
                            "Invalid supplemental candidate identity")
                    core = self.spans(inputs["core"], core=True)
                    _, boundaries = adjoining_text(self.scope, core)
                    task = {"core": inputs["core"], "sources": inputs["sources"],
                            "task": inputs["task"][answer["route"]], "gaps": self.scope.gaps,
                            "observations": {"boundaries": boundaries, "reread_turns": []}}
                    self.drafts[identity] = (
                        {**call, "route": answer["route"], "stage": "omission_draft"},
                        task, answer["candidate"], [])
                if result["status"] == "retained":
                    require(identity in self.drafts, "Supplement without independent request")
                    self.omission_ids.add(identity)
            elif call["stage"] in {"check", "cut_check", "first_revision_check", "omission_check", "omission_cut_check"}:
                self.record_check_receipt(call, inputs, answer)
        # Every actual request is checked, including a subsequently isolated
        # candidate that has no author-visible finding to call verify() on.
        # Missing entire mandatory receipts are not local answer-unit holds.
        for identity in self.drafts:
            try:
                self.candidate_request(identity)
            except (ValidationError, ScopeError):
                require(identity not in self.checks, "Unexpected receipt for invalid original candidate")

    def record_check_receipt(self, call, inputs, answer):
        """Index all submitted candidates, while preserving raw unit admission."""
        revision = call["stage"] == "first_revision_check"
        checks = self.revision_checks if revision else self.checks
        ledgers = self.revision_ledgers if revision else self.check_ledgers
        audit = Checks.model_validate(answer)
        visible = [*self.spans(inputs["core"], core=True), *self.spans(inputs["sources"])]
        accepted, ledger = admit_checks(audit, inputs["candidates"], visible)
        proof = checked_projection(audit, inputs["candidates"], visible)
        seals = [
            s
            for s in self.trace["seals"]
            if s.get("receipt") == call["id"]
            and s.get("stage") in {"checked", "cut_checked", "first_revision_checked",
                                   "omission_checked", "omission_cut_checked"}
        ]
        require(
            len(seals) == 1
            and seals[0]["route"] == call["route"]
            and seals[0]["stage"] == (
                {"first_revision_check": "first_revision_checked", "cut_check": "cut_checked",
                 "omission_check": "omission_checked", "omission_cut_check": "omission_cut_checked"}.get(
                     call["stage"], "checked")
            )
            and seals[0]["checks"] == proof
            and seals[0]["raw_answer_hash"] == call["answer_hash"],
            "Semantic receipt/seal mismatch",
        )
        packets = {p["id"]: p for p in inputs["candidates"]}
        # Request identity is a whole-receipt requirement. Answer
        # admission is per candidate: a malformed, missing, duplicate
        # or unknown *answer unit* cannot void an authentic sibling.
        require(
            len(packets) == len(inputs["candidates"]) > 0
            and set(accepted) <= set(packets)
            and set(packets) <= set(self.drafts)
            and {row["id"] for row in ledger if row["id"] is not None} == set(packets),
            "Semantic candidate identity mismatch",
        )
        for ident, packet in packets.items():
            draft_call = self.drafts[ident][0]
            require(
                ident not in checks and call["route"] == draft_call["route"]
                and draft_call["finished_at"] <= call["started_at"]
                and (not revision or (ident in self.checks and self.checks[ident][0]["finished_at"] <= call["started_at"])),
                "Duplicate or unbound semantic receipt",
            )
            check = accepted.get(ident)
            checks[ident] = (call, inputs, packet, check.model_dump(mode="json") if check else None)
            ledgers[ident] = ledger

    def verify_draft_lineage(self, call, inputs, draft, receipts):
        """Check the recorded private link, without making it a publication gate.

        The actual read and independent discovery receipts, not a draft's
        self-described identifiers, establish the available hypotheses. The
        numbered seal must account for valid, conflicting and invalid links
        as the product did; an invalid optional link is not an invalid finding.
        """
        route, identity = call["route"], call["id"]
        hypotheses = []
        if call["stage"] == "draft":
            reviewed = [s for s in self.trace["seals"] if s["stage"] == "read_reviewed"
                        and s["route"] == route and call["key"] == f"{route}.draft.part.{s['index']}"]
            require(len(reviewed) == 1, "Missing or duplicate original read review for draft")
            seal = reviewed[0]
            require(seal["read_receipt"] in receipts and seal["receipt"] in receipts,
                    "Unbound read review receipt")
            reading, original, read_answer = receipts[seal["read_receipt"]]
            review, discovery, review_answer = receipts[seal["receipt"]]
            require(
                reading["route"] == review["route"] == route
                and reading["stage"] == "read" and review["stage"] == "discover"
                and reading["key"] == f"{route}.read.{seal['index']}"
                and review["key"] == f"{route}.discover.{seal['index']}"
                and reading["finished_at"] <= review["started_at"]
                and review["finished_at"] <= call["started_at"]
                and discovery["read_receipt"] == reading["id"]
                and discovery["core"] == original["core"] and discovery["carry"] == original["carry"]
                and inputs["core"] == original["core"],
                "Read/discovery identity or source scope mismatch",
            )
            raw = ReadIntake.model_validate(read_answer)
            audited = ReadDiscovery.model_validate(review_answer)
            core, carry = self.spans(original["core"], core=True), self.spans(original["carry"])
            require(discovery["read_units"] == read_units(raw, carry), "Unbound original read unit")
            projected, _, ledger, gaps = project_read(raw, audited, core, carry)
            require(
                seal["input_ref"] == review["input_hash"]
                and seal["review_answer_hash"] == review["answer_hash"]
                and seal["review_check_count"] == len(audited.read_checks)
                and seal["projection_hash"] == digest(projected.model_dump(mode="json"))
                and seal["units"] == ledger and seal["gaps"] == gaps,
                "Read hypothesis review seal mismatch",
            )
            visible = [*core, *self.spans(inputs["sources"])]
            hypotheses = draft_hypotheses(ledger, reading["id"], visible)
        require(inputs["observations"].get("read_hypotheses", []) == hypotheses,
                "Draft hypothesis identity or source projection mismatch")
        ordinals = [f"{route}.{identity}.{n}" for n in range(1, len(draft.candidates) + 1)]
        links = []
        for ident, raw in zip(ordinals, draft.candidates, strict=True):
            try:
                candidate = Candidate.model_validate(raw)
            except ValidationError:
                continue
            links.append((ident, candidate.source_units))
        numbered = [s for s in self.trace["seals"]
                    if s["stage"] == "numbered" and s["receipt"] == identity]
        require(
            len(numbered) == 1 and numbered[0]["route"] == route
            and numbered[0]["count"] == len(ordinals) and numbered[0]["ordinals"] == ordinals
            and numbered[0]["raw_answer_hash"] == call["answer_hash"]
            and numbered[0]["hypothesis_lineage"] == source_lineage(hypotheses, links, draft.not_proposed),
            "Draft private hypothesis lineage seal mismatch",
        )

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

    def candidate_request(self, identity):
        """Independently reconstruct a mandatory request, not its answer admission."""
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
        expected_packet = expected_check_packet(identity, route, candidate, opinion.extent)
        checked_inputs = inputs
        visible = [*core, *sources]
        supplement = call["stage"] == "omission_draft" if "stage" in call else False
        stage = "omission_check" if supplement else "check"
        if opinion.extent == "first":
            limited = cut_inputs(
                opinion, candidate, core, sources, inputs["observations"], inputs["task"]
            )
            if limited is None:
                require(identity not in self.checks, "Unexpected receipt for unestablished cutoff")
                return first, opinion, core, visible, checked_inputs, None, None
            checked_inputs, visible = limited
            stage = "omission_cut_check" if supplement else "cut_check"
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
        return first, opinion, core, visible, checked_inputs, stage, check

    def reconstruct(self, identity):
        """Re-run the exact candidate deterministic bind/check mutation in wire order.

        No report evidence, fact index, reported extent, or disposition can
        feed the reconstruction. In particular, any prefix mutation already
        performed when a later locator fails is kept exactly as in production.
        """
        first, opinion, core, visible, checked_inputs, stage, check = self.candidate_request(identity)
        if stage is None:
            return first, opinion
        lane = ReviewLane(opinion.finding.route, [])
        prior = deepcopy(opinion)
        if check is None:
            # The real request and its receipt exist, but this answer unit
            # was not admitted. Apply exactly the product's local hold or
            # isolation; no typed Check, evidence or positive disposition is
            # manufactured from the rejected answer.
            retain_unchecked(lane, opinion, self.check_ledgers[identity])
        else:
            retain_checked(
                lane,
                opinion,
                Check.model_validate(check),
                checked_inputs["task"],
                checked_inputs["observations"],
                visible,
                self.request.mode == "focused",
                core if stage in {"check", "omission_check"} else (),
                self.scope.target if stage in {"check", "omission_check"}
                    and self.drafts[identity][0]["stage"] != "cross_draft" else (),
                bounded_target=self.scope.target if stage in {"check", "omission_check"} else (),
                comparison_context=self.scope.context,
            )
        require(
            lane.opinions == [opinion] and not lane.failures,
            "Candidate did not survive actual check",
        )
        if first_proof_ready(opinion):
            self.replay_prefix(opinion)
        events = [s for s in self.trace["seals"] if s.get("stage") == "first_revision_result" and s.get("origin") == identity]
        if events:
            require(len(events) == 1 and check is not None, "Duplicate or unbound revision result")
            candidate = Candidate.model_validate(self.drafts[identity][2])
            sources = self.spans(checked_inputs["sources"])
            action = eligible_revision(candidate, prior, opinion, Check.model_validate(check), core, sources,
                                       checked_inputs, self.scope.target, self.scope.context, self.checks[identity][0]["id"])
            require(action is not None, "Revision lacked independent separable supported core")
            revised = self.reconstruct_revision(identity, action, events[0], opinion)
            if revised is not None:
                opinion = revised
                self.effective_revisions[identity] = action.revised.model_dump(mode="json")
        else:
            require(identity not in self.revision_checks, "Unsealed revision request")
        return first, opinion

    def reconstruct_revision(self, identity, action, event, original):
        before, after = action.original.model_dump(mode="json"), action.revised.model_dump(mode="json")
        repair = action.repair
        base = {"origin": identity, "original_check": action.original_receipt,
                "before_hash": digest(before), "after_hash": digest(after),
                "original_status": original.finding.status, "field": repair.field,
                "start": repair.start, "end": repair.end, "removed_hash": digest(repair.text),
                "core_hash": digest(repair.core_assertion)}
        prep = [s for s in self.trace["seals"] if s.get("stage") == "first_revision_prepared" and s.get("origin") == identity]
        require(len(prep) == 1 and {k: v for k, v in prep[0].items() if k != "recorded_at"}
                == {"stage": "first_revision_prepared", **base}, "Original revision identity changed")
        try:
            new = bind(identity, original.finding.route, action.revised, action.core, action.sources,
                       [], self.request, permit_gap_admission=False)
        except ScopeError:
            new = None
        status = "held"
        result = None
        rejection = event.get("rejected_return")
        rejected = None
        if rejection:
            require(self.rejected.get(rejection["receipt"]) == rejection,
                    "Unbound revision rejection")
            failed = [(c, p) for c, p, _ in self.exchanges if c["id"] == rejection["receipt"]]
            require(len(failed) == 1, "Missing actual rejected revision receipt")
            rejected = failed[0]
            require(rejected[0]["route"] == original.finding.route
                    and rejected[0]["stage"] in {"first_revision_check", "first_revision_diff"},
                    "Rejected receipt targets a different stage")
            base["rejected_return"] = rejection
        if new is not None:
            expected = {"core": [r.visible() for r in action.core], "sources": [r.visible() for r in action.sources],
                        "task": action.task, "observations": {"boundaries": action.boundaries}, "gaps": []}
            packet = expected_check_packet(identity, original.finding.route, action.revised, new.extent)
            if rejected and rejected[0]["stage"] == "first_revision_check":
                require(identity not in self.revision_checks and rejected[1] == {**expected, "candidates": [packet]},
                        "Rejected check did not bind the revised candidate")
            else:
                receipt = self.revision_checks.get(identity)
                require(receipt is not None, "Missing independent revision check")
                call, inputs, actual_packet, check = receipt
                require(
                    actual_packet == packet and {k: v for k, v in inputs.items() if k != "candidates"} == expected,
                    "Independent revised check saw different sources, earlier result or candidate",
                )
                lane = ReviewLane(original.finding.route, [])
                if check is None:
                    retain_unchecked(lane, new, self.revision_ledgers[identity])
                else:
                    retain_checked(lane, new, Check.model_validate(check), action.task,
                                   {"boundaries": action.boundaries}, [*action.core, *action.sources], False,
                                   action.core, action.target, comparison_context=action.context)
                if not lane.failures and lane.opinions == [new] and new.finding.status == "verified":
                    want = {"before": before, "after": after, "before_hash": base["before_hash"],
                            "after_hash": base["after_hash"], "task": action.task,
                            "core": expected["core"], "sources": expected["sources"]}
                    if rejected:
                        require(
                            rejected[0]["stage"] == "first_revision_diff"
                            and rejected[0]["started_at"] >= call["finished_at"] and rejected[1] == want,
                            "Rejected difference did not bind the revised candidate",
                        )
                    else:
                        found = [(c, p, a) for c, p, a in self.exchanges if c["id"] == event.get("difference_receipt")]
                        require(len(found) == 1, "Missing independent difference audit")
                        d, payload, answer = found[0]
                        require(
                            d["stage"] == "first_revision_diff" and d["route"] == call["route"]
                            and d["started_at"] >= call["finished_at"] and payload == want,
                            "Unbound independent difference audit",
                        )
                        delta = RepairDifference.model_validate(answer)
                        base["difference_receipt"] = d["id"]
                        base["difference_hash"] = digest(delta.model_dump(mode="json"))
                        if difference_approved(delta, base["before_hash"], base["after_hash"]):
                            status, result = "retained", new
                else:
                    require(not rejected, "Unexpected rejection after the revised check failed")
        else:
            require(identity not in self.revision_checks and not rejected, "Invalid revised draft received a check")
        require({k: v for k, v in event.items() if k != "recorded_at"}
                == {"stage": "first_revision_result", **base, "status": status},
                "Revision outcome differs from evidence")
        return result

    def replay_prefix(self, opinion):
        """Replay any later prefix proof from recorded actual calls, never dispatch."""
        audit = self
        route = opinion.finding.route
        identity = opinion.finding.id
        phase = "omission" if self.drafts[identity][0]["stage"] == "omission_draft" else None
        earlier = "omission_earlier" if phase else "earlier"
        remaining = {
            c["id"]: (c, payload, answer)
            for c, payload, answer in self.exchanges
            if c["stage"] == earlier and c["route"] == route
            and c["key"].startswith(f"{route}.{earlier}.{identity}.")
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
            executor.submit(asyncio.run, check_prefix(PrefixReplay(), self.scope, opinion, phase=phase)).result()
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
        original, opinion = self.reconstruct(identity)
        effective = self.effective_revisions.get(identity, raw)
        prefix = deepcopy(finding)
        prefix["evidence"] = finding["evidence"][: len(effective["evidence"])]
        check_original(prefix, effective)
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


def audit_front(chapter, report, trace, wire, assigned, *, plan=None, catalog=None):
    """Check local dispositions and the complete diagnostic first report.

    This is not anonymous sample admission. The optional plan is the actual
    synthetic assignment; legacy front probes attest recorded protocol only.
    """
    audit = EvidenceAudit(chapter, report, trace, wire)
    projected = deepcopy(report)
    for finding in projected["findings"]:
        _, _, original, _ = audit.drafts[finding["id"]]
        # The old audit skipped held findings. On the candidate, check all
        # retained items independently, so an appended counter cannot bypass.
        audit.verify(finding, original)
        finding["evidence"] = finding["evidence"][: len(original["evidence"])]
        finding["counter"] = finding["counter"][: len(original["counter"])]
    preserved = m1_audit_front(
        chapter, projected, trace, wire, assigned, accepted_revisions=audit.effective_revisions,
        accepted_omissions={i: audit.drafts[i][2] for i in audit.omission_ids},
        allow_optional_rejections=True,
    )
    capture = {"report": report, "trace": trace, "wire": wire}
    if plan is None:
        plan = internal_diagnostic_plan(capture)
    if catalog is not None:
        capture["catalog"] = catalog
    verify_diagnostic_product(plan, capture, chapter)
    return preserved
