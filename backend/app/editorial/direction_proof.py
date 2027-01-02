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
from .intent import (
    ACTION,
    BOUNDARY,
    MAIN_CLAUSE,
    OPERATOR,
    STANCE,
    advice,
    compact,
    operators,
    opposite_direction,
)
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


def operator_cue(text):
    """Only a complete pre-existing grammatical operator chain is evidence.

    Splitting arbitrary words or merely calling a span "negative" proves
    nothing. The same existing grammatical operators are used everywhere;
    no new language vocabulary or response-specific exception.
    """
    actual = compact(text)
    rest, affirmative = operators(actual)
    if not actual or rest:
        return None
    parts = []
    while actual:
        matched = OPERATOR.search(actual)
        if matched is None:
            return None
        parts.append(matched.group())
        actual = actual[:matched.start()]
    return affirmative, parts


def one_action(action, segment):
    """Require one exact action with a directly checkable polarity scope.

    Existing grammar supplies necessary corroboration, not a full semantic
    oracle. When grammar cannot bind the operation/cue, leave the direction
    held; the independent Check's target, role and complete field evidence
    remain necessary. In particular, one statement cannot hide another
    direction, and a polarity claim cannot be established by an unrelated word.
    """
    spot = locate(segment, action.statement)
    verb = locate(action.statement, action.operation_text)
    if spot is None or verb is None:
        return False
    text = compact(action.statement)
    operation = compact(action.operation_text)
    matches = list(ACTION.finditer(text))
    offset = len(compact(action.statement[:verb]))
    if (
        len(matches) != 1
        or matches[0].span() != (offset, offset + len(operation))
        or matches[0].group() != operation
        or matches[0].lastgroup != action.operation
        or any(mark.end() < len(text) for mark in BOUNDARY.finditer(text))
    ):
        return False

    # Don't allow a second recommendation to sit outside the selected
    # statement in the same segment, even one in the labeled direction.
    if any(advice(segment[:spot])) or any(advice(segment[spot + len(action.statement):])):
        return False

    readings = list(advice(action.statement))
    # A non-operative role cannot hide a positively identified actual
    # recommendation in the complete original segment. Quoted literal
    # words and genuine hypothetical contexts are already excluded by the
    # existing grammar; an ambiguous role remains held.
    if action.role in {"hypothesis", "quotation"} and any(advice(segment)):
        return False
    if action.role in {"advice", "conditional"} and (
        len(readings) != 1 or readings[0].action != action.operation
    ):
        return False
    if action.affirmative and any(not item.affirmative for item in readings):
        return False

    if action.polarity_text is None:
        return action.affirmative

    polarity = locate(action.statement, action.polarity_text)
    cue = operator_cue(action.polarity_text)
    if polarity is None or cue is None or cue[0] != action.affirmative:
        return False
    polarity_end = polarity + len(action.polarity_text)
    verb_end = verb + len(action.operation_text)
    if polarity_end <= verb:
        bridge = compact(action.statement[polarity_end:verb])
    elif verb_end <= polarity:
        bridge = compact(action.statement[verb_end:polarity])
        # For a postposed operator, the actual target must already appear
        # before it. A bare negator in a post-verbal object is not a
        # complete stance about the preceding action.
        if (
            action.target.quote not in action.statement[:polarity]
            or (len(cue[1]) == 1 and not cue[0] and len(cue[1][0]) == 1)
        ):
            return False
    else:
        return False
    # No other clause, stance, operation or negating operator separates cue
    # and action. If there is another grammatical operator, its scope is
    # unresolved rather than guessed from a model boolean.
    return not (
        BOUNDARY.search(bridge) or MAIN_CLAUSE.search(bridge)
        or STANCE.search(bridge) or ACTION.search(bridge)
        or not operators(bridge)[1]
    )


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
                if any(advice(segment.text)):
                    return False
                continue
            target = position(action.target, identity, evidence)
            spot = locate(segment.text, action.statement)
            if target is None or spot is None or not one_action(action, segment.text):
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
        "version": 3,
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
            type(proof["version"]) is not int or proof["version"] != 3 or proof["id"] != finding["id"]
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
