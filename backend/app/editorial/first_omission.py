"""One optional, independently deduplicated addition to a full first report."""
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StringConstraints, TypeAdapter, ValidationError

from .anchors import adjoining_text, partition
from .contracts import Contract
from .hypothesis_lineage import HypothesisRef, draft_hypotheses
from .policy import ModelBlocked, ReturnedAnswerRejected, digest, packed
from .reading import Locator, ScopeError, citation

Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", strict=True)]
Route = Literal["literary", "commercial", "free"]

# Original drafts deliberately retain raw source metadata for later lineage
# measurement. A supplement, by contrast, must establish its actual source
# relationship before it can be considered: enforce the advertised maxItems
# and strict JSON array shape here, not on original Draft intake.
OMISSION_SOURCE_UNITS = TypeAdapter(Annotated[list[HypothesisRef], Field(min_length=1, max_length=12, strict=True)])


class OmissionProposal(Contract):
    route: Route | None
    hypothesis: Hash | None
    candidate: dict | None


class DistinctReview(Contract):
    origin: Annotated[str, StringConstraints(min_length=1, max_length=280, strict=True)]
    relation: Literal["distinct", "duplicate", "uncertain"]


class OmissionDifference(Contract):
    candidate_hash: Hash
    original_catalog_hash: Hash
    valuable: StrictBool
    complete: StrictBool
    reviews: list[DistinctReview] = Field(max_length=4096)


PROPOSE = """核对本次已独立核证的初读线索与全部原始及修订审稿意见。仅当存在足以改变作者对关键亮点或主要障碍、实际阅读效果及取舍理解的新发现时，最多返回一条本次 Candidate，并指明有效 hypothesis 和实际路别，否则 route/hypothesis/candidate 全为 null。初读仍是待独立核验的假设，不是事实。待核、撤回、修改前后（包括失败的改案）都算已提过的观点，换词、换路别或换引文不是新增。不得根据卡片数量、分数、期待结果补意见。完整回答原路标准、基于实际可见正文，不修改/代写作者文字。"""
DEDUP = """独立核对新增提议是否真有原目录尚未表达的关键编辑价值。逐项原样返回 origin，针对原案及其改案整体核实所评对象、命题、阅读效果和作者取舍，完全不同才 distinct；重复或不确定分别标 duplicate/uncertain。同一句原文不同判断只有实际新增价值才可区别。不得把待核/撤回旧意见或失败改案换词再次提议；没有真正新增填 valuable=false。回传两个原样摘要。本步骤不替代后续完整原文核验。"""


def collect_catalog(lanes):
    """Include original, held/withdrawn, and all completed revision attempts once.

    An unbound raw unit cannot safely be represented in the dedup application.
    Do not issue a supplementary nomination if the original catalogue is incomplete.
    """
    catalog = []
    for lane in lanes:
        if len(lane.original_catalog) != lane.count or any(v is None for v in lane.original_catalog.values()):
            return None
        for identity, raw in lane.original_catalog.items():
            action = lane.revision_tasks.get(identity)
            revised = (action.revised.model_dump(mode="json")
                       if action and lane.revision_dispositions.get(identity) in {"retained", "held"} else None)
            catalog.append({"origin": identity, "route": lane.route, "original": raw, "revised": revised})
    return catalog


def hypotheses_for(readings, visible):
    hypotheses = {}
    for reading in readings:
        for meta in reading.intake.values():
            for unit in draft_hypotheses(meta["hypothesis_ledger"], meta["receipt"], visible):
                if not (unit["original_anchors"] or unit["supporting_context"]):
                    continue
                # Composite receipt namespace: same observation name in a
                # second lane is not silently a claim about the first one.
                identity = digest([reading.route, meta["receipt"], unit["id"], unit["content_hash"]])
                hypotheses[identity] = {
                    "hypothesis": identity, "route": reading.route, **unit,
                }
    return hypotheses


def overlaps(evidence, unit, visible):
    # Public Read projections carry actual ref/start/quote, not manuscript
    # UUIDs. Recover the same frozen version/pointer using actual source text.
    anchors = []
    try:
        for row in [*unit["original_anchors"], *unit["supporting_context"]]:
            item = citation(Locator(ref=row["ref"], start=row["start"], quote=row["quote"]), visible)
            if item.end != row["end"]:
                return False
            anchors.append(item)
    except ScopeError:
        return False
    return any(
        (e.chapter_id, e.version, e.paragraph_id) == (w.chapter_id, w.version, w.paragraph_id)
        and e.start < w.end and w.start < e.end
        for e in evidence for w in anchors
    )


def distinct_approved(difference, catalog, candidate_hash):
    ids = [row.origin for row in difference.reviews]
    return bool(difference.candidate_hash == candidate_hash
                and difference.original_catalog_hash == digest(catalog)
                and difference.valuable and difference.complete
                and len(ids) == len(catalog)
                and len(ids) == len(set(ids))
                and set(ids) == {row["origin"] for row in catalog}
                and all(row.relation == "distinct" for row in difference.reviews))


async def apply_omission(session, scope, readings, lanes):
    from .assessment import Candidate, ReviewLane, bind, check_candidates
    from .discovery import standards
    from .gateway import serialize
    from .proofs import check_prefix, check_whole, first_proof_ready
    from .publication import conflicting_facts
    from .session import instruction

    if any(lane.omission_attempted for lane in lanes):
        return
    for lane in lanes:
        lane.omission_attempted = True

    catalog = collect_catalog(lanes)
    core, sources = partition(scope.context, scope.target)
    visible = [*core, *sources]
    hypotheses = hypotheses_for(readings, visible)
    event = {"stage": "first_omission", "original_count": sum(lane.count for lane in lanes),
             "catalog_hash": digest(catalog), "hypotheses_hash": digest(hypotheses),
             "hypotheses_count": len(hypotheses), "new_count": 0}
    status = "incomplete_catalog" if catalog is None else "no_bound_hypothesis" if not hypotheses else None

    async def finish(outcome):
        await session.record("seal", "first_omission.result", {**event, "status": outcome})

    if status:
        await finish(status)
        return
    task = {l.route: standards(session, l.route) for l in lanes}
    material = {"core": [r.visible() for r in core], "sources": [r.visible() for r in sources]}
    payload = {**material, "task": task, "original_catalog": catalog,
               "source_hypotheses": list(hypotheses.values()),
               "candidate_schema": Candidate.model_json_schema()}
    # Optional whole-report comparison cannot omit material to fit its window.
    try:
        serialize(session.rate, instruction(PROPOSE, OmissionProposal), payload)
    except ModelBlocked:
        await finish("scope_over_window")
        return

    try:
        await session.record("seal", "first_omission.begin", {**event, "status": "planned"})
        session.last_step = "joint.omission.first"
        if planner := getattr(session, "plan_resources", None):
            await planner("joint", "first_omission", [("omission", "first", PROPOSE, payload, OmissionProposal)])
        proposal, receipt = await session.invoke("joint", "omission", "first", PROPOSE, payload, OmissionProposal)
        event["proposal_receipt"] = receipt["id"]
        event["proposal_hash"] = digest(proposal.model_dump(mode="json"))
        if proposal.candidate is None:
            await finish("none" if proposal.route is None and proposal.hypothesis is None else "invalid")
            return
        selected = next((l for l in lanes if l.route == proposal.route), None)
        hypothesis = hypotheses.get(proposal.hypothesis)
        if selected is None or hypothesis is None or hypothesis["route"] != proposal.route:
            await finish("invalid")
            return
        try:
            candidate = Candidate.model_validate(proposal.candidate)
            try:
                references = OMISSION_SOURCE_UNITS.validate_python(candidate.source_units)
            except ValidationError:
                event["reason"] = "invalid_source_units"
                await finish("invalid")
                return
            links = {(u.id, u.content_hash) for u in references}
            if len(links) != len(references):
                event["reason"] = "duplicate_source_units"
                await finish("invalid")
                return
            if (hypothesis["id"], hypothesis["content_hash"]) not in links:
                event["reason"] = "selected_hypothesis_not_linked"
                await finish("invalid")
                return
            allowed_links = {(u["id"], u["content_hash"]) for u in hypotheses.values()
                             if u["route"] == selected.route}
            if not links <= allowed_links:
                event["reason"] = "unbound_source_units"
                await finish("invalid")
                return
            identity = f"{selected.route}.{receipt['id']}.1"
            opinion = bind(identity, selected.route, candidate, core, sources, scope.gaps,
                           session.request, permit_gap_admission=False)
            if not overlaps(opinion.finding.evidence, hypothesis, visible):
                event["reason"] = "hypothesis_not_bound_to_evidence"
                await finish("invalid")
                return
        except (ValidationError, ScopeError, AttributeError):
            await finish("invalid")
            return
        raw = candidate.model_dump(mode="json")
        event.update(candidate_id=identity, candidate_hash=digest(raw), hypothesis=proposal.hypothesis)
        # Exact same substantive original fields are never 'novel' by changing
        # evidence or route. Non-exact semantic comparisons require independent audit.
        fields = ("judgment", "effect", "condition", "direction", "cost")
        if any(all(raw[k] == prev[k] for k in fields)
               for entry in catalog for prev in (entry["original"], entry["revised"]) if prev):
            await finish("duplicate")
            return
        delta_payload = {"candidate": raw, "candidate_hash": event["candidate_hash"],
                         "original_catalog": catalog, "original_catalog_hash": event["catalog_hash"],
                         "task": task, **material}
        session.last_step = "joint.omission_dedup.first"
        if planner := getattr(session, "plan_resources", None):
            await planner("joint", "omission_dedup", [
                ("omission_dedup", "first", DEDUP, delta_payload, OmissionDifference)])
        difference, checked = await session.invoke("joint", "omission_dedup", "first", DEDUP,
                                                   delta_payload, OmissionDifference)
        event["dedup_receipt"] = checked["id"]
        event["dedup_hash"] = digest(difference.model_dump(mode="json"))
        if not distinct_approved(difference, catalog, event["candidate_hash"]):
            await finish("duplicate_or_uncertain")
            return
        lane = ReviewLane(selected.route, [])
        _, boundaries = adjoining_text(scope, core)
        # Same full independent candidate gate; it does not receive original
        # decisions, candidate catalog or the expected deduction conclusion.
        inputs = {**material, "task": task[selected.route], "gaps": scope.gaps,
                  "observations": {"boundaries": boundaries, "reread_turns": []}}
        key = "first_omission"
        session.last_step = f"{selected.route}.omission_check.{key}.0"
        await check_candidates(session, lane, key, core, sources, inputs, [(opinion, candidate)],
                               full_target=scope.target, comparison_context=scope.context, phase="omission")
        if first_proof_ready(opinion):
            await check_prefix(session, scope, opinion, phase="omission")
        if opinion.extent == "whole" and session.request.scope == "book":
            reading = next(r for r in readings if r.route == selected.route)
            await check_whole(session, reading, opinion, bool(scope.gaps or reading.gaps), phase="omission")
        if lane.failures or lane.opinions != [opinion] or opinion.finding.status != "verified":
            await finish("check_held")
            return
        others = [item for l in lanes for item in l.opinions if item.finding.status == "verified"]
        if conflicting_facts([*others, opinion]):
            await finish("competing_verified_facts")
            return
        # Do not turn a formerly complete scoring input into a reduction solely
        # to make space for a supplemental candidate.
        eligible = [item for item in selected.opinions if item.finding.status == "verified"]
        if len(packed([item.packet() for item in [*eligible, opinion]])) > session.rate.input_limit // 2:
            await finish("would_reduce_existing")
            return
        selected.opinions.append(opinion)
        selected.count += 1
        selected.omission_ids.add(identity)
        event["new_count"] = 1
        await finish("retained")
    except ReturnedAnswerRejected as exc:
        event["rejected_return"] = exc.proof
        lanes[0].gaps.append("首评遗漏独立核查答卷未通过，本次补查结束")
        await finish("reply_rejected")
