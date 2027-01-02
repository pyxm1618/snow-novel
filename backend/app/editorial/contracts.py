"""Public review boundary. Positions are half-open Unicode codepoint indices."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from app.schemas import Standard, StandardName, StandardPerson

Text = Annotated[str, StringConstraints(min_length=1, max_length=2000, strip_whitespace=True)]
Index = Annotated[int, Field(strict=True, ge=0)]
Version = Annotated[int, Field(strict=True, ge=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def legal_characters(cls, value):
        if isinstance(value, dict):
            for field in value.values():
                for item in field if isinstance(field, list) else [field]:
                    if isinstance(item, str) and "\x00" in item:
                        raise ValueError("内容含无效字符")
        return value


class Position(Contract):
    paragraph_id: UUID
    offset: Index


class Evidence(Contract):
    chapter_id: UUID | None
    version: Index
    paragraph_id: str = Field(min_length=1, max_length=64)
    start: Index
    end: Index
    quote: str = Field(min_length=1, max_length=1200)
    context: str = Field(default="", max_length=3000)

    @model_validator(mode="after")
    def valid_span(self):
        if self.end - self.start != len(self.quote) or not self.quote.strip():
            raise ValueError("引文与段内码点范围不符")
        return self


class Grant(Contract):
    operation_id: UUID
    allow_model: StrictBool = False
    allow_pro: StrictBool = False
    max_tokens: int = Field(default=200000, strict=True, gt=0, le=10**10)


ScopeName = Literal[
    "chapter",
    "selection",
    "volume",
    "book",
    "range",
    "character",
    "storyline",
    "outline",
]


class IntentChoice(Contract):
    effect: str | None = Field(default=None, max_length=4000)
    check: str | None = Field(default=None, max_length=4000)


class StandardOptions(Contract):
    profile_version: Index
    person: StandardPerson | None = None
    intent: IntentChoice | None = None
    edits: list[Standard] = Field(default_factory=list, max_length=24)
    removals: list[StandardName] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def distinct_edits(self):
        names = [c.dimension for c in self.edits] + self.removals
        if len(names) != len(set(names)):
            raise ValueError("同一标准不能重复编辑或同时移除")
        return self


class StandardPreview(Contract):
    scope: ScopeName
    mode: Literal["full", "focused"]
    subject: str = Field(default="", max_length=120)
    goal: str | None = Field(default=None, max_length=4000)
    chapter_type: str = Field(default="", max_length=200)
    criteria: list[Text] | None = Field(default=None, max_length=24)
    standard_options: StandardOptions
    revision: Index
    memory_version: Index


class ReviewRequest(Grant):
    scope: ScopeName
    mode: Literal["full", "focused", "reader"] = "full"
    context: Literal["target", "prefix", "book"] = "prefix"
    reader_profile: Literal["general", "plot", "emotion", "mystery"] = "general"
    revision: Index | None = None
    memory_version: Index | None = None
    chapter_id: UUID | None = None
    version: Version | None = None
    volume_id: UUID | None = None
    end_chapter_id: UUID | None = None
    subject: str = Field(default="", max_length=120)
    start: Position | None = None
    end: Position | None = None
    chapter_type: str = Field(default="", max_length=200)
    goal: str = Field(default="", max_length=4000)
    criteria: list[Text] = Field(default_factory=list, max_length=24)
    standard_options: StandardOptions | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def check_scope(self):
        if self.scope in {"chapter", "selection", "range"} and (
            self.chapter_id is None or self.version is None
        ):
            raise ValueError("请指定已保存的首章与版本")
        if self.scope == "range" and not self.end_chapter_id:
            raise ValueError("缺少区间末章")
        if self.scope == "selection" and not (self.start and self.end):
            raise ValueError("选段须有两个端点")
        if self.start and self.scope != "selection":
            raise ValueError("仅选段可指定起点")
        if self.end and self.scope not in {"chapter", "selection"}:
            raise ValueError("截止点仅适用于章节或选段")
        if self.scope == "volume" and not self.volume_id:
            raise ValueError("请指定卷")
        if self.scope in {"character", "storyline"} and not self.subject.strip():
            raise ValueError("请指定人物或故事线")
        if self.mode == "reader" and (
            self.scope not in {"chapter", "selection"}
            or self.context == "book"
            or self.standard_options
        ):
            raise ValueError("模拟读者只可读至指定的章、选段末尾")
        if self.mode == "focused" and "criteria" in self.model_fields_set and not self.criteria:
            raise ValueError("专项审稿须指定标准")
        if len(set(self.criteria)) != len(self.criteria):
            raise ValueError("标准重复")
        return self


class Followup(Grant):
    report_revision: Index
    revision: Index | None = None
    memory_version: Index | None = None


class Verify(Followup):
    target_id: Text


class Feedback(Verify):
    kind: Literal[
        "useful",
        "missing",
        "incorrect",
        "adopt",
        "keep",
        "intentional",
        "defer",
        "reopen",
        "challenge",
        "goal",
        "plan",
        "evidence",
    ]
    message: str = Field(default="", max_length=4000)
    evidence: list[Evidence] = Field(default_factory=list, max_length=20)
    context: Literal["book"] | None = None

    @property
    def needs_review(self):
        return self.kind in {"challenge", "goal", "plan", "evidence"}

    @model_validator(mode="after")
    def valid_request(self):
        if self.needs_review and not self.message.strip():
            raise ValueError("请写明异议、目标或要核对的原文")
        if self.evidence and self.kind != "evidence":
            raise ValueError("仅原文反证可附正文锚点")
        return self


class Rereview(Followup):
    version: Version | None = None


class Cancel(Contract):
    operation_id: UUID
    report_revision: Index


class Summary(BaseModel):
    run_id: UUID
    status: Literal[
        "queued",
        "running",
        "blocked",
        "failed",
        "uncertain",
        "partial",
        "complete",
        "stale",
        "cancelled",
    ]
    kind: Literal["review", "reader", "verify", "challenge", "rereview"]
    scope: str
    mode: str
    chapter_id: UUID | None
    version: int | None
    revision: int
    memory_version: int
    report_revision: int
    parent_id: UUID | None
    created_at: str
    stage: str
    error: str | None


class Coverage(Contract):
    route: str
    total: Index
    completed: Index
    missing: list[str]


class Finding(Contract):
    id: str
    route: str
    kind: Literal["keep", "revisit", "question", "proofread", "conflict", "plan"]
    dimension: str
    judgment: str
    effect: str
    condition: str
    alternative: str
    direction: str
    cost: str
    priority_reason: str
    evidence: list[Evidence]
    counter: list[Evidence]
    checked_support: Evidence | None = Field(default=None, exclude_if=lambda v: v is None)
    direction_proof: dict | None = Field(default=None, exclude_if=lambda v: v is None)
    status: Literal["verified", "pending", "withdrawn", "failed"]
    reason: str


class Assessment(Contract):
    id: str
    route: str
    dimension: str
    score: Annotated[int, Field(strict=True, ge=1, le=10)] | None
    reason: str
    finding_ids: list[str]
    criterion_id: str | None = None


class ScoreChange(Contract):
    id: str
    route: str
    dimension: str
    previous_score: int | None
    new_score: int | None
    previous_reason: str
    new_reason: str
    affected: bool


class EffectiveSettings(Contract):
    version: Version
    profile_version: Index
    goal: str
    goal_source: Literal["book", "override", "cleared", "feedback"]
    criteria: list[str]
    criteria_source: Literal["book", "character", "override", "cleared"]
    standards: list[dict] = Field(default_factory=list)
    changes: list[dict] = Field(default_factory=list)
    criteria_selection: list[str] | None = None
    intent: dict | None = None


class Front(Contract):
    id: str
    judgment: str
    effect: str
    condition: str
    priority_reason: str
    cost: str
    quote: str


class CheckItem(Contract):
    route: str
    item: str
    status: Literal["checked", "insufficient", "inapplicable", "missing"]
    reason: str


class Verdict(Contract):
    score_changes: list[ScoreChange] = Field(default_factory=list)
    previous_ids: list[str] = Field(default_factory=list)
    current_ids: list[str] = Field(default_factory=list)
    parent_revision: Index | None = None
    target_id: str
    decision: Literal["uphold", "modify", "withdraw", "disagree", "unknown"]
    reason: str
    common: str
    difference: str
    independence: str
    previous_score: int | None
    new_score: int | None
    evidence: list[Evidence]


class Simulation(Contract):
    profile: str
    impression: str
    question: str
    comparison: str
    evidence: list[Evidence]


class Edition(BaseModel):
    report_revision: Version
    recorded_at: str
    first_screen: list[str]
    front: list[Front] = Field(default_factory=list)
    findings: list[Finding]
    assessments: list[Assessment]
    verdict: Verdict | None
    gaps: list[str]
    settings: EffectiveSettings | None = None
    feedback: list[dict]
    simulation: Simulation | None = None
    checks: list[CheckItem] = Field(default_factory=list)
    source_run_id: UUID


class Review(Summary):
    parent_revision: Index | None = None
    front: list[Front] = Field(default_factory=list)
    settings: EffectiveSettings | None = None
    checks: list[CheckItem] = Field(default_factory=list)
    verification: Literal["none", "pending", "incomplete", "complete"] = "none"
    request: dict
    coverage: list[Coverage]
    gaps: list[str]
    first_screen: list[str]
    findings: list[Finding]
    assessments: list[Assessment]
    feedback: list[dict]
    changes: list[dict]
    usage: dict
    model: str | None
    verdict: Verdict | None
    simulation: Simulation | None
