"""An original finite comparison plan and its independent range review.

Only actual original counter citations can receive an outside-body role.
The body remains continuous. No semantic classification based on manuscript
words is introduced: an independent audit must explicitly bind the plan.
"""
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StringConstraints

from .anchors import merge_intervals
from .check_identity import SourceId
from .contracts import Contract, Index
from .intake import canonical_json
from .policy import digest
from .reading import Locator, ScopeError, citation

Name = Annotated[str, StringConstraints(min_length=1, max_length=300, strip_whitespace=True)]
Dimensions = Literal["person", "action", "time", "negation", "reported_speech", "speaker"]
ALL_DIMENSIONS = {"person", "action", "time", "negation", "reported_speech", "speaker"}


class ExactLocator(Locator):
    start: Index


class OutsidePlan(Contract):
    counter_index: Index
    fact: Name
    role: Literal["qualifies", "contradicts"]
    condition: Name | None = None


class ComparisonPlan(Contract):
    subject: Name
    change: Name
    start: ExactLocator
    end: ExactLocator
    outside: list[OutsidePlan] = Field(min_length=1, max_length=8)


class OutsideAuditBase(Contract):
    counter_index: Index
    relation: Literal["qualifies", "contradicts", "unresolved"]
    dependency: Literal["independent", "requires_continuity", "uncertain"]
    fact_confirmed: StrictBool
    condition_confirmed: StrictBool
    checked: list[Dimensions] = Field(max_length=6)


class OutsideAudit(OutsideAuditBase):
    source: Locator
    context: list[Locator] = Field(min_length=1, max_length=10)


class CompactOutsideAudit(OutsideAuditBase):
    source: SourceId
    context: list[SourceId] = Field(min_length=1, max_length=10)


class PlanAuditBase(Contract):
    plan_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", strict=True)]
    body_confirmed: StrictBool


class PlanAudit(PlanAuditBase):
    outside: list[OutsideAudit] = Field(min_length=1, max_length=8)


class CompactPlanAudit(PlanAuditBase):
    outside: list[CompactOutsideAudit] = Field(min_length=1, max_length=8)


def plan_identity(plan):
    raw = plan.model_dump(mode="json") if isinstance(plan, ComparisonPlan) else plan
    return digest(canonical_json(raw))


def same_location(left, right):
    return (left.chapter_id, left.version, left.paragraph_id, left.start, left.end, left.quote) == (
        right.chapter_id, right.version, right.paragraph_id, right.start, right.end, right.quote,
    )


def positioned(evidence, spans):
    rows = [
        row for row in spans
        if (str(evidence.chapter_id), evidence.version, evidence.paragraph_id)
        == (str(row.chapter_id), row.version, row.paragraph_id)
        and row.start <= evidence.start < evidence.end <= row.end
    ]
    if len(rows) != 1:
        raise ScopeError("有限比较的原始范围不能唯一锚定")
    row = rows[0]
    return (row.index, evidence.start), (row.index, evidence.end)


def body_required(target, first, last):
    """Require contiguous frozen positions, not just spans surviving scope filtering.

    Span.index is allocated before a character/storyline filter; chapter_order
    comes from the frozen catalogue and survives an empty chapter. Neither is
    supplied by the model. A missing position therefore cannot be interpreted as
    an empty interval, even when its text was not authorized for this request.
    """
    body = []
    for row in target:
        if not first[0] <= row.index <= last[0]:
            continue
        left = max(row.start, first[1]) if row.index == first[0] else row.start
        right = min(row.end, last[1]) if row.index == last[0] else row.end
        if left < right or (row.start == row.end and first[0] < row.index < last[0]):
            body.append((row, left, right))
    if not body or (body[0][0].index, body[0][1]) != first or (body[-1][0].index, body[-1][2]) != last:
        raise ScopeError("有限比较首尾之间缺少冻结正文位置")
    for (previous, _, previous_end), (row, start, _) in pairwise(body):
        if previous.index == row.index:
            # Trimmed pieces of the same paragraph may not conceal a missing
            # interior codepoint. Other paragraphs may not reuse its index.
            if (previous.ref, previous.chapter_id, previous.version, previous.paragraph_id, previous_end) != (
                row.ref, row.chapter_id, row.version, row.paragraph_id, start,
            ):
                raise ScopeError("有限比较同段中间范围不连续")
        elif row.index != previous.index + 1:
            raise ScopeError("有限比较中间有未核正文位置")
        if (
            previous.chapter_id != row.chapter_id
            and previous.chapter_order is not None and row.chapter_order is not None
            and row.chapter_order != previous.chapter_order + 1
        ):
            # For an empty chapter, paragraph indices alone are adjacent.
            # This catalogue gap is unknown coverage, not invented text.
            raise ScopeError("有限比较中间有未核章节")
    return [(row, left, right) for row, left, right in body if left < right]


def planned_proof(opinion, proof, core, target, visible, authorized):
    """A failure returns no exemption, never a narrower fallback range."""
    from .bounded_scope import BOUNDED_HOLD, covers, covers_evidence

    plan = opinion.comparison_plan
    audit = proof.plan_audit
    claim = opinion.finding.judgment + "\n" + opinion.finding.effect + "\n" + opinion.finding.condition
    if (
        not target or not authorized or not audit or not audit.body_confirmed
        or audit.plan_id != plan_identity(plan)
        or plan.subject not in claim or plan.change not in claim
    ):
        return BOUNDED_HOLD, []
    frozen = merge_intervals(target)
    allowed = merge_intervals(authorized)
    # The original draft bounds must both lie in its actual core, not invented
    # in Check. Positional ordering and all original E witnesses are mandatory.
    try:
        first, start_end = positioned(citation(plan.start, core), frozen)
        end_start, last = positioned(citation(plan.end, core), frozen)
        if first >= last or start_end > last or end_start < first:
            return BOUNDED_HOLD, []
        witnessed = [citation(loc, core) for loc in proof.sources]
        body_counters = [(c.relation, citation(c.source, core)) for c in proof.counterexamples]
        external_plan = {c.counter_index: c for c in plan.outside}
        external_audit = {c.counter_index: c for c in audit.outside}
        if (
            len(external_plan) != len(plan.outside) or len(external_audit) != len(audit.outside)
            or set(external_plan) != set(external_audit)
            or any(i >= len(opinion.finding.counter) for i in external_plan)
        ):
            return BOUNDED_HOLD, []
        referenced = [*opinion.finding.evidence,
                      *(e for i, e in enumerate(opinion.finding.counter) if i not in external_plan),
                      *(e for _, e in body_counters)]
        for e in [*witnessed, *referenced]:
            left, right = positioned(e, frozen)
            if left < first or right > last:
                return BOUNDED_HOLD, []
        if any(not covers_evidence(e, witnessed) for e in referenced):
            return BOUNDED_HOLD, []
        needed = body_required(frozen, first, last)
        if not needed or any(
            not covers(s.chapter_id, s.version, s.paragraph_id, left, right, witnessed)
            for s, left, right in needed
        ):
            return BOUNDED_HOLD, []
        counters = [*body_counters]
        for index, declared in external_plan.items():
            checked = external_audit[index]
            original = opinion.finding.counter[index]
            e = citation(checked.source, visible)
            if not same_location(original, e):
                return BOUNDED_HOLD, []
            left, right = positioned(e, allowed)
            # A remote counter cannot be used to disguise something in the body.
            if not (right <= first or left >= last):
                return BOUNDED_HOLD, []
            context = [citation(loc, visible) for loc in checked.context]
            # Require the full authorized local paragraph surrounding the
            # actual outside observation. Any other necessary process cannot
            # be separated merely by assigning an outside role.
            rows = [s for s in allowed if (str(s.chapter_id), s.version, s.paragraph_id)
                    == (str(e.chapter_id), e.version, e.paragraph_id)]
            if (
                not rows or any(not covers(s.chapter_id, s.version, s.paragraph_id, s.start, s.end, context)
                                for s in rows)
                or checked.dependency != "independent"
                or not checked.fact_confirmed
                or set(checked.checked) != ALL_DIMENSIONS or len(checked.checked) != len(ALL_DIMENSIONS)
            ):
                return BOUNDED_HOLD, []
            # A contrary observation is never discarded by the draft's label.
            if checked.relation == "contradicts":
                return "有限比较有独立核对确认的反证，暂不采用此判断", [e]
            if (
                declared.role != "qualifies" or checked.relation != "qualifies"
                or not declared.condition or declared.condition not in opinion.finding.condition
                or not checked.condition_confirmed
            ):
                return BOUNDED_HOLD, []
            counters.append(("qualifies", e))
    except ScopeError:
        return BOUNDED_HOLD, []
    if any(relation == "contradicts" for relation, _ in counters):
        return "有限比较有独立核对确认的反证，暂不采用此判断", [e for _, e in counters]
    return None, [e for _, e in counters]
