"""Candidate-only audit of the new independently checked source additions.

This is bounded to the M1/M2 single clipped chapter comparison. Original M1
audit and anonymous replay are unchanged; only the candidate may add evidence.
"""

from copy import deepcopy

from app.editorial.assessment import SEMANTIC_FIELDS, Candidate, Checks
from app.editorial.reading import Locator, Span, citation
from benchmarks.exercise import check_quotes, require
from benchmarks.review import blind
from benchmarks.review.trace import audit_front as m1_audit_front
from benchmarks.review.trace import check_original, exchanges

_BASE_PRODUCT_TEXT = blind.product_text


class EvidenceAudit:
    def __init__(self, chapter, report, trace, wire):
        self.chapter = chapter
        self.report = report
        self.trace = trace
        self.drafts = {}
        self.checks = {}
        for call, inputs, answer in exchanges(report, trace, wire):
            if call["stage"] in {"draft", "cross_draft"}:
                for n, row in enumerate(answer["candidates"], 1):
                    identity = f"{call['route']}.{call['id']}.{n}"
                    require(identity not in self.drafts, "Duplicate draft identity")
                    self.drafts[identity] = (call, inputs, row)
            elif call["stage"] in {"check", "cut_check"}:
                checks = Checks.model_validate(answer).model_dump(mode="json")["checks"]
                seals = [
                    s
                    for s in trace["seals"]
                    if s.get("receipt") == call["id"]
                    and s.get("stage") in {"checked", "cut_checked"}
                ]
                require(
                    len(seals) == 1
                    and seals[0]["route"] == call["route"]
                    and seals[0]["checks"] == checks,
                    "Semantic receipt/seal mismatch",
                )
                packets = {p["id"]: p for p in inputs["candidates"]}
                require(
                    len(packets) == len(inputs["candidates"]) == len(checks)
                    and set(packets) == {c["id"] for c in checks},
                    "Semantic candidate identity mismatch",
                )
                for check in checks:
                    ident = check["id"]
                    require(ident not in self.checks, "Duplicate semantic receipt")
                    self.checks[ident] = (call, inputs, packets[ident], check)

    def bind(self, loc, inputs):
        # The actual request's ref and coordinate map, not the report, supply identity.
        spans = []
        for row in [*inputs["core"], *inputs["sources"]]:
            ref, start, text = row["ref"], row["start"], row["text"]
            p = self.chapter["paragraphs"][int(ref[1:]) - 1]
            require(
                ref == f"p{int(ref[1:])}"
                and 0 <= start <= start + len(text) <= len(p["text"])
                and p["text"][start : start + len(text)] == text,
                "Source outside assigned chapter",
            )
            spans.append(
                Span(
                    ref,
                    self.chapter["id"],
                    self.chapter["version"],
                    p["id"],
                    None,
                    int(ref[1:]),
                    start,
                    text,
                    row["sep"],
                )
            )
        bound = citation(Locator.model_validate(loc), spans).model_dump(mode="json")
        require(
            check_quotes([bound], {self.chapter["id"]: self.chapter}) > 0,
            "Wrong chapter/edition/paragraph coordinates",
        )
        return bound

    def verify(self, finding, item=None):
        identity = finding["id"]
        call, inputs, raw = self.drafts[identity]
        require(item is None or item == raw, "Wrong original draft")
        require(finding["route"] == call["route"], "Wrong draft route")
        # Retain M1's strict original text check, applied only to the exact original
        # prefix. Separate checks below require all original support and counters.
        prefix = deepcopy(finding)
        prefix["evidence"] = finding["evidence"][: len(raw["evidence"])]
        check_original(prefix, raw)
        support = [self.bind(loc, inputs) for loc in raw["evidence"]]
        counter = [self.bind(loc, inputs) for loc in raw["counter"]]
        original = Candidate.model_validate(raw).model_dump(mode="json")
        facts = deepcopy(original["premises"])
        require(
            finding["evidence"][: len(support)] == support
            and finding["counter"][: len(counter)] == counter,
            "Original evidence or counter coordinates changed",
        )
        original_support, original_facts = support.copy(), facts.copy()
        basis = self.trace["reports"][0]["basis"][identity]["facts"]
        if (
            finding["status"] != "verified"
            and finding["evidence"] == support
            and finding["counter"] == counter
            and basis == facts
        ):
            # A genuinely paused malformed or unresolved check need not be a
            # successful source proof; it simply cannot authorize additions.
            return
        audited = self.checks.get(identity)
        verified_check = False
        if audited:
            checked_call, checked_inputs, packet, check = audited
            require(
                checked_call["route"] == call["route"]
                and checked_call["started_at"] >= call["finished_at"]
                and all(packet[k] == v for k, v in original.items() if k != "extent"),
                "Semantic request differs from original candidate",
            )
            audit = check["semantic"]
            if audit:
                fields = {field["field"]: field for field in audit["fields"]}
                valid = (
                    len(fields) == len(audit["fields"])
                    and set(fields) == set(SEMANTIC_FIELDS)
                    and all(
                        field["text"] == raw[name] and field["coverage"] == "complete"
                        for name, field in fields.items()
                    )
                    and audit["advice_consistent"]
                )
                if valid:
                    candidates = []
                    all_supported = True
                    for field in audit["fields"]:
                        for claim in field["claims"]:
                            require(
                                claim["assertion"] in field["text"],
                                "Semantic claim not bound to original prose",
                            )
                            witnesses = [self.bind(loc, checked_inputs) for loc in claim["sources"]]
                            if claim["relation"] == "contradicted":
                                all_supported = False
                                for witness in witnesses:
                                    if witness not in counter:
                                        counter.append(witness)
                            elif claim["relation"] == "supported" and witnesses:
                                candidates.append((claim["fact"], witnesses))
                            else:
                                valid = False
                    verified_check = (
                        valid
                        and all_supported
                        and check["verdict"] == "supported"
                        and check["checked_extent"]
                        == self.trace["reports"][0]["basis"][identity]["extent"]
                        and check["support"]
                        and check["safe"]
                        and check["right_perspective"]
                        and check["goal_matched"]
                        and len(check["evidence_relevant"]) == len(original_support)
                        and len(check["counter_relevant"]) == len(raw["counter"])
                        and len(check["premises"]) == len(original_facts)
                        and all(
                            [
                                *check["evidence_relevant"],
                                *check["counter_relevant"],
                                *check["premises"],
                            ]
                        )
                    )
                    if verified_check:
                        for fact, witnesses in candidates:
                            for witness in witnesses:
                                if witness not in support:
                                    support.append(witness)
                            new_fact = {**fact, "source": support.index(witnesses[0])}
                            if new_fact not in facts:
                                facts.append(new_fact)
        require(
            finding["status"] != "verified" or verified_check,
            "Verified finding lacks complete supported semantic check",
        )
        aligned = (finding["evidence"], basis)
        permitted = [(support, facts)]
        if finding["status"] != "verified":
            permitted.append((original_support, original_facts))
        require(
            aligned in permitted and finding["counter"] == counter,
            "Unwitnessed evidence addition, deletion, or fact binding",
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
    blind.check_original = audit.verify
    try:
        text = _BASE_PRODUCT_TEXT(plan, capture)
    finally:
        blind.check_original = original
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
        _, _, original = audit.drafts[finding["id"]]
        # The old audit skipped held findings. On the candidate, check all
        # retained items independently, so an appended counter cannot bypass.
        audit.verify(finding, original)
        finding["evidence"] = finding["evidence"][: len(original["evidence"])]
        finding["counter"] = finding["counter"][: len(original["counter"])]
    return m1_audit_front(chapter, projected, trace, wire, assigned)
