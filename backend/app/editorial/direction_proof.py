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
    CONDITION,
    CURRENT,
    MAIN_CLAUSE,
    OPERATOR,
    QUOTED,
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


def source_literal(anchor, identity, evidence):
    ids = [evidence_id(identity, i) for i in range(len(evidence))]
    if anchor.evidence_id not in ids:
        return None
    quote = evidence[ids.index(anchor.evidence_id)]["quote"]
    start = locate(quote, anchor.quote, anchor.start)
    if start is None:
        return None
    return compact(quote), len(compact(quote[:start]))


def exact_argument_overlap(argument, literal, source, source_start):
    # Maximum *actual* shared span, at the declared unique occurrence.
    # No inferred synonym or invented object. A non-terminal span can
    # name a nominalized manuscript action (its editorial description is
    # not itself manuscript text), but cannot displace another literal
    # object at the end of the argument or any competing equal overlap.
    start = locate(argument, literal)
    size = len(literal)
    if start is None or not size or source[source_start:source_start + size] != literal:
        return False
    if start and source_start and argument[start - 1] == source[source_start - 1]:
        return False
    end, source_end = start + size, source_start + size
    if end < len(argument) and source_end < len(source) and argument[end] == source[source_end]:
        return False
    if end == len(argument):
        return True
    if argument[-1] in source:
        return False
    for i in range(len(argument) - size + 1):
        fragment = argument[i:i + size]
        j = source.find(fragment)
        if j < 0:
            continue
        if (i, j) != (start, source_start) or source.find(fragment, j + 1) >= 0:
            return False
    return True


def literal_argument(action, reading, source):
    """Corroborate the identified manuscript object in the *actual action*.

    A real E quotation is not enough: the action must literally identify
    that object at the actual argument position. Where the established
    grammar does not resolve an argument, only the unique directly attached
    original object span is admissible; unresolved reference stays held.
    """
    text = action.statement
    anchor = action.target.quote
    obj = locate(text, anchor)
    verb = locate(text, action.operation_text)
    if obj is None or verb is None:
        return None
    end, verb_end = obj + len(anchor), verb + len(action.operation_text)
    if not (end <= verb or verb_end <= obj):
        return None
    polarity = locate(text, action.polarity_text) if action.polarity_text else None
    if polarity is not None and not (
        end <= polarity or polarity + len(action.polarity_text) <= obj
    ):
        return None

    referent, actual = compact(reading.target), compact(anchor)
    if not actual:
        return None
    # A known argument must corroborate the exact source literal at its
    # actual object position. The complete argument remains authoritative
    # below, never a narrowed substitute invented by the anchor.
    if referent and exact_argument_overlap(referent, actual, *source):
        return referent
    # The established grammar can return a postposed polarity predicate as
    # an apparent argument. That is not an object. Only the independently
    # validated cue and a directly attached, unique literal object can
    # resolve this case; do not guess what a different argument means.
    if referent and not (
        not action.affirmative and polarity is not None and verb_end <= polarity
        and compact(action.polarity_text) in referent and end <= polarity
    ):
        return None
    if end <= verb:
        bridge = compact(text[end:verb])
        rest, _ = operators(bridge)
        return actual if not rest or STANCE.fullmatch(rest) else None
    # A post-verbal object with no resolved argument must be attached to
    # the verb, not buried inside another phrase or subsequent clause.
    before = compact(text[verb_end:obj])
    if before and not CURRENT.fullmatch(before):
        return None
    after = compact(text[end:polarity] if polarity is not None and end <= polarity else text[end:])
    if after and not BOUNDARY.fullmatch(after):
        return None
    return actual


def unique_ordered_indices(tokens, required):
    """Independent ordered span alignment, or no proof if it is ambiguous.

    Earliest/latest monotone matches bound *every* possible occurrence
    assignment. If they disagree, the existing whole-field grammar does
    not uniquely identify the actual operative token spans. A model's
    arbitrary segmentation cannot choose between the possibilities.
    """
    def choose(sequence, wanted):
        found = []
        cursor = 0
        for item in wanted:
            while cursor < len(sequence) and sequence[cursor] != item:
                cursor += 1
            if cursor == len(sequence):
                return None
            found.append(cursor)
            cursor += 1
        return found

    first = choose(tokens, required)
    reverse = choose(tokens[::-1], required[::-1])
    if first is None or reverse is None:
        return None
    last = [len(tokens) - 1 - i for i in reversed(reverse)]
    return first if first == last else None


def fixed_ranges(text, boundary, begin, end):
    """Normalized original ranges; never infer a boundary from a Check row."""
    start = begin
    for mark in boundary.finditer(text, begin, end):
        if start < mark.start():
            yield start, mark.start(), mark.end()
        start = mark.end()
    if start < end:
        yield start, end, end


def immutable_scopes(text, actions):
    """Original operation scopes with no model-chosen cut points.

    Keep a whole original sentence if it identifies a single operative
    action. Use the established main-clause boundary only for an explicit
    condition (whose original prefix is also required) or independently
    separable actions with exactly one operative verb in every clause.
    Ambiguous/incomplete scope cannot authorize an override. Mask quoted
    delimiters at equal length so they cannot change the actual coordinates.

    Returns the required statement start/core end/optional separator end
    and the complete original conditional prefix, if any, for each verb.
    """
    masked = QUOTED.sub(lambda m: " " * len(m[0]), text)
    scopes = {}
    for start, end, tail in fixed_ranges(masked, BOUNDARY, 0, len(masked)):
        verbs = [span for span in actions if start <= span[0] and span[1] <= end]
        if not verbs:
            continue
        if CONDITION.match(text[start:end]):
            main = MAIN_CLAUSE.search(masked, start, end)
            if len(verbs) != 1 or main is None or not main.end() <= verbs[0][0]:
                return None
            scopes[verbs[0]] = (main.end(), end, tail, (start, main.end()))
            continue
        if len(verbs) == 1:
            scopes[verbs[0]] = (start, end, tail, None)
            continue
        # Distinct real actions remain possible in a compound sentence.
        # No unassigned clause or arbitrary cut can supply/remove context.
        for lo, hi, sep in fixed_ranges(masked, MAIN_CLAUSE, start, end):
            contained = [span for span in verbs if lo <= span[0] and span[1] <= hi]
            if len(contained) != 1:
                return None
            scopes[contained[0]] = (lo, hi, tail if hi == end else sep, None)
    return scopes if set(scopes) == set(actions) else None


def whole_field_inventory(text, segments, identity, evidence):
    """Use the immutable entire field, not a model's chosen cut boundaries.

    All recognized operative recommendations must have one ordered exact
    declared action in that same field. Locate verb spans in the full text;
    a subsegment cannot turn an action into a noun, hide it in null rows,
    or move it to a different occurrence. Both whole-field and isolated
    action argument analyses must corroborate the actual source object.
    """
    if "".join(segment.text for segment in segments) != text:
        return None
    full = compact(text)
    tokens = list(ACTION.finditer(full))
    spans = {(m.start(), m.end(), m.lastgroup) for m in tokens}
    offset, used, active, declared = 0, set(), [], {}
    for i, segment in enumerate(segments):
        action = segment.action
        if action is not None:
            spot = locate(segment.text, action.statement)
            verb = locate(action.statement, action.operation_text)
            if spot is None or verb is None or not one_action(action, segment.text):
                return None
            begin = len(compact(text[:offset + spot + verb]))
            length = len(compact(action.operation_text))
            span = (begin, begin + length, action.operation)
            if span not in spans or span in used:
                return None
            used.add(span)
            if action.role in {"advice", "conditional"}:
                source = source_literal(action.target, identity, evidence)
                if source is None:
                    return None
                local = literal_argument(action, next(advice(action.statement)), source)
                if local is None:
                    return None
                active.append((i, action, local, span, source))
                begin, end = (
                    len(compact(text[:offset + spot])),
                    len(compact(text[:offset + spot + len(action.statement)])),
                )
                context = locate(segment.text, action.context) if action.context is not None else None
                declared[span] = (
                    begin, end,
                    None if context is None else (
                        len(compact(text[:offset + context])),
                        len(compact(text[:offset + context + len(action.context)])),
                    ),
                )
        elif any(advice(segment.text)):
            return None
        offset += len(segment.text)
    entire = list(advice(text))
    indices = unique_ordered_indices(
        [token.lastgroup for token in tokens], [reading.action for reading in entire]
    )
    if indices is None or [
        (tokens[i].start(), tokens[i].end(), tokens[i].lastgroup) for i in indices
    ] != [span for _, _, _, span, _ in active]:
        return None
    scopes = immutable_scopes(full, [span for _, _, _, span, _ in active])
    if scopes is None:
        return None
    objects = {}
    for (i, action, local, span, source), reading in zip(active, entire, strict=True):
        start, end, tail, prefix = scopes[span]
        a, b, context = declared[span]
        if (
            a != start or b not in {end, tail} or context != prefix
            or (prefix is not None) != (action.role == "conditional")
            # A definite negative in the original field cannot be erased
            # by a local affirmative label. Conversely a complete original
            # scope with a corroborated explicit negative operator may
            # resolve the older grammar's incomplete negative reading.
            or (not reading.affirmative and action.affirmative)
        ):
            return None
        actual = literal_argument(action, reading, source)
        if actual is None:
            return None
        objects[i] = {local, actual, compact(action.target.quote)}
    return objects


def same_object(a, a_names, b, b_names):
    # An exact repeated/contained actual object reference cannot be made
    # independent merely by choosing another position in the manuscript.
    # If the scope is ambiguous, retain the hold rather than infer distinction.
    return overlap(a, b) or any(
        first in second or second in first for first in a_names for second in b_names
    )


def required_fields(fields):
    return {name for name in FIELDS if any(advice(fields.get(name, "")))} | {"direction"}


def review_valid(review, identity, kind, fields, evidence):
    if kind not in {"keep", "revisit"}:
        return False
    primary = position(review.primary, identity, evidence)
    if primary is None or not compact(review.primary.quote):
        return False
    by_name = {field.field: field for field in review.fields}
    if len(by_name) != len(review.fields) or not required_fields(fields) <= by_name.keys():
        return False
    principal = False
    commitments = []
    primary_names = {compact(review.primary.quote)}
    for name, field in by_name.items():
        objects = whole_field_inventory(fields[name], field.segments, identity, evidence)
        if objects is None:
            return False
        for i, segment in enumerate(field.segments):
            action = segment.action
            if action is None:
                continue
            target = position(action.target, identity, evidence)
            spot = locate(segment.text, action.statement)
            if target is None or spot is None:
                return False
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
            names = objects[i]
            same = same_object(primary, primary_names, target, names)
            # Keep/remove are mutually exclusive for the same actual
            # object, not just the same selected source coordinates.
            if action.operation != "review":
                keep = action.affirmative == (action.operation == "keep")
                if any(same_object(target, names, previous, previous_names) and keep != previous_keep
                       for previous, previous_names, previous_keep in commitments):
                    return False
                commitments.append((target, names, keep))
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
        "version": 5,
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
            type(proof["version"]) is not int or proof["version"] != 5 or proof["id"] != finding["id"]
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
