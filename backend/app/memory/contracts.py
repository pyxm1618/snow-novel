"""Author input. Require explicit scope and reject unrecognized patch fields."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from app.schemas import Input, Notes, Operation, Title

Index = Annotated[int, Field(strict=True, ge=0, le=2_147_483_647)]
Question = Annotated[str, Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")]
EventKind = Literal[
    "mention", "advance", "pause", "action", "information", "consequence", "cross", "payoff"
]


class Edit(Operation):
    revision: Index
    base_version: Index


class Consent(Edit):
    enabled: StrictBool


class Search(Input):
    q: Question
    first: UUID | None = Field(None, alias="from")
    through: UUID | None = None
    paragraph_id: UUID | None = None
    offset: Index | None = None
    person_id: UUID | None = None
    story_order: Index | None = None
    page: int = Field(default=1, strict=True, ge=1, le=1_000_000)


class Ask(Edit):
    question: Question
    through: UUID | None = None
    paragraph_id: UUID | None = None
    offset: Index | None = None
    person_id: UUID | None = None
    story_order: Index | None = None
    allow_model: StrictBool = False
    allow_pro: StrictBool = False
    max_tokens: int = Field(default=200_000, strict=True, gt=0, le=10**10)


class Quote(Input):
    chapter_id: UUID
    version: Index
    paragraph_id: UUID
    start: Index
    end: Index
    quote: str = Field(min_length=1, max_length=200_000)
    context: Notes = ""

    @model_validator(mode="after")
    def matches(self):
        if self.end - self.start != len(self.quote) or not self.quote.strip():
            raise ValueError("引文长度与段内范围不符")
        return self


class Patch(Edit):
    kind: Literal[
        "person",
        "relation",
        "knowledge",
        "world",
        "goals",
        "alerts",
        "events",
        "hook",
        "thread",
        "thread_event",
    ]
    action: Literal[
        "edit",
        "create",
        "merge",
        "split",
        "follow",
        "open",
        "restore",
        "defer",
        "partial",
        "paid",
        "dismiss",
    ]
    id: UUID | None = None
    title: Title | None = None
    name: Title | None = None
    aliases: list[Title] | None = Field(None, max_length=256)
    summary: Notes | None = None
    followed: StrictBool | None = None
    faction: Notes | None = None
    visibility: Notes | None = None
    motive: Notes | None = None
    cost: Notes | None = None
    label: Title | None = None
    source: UUID | None = None
    target: UUID | None = None
    category: Title | None = None
    story_order: Index | None = None
    state: Notes | None = None
    # Old receipt fingerprints include every default in model_dump().
    keep_state: StrictBool = Field(default=False, exclude_if=lambda value: not value)
    story_time: Notes | None = None
    channel: Notes | None = None
    chapter_id: UUID | None = None
    person_id: UUID | None = None
    thread_id: UUID | None = None
    planned_chapter_id: UUID | None = None
    deadline: Notes | None = None
    remind_on: date | None = None
    evidence: list[Quote] | None = Field(None, max_length=500)
    ids: list[UUID] | None = Field(None, min_length=1, max_length=500)
    event_ids: list[UUID] | None = Field(None, min_length=1, max_length=1000)
    goal: Notes | None = None
    event_kind: EventKind | None = None
