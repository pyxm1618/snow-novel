"""Candidate-local gap obligations, not an authorization to skip original evidence.

Only fully source-bound, separately identified criterion requests can be
reviewed as independent of a particular first/cut judgment. Unstructured
reports, missing actual scope, unknown identity and other ambiguous gaps
remain held. Never carry a free gap description or an out-of-cut witness to
the temporal verifier. The route's original gaps and original proof gates
are separate from this narrowly scoped eligibility.
"""
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError

from .check_identity import EvidenceId, evidence_id
from .contracts import Contract
from .intake import canonical_json
from .policy import digest
from .reading import Locator, ScopeError, citation

GapId = Annotated[str, StringConstraints(strict=True, pattern=r"^G:[0-9a-f]{16}$")]
GapSourceId = Annotated[str, StringConstraints(strict=True, pattern=r"^G:[0-9a-f]{16}:[0-9]+$")]
FieldName = Literal["judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"]


class GapReview(Contract):
    gap_id: GapId
    relation: Literal["independent", "dependent", "unknown"]
    evidence_ids: list[EvidenceId] = Field(max_length=10)
    gap_sources: list[GapSourceId] = Field(max_length=6)
    fields: list[FieldName] = Field(max_length=7)


GAP_CHECK = """若 observations.gap_dependencies 含逐项独立待核缺口，仍须核清该条候选的所有实际事实、时点、条件、方向、代价。gap_reviews 每项原样复制 gap_id、实际本候选全部 evidence_ids、该缺口 sources[].id（全部真实绑定来源）和独立核过的七个 fields。只在完整核清自己的原文、标准、语义与实际依赖，并确认该缺口与此条全部判断确实独立时填 independent；不能排除影响填 unknown，确有依赖填 dependent。不是把缺口本身、其他标准或更后文字认作证据。不可仅凭标签自报无关、减少实际核查或代替此前完整前缀核验。没有这些待核身份时省略 gap_reviews。"""


def same_edition_overlap(left, right):
    return (
        left.chapter_id == right.chapter_id
        and left.version == right.version
        and left.paragraph_id == right.paragraph_id
        and left.start < right.end and right.start < left.end
    )


def cut_gap_dependencies(opinion, allowed, background):
    """Safe, narrow projection, not a judgment about relevance.

    A missing or unknown item is not synthesized as an independent one.
    The private original complete list is retained on the opinion. The
    temporal packet receives only exact in-scope locators and opaque
    criterion IDs that are already part of the frozen task.
    """
    from .assessment import GapRequest

    known = {row["id"] for row in background["standards"]}
    own = set(opinion.criterion_ids)
    if not own or not own <= known:
        return []
    original = [*opinion.finding.evidence, *opinion.finding.counter]
    rows = []
    for index, raw in enumerate(opinion.first_gap_units):
        if not isinstance(raw, dict):
            continue
        try:
            request = GapRequest.model_validate(raw)
            other = set(request.criterion_ids)
            if not (
                request.sources and other and other <= known and not own.intersection(other)
                and len(other) == len(request.criterion_ids)
            ):
                continue
            sources = [citation(loc, allowed) for loc in request.sources]
        except (ValidationError, ScopeError):
            continue
        # Separate declared criteria are necessary, never sufficient. A
        # witness that overlaps this claim's admitted evidence remains
        # ambiguous. Relevance must still be independently checked.
        if any(same_edition_overlap(s, e) for s in sources for e in original):
            continue
        exact = [s.model_dump(mode="json") for s in sources]
        if len({digest(canonical_json(s)) for s in exact}) != len(exact):
            continue
        ident = "G:" + digest(canonical_json([opinion.finding.id, index, request.model_dump(mode="json"), exact]))[:16]
        rows.append({
            "gap_id": ident,
            "purpose": request.purpose,
            "criterion_ids": request.criterion_ids,
            "sources": [
                {"id": f"{ident}:{i}", "ref": loc.ref, "start": source.start,
                 "end": source.end, "quote": source.quote}
                for i, (loc, source) in enumerate(zip(request.sources, sources, strict=True))
            ],
        })
    return rows


def gap_dependencies_proven(opinion, check, fields):
    expected = opinion.first_gap_dependencies
    if (
        not expected or len(expected) != len(opinion.first_gap_units)
        or len(check.criterion_ids) != len(set(check.criterion_ids))
        or set(check.criterion_ids) != set(opinion.criterion_ids)
    ):
        return False
    reviewed = {row.gap_id: row for row in check.gap_reviews}
    if len(reviewed) != len(check.gap_reviews) or set(reviewed) != {row["gap_id"] for row in expected}:
        return False
    evidence_ids = [evidence_id(opinion.finding.id, i) for i in range(len(opinion.finding.evidence))]
    for row in expected:
        proof = reviewed[row["gap_id"]]
        if not (
            proof.relation == "independent"
            and proof.evidence_ids == evidence_ids
            and proof.gap_sources == [item["id"] for item in row["sources"]]
            and len(proof.fields) == len(fields) and set(proof.fields) == set(fields)
        ):
            return False
    return True



def gap_dependencies_still_separate(opinion, visible, *, additional_witnesses=()):
    """No later actual witness may silently overlap a source independently
    declared unrelated. The additional witnesses are resolved citations, not
    the range traversed by a verifier or the verifier's opinion label.
    """
    evidence = [*opinion.finding.evidence, *opinion.finding.counter, *additional_witnesses]
    try:
        sources = [
            citation(Locator(ref=row["ref"], start=row["start"], quote=row["quote"]), visible)
            for item in opinion.first_gap_dependencies for row in item["sources"]
        ]
    except ScopeError:
        return False
    return not any(same_edition_overlap(s, e) for s in sources for e in evidence)
