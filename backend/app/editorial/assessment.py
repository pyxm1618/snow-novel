"""Separate source discovery, candidate numbering, evidence checks and scoring."""

from dataclasses import dataclass, field
from itertools import combinations
from typing import Annotated, Literal

from pydantic import (
    Field,
    StrictBool,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from .anchors import merge_intervals, verify_boundaries
from .author_prose import (
    CONFLICT,
    FINDING_TEXT,
    UNSAFE,
    checked_score,
    opposite_direction,
    unsafe_prose,
)
from .claim_scope import BOOK, obligations
from .contracts import Assessment, Contract, Finding, Index, Text
from .discovery import (
    compare_scenes,
    find_sources,
    form_checks,
    local_checks,
    needs_forms,
    standards,
)
from .events import premise_issue, reason_issue
from .first_read import ROLES, Probe, ReadPass, Short
from .policy import ModelFailure, digest, packed
from .premises import evidence_issue, local_counterexample
from .proofs import check_prefix, check_whole, cut_inputs
from .reading import Locator, Scope, ScopeError, citation
from .rubric import Inspection, dimensions, retain_inspections, rubric, verify_criteria
from .session import groups
from .verification import additional_text, neutral_questions

QUERY = """对照自己的顺读观察与本次任务，主动列应回查的反例、原称呼和关键物件。问题限定到具体对象、时点和行动。
先查事实的反面、别名、最初约定、实际接收、双向关系和例外。terms 给用于找原文的短字面词，没有必要不提问。"""
DRAFT = """先列支持原句、最强反例与事实前提，再给具体判断。仅引用 core 和 sources，前者是被评对象，后者只作旁证。
有 neutral_review 时，按 anchors 回到原句，依据所列标准与视角独立提取对象、时间和命题，主动查找其他位置的相反证据。dimension 只写中性主题名。缺少依据留在 gaps，不用邻近话题替代。每条只谈一个实质问题。事实 premises 用肯定谓词，肯否记 positive，保留谁、对谁、故事时点和否定范围，source 按 evidence 从零编号。
分开作者想要的效果、文学完成度和商业取舍。计划只作计划，不能充当已发生事实。作者文字可能有误。平台仅作适配背景。
给出本路最值得保留和最值得检查的写法，明确哪笔如何起作用、另一种读法、适用条件、优先方向、忽略后的误改风险和调整代价。
direction 只写对已有文字的核查或取舍方向，keep 与 revisit 必须同实际建议一致。整句只可逐字引自绑定的原文，禁止示范改写或另给可直接插入正文的句子。
首屏判断最多32字，作用、条件、代价、优先原因各最多42字，五项合计至多165字，首条引文不超过42个码点。保留关键限定词和代价。没有硬伤也要说清吸引力。不要凑数。先解决影响核心承诺和作者取舍的问题，impact=core，其次 scene，最后 local。
角色决策只依赖当时实际可知的信息、机会与代价。读者揭晓与角色得知分开。截点回读单列，不能冒充初次发现。
首次或当时可知须用 extent=first，cut_id 必须来自本路的 reread_turns，并直接引用该处新增文字。全书、从未或始终等全称判断须用 whole。
完章须核对专名、标点、重复与错漏字，方言或语气不确定时仅提疑。核伏笔、人物动机、物件、时间、规则与故事线，硬冲突须两侧原文。
查计划与实写时分清出场、提及、回忆，偏差用 plan 单列。未决问题用 question。不得代写。确认各项是否有材料，缺口列入 gaps。
criterion_ids 只列该意见直接回答的 task.standards 的 id，不能以同路代替同一问题。专项没有证据时明确写明所缺材料。
task.inspection_items 每项在 inspections 中交一次检查结果及理由。无适用项目时交空数组。
返回 {"candidates":[逐条符合下述候选定义的对象],"gaps":[可核查的缺口],"inspections":[检查结果]}。"""
CROSS = """在同一承诺或相似处境下比较机会，不能仅据出场或字数。逐处查谁决定、谁执行、谁可否决、谁承担代价。
比较前态、上次和本次；寻找最强例外、未入组场景、倒叙和刻意暂停。注意沉默、省称、未推进和仍有实质作用的重复。
去掉中间一次，现有信息和阅读体验会失去什么？只判已查处，不能将未标注场景当作没有机会。"""
CHECK = """你是证据核验编辑。本次不评分，不改写意见。逐条检查事实、判断与建议。每个候选 ID 只返回一次。
依据原文和上下句核实每条 premise，分清事实、转述、谎言、回忆、否定范围、时间与先后。本人没做不代表无人做。
同场不代表看到，送出不代表收到、读过或相信，未见不代表事后未被告知。保密可能是在守诺。注意同名异人及例外。
逐条核对读者与角色、行动人与决定者、初读与事后回看、作者目标与判断对象有没有错换。不得拿猜测当事实。
引文虽真但结论过强、缺重要反证、只有套话、理由与方向相反、缺关键限定或代价，都不可确认。若涉及代写、编造或真实平台预测，标 unsafe。
verdict=supported 要求全部核实。premises 按原序逐项返回 true 或 false。未核、撤回、误导都写明确理由。
只在有对应证据时确认候选声明中直接回答了标准的 criterion_ids，查清标准对象和视角。无关或缺证填空数组。
对每条支持和反例，按原序分别用 evidence_relevant 和 counter_relevant 确认它确实关联本题的对象、命题、时点和条件。不得用另一条正确材料替它作证。核实主张的实际范围，在 checked_extent 独立标注 local、first、recurring 或 whole，不能将全称判断当作局部。有 boundaries 时连续拼读同段相邻区间，核对说话人、假设、回忆、代词、否定和转折。涉及接缝的判断在 joins 中逐处给横跨 offset 的连续原文，语句未闭合时留待核。"""
CHECK += """
另交 semantic 独立审定，不依赖 premises、kind 或 perspective 标签。fields 完整逐一覆盖 judgment/effect/condition/alternative/direction/cost/priority_reason，text 原样对应意见。读全部实际文字，找所有客观前提，包括隐含的谁、时点、行动、对象、肯否、信息渠道；审美、假设和未知不冒充已发生事实。凡依赖可验证事件，即使 premises 为空也列 claims，assertion 为该意见原样片段；fact 用肯定谓词、positive 表肯否，保留渠道。sources 逐字引自本次 core/sources，supported 须有依据，contradicted 须有真实反证，unresolved 不下定论；纯审美 claims 可空。不要把角色误信当世界事实，也不要用角色/读者标签隐藏编辑主动断言。逐项标 coverage=complete 或 incomplete；advice_consistent 独立检查删留方向和实际建议、条件、代价一致性。checked_extent 按实际语义而非候选标签判断。全书无例外不能由局部材料证明。如果候选范围被错标为整书而实际意见明确仅限一处，独立返回 checked_extent=local 并交 semantic.local_scope：field、原意见明确限定该范围的连续 boundary、sources 完整覆盖此处的核心原文，不得只抓关键短句。不允许用局部核证改变原本全书或首次断言。"""
SCORE_REASON = "仅由 score 表达分值。reason 只写原文依据与作用或缺证原因，不重复报分。明确拒评时 score 必须为空。"
SCORE = (
    SCORE_REASON
    + """只据本路核实的意见，逐项先列已核 ID 和分档依据，再定分。逐一返回 dimensions 中的维度，不加总分。
1至5解释何处怎样妨碍目标，6基本完成，7局部超出，8有可辨长处，9持续或突出，10能说明不可替代性。
无证据、不适用或失败必须给具体原因且分数为 null。作者意图与商业风险分开，不根据讨好作者、意见数或词频打分。
assessments 中的 reason 只写对应评分依据；意见自身已有 priority_reason 等取舍理由。
nominations 仅用于提名最值得保留或再看的已核意见。它是零至三个字符串组成的数组，每个字符串必须逐字复制本次输入 verified 中某项的 id（即 verified[].id），不得写推荐理由、意见正文、对象、改写 ID 或其他路别的 ID；没有必要提名时返回 []，不要凑数。"""
)


class ProbeList(Contract):
    queries: list[Probe] = Field(max_length=12)


class Fact(Contract):
    subject: Short
    predicate: Short
    object: Short
    time: Short
    channel: Literal["objective", "seen", "belief", "statement", "reader"]
    positive: StrictBool
    source: Index


class Candidate(Contract):
    cut_id: Short | None = None
    criterion_ids: list[Short] = Field(default_factory=list, max_length=26)
    evidence: list[Locator] = Field(min_length=1, max_length=10)
    counter: list[Locator] = Field(max_length=8)
    premises: list[Fact] = Field(max_length=12)
    perspective: Literal["reader", "character", "text", "plan"]
    extent: Literal["local", "first", "recurring", "whole"]
    kind: Literal["keep", "revisit", "question", "proofread", "conflict", "plan"]
    dimension: Short
    effect: Short
    condition: Short
    alternative: Short
    direction: Short
    cost: Short
    impact: Literal["core", "scene", "local"]
    priority_reason: Short
    judgment: Short


class Draft(Contract):
    # Preserve every original ordinal, including entries that cannot be parsed.
    candidates: list
    gaps: list[Short]
    inspections: list[Inspection] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def private_candidates(self):
        cleaned = []
        for ordinal, value in enumerate(self.candidates, 1):
            try:
                cleaned.append(Candidate.model_validate(value).model_dump(mode="json"))
            except ValidationError:
                # Keep a countable reference, not arbitrary untrusted fields from an invalid answer.
                cleaned.append({"invalid_ordinal": ordinal})
        self.candidates = cleaned
        return self


class ObservedFact(Contract):
    subject: Short
    predicate: Short
    object: Short
    time: Short
    channel: Literal["objective", "seen", "belief", "statement", "reader"]
    positive: StrictBool


class SemanticClaim(Contract):
    assertion: Text
    fact: ObservedFact
    relation: Literal["supported", "contradicted", "unresolved"]
    sources: list[Locator] = Field(max_length=6)


class FieldReview(Contract):
    field: Literal[
        "judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"
    ]
    text: Text
    coverage: Literal["complete", "incomplete"]
    claims: list[SemanticClaim] = Field(max_length=12)


class LocalScopeReview(Contract):
    field: Literal[
        "judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"
    ]
    boundary: Short
    sources: list[Locator] = Field(min_length=1, max_length=10)


class SemanticReview(Contract):
    fields: list[FieldReview] = Field(max_length=7)
    advice_consistent: StrictBool
    local_scope: LocalScopeReview | None = None


SEMANTIC_FIELDS = (
    "judgment",
    "effect",
    "condition",
    "alternative",
    "direction",
    "cost",
    "priority_reason",
)


class Check(Contract):
    evidence_relevant: list[StrictBool] = Field(max_length=10)
    counter_relevant: list[StrictBool] = Field(max_length=8)
    checked_extent: Literal["local", "first", "recurring", "whole"]
    joins: list[Locator] = Field(default_factory=list, max_length=10)
    criterion_ids: list[Short] = Field(default_factory=list, max_length=26)
    id: Short
    semantic: SemanticReview | None = None
    premises: list[StrictBool]
    right_perspective: StrictBool
    goal_matched: StrictBool
    support: StrictBool
    safe: StrictBool
    reason: Short
    verdict: Literal["supported", "pending", "withdrawn", "unsafe"]

    @field_validator("semantic", mode="before")
    @classmethod
    def invalid_semantic_is_unverified(cls, value):
        # A broken subordinate audit cannot authorize this candidate. It
        # also must not erase a separately valid opinion in the same packet.
        if value is None:
            return None
        try:
            return SemanticReview.model_validate(value)
        except ValidationError:
            return None


class Checks(Contract):
    checks: list[Check]


class Grade(Contract):
    dimension: Text
    finding_ids: list[Short]
    reason: Short
    score: int | None = Field(strict=True, ge=1, le=10)


# Unlike prose Short, an opaque server ID must not strip surrounding whitespace.
NominationId = Annotated[str, StringConstraints(min_length=1, max_length=280, strict=True)]


class Grading(Contract):
    assessments: list[Grade]
    nominations: list[NominationId] = Field(
        max_length=3,
        description=(
            "零至三个本次输入 verified[].id 的原样字符串；可为空数组。"
            "不填推荐理由、正文、对象、改写 ID 或其他路别 ID。评分理由只在 assessments[].reason。"
        ),
    )


@dataclass
class Opinion:
    finding: Finding
    facts: list[Fact]
    impact: str
    extent: str
    perspective: str
    source: str
    criterion_ids: list[str] = field(default_factory=list)
    cut: dict | None = None
    scope_recoverable: bool = False

    def packet(self):
        packet = {
            "id": self.finding.id,
            "route": self.finding.route,
            "kind": self.finding.kind,
            "judgment": self.finding.judgment,
            "effect": self.finding.effect,
            "condition": self.finding.condition,
            "direction": self.finding.direction,
            "cost": self.finding.cost,
            "priority_reason": self.finding.priority_reason,
            "extent": self.extent,
            "perspective": self.perspective,
            "dimension": self.finding.dimension,
            "criterion_ids": self.criterion_ids,
            "cut": self.cut,
            "impact": self.impact,
            "facts": [f.model_dump() for f in self.facts],
            "quotes": [e.quote for e in self.finding.evidence],
            "counter": [e.quote for e in self.finding.counter],
        }
        if self.finding.route == "independent":
            # The label is private metadata. The question is bound by
            # criterion IDs, original coordinates and independently read facts.
            del packet["dimension"]
        return packet


@dataclass
class ReviewLane:
    route: str
    gaps: list[str]
    opinions: list[Opinion] = field(default_factory=list)
    assessments: list[Assessment] = field(default_factory=list)
    nominations: list[str] = field(default_factory=list)
    failures: list[dict] = field(default_factory=list)
    inspections: list[dict] = field(default_factory=list)
    count: int = 0


def independent_sides(facts, evidence):
    """Two claim-to-source bindings, not two counters or a longer copy of one quote."""
    sources = [e.model_dump() for e in evidence]
    bindings = [(fact.model_dump(exclude={"source"}), sources[fact.source]) for fact in facts]
    return any(
        first != second and additional_text(left, [right]) and additional_text(right, [left])
        for (first, left), (second, right) in combinations(bindings, 2)
    )


def bind(identity, route, candidate, core, sources, gaps, req):
    references = [*core, *sources]
    support = [citation(loc, references) for loc in candidate.evidence]
    against = [citation(loc, references) for loc in candidate.counter]
    if not any(
        s.ref == loc.ref and s.start <= ev.start and ev.end <= s.end
        for s in core
        for loc, ev in zip(candidate.evidence, support, strict=True)
    ):
        raise ScopeError("意见没有依据目标原文")
    if any(f.source >= len(support) for f in candidate.premises):
        raise ScopeError("事实前提未绑定有效引文")
    if unsafe_prose(candidate.model_dump(), [e.quote for e in support + against]):
        raise ScopeError(UNSAFE)
    if candidate.kind == "conflict" and not independent_sides(candidate.premises, support):
        raise ScopeError("确定冲突必须核对两侧原文及事实")
    if candidate.kind == "plan" and req.scope == "outline" and candidate.perspective != "plan":
        raise ScopeError("大纲不能认作当前正文事实")
    required = obligations(candidate)
    extent = candidate.extent
    if "first" in required:
        extent = "first"
    elif "whole" in required:
        extent = "whole"
    elif "book_trend" in required:
        extent = "recurring"
    pending = ""
    if extent in {"whole", "recurring"} and (
        req.scope not in {"book", "volume", "range", "character", "storyline"}
        or len({e.chapter_id for e in support}) < 2
    ):
        pending = "长期趋势需要在相应范围跨章举证"
    if (extent == "whole" or "book_trend" in required) and req.scope != "book":
        pending = "未获全书评价范围"
    if extent in {"whole", "first"} and gaps:
        pending = "存在尚未核对的时点或场景"
    scope_recoverable = bool(
        pending
        and extent in {"whole", "recurring"}
        and not required.intersection({"first", "book_trend"})
        and not any(BOOK.search(getattr(candidate, name)) for name in SEMANTIC_FIELDS)
        and candidate.kind in {"keep", "revisit"}
        and req.start is None
        and req.end is None
    )
    if extent == "first" and req.scope == "outline":
        pending = "计划不能证明读者或角色已经获知"
    if extent == "first":
        if candidate.perspective not in {"reader", "character"}:
            pending = "首次认知缺少明确的读者或角色视角"
        boundary = core[-1]
        for loc, ev in zip(candidate.evidence, support, strict=True):
            if any(
                s.ref == loc.ref and (s.index, ev.end) > (boundary.index, boundary.end)
                for s in references
            ):
                pending = "当时可知的判断不能由截止点之后的文字证明"
                break
        if required.intersection({"whole", "book_trend"}):
            pending = "当时可知与全书判断需要分开举证"
    if candidate.kind == "question":
        pending = "尚待核实的疑问"
    if opposite_direction(candidate.kind, *(getattr(candidate, k) for k in FINDING_TEXT)):
        pending = CONFLICT
        scope_recoverable = False
    values = candidate.model_dump(
        exclude={
            "premises",
            "evidence",
            "counter",
            "perspective",
            "extent",
            "impact",
            "criterion_ids",
            "cut_id",
        }
    )
    finding = Finding(
        id=identity,
        route=route,
        evidence=support,
        counter=against,
        **values,
        status="pending" if pending else "verified",
        reason=pending,
    )
    return Opinion(
        finding,
        candidate.premises,
        candidate.impact,
        extent,
        candidate.perspective,
        identity,
        candidate.criterion_ids,
        scope_recoverable=scope_recoverable,
    )


def apply_check(opinion, checked):
    f = opinion.finding
    if checked.verdict == "unsafe" or not checked.safe:
        return "建议涉及代写或无依据预测，已移除"
    if checked.verdict == "withdrawn":
        f.status = "withdrawn"
    elif opposite_direction(f.kind, checked.reason):
        f.status, f.reason = "pending", CONFLICT
    elif (
        checked.verdict != "supported"
        or checked.checked_extent != opinion.extent
        or len(checked.evidence_relevant) != len(f.evidence)
        or len(checked.counter_relevant) != len(f.counter)
        or not all([*checked.evidence_relevant, *checked.counter_relevant])
        or not checked.support
        or not checked.right_perspective
        or not checked.goal_matched
        or len(checked.premises) != len(opinion.facts)
        or not all(checked.premises)
    ):
        f.status = "pending"
    if not f.reason:
        f.reason = checked.reason
    return None


def reconsider_local_scope(opinion, check, core, full_target):
    """Release only the prior range-only hold with independent complete local evidence."""
    audit = check.semantic
    proof = audit.local_scope if audit else None
    if (
        not opinion.scope_recoverable
        or opinion.finding.status != "pending"
        or check.checked_extent != "local"
        or not proof
        or proof.boundary not in getattr(opinion.finding, proof.field)
    ):
        return
    try:
        witnesses = [citation(loc, core) for loc in proof.sources]
    except ScopeError:
        return
    rows = merge_intervals(
        row for row in full_target if row.ref in {loc.ref for loc in proof.sources}
    )
    if not rows or any(row.start != 0 for row in rows):
        return

    def covered(chapter, version, paragraph, start, end, candidates):
        spans = sorted(
            (item.start, item.end)
            for item in candidates
            if str(item.chapter_id) == str(chapter)
            and item.version == version
            and item.paragraph_id == paragraph
        )
        pos = start
        for left, right in spans:
            if left <= pos:
                pos = max(pos, right)
        return pos >= end

    if any(
        not covered(row.chapter_id, row.version, row.paragraph_id, row.start, row.end, witnesses)
        for row in rows
    ):
        return
    if any(
        not covered(ev.chapter_id, ev.version, ev.paragraph_id, ev.start, ev.end, witnesses)
        for ev in opinion.finding.evidence
    ):
        return
    opinion.extent = "local"
    opinion.finding.status = "verified"
    opinion.finding.reason = ""


def apply_semantic_review(opinion, audit, visible):
    """Bind independently extracted assertions to visible spans; no lexical classification."""
    finding = opinion.finding
    if audit is None:
        return "客观前提与实际取舍缺少有效独立审定"
    fields = {field.field: field for field in audit.fields}
    if (
        len(fields) != len(audit.fields)
        or set(fields) != set(SEMANTIC_FIELDS)
        or any(
            field.text != getattr(finding, name) or field.coverage != "complete"
            for name, field in fields.items()
        )
    ):
        return "实际意见的独立审定覆盖不足"
    if not audit.advice_consistent:
        return CONFLICT
    supported = []
    reason = ""
    for reviewed in audit.fields:
        for claim in reviewed.claims:
            if claim.assertion not in reviewed.text:
                return "独立审定的事实未绑定原意见"
            try:
                evidence = [citation(loc, visible) for loc in claim.sources]
            except ScopeError:
                return "独立审定的依据不在本次可见原文"
            if claim.relation == "contradicted" and evidence:
                for item in evidence:
                    if item not in finding.counter:
                        finding.counter.append(item)
                reason = "独立核对发现意见所依赖的事实有反证，请复核"
            elif claim.relation != "supported" or not evidence:
                if not reason:
                    reason = "独立核对尚未找到意见所依赖事实的充分依据"
            else:
                supported.append((claim.fact, evidence))
    if reason or finding.status != "verified":
        return reason or None
    # Preserve the draft indices and bind newly witnessed omitted facts.
    for fact, witnesses in supported:
        evidence = witnesses[0]
        for witness in witnesses:
            if witness not in finding.evidence:
                finding.evidence.append(witness)
        position = next(
            (i for i, original in enumerate(finding.evidence) if original == evidence), None
        )
        values = fact.model_dump()
        if any(
            existing.model_dump(exclude={"source"}) == values
            and finding.evidence[existing.source] == evidence
            for existing in opinion.facts
        ):
            continue
        assert position is not None
        opinion.facts.append(Fact(**values, source=position))
    return None


def fail_candidate(lane, identity, reason):
    lane.failures.append({"id": identity, "status": "failed", "reason": reason, "target_id": None})
    lane.gaps.append(f"{identity} · {reason}")


def draft_instruction(session, route, cross=False):
    role = ROLES[route]
    if session.request.mode == "focused":
        role += "本轮只回答指定标准，不夹带校对或其他维度；缺证时列明需要什么。"
    if route == "free":
        role += "只交开放审读发现，无特别意见可留空，不按预设维度填表。"
    if session.request.scope == "outline":
        role += "仅评价大纲的承接、动机和出场条件。所有内容都是计划，不可断定已经发生。"
    return role + DRAFT + (CROSS if cross else "") + packed(Candidate.model_json_schema()).decode()


async def judge_batch(
    session,
    lane,
    key,
    core,
    sources,
    observations,
    background,
    scope_gaps,
    *,
    cross=False,
    full_target=(),
):
    route = lane.route
    prompt = draft_instruction(session, route, cross)
    inputs = {
        "core": [s.visible() for s in core],
        "sources": [s.visible() for s in sources],
        "observations": observations,
        "task": background,
        "gaps": scope_gaps,
    }
    draft, receipt = await session.invoke(
        route, "cross_draft" if cross else "draft", key, prompt, inputs, Draft
    )
    lane.gaps.extend(draft.gaps)
    retain_inspections(lane, background["inspection_items"], draft.inspections, key)
    lane.count += len(draft.candidates)
    candidates = []
    for ordinal, raw in enumerate(draft.candidates, 1):
        identity = f"{route}.{receipt['id']}.{ordinal}"
        try:
            candidate = Candidate.model_validate(raw)
            bound = bind(
                identity,
                route,
                candidate,
                core,
                sources,
                scope_gaps + list(draft.gaps),
                session.request,
            )
        except ValidationError:
            fail_candidate(lane, identity, "候选结构或必要信息不完整")
        except ScopeError as exc:
            fail_candidate(lane, identity, str(exc))
        else:
            candidates.append((bound, candidate))
    await session.record(
        "seal",
        f"{route}.candidates.{key}",
        {
            "route": route,
            "stage": "numbered",
            "receipt": receipt["id"],
            "count": len(draft.candidates),
            "ordinals": [f"{route}.{receipt['id']}.{i + 1}" for i in range(len(draft.candidates))],
        },
    )
    await check_candidates(
        session, lane, key, core, sources, inputs, candidates, full_target=full_target
    )


def retain_checked(
    lane, opinion, check, background, observations, visible, focused, core=(), full_target=()
):
    """Every candidate must pass the same gates, including cut and corrected ones."""
    reconsider_local_scope(opinion, check, core, full_target)
    reason = apply_check(opinion, check)
    if reason:
        fail_candidate(lane, opinion.finding.id, reason)
        return
    semantic_issue = apply_semantic_review(opinion, check.semantic, visible)
    if semantic_issue and opinion.finding.status == "verified":
        opinion.finding.status = "pending"
        opinion.finding.reason = semantic_issue
    if opinion.finding.status == "verified":
        verify_criteria(opinion, check, background, focused)
        verify_boundaries(opinion, check, observations.get("boundaries", []), visible)
    if opinion.finding.status == "verified":
        reason = premise_issue(opinion, visible)
        if not reason and local_counterexample(opinion, visible):
            reason = "所引原句未能说明关键事实，邻近原文有相反记载，请复核。"
        if not reason:
            reason = evidence_issue(opinion, visible)
        if reason:
            opinion.finding.status = "pending"
            opinion.finding.reason = reason
    lane.opinions.append(opinion)


async def check_candidates(
    session, lane, key, core, sources, inputs, candidates, *, full_target=()
):
    if not candidates:
        return
    route = lane.route
    observations = inputs["observations"]
    background = inputs["task"]
    packets = []
    for op, candidate in candidates:
        hidden = {"dimension"} if route == "independent" else set()
        packet = {"id": op.finding.id, **candidate.model_dump(mode="json", exclude=hidden)}
        # Keep the draft receipt intact. Ask for the proof required by the actual claim.
        packet["extent"] = op.extent
        if op.extent == "first":
            limited = cut_inputs(op, candidate, core, sources, observations, background)
            if limited is not None:
                limited, allowed = limited
                audit, call = await session.invoke(
                    route,
                    "cut_check",
                    op.finding.id,
                    CHECK + "仅按封存的实际截止点判断新增信息，标准本身不得作证。",
                    {**limited, "candidates": [packet]},
                    Checks,
                )
                if len(audit.checks) != 1 or audit.checks[0].id != op.finding.id:
                    raise ModelFailure("截止核验缺少对应判断")
                check = audit.checks[0]
                await session.record(
                    "seal",
                    "cut_check." + op.finding.id,
                    {
                        "stage": "cut_checked",
                        "route": route,
                        "receipt": call["id"],
                        "cut": op.cut,
                        "checks": audit.model_dump(mode="json")["checks"],
                    },
                )
                retain_checked(
                    lane,
                    op,
                    check,
                    background,
                    limited["observations"],
                    allowed,
                    session.request.mode == "focused",
                )
            else:
                lane.opinions.append(op)
        else:
            packets.append(packet)
    by_id = {op.finding.id: op for op, _ in candidates}
    for i, group in enumerate(groups(packets, session.rate.input_limit // 4)):
        payload = {**inputs, "candidates": group}
        stage = "correction_check" if key == "correction" else "check"
        audit, call = await session.invoke(route, stage, f"{key}.{i}", CHECK, payload, Checks)
        checks = {c.id: c for c in audit.checks}
        if len(checks) != len(audit.checks) or set(checks) != {p["id"] for p in group}:
            raise ModelFailure("语义核实遗漏、重复或引入其他候选")
        await session.record(
            "seal",
            f"{route}.checks.{key}.{i}",
            {
                "route": route,
                "stage": "checked",
                "receipt": call["id"],
                "checks": audit.model_dump(mode="json")["checks"],
            },
        )
        for packet in group:
            opinion = by_id[packet["id"]]
            retain_checked(
                lane,
                opinion,
                checks[packet["id"]],
                background,
                observations,
                [*core, *sources],
                session.request.mode == "focused",
                core,
                full_target,
            )
            if opinion.finding.checked_support:
                # Preserve the draft's citations and fact indices, including on replay.
                await session.record(
                    "dependency",
                    "support." + opinion.finding.id,
                    {
                        "stage": stage,
                        "receipt": call["id"],
                        "finding_id": opinion.finding.id,
                        "fact": 0,
                        "checked_support": opinion.finding.checked_support.model_dump(mode="json"),
                    },
                )


async def evaluate(session, scope: Scope, reading: ReadPass):
    route = reading.route
    lane = ReviewLane(route, [*scope.gaps, *reading.gaps])
    task = standards(session, route)
    if route == "independent":
        task["neutral_review"] = neutral_questions(session.state["focus"], scope, session.request)
    include_forms = needs_forms(session, route)
    checks = form_checks(scope, reading) if include_forms else {}
    for index, (note, core) in enumerate(zip(reading.notes, reading.batches, strict=True)):
        observations = {
            "first_read": note.model_dump(mode="json"),
            "reread_turns": reading.turns.get(index, []),
        }
        if include_forms:
            observations["form_checks"] = local_checks(checks, core)
        new, _ = await session.invoke(
            route, "discover", index, QUERY, {"task": task, "observations": observations}, ProbeList
        )
        questions = [*note.queries, *new.queries]
        sources, dependency = find_sources(scope, questions, core, session.rate.input_limit // 6)
        key = f"part.{index}"
        await session.record(
            "dependency",
            f"{route}.{key}",
            {"route": route, "stage": "lookup", "purpose": session.request.context, **dependency},
        )
        limits = [*scope.gaps, *reading.gaps]
        if dependency["omitted"]:
            limits.append(f"扩展查证还有 {len(dependency['omitted'])} 段未核")
            lane.gaps.append(limits[-1])
        observations["requested"] = [q.question for q in questions]
        observations["boundaries"] = dependency["boundaries"]
        await judge_batch(
            session, lane, key, core, sources, observations, task, limits, full_target=scope.target
        )
    if len({row.chapter_id for row in scope.target}) > 1:
        missing = []
        for note, part in zip(reading.notes, reading.batches, strict=True):
            covered = set()
            for scene in note.scenes:
                a, b = scope.by_ref[scene.first].index, scope.by_ref[scene.last].index
                covered.update(s.ref for s in part if a <= s.index <= b)
            missing.extend(s.ref for s in part if s.text.strip() and s.ref not in covered)
        await session.record(
            "dependency",
            f"{route}.opportunities",
            {
                "stage": "opportunities",
                "route": route,
                "unclassified": missing,
                "target_paragraphs": len(scope.target),
                "memory_scene_anchors": sorted(scope.indexed_scenes),
            },
        )
        if missing:
            for op in lane.opinions:
                if op.extent in {"first", "whole"} and op.finding.status == "verified":
                    op.finding.status = "pending"
                    op.finding.reason = "观察机会未归类，需补查完整适用范围"
            lane.gaps.append(f"{len(missing)} 处跨场景观察机会未归类，不能据此断言全书无例外")
        comparisons = list(compare_scenes(scope, reading, session.window))
        await session.record(
            "comparisons", route, {"route": route, "items": [c.pointer() for c in comparisons]}
        )
        for i, comparison in enumerate(comparisons):
            key = f"comparison.{i}"
            queries = [
                Probe(
                    question="查同类决定、结果、别名和最强反例",
                    terms=comparison.subjects[start : start + 8],
                )
                for start in range(0, len(comparison.subjects), 8)
            ]
            sources, dependency = find_sources(
                scope, queries, comparison.rows, session.rate.input_limit // 6
            )
            limits = [*scope.gaps, *reading.gaps]
            if comparison.missing or dependency["omitted"]:
                limits.append("有未核的观察机会或扩展候选，只能限定到已见场景")
                lane.gaps.append(limits[-1])
            await session.record(
                "dependency",
                f"{route}.{key}",
                {
                    "route": route,
                    "stage": "comparison",
                    "scenes": comparison.scenes,
                    "pointer": comparison.pointer()["id"],
                    "subjects": comparison.subjects,
                    "unverified": comparison.missing,
                    **dependency,
                },
            )
            await judge_batch(
                session,
                lane,
                key,
                comparison.rows,
                sources,
                {
                    "comparison": comparison.scenes,
                    "boundaries": dependency["boundaries"],
                    "subjects": comparison.subjects,
                    "volume_order": [
                        {"ref": s.ref, "volume": scope.volume_numbers[s.volume]}
                        for s in comparison.rows
                    ],
                },
                task,
                limits,
                cross=True,
            )
            await session.progress("compare." + route, i + 1)
    for opinion in lane.opinions:
        if opinion.extent == "first" and opinion.finding.status == "verified":
            await check_prefix(session, scope, opinion)
        if opinion.extent == "whole" and session.request.scope == "book":
            await check_whole(session, reading, opinion, bool(lane.gaps))
    if len(lane.opinions) + len(lane.failures) != lane.count:
        raise ModelFailure("原答候选总数与核实结果不一致")
    return lane


async def score(session, lane, shortlist):
    route = lane.route
    required = dimensions(session, route)
    standards_by_name = {s["dimension"]: s["id"] for s in rubric(session, route)}
    if route != "free" and not shortlist and not lane.gaps:
        label = {
            "literary": "文学审读",
            "commercial": "商业审读",
            "independent": "独立复核",
            "focused": "专项审读",
        }[route]
        if lane.count:
            reasons = list(
                dict.fromkeys(
                    op.finding.reason
                    for op in lane.opinions
                    if op.finding.reason
                    and not (op.finding.status == "pending" and op.criterion_ids)
                )
            )
            lane.gaps.append(f"{label}核验后没有可用于评分的意见。" + "。".join(reasons))
        else:
            lane.gaps.append(f"{label}未交意见，也未说明逐项缺证原因")
    eligible = {op.finding.id for op in shortlist}
    if required and shortlist:
        grades, call = await session.invoke(
            route,
            "score",
            0,
            SCORE,
            {
                "dimensions": required,
                "task": standards(session, route),
                "verified": [op.packet() for op in shortlist],
            },
            Grading,
        )
        by_name = {a.dimension: a for a in grades.assessments}
        if len(by_name) != len(grades.assessments) or set(by_name) != set(required):
            raise ModelFailure("定分维度有遗漏、重复或超出本次任务")
        if not set(grades.nominations) <= eligible:
            raise ModelFailure("本路提名未通过证据核验")
        lane.nominations = list(dict.fromkeys(grades.nominations))
    else:
        by_name = {}
        call = {}
        lane.nominations = [op.finding.id for op in shortlist]
    for n, dimension in enumerate(required):
        criterion_id = standards_by_name[dimension]
        applicable = {op.finding.id for op in shortlist if criterion_id in op.criterion_ids}
        grade = by_name.get(dimension)
        score = grade.score if grade else None
        ids = grade.finding_ids if grade else []
        if grade:
            reason = grade.reason
        else:
            # The report retains coverage notices separately. Explain an empty
            # grade with the held findings for this criterion, never another one.
            held = dict.fromkeys(
                op.finding.reason
                for op in lane.opinions
                if op.finding.status == "pending"
                and criterion_id in op.criterion_ids
                and op.finding.reason
            )
            reason = "；".join(held or lane.gaps) or "没有已核实的本路依据，暂不评分"
        kinds = {op.finding.kind for op in shortlist if op.finding.id in ids}
        score, reason = checked_score(score, reason, kinds, dimension)
        if (
            not set(ids) <= applicable
            or len(set(ids)) != len(ids)
            or (score is not None and not ids)
        ):
            score = None
            ids = []
            reason = f"{dimension} 的评分没有绑定已核实的本路同一标准意见"
            lane.gaps.append(reason)
        elif grade and ids:
            linked = [op for op in shortlist if op.finding.id in ids]
            if issue := reason_issue(linked, reason, "评分理由"):
                score, reason = None, issue
        lane.assessments.append(
            Assessment(
                id=f"{route}.score.{n}",
                route=route,
                dimension=dimension,
                score=score,
                reason=reason,
                finding_ids=ids,
                criterion_id=criterion_id,
            )
        )
    await session.record(
        "seal",
        f"{route}.submitted",
        {
            "stage": "submitted",
            "route": route,
            "receipt": call.get("id"),
            "count": lane.count,
            "nominations": lane.nominations,
            "assessments": [a.model_dump(mode="json") for a in lane.assessments],
            "checked_hash": digest([op.packet() for op in lane.opinions]),
        },
    )
