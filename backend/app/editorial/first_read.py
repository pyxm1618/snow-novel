"""S1. Blind, ordered reads and clean prefix rereads. No draft or rubric input."""

from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import (
    ConfigDict,
    Field,
    JsonValue,
    SkipValidation,
    StringConstraints,
    field_serializer,
    field_validator,
)

from .contracts import Contract, Simulation
from .intake import original_json
from .policy import ModelFailure, digest
from .reading import (
    Locator,
    Scope,
    ScopeError,
    Span,
    citation,
    describe,
    reconcile,
    tail,
    windows,
)
from .session import Session

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=280)]
ROLES = {
    "literary": "文学编辑。找出最改变人物、叙事距离、语气或情绪的动作、省略或顺序。主动找值得留和值得重看的写法。",
    "commercial": "商业网文编辑。读者进来等什么？哪处改变选项、代价、期待或兑现？离开时有什么具体理由翻页或走神？找值得留和重看之处。",
    "free": "开放审读。假如只留给作者一条具体意见，选哪处？读到它前后有何不同？没有额外发现可留空。",
    "focused": "先按行文观察行动、信息来源、决定和情绪变化，暂不预设评价标准。",
    "independent": "根据所见独立审读，不预设存在问题。指出改变体验的位置，查清能推翻观察的条件。",
    "reader": "这是模拟体验。描述此刻感兴趣、困惑、疲劳或触动的具体文字，读完想知道什么。不代表真实读者。",
}
READER_PROFILES = {
    "general": "普通连载读者",
    "plot": "关注情节推进的读者",
    "emotion": "关注人物情感的读者",
    "mystery": "关注谜面与线索的读者",
}
BLIND = """按行文顺序阅读 core。carry 只用来衔接，notes 只来自本路前文。逐字读到本轮结束，绝不猜已写后文。
在 note 中区分已明示、可推断、猜测与未知。effects 记录短引文及引起的变化，queries 只列能动摇判断的查证对象和反例。
如有承接，seam 须重新连读交界处的原文，核实指代、对白、停顿和否定；否则填空字符串。turns 可标注最关键揭晓的新增短句。
scenes 按自然场景列锚点（首末 ref），留意实际可选方案、决定者、执行者、否决权、代价与后果、承诺及阅读变化，区分有变化、无变化、无机会和未知。
每个 effect 先说读到该处前后体验如何改变，而非仅概括剧情。主动留意具体亮点以及在选择、转折、动机、情感递进和潜台词上缺少变化的段落；不要为凑数虚构缺点。分辨作者可能有意拖延与无新信息的重复，保留不同读法的原句。没有额外发现时相关数组可空。此时不评分。"""


class Probe(Contract):
    question: Short
    terms: list[Short] = Field(min_length=1, max_length=8)


LookupPurpose = Literal[
    "source_check", "chronology", "identity", "perspective", "counterexample",
    "promise_delivery", "causality", "comparison",
]


class ReadProbe(Probe):
    purpose: LookupPurpose = "source_check"


@dataclass(frozen=True, slots=True)
class LookupHint:
    """Private search input. Only the source projector may expose its result."""

    id: str
    origin: Literal["read", "discover", "lookup"]
    probe: Probe
    source_unit: str | None = None
    source_hash: str | None = None

    @property
    def purpose(self) -> LookupPurpose:
        return self.probe.purpose if isinstance(self.probe, ReadProbe) else "source_check"


class Scene(Contract):
    first: str
    last: str
    topic: Short
    involved: list[Short]
    options: Short | None = None
    veto: Short | None = None
    consequence: Short | None = None
    promise: Short | None = None
    decider: Short
    actor: Short
    cost: Short
    change: Short
    opportunity: Literal["changed", "unchanged", "none", "unknown"]


class Effect(Contract):
    source: Locator
    effect: Short


class Read(Contract):
    note: Short
    note_sources: list[Locator] = Field(default_factory=list, max_length=8)
    effects: list[Effect] = Field(max_length=16)
    queries: list[ReadProbe] = Field(max_length=12)
    turns: list[Locator] = Field(max_length=3)
    seam: str = Field(max_length=300)
    scenes: list[Scene] = Field(max_length=100)


class ReadIntake(Contract):
    """Required outer object; individual observations are original JSON.

    The wire still advertises the expected typed units. All internal units
    must be admitted independently before use, never by mere collection.
    """
    model_config = ConfigDict(title="Read")
    note: SkipValidation[Short]
    note_sources: list[SkipValidation[Locator]] = Field(default_factory=list, max_length=8, strict=True)
    effects: list[SkipValidation[Effect]] = Field(max_length=16, strict=True)
    queries: list[SkipValidation[ReadProbe]] = Field(max_length=12, strict=True)
    turns: list[SkipValidation[Locator]] = Field(max_length=3, strict=True)
    seam: SkipValidation[Annotated[str, StringConstraints(max_length=300)]]
    scenes: list[SkipValidation[Scene]] = Field(max_length=100, strict=True)

    @field_validator("note", "note_sources", "effects", "queries", "turns", "seam", "scenes")
    @classmethod
    def raw_values(cls, value):
        return original_json(value)

    @field_serializer("note", "note_sources", "effects", "queries", "turns", "seam", "scenes")
    def private_values(self, value) -> JsonValue:
        return value


class Impression(Contract):
    note: Short
    question: Short
    effects: list[Effect] = Field(min_length=1, max_length=8)
    seam: str = Field(max_length=300)


class Contrast(Contract):
    comparison: Short


class AtCut(Contract):
    """Private cutoff observation; source projection is performed separately."""
    known: SkipValidation[Short]
    uncertain: SkipValidation[Short]
    sources: list[SkipValidation[Locator]] = Field(max_length=6, strict=True)
    uncertainty_kind: SkipValidation[LookupPurpose] = "source_check"
    uncertainty_sources: list[SkipValidation[Locator]] = Field(default_factory=list, max_length=6, strict=True)

    @field_validator("known", "uncertain", "sources", "uncertainty_kind", "uncertainty_sources")
    @classmethod
    def raw_values(cls, value):
        return original_json(value)

    @field_serializer("known", "uncertain", "sources", "uncertainty_kind", "uncertainty_sources")
    def private_values(self, value) -> JsonValue:
        return value


@dataclass
class ReadPass:
    route: str
    batches: list[list[Span]]
    notes: list[ReadIntake | Read | Impression]
    gaps: list[str]
    turns: dict[int, list[dict]]
    intake: dict[int, dict] = field(default_factory=dict)


def routes_for(session: Session):
    if session.state["kind"] == "verify":
        return ["independent"]
    return {
        "reader": ["reader"],
        "focused": ["focused"],
        "full": ["literary", "commercial", "free"],
    }[session.request.mode]


async def plan(session, scope):
    batches = windows(scope.target, session.window)
    reconcile(scope.target, batches)
    prefix = windows(scope.lead, session.window)
    reconcile(scope.lead, prefix)
    routes = routes_for(session)
    await session.record(
        "plan",
        "main",
        {
            "labels": [describe(b) for b in batches] + scope.missing_target,
            "prefix_labels": [describe(b) for b in prefix] + scope.missing_prefix,
            "routes": routes,
            "target": [row.anchor() for row in scope.target],
            "core_windows": len(batches) * len(routes),
            "core_utf8_bytes": sum(len((r.separator + r.text).encode()) for r in scope.target),
        },
    )
    return batches, routes


def validate_read(answer, core, carry):
    if carry and not answer.seam.strip():
        raise ModelFailure("片段接缝尚未复核")
    for effect in answer.effects:
        citation(effect.source, core)
    if isinstance(answer, Read):
        for locator in answer.note_sources:
            citation(locator, core)
        ordered = {s.ref: i for i, s in enumerate(core)}
        for scene in answer.scenes:
            if (
                scene.first not in ordered
                or scene.last not in ordered
                or ordered[scene.first] > ordered[scene.last]
            ):
                raise ScopeError("场景越过本次阅读范围")
        for turn in answer.turns:
            citation(turn, core)


def read_instruction(session, route):
    prompt = ROLES[route]
    if route == "independent":
        focus = session.state.get("focus", {}).get("perspective", "")
        if focus in ROLES and focus != "independent":
            prompt += ROLES[focus]
    if route == "reader":
        prompt += (
            READER_PROFILES[session.request.reader_profile]
            + "。在 note 中保留截止处的感受，question 写最关心的问题。"
        )
    if session.request.scope == "outline":
        prompt += "只评大纲中的构思、目标承接与出场条件，不当作已写事实。"
    return prompt + (
        "只读 core，carry 只作前后衔接。effects 引用本片原句。核对接缝，在 seam 记下变化，无接缝填空字符串。"
        if route == "reader"
        else BLIND + "\n初读仅提交尚未独立核对的观察，按要求逐项提供合法对象；每项 effect 和 note_sources 绑定本片原句；note 没有材料时 note_sources 可空。禁止供应拟采用的新正文、推测无证平台数据。notes 中只带本路前一片已经定位的原文，不是已核实结论。"
    )


async def read_route(session, scope, batches, route):
    gaps = []
    prompt = read_instruction(session, route)
    lead = windows(scope.lead, session.window)
    previous = []
    prev_receipt = None
    notes = []
    retained = []
    confirmed = []
    intake = {}
    for phase, parts in [("prefix", lead), ("read", batches)]:
        for index, core in enumerate(parts):
            carry = tail(previous)
            payload = {
                "core": [r.visible() for r in core],
                "carry": [r.visible() for r in carry],
                "notes": retained,
            }
            answer, receipt = await session.invoke(
                route,
                phase,
                index,
                prompt,
                payload,
                Impression if route == "reader" else ReadIntake,
            )
            if not isinstance(answer, ReadIntake):
                validate_read(answer, core, carry)
            sealed = {
                "stage": phase,
                "route": route,
                "index": index,
                "receipt": receipt["id"],
                "input_ref": receipt["input_hash"],
                "attempt": receipt["attempt"],
                "core_ranges": [s.anchor() for s in core],
                "carry_ranges": [s.anchor() for s in carry],
                "prev_receipt": prev_receipt,
            }
            if isinstance(answer, ReadIntake):
                from .read_guard import prepare_read

                units, bodies, shapes, sources, valid_turns = prepare_read(answer, core, carry)
                invalid = shapes | sources
                # Raw text remains in the private answer receipt. The public
                # initial-read seal proves delivery/identity, not semantics.
                sealed.update(
                    status="collected",
                    raw_digest=receipt["raw_wire_sha256"],
                    raw_answer_hash=receipt["answer_hash"],
                    shape_holds=sorted(shapes),
                    source_holds=sorted(sources),
                    units=[
                        {k: u[k] for k in ("id", "kind", "content_hash")} for u in units
                    ],
                )
                if phase == "prefix" and invalid:
                    gaps.append("前文初读有未核定位，仅保留原文衔接")
                if phase == "read":
                    intake[index] = {
                        "receipt": receipt["id"],
                        "core_ranges": sealed["core_ranges"],
                        "carry_ranges": sealed["carry_ranges"],
                        "carry": carry,
                        "source_holds": invalid,
                        "turns": valid_turns,
                    }
                # The next blind read can carry literal original references,
                # never an unaudited free-text model statement.
                retained = [
                    *retained[-1:],
                    {
                        "original": [
                            citation(Locator.model_validate(bodies[key]["source"]), core).model_dump(mode="json")
                            for key in bodies if key.startswith("effects.") and key not in invalid
                        ],
                        "last": core[-1].ref,
                    },
                ]
            else:
                # A reader simulation is a subjective sample, not verified
                # world knowledge. The receipt is private and next blind read
                # carries only actually witnessed source text.
                original = [
                    citation(e.source, core).model_dump(mode="json") for e in answer.effects
                ]
                sealed.update(
                    status="simulated_impression", subjective_only=True,
                    raw_digest=receipt["raw_wire_sha256"], raw_answer_hash=receipt["answer_hash"],
                    evidence=original,
                )
                retained = [*retained[-1:], {"original": original, "last": core[-1].ref}]
            await session.record("seal", f"{route}.{phase}.{index}", sealed)
            prev_receipt = receipt["id"]
            previous = core
            if phase == "read":
                confirmed.append(core)
                notes.append(answer)
                await session.progress(route, index + 1)
            else:
                await session.progress(route + ".prefix", index + 1)
    reconcile(scope.target, confirmed)
    await session.record(
        "seal",
        f"{route}.read",
        {
            "stage": "read_sealed",
            "route": route,
            "prev_receipt": prev_receipt,
            "count": len(confirmed),
            "gaps": gaps,
        },
    )
    return ReadPass(route, batches, notes, gaps, {}, intake)


async def revisit_turns(session, scope: Scope, reading: ReadPass):
    """One fresh prefix per nominated turning point. Candidate text goes only to step two."""
    from .evidence_projection import project_cut

    seen = set()
    for index in range(len(reading.notes)):
        for _, turn in reading.intake[index]["turns"]:
            if len(seen) >= 8:
                reading.gaps.append("额外截点超过单轮上限，剩余转折未回读")
                return
            hit = citation(turn, reading.batches[index])
            before, new = scope.before(turn.model_copy(update={"start": hit.start}))
            if (turn.ref, new.start) in seen:
                continue
            seen.add((turn.ref, new.start))
            earlier = None
            pieces = windows(before, session.window)
            reconcile(before, pieces)
            for i, batch in enumerate(pieces):
                contents = {"core": [s.visible() for s in batch], "notes": earlier}
                answer, receipt = await session.invoke(
                    reading.route,
                    "cut",
                    f"{len(seen)}.{i}",
                    "到此能确定什么，还有什么疑问？sources 只绑定本次 core 的逐字原文；"
                    "不能确定的疑问选择 uncertainty_kind 并可附 uncertainty_sources。"
                    "自由判断仅私有留存，对外只封存实际原文和不确定属性。",
                    contents,
                    AtCut,
                )
                earlier, cut_gaps = project_cut(answer, batch)
                reading.gaps.extend(cut_gaps)
                await session.record(
                    "seal",
                    f"{reading.route}.cut.{len(seen)}.{i}",
                    {
                        "stage": "cut_reread",
                        "route": reading.route,
                        "input_ref": receipt["input_hash"],
                        "receipt": receipt["id"],
                        "ranges": [s.anchor() for s in batch],
                        "raw_answer_hash": receipt["answer_hash"],
                        "raw_wire_sha256": receipt["raw_wire_sha256"],
                        "note": earlier,
                        "gaps": cut_gaps,
                    },
                )
            update, call = await session.invoke(
                reading.route,
                "revealed",
                len(seen),
                "只看新增句，说明它改变了谁的认识，有哪些仍不能确定。"
                "sources/uncertainty_sources 只引用新增句，指明不确定类型；"
                "自由判断仅留私有收件，后续只使用可定位原文与不确定属性。",
                {"before": earlier, "added": new.visible()},
                AtCut,
            )
            projected, reveal_gaps = project_cut(update, [new])
            reading.gaps.extend(reveal_gaps)
            comparison = {
                "cut_id": f"turn.{len(seen)}",
                "before": earlier,
                "added": new.visible(),
                "after": projected,
            }
            reading.turns.setdefault(index, []).append(comparison)
            await session.record(
                "seal",
                f"{reading.route}.revealed.{len(seen)}",
                {
                    "stage": "after_cut", "route": reading.route, "receipt": call["id"],
                    "raw_answer_hash": call["answer_hash"], "raw_wire_sha256": call["raw_wire_sha256"],
                    "gaps": reveal_gaps, **comparison,
                },
            )
    if session.request.end:
        last = reading.batches[-1][-1]
        terminal = {"cut_id": "selected", "ref": last.ref, "offset": last.end}
        await session.record(
            "seal",
            f"{reading.route}.selected",
            {"stage": "selected_cut", "route": reading.route, **terminal},
        )
        reading.turns.setdefault(len(reading.batches) - 1, []).append(terminal)


async def simulate(session, reading: ReadPass):
    last = reading.notes[-1]
    profile = session.request.reader_profile
    # The author's words enter only after the first impressions have been committed.
    goal = session.request.goal
    frozen = {"impression": last.note, "question": last.question}
    source = [citation(e.source, reading.batches[-1]) for e in last.effects]
    if goal:
        result, _ = await session.invoke(
            "reader",
            "comparison",
            0,
            "对照已封存的模拟感受与创作意图，简述一致或落差。不得倒改首次感受或预测真实行为。",
            {
                "sealed": frozen, "sealed_role": "simulated_subjective_impression_not_verified_facts",
                "sources": [
                    {"ref": e.source.ref, "start": proof.start, "sep": "", "text": proof.quote}
                    for e, proof in zip(last.effects, source, strict=True)
                ],
                "intention": goal,
            },
            Contrast,
        )
        comparison = result.comparison
    else:
        comparison = "没有提供作者意图，未作对照。"
    value = Simulation(profile=profile, **frozen, comparison=comparison, evidence=source)
    await session.record(
        "seal",
        "reader.final",
        {
            "stage": "simulation",
            "route": "reader",
            "result_hash": digest(value.model_dump(mode="json")),
        },
    )
    return value.model_dump(mode="json")
