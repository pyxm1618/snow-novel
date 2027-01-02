"""Source-only pre-judgment evidence; an observed quotation is not a proven fact."""

from pydantic import TypeAdapter, ValidationError

from .author_prose import unsafe_prose
from .first_read import LookupPurpose, Short
from .intake import canonical_json
from .policy import digest
from .reading import Locator, ScopeError, citation

_SHORT = TypeAdapter(Short)
_PURPOSE = TypeAdapter(LookupPurpose)


def witness_projection(values, visible):
    """Resolve each locator to actual visible text; never echo unbound quotes."""
    accepted = []
    invalid = 0
    for value in values:
        try:
            locator = Locator.model_validate(value)
            source = citation(locator, visible)
        except (ValidationError, ScopeError):
            invalid += 1
            continue
        pointer = {"ref": locator.ref, "start": source.start, "end": source.end, "quote": source.quote}
        if pointer not in accepted:
            accepted.append(pointer)
    return accepted, invalid


def project_cut(answer, visible):
    """No free model assertion/question becomes a known source at a cutoff.

    A literal witness is just the manuscript's wording, not an attestation
    of a model's interpretation. Preserve typed uncertainty without relaying
    potentially affirmative claims hidden in a purported question.
    """
    witnesses, invalid = witness_projection(answer.sources, visible)
    uncertain, unclear = witness_projection(answer.uncertainty_sources, visible)
    gaps = []
    malformed = False
    try:
        purpose = _PURPOSE.validate_python(answer.uncertainty_kind, strict=True)
    except ValidationError:
        purpose = "source_check"
        malformed = True
    for value in (answer.known, answer.uncertain):
        try:
            text = _SHORT.validate_python(value, strict=True)
        except ValidationError:
            malformed = True
        else:
            if unsafe_prose(text, [w["quote"] for w in witnesses + uncertain]):
                malformed = True
    if malformed:
        gaps.append("截点自由观察未通过核对，未用其断言")
    if invalid or unclear:
        gaps.append(f"截点有 {invalid + unclear} 个无有效原文定位，未采用对应材料")
    if not witnesses:
        gaps.append("截点可确定信息无原文定位，未采用其断言")
    return {
        "known": {"kind": "literal_source_only", "sources": witnesses,
                  "status": "source_bound" if witnesses else "unwitnessed"},
        "uncertain": {"kind": purpose, "status": "unresolved", "sources": uncertain},
    }, gaps


def checked_projection(audit, candidates, visible):
    """Public proof of a private candidate audit, not raw assertions or prose.

    The semantic evaluator still consumes the full private typed Check to
    adjudicate the candidate. These diagnostics expose only scope-bound
    witnesses, typed reported checks, and hashes of the exact audited fields.
    """
    from .assessment import admit_checks

    packets = {p["id"]: p for p in candidates}
    accepted, ledger = admit_checks(audit, candidates, visible)
    rows = []

    def sources(values):
        accepted, invalid = witness_projection(values, visible)
        return {"witnesses": accepted, "invalid": invalid}

    for entry in ledger:
        check = accepted.get(entry["id"])
        if entry["disposition"] != "received" or check is None:
            rows.append(entry)
            continue
        packet = packets[check.id]
        row = {
            **entry,
            "id": check.id if packet is not None else None,
            "check_hash": digest(check.model_dump(mode="json")),
            "status": "reported_audit_not_fact",
            "reason_hash": digest(check.reason),
            "evidence_relevant": check.evidence_relevant,
            "counter_relevant": check.counter_relevant,
            "checked_extent": check.checked_extent,
            "joins": sources(check.joins),
            "criterion_hash": digest(check.criterion_ids),
            "premises": check.premises,
            "right_perspective": check.right_perspective,
            "goal_matched": check.goal_matched,
            "support": check.support,
            "safe": check.safe,
            "verdict": check.verdict,
            "semantic": None,
        }
        if check.gap_reviews:
            row["gap_reviews"] = [
                review.model_dump(mode="json") for review in check.gap_reviews
            ]
        if check.semantic:
            review = check.semantic
            fields = [
                {
                    "field": field.field,
                    "text_hash": digest(field.text),
                    "candidate_bound": packet is not None and field.text == packet.get(field.field),
                    "coverage": field.coverage,
                    "claims": [
                        {
                            "assertion_hash": digest(claim.assertion),
                            "fact_hash": digest(claim.fact.model_dump(mode="json")),
                            "reported_relation": claim.relation,
                            **sources(claim.sources),
                        }
                        for claim in field.claims
                    ],
                }
                for field in review.fields
            ]
            local = review.local_scope
            row["semantic"] = {
                "fields": fields,
                "advice_consistent": review.advice_consistent,
                **({"direction_review_hash": digest(canonical_json(review.direction_review.model_dump(mode="json")))}
                   if review.direction_review else {}),
                **({"repair": {"field": review.repair.field,
                                  "start": review.repair.start, "end": review.repair.end,
                                  "text_hash": digest(review.repair.text),
                                  "core_field": review.repair.core_field,
                                  "core_assertion_hash": digest(review.repair.core_assertion),
                                  "high_value": review.repair.high_value,
                                  "separable": review.repair.separable}}
                   if review.repair else {}),
                "local_scope": {
                    "field": local.field,
                    "boundary_hash": digest(local.boundary),
                    **sources(local.sources),
                    "occurrences": local.occurrences,
                    "occurrence_ids": [
                        entry["original_evidence"][index]["id"]
                        for index in local.occurrences
                    ] if local.occurrences is not None else None,
                    "counterexamples": [
                        {"reported_relation": item.relation, **sources([item.source])}
                        for item in local.counterexamples
                    ],
                    **({"plan_audit": {
                        "plan_id": local.plan_audit.plan_id,
                        "body_confirmed": local.plan_audit.body_confirmed,
                        "candidate_bound": packet.get("comparison_plan_id") == local.plan_audit.plan_id,
                        "declared_start": sources([Locator.model_validate(packet["comparison_plan"]["start"])])
                        if packet.get("comparison_plan") else None,
                        "declared_end": sources([Locator.model_validate(packet["comparison_plan"]["end"])])
                        if packet.get("comparison_plan") else None,
                        "outside": [
                            {"counter_index": item.counter_index, "reported_relation": item.relation,
                             "dependency": item.dependency, "fact_confirmed": item.fact_confirmed,
                             "condition_confirmed": item.condition_confirmed, "checked": item.checked,
                             "source": sources([item.source]), "context": sources(item.context)}
                            for item in local.plan_audit.outside
                        ],
                    }} if local.plan_audit else {}),
                } if local else None,
            }
        rows.append(row)
    return rows


def selection_projection(answer):
    # IDs have already been checked against the exact input set. Keep
    # unpublished explanations private; final accepted decisions are separate.
    return {
        "first": answer.first,
        "placements": [
            {"id": row.id, "reason_hash": digest(row.reason), **({"arrangement": row.arrangement} if row.arrangement is not None else {})} for row in answer.placements
        ],
        "disputes": [
            {"ids": row.ids, "reason_hash": digest(row.reason)} for row in answer.disputes
        ],
        "score_reviews": [
            {"grade_id": row.grade_id, "opinion_id": row.opinion_id,
             "verdict": row.verdict, "reason_hash": digest(row.reason),
             "audit_hash": digest(row.audit.model_dump(mode="json")) if row.audit else None}
            for row in answer.score_reviews
        ],
    }

def verified_explanation(text, findings, status):
    """Publish only exact already independently admitted prose or a
    source-bound summary. A new reviewer phrase cannot prove itself.

    The first seven substantive candidate fields were checked as whole fields;
    do not extend the admission to arbitrary substrings or new facts.
    """
    admitted = [getattr(f, field) for f in findings if f.status == "verified"
                for field in ("judgment", "effect", "condition", "alternative",
                              "direction", "cost", "priority_reason")]
    literals = [e.quote for f in findings if f.status == "verified" for e in f.evidence + f.counter]
    if text in admitted or text in literals:
        return text
    from .direction_proof import verified_proof
    if len(findings) == 1 and verified_proof(findings[0].model_dump(mode="json")):
        return findings[0].priority_reason
    priorities = list(dict.fromkeys(f.priority_reason for f in findings if f.status == "verified"))
    return status + ("：" + "；".join(priorities) if priorities else "")


def grade_submission(assessment):
    """Pre-adjudication score receipt: no proposed numeric value or text."""
    values = assessment.model_dump(mode="json")
    return {
        "id": assessment.id, "route": assessment.route,
        "dimension": assessment.dimension, "criterion_id": assessment.criterion_id,
        "finding_ids": assessment.finding_ids,
        "status": "proposed" if assessment.score is not None else "withheld",
        "assessment_hash": digest(values),
    }

def reported_gap_summary(route, standards, count, requests=(), visible=()):
    from .assessment import GapRequest

    if not (count or requests):
        return [], []
    labels = {s["id"]: s["dimension"] for s in standards}
    names = "、".join(labels.values())
    lane = {"literary": "文学审读", "commercial": "商业审读", "free": "开放审读",
            "independent": "独立复核", "focused": "专项审读"}.get(route, "独立审读")
    purposes = {"context": "上下文", "counterexample": "反证", "character": "人物与关系",
                "timeline": "时点或事件", "term": "称呼或规则", "platform_context": "平台或栏目定位",
                "goal": "作者目标", "whole_scope": "完整范围", "other": "其他待核材料"}
    projected = []
    proof = []
    if count:
        projected.append(f"{lane}对{names or '当前范围'}自报 {count} 项待核材料，尚未形成证据结论")
    for raw in requests:
        row = {"raw_request_hash": digest(raw), "status": "held"}
        try:
            request = GapRequest.model_validate(raw)
        except ValidationError:
            projected.append(f"{lane}一项缺口请求结构无效，尚待核对")
            proof.append(row)
            continue
        sources, invalid = witness_projection(request.sources, visible)
        if invalid or not set(request.criterion_ids) <= labels.keys():
            projected.append(f"{lane}一项查证请求未绑定本次原文或标准，尚待核对")
            proof.append(row)
            continue
        row.update(status="reported_unresolved", purpose=request.purpose,
                   criterion_ids=request.criterion_ids, sources=sources)
        proof.append(row)
        dimensions = "、".join(labels[i] for i in request.criterion_ids) or "当前范围"
        text = f"{lane} · {dimensions} · 待补{purposes[request.purpose]}"
        if sources:
            text += f"（已定位原文 {len(sources)} 处，见查证记录）"
        projected.append(text)
    return projected, proof
