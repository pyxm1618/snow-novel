"""S3/S4. A model may select checked IDs, never rewrite an approved judgment."""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import Field, PrivateAttr, StringConstraints, ValidationError, field_validator

from .assessment import ObservedFact, ReviewLane
from .author_prose import CONFLICT, opposite_direction, unsafe_prose
from .contracts import Contract, Evidence, Text
from .direction_proof import independent_text_conflict
from .events import attributed_source, events, shared_event, story_time, time_supports
from .evidence_projection import grade_submission, selection_projection
from .first_read import Short
from .grade_quotes import EditorialSpanProof, reason_spans
from .models import Artifact
from .placement_proof import AUDIT as PLACEMENT_AUDIT
from .placement_proof import (
    HOLD_REASON,
    PlacementAudit,
    apply_audit,
    destination,
    prepare_audit,
    project_public_placement,
    render_basis,
)
from .policy import ModelBlocked, ModelFailure, digest, packed
from .reading import CITATION_CONTEXT_RADIUS
from .session import groups
from .store import in_book, latest
from .verification import additional_text, coordinates, known_evidence, proposition, same_passage

COMPARE = """意见已经逐条核实，现在只决定已核 ID 的去向，不得改写或新增意见。不要投票、平均分或按长度、位置、重复次数排序。
先查事实前提与建议方向。跨路对同一事同一时刻，发出、收到、读到、相信要分清。角色得知与读者得知是不同命题。
相同事实肯否相反、同一行为被当作守诺又当成无依据变节、评分理由与意见方向相反，列入 disputes，给具体 ID 和原因。
同一事实下有条件的审美或商业分歧可以并列，不作为事实冲突。
比较哪处直接改变本次核心目标或容易造成重要误改，其次才是场景、润色与校对。按优先级选一至三项放在 first，
优先保住最值得留和最该重看之处。不强求两侧。对每个 ID 给一个取舍理由，说明为何在首屏或详情。排序对象就是本次 entries 中的已核意见 ID，而不是手稿段落。placements 可独立声明 arrangement（first 或 details，必须与 first 清单对应）；reason 尽量原样引用本 ID 已独立核实的评价字段（judgment/effect/condition/alternative/direction/cost/priority_reason）或实际原文，完整保留取舍含义；服务端按实际去向形成编排标识。确需自由表达时，保留完整理由并明确实际编辑对象，额外独立语义核对全文后才能使用；未核理由留待核，不以它决定排序。不得供应正文、引入新断言或平台预测；结构标签不能免核。
独立核对每条 entries.grades：以当前稿、同一标准、十分制为范围，不把引用、假设、其他维度或旧稿分值当成本项结论。
核查数值是否与理由主张及这个已核意见相容，理由明示数值上限或无分条件时不得认可相反的数字；纯审美不要求唯一正确分数。
每个 grade 与关联 opinion ID 分别返回 score_reviews，compatible 表示未发现矛盾而非真人校准通过；contradicted 或 insufficient 只暂停该分，
不要把评分矛盾自动当成原有意见的事实错误。多个关联意见需逐个核。没有 grades 的条目不返回 score_reviews。
每条兼容复核另须在 audit 中原样返回对应 grade.reason 及 grade.score，coverage=complete 表示检查了完整理由。抽取理由中的实际客观断言（含隐含行为、人物、时点、肯否、信息渠道），每条 assertion 原样连续片段、fact 与候选语义规则一致；纯审美不虚构事实，claims可为空。每个事实只能按当前 entries 中该意见 reason_sources 的 source_id、quote 内第零起点 start 和实际逐字引文作证。未见、无据、矛盾必须标 unresolved/contradicted，不以相似词或模型自评作依据。事实中的同一主体、动作、对象、时点、渠道不能同时成立和不成立。任何事实（包括被引用的客观事件、用引语推导的事件）都须绑定该意见同范围已核 facts 的实际证源，或本次完整可见原文语境中的单一明确独立叙事陈述。多句、截断、未闭合的语境须使用同范围已核事实，不能仅截取其中一句确认新事件；不是把多句当作虚假。相同文字可能只是假设、被否定的说法或其他渠道的转述，不能证明事件发生。核对 reason_sources 的 quote 和实际可见 context，无法确定则保留缺口。服务端按实际 grade.reason 对所有引述形态逐处对账。服务端以项目符号排版的点评各点是同一完整理由，不是结构标签提供的证源；逐点核对所有原稿引语和客观断言，不能仅因其为点评列表就免核。audit.quotations 必须覆盖每一处明确引号/可辨引述段，text 是逐字引述内容，sources 的实际原稿切片须逐字等于 text；start 是理由中该处开引号或引述起标的第零字符位置，同样片段多次出现必须分别提供确切 start，只有唯一出现才可省略。不因同一段一个引用正确就确认全理由。服务端单独形成的 ⟦编辑术语等（非原文引语）：…⟧ 只能在 audit.editorial_mentions 独立逐个给 start（开标记的第零字符位置）、kind、text，text 是服务端渲染后完整词值及固定同义称谓标隔（若有），确认各值确为编辑术语、题名或非代写抽象类型；后注不是自由解释，无 other 自由叙述角色，不得用后注代替明确原稿断言。如果用了这些非原文用语来声称原稿原话、含义不明或任何引用未证实，verdict=insufficient。若理由把引语的命题当作事件成立，必须另外列 claims 逐项核事实，不得以 quotations 替代。引述仅证明被引用的文字确实存在。纯审美无需虚构事实，quotations、editorial_mentions、claims 没有相应内容可为空，但不得漏列。任何未完整核实的评分理由标 insufficient，不给分。"""


class Dispute(Contract):
    ids: list[Short] = Field(min_length=1)
    reason: Short


class Placement(Contract):
    id: Short
    reason: Annotated[str, StringConstraints(min_length=1, max_length=280, strict=True)]

    @field_validator("reason")
    @classmethod
    def substantive(cls, value):
        if not value.strip():
            raise ValueError("排序理由为空")
        return value
    arrangement: Literal["first", "details"] | None = Field(default=None, exclude_if=lambda v: v is None)


class GradeWitness(Contract):
    source_id: Short
    start: int = Field(strict=True, ge=0)
    quote: Text


class GradeClaim(Contract):
    assertion: Text
    fact: ObservedFact
    relation: Literal["supported", "contradicted", "unresolved"]
    sources: list[GradeWitness] = Field(max_length=8)


class GradeQuotation(Contract):
    """A literal manuscript citation occurrence, never a factual premise."""

    start: int | None = Field(default=None, strict=True, ge=0)
    text: Text
    sources: list[GradeWitness] = Field(min_length=1, max_length=8)


class GradeAudit(Contract):
    text: Text
    score: int = Field(strict=True, ge=1, le=10)
    coverage: Literal["complete", "incomplete"]
    claims: list[GradeClaim] = Field(max_length=14)
    quotations: list[GradeQuotation] = Field(default_factory=list, max_length=14)
    editorial_mentions: list[EditorialSpanProof] = Field(default_factory=list, max_length=14)


class ScoreReview(Contract):
    grade_id: Short
    opinion_id: Short
    verdict: Literal["compatible", "contradicted", "insufficient"]
    reason: Short
    audit: GradeAudit | None = None

    @field_validator("audit", mode="before")
    @classmethod
    def invalid_audit_is_unverified(cls, value):
        if value is None:
            return None
        try:
            return GradeAudit.model_validate(value)
        except ValidationError:
            return None


class Selection(Contract):
    disputes: list[Dispute]
    placements: list[Placement]
    first: list[Short] = Field(max_length=3)
    score_reviews: list[ScoreReview] = Field(default_factory=list)
    _placement_admissions: dict = PrivateAttr(default_factory=dict)

    @property
    def placement_admissions(self):
        """Private stage disposition; parsed JSON is not approval."""
        return self._placement_admissions

    def establish_placement_intake(self, packets):
        ids = {p["id"] for p in packets}
        returned = [p.id for p in self.placements]
        if (set(returned) != ids or len(returned) != len(ids) or not set(self.first) <= ids
                or len(set(self.first)) != len(self.first)
                or any(p.arrangement is not None and p.arrangement != destination(p.id, self.first)
                       for p in self.placements)):
            raise ModelFailure("排序遗漏、重复或引用了未提交的意见")
        self._placement_admissions, private = prepare_audit(self, packets)
        return self._placement_admissions, private


@dataclass
class Ranking:
    first: list[str]
    choices: dict[str, str]
    disputes: list[Dispute]
    held_scores: dict[str, str] = field(default_factory=dict)
    held_reasons: dict[str, dict] = field(default_factory=dict)
    placement_proofs: dict[str, dict] = field(default_factory=dict)


def fact_identity(fact):
    return (fact.subject, fact.predicate, fact.object, fact.channel, fact.time)


def fact_keys(fact, evidence):
    # Same proposition and scope, or an event the existing source-bound
    # event identity can uniquely align. Never discard time or channel.
    yield ("claim", fact_identity(fact))
    if evidence and (event := shared_event(fact, evidence)):
        yield ("event", fact_identity(fact)[:-1], event)


def conflicting_facts(opinions):
    """Group by the claim, excluding its polarity and editorial discipline."""
    buckets = defaultdict(lambda: defaultdict(set))
    for op in opinions:
        if op.finding.status != "verified":
            continue
        for fact in op.facts:
            for key in fact_keys(fact, op.finding.evidence[fact.source]):
                buckets[key][fact.positive].add(op.finding.id)
    disputed = {
        tuple(sorted(values[True] | values[False]))
        for values in buckets.values()
        if len(values) > 1
    }
    return [
        Dispute(ids=list(ids), reason="同一主体、时间和命题存在相反依据，请独立复核")
        for ids in sorted(disputed)
    ]


def suspend(opinions, disputes, assessments):
    reasons = {identity: d.reason for d in disputes for identity in d.ids}
    for op in opinions:
        f = op.finding
        if f.id in reasons:
            f.status = "pending"
            f.reason = reasons[f.id]
    for score in assessments:
        if set(score.finding_ids) & reasons.keys():
            score.score = None
            score.reason = "依赖的事实或解释存在争议，已暂停评分"


def retained_nomination(eligible, first, reasons):
    """Recover an unambiguous loss, never choose among competing nominations."""
    core = [p for p in eligible if p["impact"] == "core" and p.get("nominated")]
    if not first:
        # The chosen ID was suspended. Its rejection does not extend to a sibling.
        return core[0] if len(core) == 1 else None
    if len(first) >= 3:
        return None
    selected = [p for p in core if p["id"] in first]
    directions = {p["kind"] for p in selected}
    if directions not in ({"keep"}, {"revisit"}):
        return None
    missing = [p for p in core if p["kind"] in {"keep", "revisit"} - directions]
    if len(missing) != 1:
        return None
    # A copied placement cannot distinguish two opposite, separately nominated
    # priorities. Keep a distinct explanation for a lower priority as submitted.
    if any(reasons[p["id"]] == reasons[missing[0]["id"]] for p in selected):
        return missing[0]
    return None


GRADE_INSUFFICIENT = "评分理由缺乏完整的独立原文核对，暂停评分"
GRADE_FACT_CONFLICT = "评分理由中的同一事实存在相反核验依据，暂停评分"


class GradeFacts:
    """A grade's evidence ledger spans every opinion, chunk and ranking level.

    Distinguish the candidate's already-admitted propositions from new
    assertion witnesses; self-declared supported is not a positive proof.
    Conflicting entries never invalidate their independently checked opinions.
    """

    def __init__(self):
        self.values = defaultdict(lambda: defaultdict(set))
        self.conflicts = set()

    def add(self, grade_id, fact, evidence):
        for key in fact_keys(fact, evidence):
            values = self.values[grade_id][key]
            values.add(fact.positive)
            if len(values) > 1:
                self.conflicts.add(grade_id)

    def seed(self, packet, opinion=None):
        if not packet.get("grades"):
            return
        sources = grade_sources(packet, opinion)
        for grade in packet["grades"]:
            for raw in packet.get("facts", []):
                fact = ObservedFact.model_validate({k: v for k, v in raw.items() if k != "source"})
                self.add(grade["id"], fact, admitted_fact_source(raw, sources, opinion))


def opinion_sources(opinion):
    finding = opinion.finding
    sources = finding.evidence + finding.counter
    if finding.checked_support and finding.checked_support not in sources:
        sources = [*sources, finding.checked_support]
    return sources


def admitted_fact_source(raw, sources, opinion):
    # A verified single premise can be established by the service's actual
    # supplemental evidence rather than the initially unrelated citation.
    if opinion is not None and len(opinion.facts) == 1 and opinion.finding.checked_support:
        return opinion.finding.checked_support
    return sources[f"source.{raw['source']}"]


def grade_sources(packet, opinion=None):
    # IDs are server-built, not taken from the reply. Actual source context
    # remains private, but can disambiguate a clipped objective assertion.
    if opinion is not None:
        return {f"source.{i}": e for i, e in enumerate(opinion_sources(opinion))}
    return {
        row["source_id"]: Evidence.model_validate(
            {k: v for k, v in row.items() if k != "source_id"}
        )
        for row in packet.get("reason_sources", [])
    }


def witness_slice(witness, sources):
    source = sources.get(witness.source_id)
    end = witness.start + len(witness.quote)
    if not source or source.quote[witness.start : end] != witness.quote:
        return None
    return source.model_copy(
        update={
            "start": source.start + witness.start,
            "end": source.start + end,
            "quote": witness.quote,
        }
    )


def same_source(left, right):
    return (
        left.chapter_id == right.chapter_id
        and left.version == right.version
        and left.paragraph_id == right.paragraph_id
        and left.start <= right.start <= right.end <= left.end
    )


def direct_fact_values(fact, witness):
    """Only a complete, visible narrative statement can prove a new event.

    The existing conservative event reader recognizes explicit actions. Do
    not start that reader from a cut fragment or treat a match inside an
    unfinished/multi-clause sentence as having established its whole scope.
    Independently verified same-scope premises remain a separate proof path.
    """
    if (
        fact.channel != "objective"
        or witness.chapter_id is None
        or not witness.context
        or attributed_source(fact, witness)
    ):
        return set()
    context = witness.context
    if context.count(witness.quote) != 1:
        return set()
    start = context.index(witness.quote)
    end = start + len(witness.quote)
    # A bounded source excerpt may have lost its introducing or trailing
    # scope. If our visible context cannot show an independently complete
    # single statement, require an already established premise instead.
    # In particular, neither sentence position nor exact wording proves a
    # new event inside a multi-statement narrative frame.
    if witness.start - start != 0 or len(context) - witness.end >= CITATION_CONTEXT_RADIUS:
        return set()
    whole = context.rstrip()
    return {
        value
        for left, right, moment, value in events(fact, context, strict=True)
        if start <= left < right <= end
        and left == 0
        and right == len(whole) - 1
        and whole[right] in "。！!"
        and time_supports(moment, story_time(fact.time))
    }


def verified_grade_quote_coverage(audit, reason, sources):
    """Exactly cover the *actual* quotation and explicit non-source segments.

    A reviewer cannot omit a source-shaped occurrence or substitute another
    real quote. Source proof uses only exact current evidence slices. Editor
    notes were separately formed by the submission service and require the
    independent matching role and position, never source authorization.
    """
    spans = reason_spans(reason)
    if spans is None:
        return False
    sources_at = {s.start: s for s in spans if s.kind is None}
    editors = {(s.start, s.kind, s.text) for s in spans if s.kind is not None}
    seen = set()
    for quotation in audit.quotations:
        matching = [s for s in sources_at.values() if s.text == quotation.text]
        if quotation.start is None:
            if len(matching) != 1:
                return False
            position = matching[0].start
        else:
            position = quotation.start
        target = sources_at.get(position)
        if target is None or target.text != quotation.text or position in seen:
            return False
        if not all(
            (source := witness_slice(witness, sources)) is not None
            and source.quote == quotation.text
            for witness in quotation.sources
        ):
            return False
        seen.add(position)
    reported = {(m.start, m.kind, m.text) for m in audit.editorial_mentions}
    return (
        seen == sources_at.keys()
        and reported == editors
        and len(reported) == len(audit.editorial_mentions)
    )


def grade_claim_support(claim, witnesses, packet, sources, opinion):
    # Existing admitted structured facts remain usable only with the full
    # source that supported them, or with independently justified new slices.
    # A quote's display proof is not a fact proof, regardless of the
    # apparent assertion's equality with the source words.
    fact = claim.fact
    direct = set().union(*(direct_fact_values(fact, witness) for witness in witnesses))
    if (not fact.positive) in direct:
        return GRADE_FACT_CONFLICT
    for raw in packet.get("facts", []):
        prior = ObservedFact.model_validate({k: v for k, v in raw.items() if k != "source"})
        source = admitted_fact_source(raw, sources, opinion)
        if (
            fact_identity(prior) == fact_identity(fact)
            and prior.positive == fact.positive
            and any(same_source(w, source) for w in witnesses)
        ):
            return None
    if fact.positive in direct:
        return None
    return GRADE_INSUFFICIENT


def grade_audit_issue(check, grade, packet, ledger, opinion=None):
    audit = check.audit
    if (
        audit is None
        or audit.coverage != "complete"
        or audit.text != grade["reason"]
        or audit.score != grade["score"]
    ):
        return GRADE_INSUFFICIENT
    sources = grade_sources(packet, opinion)
    quotes = [source.quote for source in sources.values()]
    if unsafe_prose(check.reason, quotes):
        return GRADE_INSUFFICIENT
    if not verified_grade_quote_coverage(audit, audit.text, sources):
        return GRADE_INSUFFICIENT
    # Check exact echoes privately and scan only newly supplied assertions;
    # the originating grade reason has already passed its own guard.
    scan = audit.model_dump(mode="json")
    scan["text"] = ""
    for row in scan["quotations"]:
        # The actual displayed quotation and every exact source slice have
        # just been verified. Do not reinterpret it as newly authored prose.
        row["text"] = ""
    for row in scan["editorial_mentions"]:
        # Its role, exact displayed position and already-screened editorial
        # text have been independently accounted for. It proves no event.
        row["text"] = ""
    for row, claim in zip(scan["claims"], audit.claims, strict=True):
        if claim.assertion in audit.text:
            row["assertion"] = ""
    if unsafe_prose(scan, quotes):
        return GRADE_INSUFFICIENT
    claims = []
    for claim in audit.claims:
        if claim.assertion not in audit.text or claim.relation != "supported" or not claim.sources:
            return GRADE_INSUFFICIENT
        witnesses = [witness_slice(witness, sources) for witness in claim.sources]
        if any(w is None for w in witnesses):
            return GRADE_INSUFFICIENT
        claims.append((claim, witnesses))
    # Check the entire losslessly received typed claim set, never just the
    # first supporting assertion. Bind all witnesses before admitting a claim.
    for claim, witnesses in claims:
        for witness in witnesses:
            ledger.add(grade["id"], claim.fact, witness)
    if grade["id"] in ledger.conflicts:
        return GRADE_FACT_CONFLICT
    issues = [
        grade_claim_support(claim, witnesses, packet, sources, opinion)
        for claim, witnesses in claims
    ]
    if GRADE_FACT_CONFLICT in issues:
        return GRADE_FACT_CONFLICT
    return GRADE_INSUFFICIENT if any(issues) else None


def valid_grade_audit(check, grade, packet):
    ledger = GradeFacts()
    ledger.seed({**packet, "grades": [grade]})
    return grade_audit_issue(check, grade, packet, ledger) is None


def reconcile_selection(answer, group, *, final=True, opinions=None, grade_facts=None, placement_admissions=None):
    ids = {p["id"] for p in group}
    first = answer.first
    reasons = {choice.id: choice.reason for choice in answer.placements}
    disputed = {identity for dispute in answer.disputes for identity in dispute.ids}
    if (
        not disputed <= ids
        or not set(first) <= ids
        or len(first) != len(set(first))
        or set(reasons) != ids
        or len(reasons) != len(answer.placements)
        or any(
            row.arrangement is not None
            and row.arrangement != ("first" if row.id in first else "details")
            for row in answer.placements
        )
    ):
        raise ModelFailure("排序遗漏、重复或引用了未提交的意见")
    if placement_admissions is None:
        placement_admissions, _ = answer.establish_placement_intake(group)
    if set(placement_admissions) != ids:
        raise ModelFailure("排序理由的独立核对身份未完整对账")
    bound_reasons = {
        p["id"]: render_basis(placement_admissions[p["id"]], p) for p in group
    }
    held_reasons = {
        p["id"]: placement_admissions[p["id"]]
        for p in group if not bound_reasons[p["id"]]
    }
    # A placement cannot reverse the candidate it nominates, even if no
    # dispute was declared. Let the usual suspension logic pause its grades.
    conflicts = [
        Dispute(ids=[p["id"]], reason=CONFLICT)
        for p in group
        if p["id"] not in disputed and (
            independent_text_conflict(opinions[p["id"]].finding.model_dump(mode="json"), reasons[p["id"]])
            if opinions and p["id"] in opinions
            else opposite_direction(p.get("kind"), reasons[p["id"]])
        )
    ]
    held = disputed | {d.ids[0] for d in conflicts}
    eligible = [p for p in group if p["id"] not in held]
    eligible_first = [identity for identity in first if identity not in held]
    # Failure to prove a fresh rationale must not erase the old hard
    # contract: a proposed first screen that deliberately hides every core
    # finding is invalid, not permission for the fallback to accept it.
    if (eligible_first and any(p["impact"] == "core" for p in eligible)
            and not any(p["impact"] == "core" and p["id"] in eligible_first for p in eligible)):
        raise ModelFailure("影响核心取舍的意见全部被降到详情，首屏待核")
    first = [identity for identity in eligible_first if identity not in held_reasons]
    # A held rationale cannot determine placement. Preserve valid siblings,
    # fill only the missing already-requested slots from checked facts/impact/
    # nomination in stable input order, not the unsafe free reason.
    missing_slots = min(3, len(answer.first)) - len(first)
    if missing_slots > 0 and held_reasons:
        by_impact = {"core": 0, "scene": 1, "local": 2}
        candidates = sorted(
            (p for p in eligible if p["id"] not in first),
            key=lambda p: (by_impact.get(p["impact"], 3), not p.get("nominated", False)),
        )
        first.extend(p["id"] for p in candidates[:missing_slots])
    # Compare actual verified reasoning, never unverified free prose. An
    # exact already verified field can distinguish the two directions.
    reasons = {identity: value or "" for identity, value in bound_reasons.items()}
    if final and answer.first and (item := retained_nomination(eligible, first, reasons)):
        first.append(item["id"])
        reasons[item["id"]] = item["priority_reason"]
        placement_admissions[item["id"]] = {
            **placement_admissions[item["id"]], "origin": "server_retained_nomination",
            "status": "bound", "basis": [{"kind": "field", "field": "priority_reason"}],
        }
    if eligible and not answer.first:
        raise ModelFailure("存在有效意见但没有选出主判断")
    if (
        first
        and any(p["impact"] == "core" for p in eligible)
        and not any(p["impact"] == "core" and p["id"] in first for p in eligible)
    ):
        raise ModelFailure("影响核心取舍的意见全部被降到详情，首屏待核")
    # Public content remains the actual previously checked evaluation. The
    # destination is independently typed, rather than a free-form prefix.
    for p in group:
        identity = p["id"]
        reasons[identity] = render_basis(placement_admissions[identity], p) or HOLD_REASON
    expected = {(g["id"], p["id"]): (g, p) for p in group for g in p.get("grades", [])}
    seen = {}
    for check in answer.score_reviews:
        pair = (check.grade_id, check.opinion_id)
        if pair not in expected or pair in seen:
            raise ModelFailure("评分复核重复或引用了未提交的标准与意见")
        seen[pair] = check
    if grade_facts is None:
        grade_facts = GradeFacts()
        for packet in group:
            grade_facts.seed(packet, opinions.get(packet["id"]) if opinions else None)
    held_scores = {}
    for grade_id, opinion_id in sorted(expected):
        check = seen.get((grade_id, opinion_id))
        if not check:
            held_scores[grade_id] = "评分与理由尚未完成逐项复核，暂停评分"
        elif check.verdict != "compatible":
            held_scores[grade_id] = "评分与理由未能相互支持，暂停评分"
        elif issue := grade_audit_issue(
            check,
            *expected[(grade_id, opinion_id)],
            grade_facts,
            opinions.get(opinion_id) if opinions else None,
        ):
            held_scores[grade_id] = issue
    for grade_id in grade_facts.conflicts:
        held_scores[grade_id] = GRADE_FACT_CONFLICT
    # The model's new free dispute rationale is not itself independently
    # established. Preserve actual disputed identities and the hold state.
    disputes = [
        Dispute(ids=d.ids, reason="所列意见的事实或取舍存在待核分歧") for d in answer.disputes
    ]
    return Ranking(first, reasons, [*disputes, *conflicts], held_scores, held_reasons, placement_admissions)


async def rank(session, route, opinions, nominated=(), scores=()):
    """Reduce only after a complete, addressable ledger entry for each proposal."""
    available = [op for op in opinions if op.finding.status == "verified"]
    if not available:
        return Ranking([], {}, [])
    by_identity = {op.finding.id: op for op in available}
    packets = []
    for op in available:
        packet = op.packet()
        packet["alternative"] = op.finding.alternative
        packet["nominated"] = op.finding.id in nominated
        packet["reason_sources"] = [
            {
                "source_id": f"source.{i}",
                "quote": e.quote,
                "context": e.context,
                "chapter_id": str(e.chapter_id) if e.chapter_id else None,
                "version": e.version,
                "paragraph_id": str(e.paragraph_id),
                "start": e.start,
                "end": e.end,
            }
            for i, e in enumerate(opinion_sources(op))
        ]
        packet["grades"] = [
            {
                "id": s.id,
                "score": s.score,
                "reason": s.reason,
                "dimension": s.dimension,
                "criterion_id": s.criterion_id,
                "standard": next(
                    (
                        entry
                        for entry in session.state["settings"].get("standards", [])
                        if entry["id"] == s.criterion_id
                    ),
                    None,
                ),
            }
            for s in scores
            if s.score is not None and op.finding.id in s.finding_ids
        ]
        packets.append(packet)
    grade_facts = GradeFacts()
    for packet in packets:
        grade_facts.seed(packet, by_identity[packet["id"]])
    chosen = {}
    disputes = []
    held_scores = {}
    held_reasons = {}
    placement_proofs = {}
    level = 0
    while packets:
        chunks = list(groups(packets, session.rate.input_limit * 2 // 3))
        advanced = []
        requests = [
            ("priority", f"{level}.{i}", COMPARE, {
                "goal": session.request.goal,
                "criteria": session.request.criteria,
                "entries": chunk,
            }, Selection)
            for i, chunk in enumerate(chunks)
        ]
        if planner := getattr(session, "plan_resources", None):
            await planner(route, f"priority.{level}", requests)
        for i, chunk in enumerate(chunks):
            response, receipt = await session.invoke(route, *requests[i])
            admissions, private = response.establish_placement_intake(chunk)
            audit_receipt = None
            if private:
                request = ("placement_check", f"{level}.{i}", PLACEMENT_AUDIT,
                           {"placements": private}, PlacementAudit)
                if planner := getattr(session, "plan_resources", None):
                    await planner(route, f"placement.{level}.{i}", [request])
                audit, audit_receipt = await session.invoke(route, *request)
                apply_audit(response, chunk, admissions, audit)
            result = reconcile_selection(
                response,
                chunk,
                final=len(chunks) == 1,
                opinions=by_identity,
                grade_facts=grade_facts,
                placement_admissions=admissions,
            )
            held_reasons.update(result.held_reasons)
            placement_proofs.update(result.placement_proofs)
            chosen.update(result.choices)
            disputes.extend(result.disputes)
            held_scores.update(result.held_scores)
            await session.record(
                "seal",
                f"{route}.priority.{level}.{i}",
                {
                    "route": route,
                    "stage": "priority",
                    "receipt": receipt["id"],
                    "raw_answer_hash": receipt["answer_hash"],
                    "placement": selection_projection(response),
                    "placement_admissions": admissions,
                    "placement_audit_receipt": audit_receipt["id"] if audit_receipt else None,
                    "placement_audit_hash": audit_receipt["answer_hash"] if audit_receipt else None,
                },
            )
            by_id = {p["id"]: p for p in chunk}
            advanced.extend(by_id[identity] for identity in result.first)
        if len(chunks) == 1:
            return Ranking([p["id"] for p in advanced], chosen, disputes, held_scores, held_reasons, placement_proofs)
        if len(advanced) >= len(packets):
            raise ModelBlocked("无法在当前窗口内比较完整候选，请扩大已核窗口")
        packets = advanced
        level += 1
    return Ranking([], chosen, disputes, held_scores)


async def shortlist(session, lane):
    eligible = [op for op in lane.opinions if op.finding.status == "verified"]
    if not eligible:
        return []
    disputes = conflicting_facts(eligible)
    suspend(lane.opinions, disputes, [])
    eligible = [op for op in eligible if op.finding.status == "verified"]
    if len(packed([op.packet() for op in eligible])) <= session.rate.input_limit // 2:
        return eligible
    result = await rank(session, lane.route, eligible)
    if result.held_reasons:
        lane.gaps.append(f"{lane.route} 有 {len(result.held_reasons)} 项排序理由未获独立核对")
    suspend(lane.opinions, result.disputes, [])
    return [
        op for op in eligible if op.finding.id in result.first and op.finding.status == "verified"
    ]


def preview(lanes: list[ReviewLane]):
    return {
        "first_screen": [],
        "gaps": ["各路尚未全部交卷，仅供查看已核局部意见"],
        "findings": [
            op.finding.model_dump(mode="json")
            for lane in lanes
            for op in lane.opinions
            if op.finding.status == "verified"
        ],
        "assessments": [],
        "changes": [],
        "verdict": None,
        "simulation": None,
    }


def merge_duplicates(items, assessments, nominations):
    """Only identical scoped judgments can share a destination; keep route disagreements."""
    by_key = {}
    kept = []
    merged = {}
    for op in items:
        signature = digest(
            [
                op.finding.model_dump(mode="json", exclude={"id", "direction_proof"}),
                [f.model_dump() for f in op.facts],
                op.perspective,
                op.extent,
                op.impact,
                op.criterion_ids,
                op.cut,
            ]
        )
        if signature in by_key and op.finding.status == "verified":
            merged[op.finding.id] = by_key[signature]
        else:
            kept.append(op)
            by_key[signature] = op.finding.id
    for grade in assessments:
        grade.finding_ids = list(dict.fromkeys(merged.get(key, key) for key in grade.finding_ids))
    return kept, merged, {merged.get(key, key) for key in nominations}


def disposition(op, ranked):
    f = op.finding
    state = {
        "pending": "pending",
        "withdrawn": "withdrawn",
        "failed": "failed",
        "verified": "kept",
    }[f.status]
    if f.kind == "question" and f.status == "pending":
        state = "question"
    return {
        "id": f.id,
        "premises": [fact.model_dump(mode="json") for fact in op.facts],
        "original_receipt": op.source.split(".")[1],
        "impact": op.impact,
        "perspective": op.perspective,
        "status": state,
        "target_id": f.id,
        "reason": ranked.choices.get(f.id, f.reason) if f.status == "verified" else f.reason,
        "where": "first" if f.id in ranked.first else "detail",
    }


def same_conditions(raw):
    return {
        k: v
        for k, v in raw.items()
        if k
        not in {
            "operation_id",
            "revision",
            "memory_version",
            "allow_model",
            "allow_pro",
            "max_tokens",
        }
    }


def paragraph_key(finding, reference):
    return (
        finding["route"],
        reference["chapter_id"],
        reference["version"],
        reference["paragraph_id"],
    )


def comparable(old, proof, opinion, now):
    """Scope and text identify a comparison even if the quote's edges were moved."""
    if proof and (
        proof["perspective"] != opinion.perspective
        or proof["extent"] != opinion.extent
        or proof.get("cut") != opinion.cut
    ):
        return False
    subjects = [proposition(f) for f in proof.get("facts", [])]
    current = [proposition(f.model_dump()) for f in opinion.facts]
    if subjects and current:
        if not any(item in subjects for item in current):
            return False
    elif old["dimension"] != now["dimension"]:
        return False
    return any(same_passage(a, b) for a in old["evidence"] for b in now["evidence"])


REVERSAL_REASON = "同条件下相同依据方向反转，不稳定，需独立复核"


async def reversal_records(ctx, run_id):
    dependency = await latest(ctx, run_id, "dependency", "same_conditions")
    if not dependency:
        return {}
    return {r["current"]: r for r in dependency.payload["reversals"]}


async def same_task_editions(ctx, session):
    """Visit publications, including corrections, newest first. No parent can bypass a later hold."""
    state = session.state
    request = same_conditions(state["request"])
    model = await latest(ctx, session.run_id, "model_revision")
    revision = model.payload["value"] if model else None
    stmt = (
        in_book(ctx, "state")
        .where(
            Artifact.payload["kind"].as_string().in_(["review", "rereview"]),
            Artifact.payload["revision"].as_integer() == state["revision"],
            Artifact.payload["memory_version"].as_integer() == state["memory_version"],
            Artifact.payload["policy_ref"].as_string() == state["policy_ref"],
            Artifact.payload["template"].as_string() == state["template"],
            Artifact.payload["report_revision"].as_integer() > 0,
            # A paused job can resume after newer runs have already published.
            Artifact.scope_id != session.run_id,
        )
        .order_by(Artifact.created_at.desc(), Artifact.rev.desc())
    )
    for prior in await ctx.db.scalars(stmt):
        if same_conditions(prior.payload["request"]) != request:
            continue
        run_id = prior.scope_id
        actual = await latest(ctx, run_id, "model_revision")
        if (actual.payload["value"] if actual else None) != revision:
            continue
        edition = prior.payload["report_revision"]
        reports = list(
            await ctx.db.scalars(
                in_book(ctx, "report")
                .where(Artifact.scope_id == run_id, Artifact.rev.in_([edition, edition - 1]))
                .order_by(Artifact.rev.desc())
            )
        )
        if len(reports) != min(edition, 2):
            raise ModelFailure("同条件旧版报告缺失，无法复查稳定性")
        current = reports[0].payload
        previous = reports[1].payload if edition > 1 else {}
        yield run_id, edition, current, previous


async def indexed_claims(ctx, run_id, report, previous):
    # A correction to one claim cannot republish a stale decision on another.
    before = {f["id"]: f for f in previous.get("findings", [])}
    current = {f["id"]: f for f in report["findings"]}
    changed = [f for key, f in current.items() if f != before.get(key)]
    # A checked withdrawal also ends the old dispute, without approving a new opinion.
    changed.extend(
        {**old, "status": "withdrawn"} for key, old in before.items() if key not in current
    )
    holds = (
        await reversal_records(ctx, run_id)
        if any(f["status"] == "pending" for f in changed)
        else {}
    )
    known = defaultdict(dict)
    for f in changed:
        if f["kind"] not in {"keep", "revisit"}:
            continue
        hold = holds.get(f["id"]) if f["status"] == "pending" else None
        if f["status"] not in {"verified", "withdrawn"} and not hold:
            continue
        origin = previous if f["status"] == "withdrawn" else report
        proof = origin.get("basis", {}).get(f["id"], {})
        for anchor in f["evidence"]:
            known[paragraph_key(f, anchor)][f["id"]] = (f, proof, hold)
    return known


def compare_claim(item, now, known):
    """Only the last decision on this claim counts. An omission is not a decision."""
    related = {
        identity: previous
        for anchor in now["evidence"]
        for identity, previous in known[paragraph_key(now, anchor)].items()
    }
    matched = False
    for old, proof, hold in related.values():
        if not comparable(old, proof, item, now):
            continue
        matched = True
        if old["status"] == "withdrawn" or (not hold and old["kind"] == now["kind"]):
            continue
        # A shortened quotation cannot turn an old passage into a new counterexample.
        ranges = list(hold.get("ranges", [])) if hold else []
        for anchor in known_evidence(old):
            if (span := coordinates(anchor)) not in ranges:
                ranges.append(span)
        if any(additional_text(e, ranges) for e in now["counter"]):
            continue
        return True, {"previous": old["id"], "current": now["id"], "ranges": ranges}
    return matched, None


async def repeated_review(session, items, scores):
    # Only after all independent routes have submitted. Never send prior decisions to a reader.
    if session.state["kind"] not in {"review", "rereview"}:
        return []
    waiting = {
        op.finding.id: (op, op.finding.model_dump(mode="json"))
        for op in items
        if op.finding.status == "verified" and op.finding.kind in {"keep", "revisit"}
    }
    changes = []
    baseline = None
    async with session.job.context() as ctx:
        async for run_id, edition, report, previous in same_task_editions(ctx, session):
            if baseline is None:
                baseline = str(run_id)
                old_scores = {a["id"]: a["score"] for a in report["assessments"]}
            known = await indexed_claims(ctx, run_id, report, previous)
            for identity, (item, now) in list(waiting.items()):
                matched, hold = compare_claim(item, now, known)
                if matched:
                    del waiting[identity]
                if hold:
                    changes.append({**hold, "previous_run": str(run_id), "revision": edition})
            if not waiting:
                break
    if baseline is None:
        return []
    await session.record(
        "dependency",
        "same_conditions",
        {
            "stage": "stability",
            "previous_run": baseline,
            "reversals": changes,
            "scores": [
                {"id": a.id, "old": old_scores.get(a.id), "current_submission": grade_submission(a)}
                for a in scores
            ],
        },
    )
    return [Dispute(ids=[r["current"]], reason=REVERSAL_REASON) for r in changes]


async def publish(session, lanes, required_routes, *, revision_order=None, suspended=()):
    if [lane.route for lane in lanes] != required_routes:
        raise ModelFailure("缺少应交的独立首评，禁止合并")
    all_items = [item for lane in lanes for item in lane.opinions]
    correction = revision_order is not None
    if correction:
        order = {identity: i for i, identity in enumerate(revision_order)}
        if len(order) != len(all_items) or order.keys() != {op.finding.id for op in all_items}:
            raise ModelFailure("改判意见与原版保留及新交清单不一致")
        all_items.sort(key=lambda op: order[op.finding.id])
    scores = [score for lane in lanes for score in lane.assessments]
    nominees = {identity for lane in lanes for identity in lane.nominations}
    gaps = list(dict.fromkeys(gap for lane in lanes for gap in lane.gaps))
    failures = [item for lane in lanes for item in lane.failures]
    expected = sum(lane.count for lane in lanes)
    if len(all_items) + len(failures) != expected:
        raise ModelFailure("独立首评未完整对账")
    items, merged, nominated = merge_duplicates(all_items, scores, nominees)
    disputes = [*suspended, *conflicting_facts(items)]
    if not correction:
        disputes.extend(await repeated_review(session, items, scores))
    suspend(items, disputes, scores)
    joint = "revision_joint" if correction else "joint"
    ranked = await rank(session, joint, items, nominated, scores)
    suspend(items, ranked.disputes, scores)
    if ranked.held_reasons:
        gaps.append(f"有 {len(ranked.held_reasons)} 项排序理由未获独立核对，未用其新理由决定去向")
    for grade in scores:
        if grade.score is not None and grade.id in ranked.held_scores:
            grade.score = None
            grade.reason = ranked.held_scores[grade.id]
    pending = [
        op.finding.id
        for op in items
        if op.finding.status == "pending" and op.finding.kind != "question"
    ]
    lane_gaps = gaps.copy()
    if pending:
        gaps.append("关键前提待核，已暂停关联结论与分数。可在争议意见上发起独立复核")
    verified = {op.finding.id for op in items if op.finding.status == "verified"}
    by_id = {op.finding.id: op for op in items}
    for grade in scores:
        if grade.score is None:
            gaps.append(f"{grade.dimension} 暂无有效评分。{grade.reason}")
            continue
        if not grade.finding_ids or any(
            identity not in verified
            or by_id[identity].finding.route != grade.route
            or grade.criterion_id not in by_id[identity].criterion_ids
            for identity in grade.finding_ids
        ):
            raise ModelFailure("评分引用了未核实、不同路别或不同标准的依据")
    if any(identity not in verified for identity in ranked.first):
        raise ModelFailure("首屏包含未核判断")
    if not verified:
        gaps.append("没有足够依据形成定论")
    placement_projection = {}
    for op in items:
        if op.finding.status != "verified":
            continue
        proof = ranked.placement_proofs.get(op.finding.id)
        projected = project_public_placement(
            proof or {}, op.finding.model_dump(mode="json"), ranked.first
        )
        if projected is None:
            raise ModelFailure("正式编排理由无法从已核意见与实际去向重建")
        placement_projection[op.finding.id] = projected
        ranked.choices[op.finding.id] = projected["public_reason"]
    decisions = [*failures, *[disposition(op, ranked) for op in items]]
    decisions.extend(
        {
            "id": src,
            "status": "merged",
            "target_id": dest,
            "reason": "同路对象、条件、效果和原文完全一致",
        }
        for src, dest in merged.items()
    )
    unique = {d["id"] for d in decisions}
    if (
        len(decisions) != expected
        or len(unique) != expected
        or not nominees <= unique
        or any(not item["reason"] for item in decisions)
    ):
        raise ModelFailure("候选总数、去向或优先理由无法对账")
    for decision in decisions:
        await session.record("decision", decision["id"], decision)
    report = {
        "first_screen": ranked.first,
        "lane_gaps": lane_gaps,
        "reading_origin": str(session.run_id),
        "placement_projection": placement_projection,
        "gaps": list(dict.fromkeys(gaps)),
        "findings": [op.finding.model_dump(mode="json") for op in items],
        "assessments": [s.model_dump(mode="json") for s in scores],
        "checks": [item for lane in lanes for item in lane.inspections],
        "basis": {
            op.finding.id: {
                "facts": [f.model_dump(mode="json") for f in op.facts],
                "perspective": op.perspective,
                "extent": op.extent,
                "impact": op.impact,
                "criterion_ids": op.criterion_ids,
                "cut": op.cut,
            }
            for op in items
        },
        "simulation": None,
        "verdict": None,
        "changes": [],
        "dependencies": {
            op.finding.id: [
                digest([f.subject, f.predicate, f.object, f.time, f.channel]) for f in op.facts
            ]
            for op in items
        },
        "disputes": [d.model_dump(mode="json") for d in [*disputes, *ranked.disputes]],
    }
    await session.record(
        "seal",
        joint + ".published",
        {
            "stage": "reconciled",
            "route": joint,
            "candidates": expected,
            "unique": len(items),
            "merged": len(merged),
            "failed": len(failures),
            "first": ranked.first,
            "nominations": sorted(nominees),
            "pending": pending,
            "score_holds": ranked.held_scores,
            "report_hash": digest(report),
            **({"first_review_counts": {
                "original_candidates": sum(len(lane.original_dispositions) for lane in lanes),
                "original_verified": sum(sum(v == "verified" for v in lane.original_dispositions.values())
                                         for lane in lanes),
                "revision_attempted": sum(len(lane.revision_dispositions) for lane in lanes),
                "revision_retained": sum(sum(v == "retained" for v in lane.revision_dispositions.values())
                                         for lane in lanes),
                "omission_retained": sum(len(lane.omission_ids) for lane in lanes),
                "omission_ids": sorted(i for lane in lanes for i in lane.omission_ids),
            }} if all(lane.collect_revisions for lane in lanes) else {}),
        },
    )
    return report
