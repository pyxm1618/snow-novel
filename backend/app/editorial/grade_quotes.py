"""Structural coverage for the exact quotation-shaped segments of a score reason.

The service, rather than a reviewer, determines the occupied positions.
Only source-bound quotation proofs authorize manuscript wording. Editorial
non-source material uses a separate authored slot, rendered by the service
as a standalone explicitly non-manuscript note. It cannot relabel a free
quoted source assertion. This is a format/admission rule, not a natural
language truth classifier.
"""

from dataclasses import dataclass
from typing import Literal
from unicodedata import category

from pydantic import Field, ValidationError, field_validator, model_validator

from .author_prose import PASSAGE
from .contracts import Contract, Text
from .intent import QUOTED

MENTION_LABELS = {
    "term": "编辑术语",
    "title": "编辑指称的题名",
    "example": "编辑例示",
}
MentionKind = Literal["term", "title", "example"]
SLOT_OPEN = "[[EDITOR:"
SLOT_CLOSE = "]]"
POINTS_SLOT = "[[POINTS]]"
MAX_POINTS = 6
MAX_REASON = 280
NOTE_OPEN = "⟦"
NOTE_CLOSE = "⟧"
QUOTE_MARKS = frozenset('“”「」『』‘’"')
MAX_MENTIONS = 14
MAX_ATOM = 80
MAX_ALIASES = 6
ALIAS_OPEN = "（同义称谓："
ALIAS_SEPARATOR = "、"
ALIAS_CLOSE = "）"


class EditorialMention(Contract):
    slot: int = Field(strict=True, ge=0, lt=MAX_MENTIONS)
    kind: MentionKind
    text: Text
    aliases: list[Text] = Field(default_factory=list, strict=True, max_length=MAX_ALIASES)


class EditorialSpanProof(Contract):
    start: int = Field(strict=True, ge=0)
    kind: MentionKind
    text: Text


class GradeEditorialRoles(Contract):
    # Malformed optional role data withholds only that grade; do not let a
    # defective entry erase the other independently submitted standards.
    editorial_mentions: list[EditorialMention] | None = Field(
        default_factory=list, max_length=MAX_MENTIONS
    )

    reason_points: list[Text] | None = Field(default_factory=list, max_length=MAX_POINTS)

    @model_validator(mode="before")
    @classmethod
    def accepted_points_structure(cls, value):
        # The raw response stays in the private receipt. Invalid optional
        # point data is represented locally rather than dropping Grading.
        if not isinstance(value, dict) or "reason_points" not in value:
            return value
        points = value["reason_points"]
        if (
            not isinstance(points, list)
            or len(points) > MAX_POINTS
            or any(
                not isinstance(point, str)
                or not 0 < len(point.strip()) <= MAX_REASON
                or "\x00" in point
                for point in points
            )
        ):
            return {**value, "reason_points": None}
        return value

    @field_validator("editorial_mentions", mode="before")
    @classmethod
    def accepted_role_structure(cls, value):
        if not isinstance(value, list) or len(value) > MAX_MENTIONS:
            return None
        try:
            return [EditorialMention.model_validate(row) for row in value]
        except ValidationError:
            return None


@dataclass(frozen=True)
class ReasonSpan:
    start: int
    end: int
    text: str
    kind: MentionKind | None = None  # None is a quotation-shaped source claim, not proof.


@dataclass(frozen=True)
class GradeReason:
    text: str
    safety_text: str


def _lines(text):
    start = 0
    for raw in text.splitlines(keepends=True):
        line = raw.rstrip("\r\n")
        yield start, line, raw[len(line) :]
        start += len(raw)


def _outside_quotes(text):
    """Mask only complete existing quote spans, preserving all offsets."""
    chars = list(text)
    for m in QUOTED.finditer(text):
        chars[m.start() : m.end()] = [" "] * (m.end() - m.start())
    return "".join(chars)


def note_text(kind, text):
    return f"{NOTE_OPEN}{MENTION_LABELS[kind]}（非原文引语）：{text}{NOTE_CLOSE}"


def _valid_atom(kind, text):
    """A lexical value, not another free reason/quotation field.

    Accept language-independent letters, marks, numbers and word joiners;
    a title may have one whole-title mark pair. This grammar does not
    assert what an arbitrary unpunctuated phrase means. It disallows
    supplying any nested quote, attribution syntax or free sentence
    punctuation, while aliases are conveyed as separate typed values.
    """
    if kind == "title" and text.startswith("《") and text.endswith("》"):
        text = text[1:-1]
    if not 0 < len(text) <= MAX_ATOM or text != text.strip():
        return False
    if not any(category(c)[0] in "LN" for c in text):
        return False
    return all(category(c)[0] in "LMN" or c in " 　-‐‑·" for c in text)


def _mention_body(kind, text, aliases):
    if not all(_valid_atom(kind, value) for value in [text, *aliases]):
        return None
    if len(aliases) > MAX_ALIASES or len({text, *aliases}) != 1 + len(aliases):
        return None
    return text + (ALIAS_OPEN + ALIAS_SEPARATOR.join(aliases) + ALIAS_CLOSE if aliases else "")


def _valid_note_body(kind, body):
    # A displayed note is canonical server syntax. Independently validate
    # every value and the entire generated boundary when replaying it.
    first, sep, rest = body.partition(ALIAS_OPEN)
    if sep:
        if not rest.endswith(ALIAS_CLOSE):
            return False
        aliases = rest[: -len(ALIAS_CLOSE)].split(ALIAS_SEPARATOR)
    else:
        aliases = []
    return _mention_body(kind, first, aliases) == body


def _expand_points(raw, points):
    """Render a list as ordinary visible commentary, never a masked role.

    No caller-provided heading or punctuation is converted into a list.
    The marker must be the whole first line, optionally followed only by
    existing lexical notes. Each point stays intact, including quotations
    or source assertions: the identical full reason guards and audit see
    every character. A closed point cannot consume another as an open
    attribution. This is layout, not a semantic exemption.
    """
    if points is None:
        return None
    if not points:
        return None if POINTS_SLOT in _outside_quotes(raw) else raw
    lines = raw.splitlines()
    if not lines or lines[0] != POINTS_SLOT or not 1 <= len(points) <= MAX_POINTS:
        return None
    if any(not line.startswith(SLOT_OPEN) or not line.endswith(SLOT_CLOSE) for line in lines[1:]):
        return None
    for point in points:
        if (
            not point
            or point != point.strip()
            or point.splitlines() != [point]
            or point[-1] not in "。.!！?？"
            or reason_spans(point) is None
            or any(
                mark in _outside_quotes(point)
                for mark in (POINTS_SLOT, SLOT_OPEN, NOTE_OPEN, NOTE_CLOSE)
            )
        ):
            return None
    listing = "\n".join("• " + point for point in points)
    if len(listing) > MAX_REASON:
        return None
    return "\n".join([listing, *lines[1:]])


def prepare_grade_reason(raw, mentions, points=()):
    """Consume only independently addressable standalone editorial slots.

    Raw quote-shaped strings are never converted to editorial notes just
    because a model labels them that way. The source-quotation proof must
    still cover them. Reserved note syntax can only be emitted here.
    """
    raw = _expand_points(raw, points)
    if raw is None or mentions is None:
        return None
    declared = {m.slot: m for m in mentions}
    bodies = {m.slot: _mention_body(m.kind, m.text, m.aliases) for m in mentions}
    if len(declared) != len(mentions) or any(body is None for body in bodies.values()):
        return None
    outside = _outside_quotes(raw)
    used = set()
    public, safety = [], []
    for start, line, ending in _lines(raw):
        plain = outside[start : start + len(line)]
        if NOTE_OPEN in plain or NOTE_CLOSE in plain:
            return None
        if SLOT_OPEN not in plain:
            public.append(line + ending)
            safety.append(line + ending)
            continue
        if line != plain or not (line.startswith(SLOT_OPEN) and line.endswith(SLOT_CLOSE)):
            return None
        slot_text = line[len(SLOT_OPEN) : -len(SLOT_CLOSE)]
        slot = next((i for i in declared if str(i) == slot_text), None)
        if slot is None or slot in used:
            return None
        role = declared[slot]
        used.add(slot)
        public.append(note_text(role.kind, bodies[slot]) + ending)
        # An editorial slot must not launder author-replacement prose or
        # unsupported platform metrics through a different display delimiter.
        safety.append(" ".join("“" + value + "”" for value in [role.text, *role.aliases]) + ending)
    if used != declared.keys():
        return None
    text = "".join(public)
    if reason_spans(text) is None:
        return None
    return GradeReason(text, "".join(safety))


def reason_spans(reason):
    """Locate every actual source-shaped occurrence and separate editor note.

    Reuse the existing quotation/bare-passage form grammar. No attribution
    words are searched. An ambiguous delimiter/shape must be bound or held,
    not silently treated as verified original text.
    """
    outside = _outside_quotes(reason)
    masked = list(reason)
    notes = []
    for start, line, _ in _lines(reason):
        plain = outside[start : start + len(line)]
        if SLOT_OPEN in plain or POINTS_SLOT in plain:
            return None
        if NOTE_OPEN not in plain and NOTE_CLOSE not in plain:
            continue
        if not (line.startswith(NOTE_OPEN) and line.endswith(NOTE_CLOSE)):
            return None
        # Only a canonical service-rendered lexical note can be masked.
        # Every atom and optional alias must satisfy the same grammar.
        role = next(
            (kind for kind in MENTION_LABELS if line.startswith(note_text(kind, "")[:-1])), None
        )
        if role is None:
            return None
        prefix = note_text(role, "")[:-1]
        body = line[len(prefix) : -1]
        if not _valid_note_body(role, body):
            return None
        notes.append(ReasonSpan(start, start + len(line), body, role))
        masked[start : start + len(line)] = [" "] * len(line)
    if notes:
        # A non-source note is an independent suffix, never the complement
        # of an open attribution/clause or the lead-in to further free
        # prose. This boundary is identical for every language/role.
        prefix = reason[: notes[0].start].rstrip()
        if not prefix or prefix[-1] not in "。.!！":
            return None
        position = notes[0].start
        for note in notes:
            if reason[position : note.start].strip():
                return None
            position = note.end
        if reason[position:].strip():
            return None
    shaped = "".join(masked)
    # Unclosed quotation punctuation is an unresolved structure, not a
    # way to turn an unverified manuscript claim into ordinary prose.
    if any(c in QUOTE_MARKS for c in _outside_quotes(shaped)):
        return None
    quotes = []
    for m in PASSAGE.finditer(shaped):
        body = m.group("bare") if m.group("bare") is not None else m[0][1:-1]
        if not body or not body.strip():
            return None
        quotes.append(ReasonSpan(m.start(), m.end(), body))
    return sorted([*quotes, *notes], key=lambda v: v.start)
