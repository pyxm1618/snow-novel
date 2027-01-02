"""One pre-publication, evidence-bound deletion of an identified extra claim."""
from copy import deepcopy
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import StrictBool, StringConstraints, ValidationError

from .contracts import Contract, Index, Text
from .policy import ReturnedAnswerRejected, digest
from .reading import ScopeError, citation

FIELD = Literal["judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"]


class RepairOpportunity(Contract):
    field: FIELD
    start: Index
    end: Index
    text: Text
    core_field: Literal["judgment", "effect"]
    core_assertion: Text
    high_value: StrictBool
    separable: StrictBool


Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", strict=True)]


class RepairDifference(Contract):
    before_hash: Hash
    after_hash: Hash
    same_subject: StrictBool
    same_core_effect: StrictBool
    same_direction: StrictBool
    conditions_preserved: StrictBool
    cost_preserved: StrictBool
    no_new_claim: StrictBool
    separable_only: StrictBool
    valuable: StrictBool
    reason: Text


@dataclass
class RepairTask:
    original: object
    revised: object
    repair: RepairOpportunity
    original_receipt: str
    core: list
    sources: list
    task: dict
    boundaries: list
    target: tuple
    context: tuple


def one_deletion(candidate, before, check, repair, visible):
    """Require actual supported core and only one precisely separable defect.

    No lexical suitability scan or threshold based on cards. The independent
    original Check must have explicitly localized every unresolved claim.
    """
    from .assessment import SEMANTIC_FIELDS, Candidate

    if not repair.high_value or not repair.separable or candidate.impact not in {"core", "scene"}:
        return None
    old = getattr(candidate, repair.field)
    if not 0 <= repair.start < repair.end <= len(old) or old[repair.start:repair.end] != repair.text:
        return None
    after = old[:repair.start] + old[repair.end:]
    if not after.strip():
        return None
    fields = {f.field: f for f in check.semantic.fields}
    if (
        not check.semantic.advice_consistent
        or len(fields) != len(check.semantic.fields) or set(fields) != set(SEMANTIC_FIELDS)
        or any(f.coverage != "complete" or f.text != getattr(candidate, k) for k, f in fields.items())
    ):
        return None
    core_ok, defect = False, False
    for field, audited in fields.items():
        for claim in audited.claims:
            if claim.assertion not in audited.text:
                return None
            try:
                witnesses = [citation(loc, visible) for loc in claim.sources]
            except ScopeError:
                return None
            if claim.relation == "contradicted":
                return None
            if claim.relation == "unresolved":
                if (field != repair.field or old.count(claim.assertion) != 1
                        or claim.assertion not in repair.text or claim.assertion in after):
                    return None
                defect = True
            else:
                if not witnesses or (field == repair.field and claim.assertion not in after):
                    return None
                if field == repair.core_field and claim.assertion == repair.core_assertion:
                    core_ok = True
    if not defect or not core_ok:
        return None
    data = candidate.model_dump(mode="json")
    data[repair.field] = after
    try:
        revised = Candidate.model_validate(data)
    except ValidationError:
        return None
    if getattr(revised, repair.field) != after:
        return None
    return revised


def eligible_revision(candidate, before, outcome, check, core, sources, inputs,
                      target, context, receipt):
    from .anchors import verify_boundaries
    from .assessment import verify_criteria
    from .bounded_scope import bounded_witness
    from .direction_proof import build_proof, independent_text_conflict, original_direction_conflict
    from .events import premise_issue, reason_issue
    from .premises import evidence_issue, local_counterexample

    repair = check.semantic.repair if check.semantic else None
    if (
        repair is None or outcome.finding.status != "pending"
        or before.finding.status != "verified" or before.extent != "local"
        or check.checked_extent != "local" or check.verdict not in {"supported", "pending"}
        or not check.safe or not check.right_perspective or not check.goal_matched
        or len(check.premises) != len(before.facts) or not all(check.premises)
        or len(check.evidence_relevant) != len(before.finding.evidence)
        or len(check.counter_relevant) != len(before.finding.counter)
        or not all([*check.evidence_relevant, *check.counter_relevant])
        or independent_text_conflict(before.finding.model_dump(mode="json"), check.reason)
        or original_direction_conflict(before.finding.model_dump(mode="json"))
        or (check.semantic.direction_review and not build_proof(before.finding, check.semantic.direction_review))
    ):
        return None
    visible = [*core, *sources]
    proof = check.semantic.local_scope
    if (before.comparison_occurrences or before.comparison_plan
            or (proof and (proof.occurrences or proof.counterexamples or proof.plan_audit))):
        issue, _ = bounded_witness(before, check, core, target, visible=visible, authorized=context)
        if issue:
            return None
    checked = deepcopy(before)
    verify_criteria(checked, check, inputs["task"], False)
    verify_boundaries(checked, check, inputs["observations"].get("boundaries", []), visible)
    if (checked.finding.status != "verified" or premise_issue(checked, visible)
            or local_counterexample(checked, visible) or evidence_issue(checked, visible)
            or reason_issue([checked], check.reason, "核验理由")):
        return None
    revised = one_deletion(candidate, before, check, repair, visible)
    if revised is None:
        return None
    return RepairTask(candidate, revised, repair, receipt, core, sources, inputs["task"],
                      inputs["observations"].get("boundaries", []), tuple(target), tuple(context))


DIFF = """独立核对两个完整审稿意见。不是改稿。以实际授权原文与正反证核实原对象、核心阅读效果、取舍方向、必要限定和代价均保持；只删除可分离的无据附加表述，不能掩盖反证、增加事实或只剩套话。不能确定填 false。原样回传 before_hash/after_hash，仅对真实差异签署各项。理由只供回查，不生成作者正文或评分。"""


def difference_approved(delta, before_hash, after_hash):
    return bool(
        delta.before_hash == before_hash and delta.after_hash == after_hash
        and all(getattr(delta, k) for k in (
            "same_subject", "same_core_effect", "same_direction", "conditions_preserved",
            "cost_preserved", "no_new_claim", "separable_only", "valuable"))
    )


async def apply_revisions(session, lane):
    """One deterministic deletion, one fresh full Check, one separate difference audit."""
    from .assessment import ReviewLane, bind, check_candidates

    for index, original in enumerate(lane.opinions):
        origin = original.finding.id
        action = lane.revision_tasks.get(origin)
        if action is None or origin in lane.revision_dispositions:
            continue
        lane.revision_dispositions[origin] = "started"
        before = action.original.model_dump(mode="json")
        after = action.revised.model_dump(mode="json")
        plan = action.repair
        before_hash, after_hash = digest(before), digest(after)
        event = {"origin": origin, "original_check": action.original_receipt,
                 "before_hash": before_hash, "after_hash": after_hash,
                 "original_status": original.finding.status,
                 "field": plan.field, "start": plan.start, "end": plan.end,
                 "removed_hash": digest(plan.text), "core_hash": digest(plan.core_assertion)}
        await session.record("seal", "first_revision.prepare." + origin,
                             {"stage": "first_revision_prepared", **event})
        selected = ReviewLane(lane.route, [])
        try:
            revised = bind(origin, lane.route, action.revised, action.core, action.sources,
                           [], session.request, permit_gap_admission=False)
        except ScopeError:
            revised = None
        result = "held"
        try:
            if revised:
                # The actual independent Check sees only the new complete opinion,
                # raw authorized inputs and original objective review standards.
                material = {"core": [r.visible() for r in action.core],
                            "sources": [r.visible() for r in action.sources],
                            "task": action.task,
                            "observations": {"boundaries": action.boundaries}, "gaps": []}
                key = "first_revision." + digest(origin)[:24]
                session.last_step = f"{lane.route}.first_revision_check.{key}.0"
                await check_candidates(
                    session, selected, key, action.core, action.sources, material,
                    [(revised, action.revised)], full_target=action.target,
                    comparison_context=action.context, phase="first_revision",
                )
                if len(selected.opinions) == 1 and not selected.failures and revised.finding.status == "verified":
                    payload = {"before": before, "after": after, "before_hash": before_hash, "after_hash": after_hash,
                               "task": action.task, "core": material["core"], "sources": material["sources"]}
                    session.last_step = f"{lane.route}.first_revision_diff.{key}"
                    if planner := getattr(session, "plan_resources", None):
                        await planner(lane.route, key + ".diff", [
                            ("first_revision_diff", key, DIFF, payload, RepairDifference)])
                    delta, receipt = await session.invoke(
                        lane.route, "first_revision_diff", key, DIFF, payload, RepairDifference,
                    )
                    event["difference_receipt"] = receipt["id"]
                    event["difference_hash"] = digest(delta.model_dump(mode="json"))
                    if difference_approved(delta, before_hash, after_hash):
                        lane.opinions[index] = revised
                        result = "retained"
        except ReturnedAnswerRejected as exc:
            # This response has a known final receipt. Only this attempt
            # fails; global budget, authorization, identity and uncertainty
            # exceptions must escape. The original candidate stays unchanged.
            event["rejected_return"] = exc.proof
            lane.gaps.append(f"{origin} · 首评修订答卷未通过核验，本次修订结束")
        await session.record("seal", "first_revision.result." + origin,
                             {"stage": "first_revision_result", **event, "status": result})
        lane.revision_dispositions[origin] = result
