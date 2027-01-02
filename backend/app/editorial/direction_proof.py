"""Independent, exact candidate-direction proof; never author-prose permission.

The existing lexical scan is a suspicion trigger. Independent semantic review
must prove the actual original expression and its target. No new prose, score,
reviewer rationale, or placement text inherits that permission.
"""
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StringConstraints, ValidationError

from .check_identity import EvidenceId, evidence_id
from .contracts import Contract, Index
from .intake import canonical_json
from .intent import advice, opposite_direction
from .policy import digest

Fields = Literal["dimension", "judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"]
Exact = Annotated[str, StringConstraints(min_length=1, max_length=2000, strict=True)]
FIELDS = ("dimension", "judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason")


class Anchor(Contract):
    evidence_id: EvidenceId
    quote: Exact
    start: Index | None = None


class Action(Contract):
    operation: Literal["keep", "review", "remove"]
    affirmative: StrictBool
    role: Literal["advice", "conditional", "hypothesis", "quotation"]
    # Unique actual action words within the exact candidate segment.
    statement: Exact
    # Explicit independently identified action and polarity cues, both
    # literal subspans of that statement (not a vocabulary classifier).
    operation_text: Exact
    polarity_text: Exact | None = None
    # An independent reading of the actual object, grounded in original
    # evidence. Disjoint literal anchors distinguish separately treated objects.
    target: Anchor
    context: Exact | None = None


class Segment(Contract):
    text: Exact
    action: Action | None = None


class DirectionField(Contract):
    field: Fields
    segments: list[Segment] = Field(min_length=1, max_length=12)


class DirectionReview(Contract):
    primary: Anchor
    fields: list[DirectionField] = Field(min_length=1, max_length=8)


def locate(text, quote, start=None):
    if start is not None:
        return start if text[start:start + len(quote)] == quote else None
    i = text.find(quote)
    return i if i >= 0 and text.find(quote, i + 1) < 0 else None


def position(anchor, identity, evidence):
    ids = [evidence_id(identity, i) for i in range(len(evidence))]
    if anchor.evidence_id not in ids:
        return None
    source = evidence[ids.index(anchor.evidence_id)]
    start = locate(source["quote"], anchor.quote, anchor.start)
    if start is None:
        return None
    return (
        str(source["chapter_id"]), source["version"], source["paragraph_id"],
        source["start"] + start, source["start"] + start + len(anchor.quote),
    )


def overlap(a, b):
    return a[:3] == b[:3] and a[3] < b[4] and b[3] < a[4]


def compatible(kind, action):
    if action.operation == "review":
        return (kind == "revisit") == action.affirmative
    keep = action.affirmative == (action.operation == "keep")
    return keep == (kind == "keep")


def required_fields(kind, fields):
    if not opposite_direction(kind, *(fields.get(name, "") for name in FIELDS)):
        return set()
    return {name for name in FIELDS if any(advice(fields.get(name, "")))} | {"direction"}


def review_valid(review, identity, kind, fields, evidence):
    if kind not in {"keep", "revisit"}:
        return False
    primary = position(review.primary, identity, evidence)
    if primary is None:
        return False
    by_name = {field.field: field for field in review.fields}
    if len(by_name) != len(review.fields) or not required_fields(kind, fields) <= by_name.keys():
        return False
    principal = False
    commitments = []
    for name, field in by_name.items():
        if "".join(segment.text for segment in field.segments) != fields.get(name):
            return False
        for segment in field.segments:
            action = segment.action
            if action is None:
                # A suspicious expression cannot disappear in an uncovered
                # "other" segment merely because another action was confirmed.
                if opposite_direction(kind, segment.text):
                    return False
                continue
            target = position(action.target, identity, evidence)
            spot = locate(segment.text, action.statement)
            if target is None or spot is None:
                return False
            verb = locate(action.statement, action.operation_text)
            if verb is None:
                return False
            if action.polarity_text is not None:
                polarity = locate(action.statement, action.polarity_text)
                if polarity is None or not (
                    polarity + len(action.polarity_text) <= verb
                    or verb + len(action.operation_text) <= polarity
                ):
                    return False
            elif not action.affirmative:
                return False
            # The proof covers this exact action, not any second directive
            # incidentally included in a longer segment.
            if opposite_direction(kind, segment.text[:spot], segment.text[spot + len(action.statement):]):
                return False
            same = overlap(primary, target)
            if action.role == "quotation":
                # Actual manuscript quotation, not self-labeled editorial
                # speech. The statement must occur in this bound anchor.
                if action.statement not in action.target.quote or action.context is not None:
                    return False
                continue
            if action.role in {"conditional", "hypothesis"}:
                context = action.context
                other = locate(segment.text, context) if context else None
                if other is None or not (
                    other + len(context) <= spot or spot + len(action.statement) <= other
                ):
                    return False
                if action.role == "hypothesis":
                    continue
            elif action.context is not None:
                return False
            # Keep/remove are mutually exclusive on overlapping real target
            # spans; review is not a promise to remove or to keep.
            if action.operation != "review":
                keep = action.affirmative == (action.operation == "keep")
                if any(overlap(target, previous) and keep != previous_keep
                       for previous, previous_keep in commitments):
                    return False
                commitments.append((target, keep))
            if same and not compatible(kind, action):
                return False
            if same and compatible(kind, action) and name in {"direction", "judgment"}:
                principal = True
    return principal


def build_proof(finding, review):
    values = finding.model_dump(mode="json")
    evidence = values["evidence"]
    if not review_valid(review, finding.id, finding.kind, values, evidence):
        return None
    return {
        "version": 2,
        "id": finding.id,
        "kind": finding.kind,
        "field_hashes": {name: digest(values[name]) for name in FIELDS},
        # Structural identity survives PostgreSQL JSONB key reordering;
        # raw independent response hashes remain byte-exact elsewhere.
        "evidence_hashes": [digest(canonical_json(item)) for item in evidence],
        "review": review.model_dump(mode="json"),
    }


def verified_proof(finding):
    proof = finding.get("direction_proof")
    if not isinstance(proof, dict):
        return False
    try:
        if (
            type(proof["version"]) is not int or proof["version"] != 2 or proof["id"] != finding["id"]
            or proof["kind"] != finding["kind"]
            or proof["field_hashes"] != {name: digest(finding[name]) for name in FIELDS}
            or not 1 <= len(proof["evidence_hashes"]) <= len(finding["evidence"])
        ):
            return False
        evidence = finding["evidence"][:len(proof["evidence_hashes"])]
        if [digest(canonical_json(item)) for item in evidence] != proof["evidence_hashes"]:
            return False
        return review_valid(
            DirectionReview.model_validate(proof["review"]),
            finding["id"], finding["kind"], finding, evidence,
        )
    except (KeyError, TypeError, ValueError, ValidationError):
        return False


def original_direction_conflict(finding):
    if not opposite_direction(finding["kind"], *(finding.get(name, "") for name in FIELDS)):
        return False
    return not verified_proof(finding)


def independent_text_conflict(finding, reason):
    """Only an exact already checked candidate field can reuse its proof."""
    return opposite_direction(finding["kind"], reason) and not (
        verified_proof(finding)
        and any(finding.get(row["field"]) == reason for row in finding["direction_proof"]["review"]["fields"])
    )
