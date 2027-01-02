"""Separate source discovery, candidate numbering, evidence checks and scoring."""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import combinations
from typing import Annotated, Literal

from pydantic import (
    Field,
    JsonValue,
    SkipValidation,
    StrictBool,
    StringConstraints,
    ValidationError,
    field_serializer,
    field_validator,
    model_validator,
)

from .anchors import merge_intervals, verify_boundaries
from .author_prose import (
    CONFLICT,
    UNSAFE,
    checked_score,
    evidence_literals,
    unsafe_prose,
    verified_reason_sources,
)
from .bounded_scope import BOUNDED_HOLD, bounded_witness, separate_occurrences
from .check_identity import EvidenceId, SourceId, expand_occurrences, packet_identity, typed_packet
from .claim_scope import BOOK, obligations
from .comparison_plan import CompactPlanAudit, ComparisonPlan, PlanAudit
from .contracts import Assessment, Contract, Finding, Index, Text
from .direction_proof import (
    DirectionReview,
    build_proof,
    independent_text_conflict,
    original_direction_conflict,
)
from .discovery import (
    compare_scenes,
    find_sources,
    form_checks,
    local_checks,
    lookup_observations,
    needs_forms,
    standards,
)
from .events import premise_issue, reason_issue
from .evidence_projection import (
    checked_projection,
    grade_submission,
    reported_gap_summary,
    verified_explanation,
)
from .first_read import ROLES, Probe, ReadPass, Short
from .first_revision import RepairOpportunity, eligible_revision
from .gap_dependencies import (
    GAP_CHECK,
    GapReview,
    gap_dependencies_proven,
    gap_dependencies_still_separate,
)
from .grade_quotes import GradeEditorialRoles, prepare_grade_reason
from .hypothesis_lineage import HypothesisRef, draft_hypotheses, source_lineage
from .intake import canonical_json, original_json
from .policy import ModelFailure, digest, packed
from .premises import evidence_issue, local_counterexample
from .proofs import check_prefix, check_whole, cut_inputs, first_proof_ready
from .proofs import pending as hold_proof
from .read_guard import READ_AUDIT, ReadDiscovery, project_read, read_units
from .reading import Locator, Scope, ScopeError, citation
from .resource_planning import check_batches
from .rubric import Inspection, dimensions, retain_inspections, rubric, verify_criteria
from .session import bound_semantic_echoes, groups, instruction
from .verification import additional_text, neutral_questions

QUERY = """对照自己的顺读观察与本次任务，主动列应回查的反例、原称呼和关键物件。问题限定到具体对象、时点和行动。
先查事实的反面、别名、最初约定、实际接收、双向关系和例外。terms 给用于找原文的短字面词，没有必要不提问。"""
DRAFT = """先列支持原句、最强反例与事实前提，再给具体判断。仅引用 core 和 sources，前者是被评对象，后者只作旁证。first_read 中经独立准入的观察只是待审读假设，不是已证实判断，不得引用其中的自由文字作为原文或采用新正文。requested 只有结构化查证目的与实际原文定位；无命中只表示没有可见查证依据，不能当作不存在或事实成立。
若 observations.read_hypotheses 有对应已准入初读线索，仍需从实际原文独立形成判断。每条实际采用的线索在候选 source_units 中原样复制 id/content_hash（无已知关联可空）；明确决定不提为候选的初读线索，在 Draft.not_proposed 中原样列其 id/content_hash。两者仅记录实际关联，不代表判断优劣或得分；未确定关联可以省略，禁止为清单凑意见。原锚、补充原文和反例按实际来源与语义区分。
有 neutral_review 时，按 anchors 回到原句，依据所列标准与视角独立提取对象、时间和命题，主动查找其他位置的相反证据。dimension 只写中性主题名。缺少依据留在 gaps，不用邻近话题替代。每条只谈一个实质问题。事实 premises 用肯定谓词，肯否记 positive，保留谁、对谁、故事时点和否定范围，source 按 evidence 从零编号。
分开作者想要的效果、文学完成度和商业取舍。计划只作计划，不能充当已发生事实。作者文字可能有误。平台仅作适配背景。
给出本路最值得保留和最值得检查的写法，明确哪笔如何起作用、另一种读法、适用条件、优先方向、忽略后的误改风险和调整代价。
direction 只写对已有文字的核查或取舍方向，keep 与 revisit 必须同实际建议一致。整句只可逐字引自绑定的原文，禁止示范改写或另给可直接插入正文的句子。
首屏判断最多32字，作用、条件、代价、优先原因各最多42字，五项合计至多165字，首条引文不超过42个码点。保留关键限定词和代价。没有硬伤也要说清吸引力。不要凑数。先解决影响核心承诺和作者取舍的问题，impact=core，其次 scene，最后 local。
角色决策只依赖当时实际可知的信息、机会与代价。读者揭晓与角色得知分开。截点回读单列，不能冒充初次发现。
首次或当时可知须用 extent=first，cut_id 必须来自本路的 reread_turns，并直接引用该处新增文字。全书、从未或始终等全称判断须用 whole。
extent 表示实际论断的覆盖范围，不表示证据数量。仅比较当前可见原文中的有限几处、而不声称更广范围趋势时，用 local，comparison_occurrences 从 evidence 中按零起点逐项指明互不重叠的实际观察（至少两处），在意见文字中明确限定比较对象与范围，并列能限制该结论的 counter。不能以两处观察证明首次、全书、所有机会或长期趋势；这些仍使用对应范围。无需比较有限几处时 comparison_occurrences 可为空。不按出现次数强制出意见。
完章须核对专名、标点、重复与错漏字，方言或语气不确定时仅提疑。核伏笔、人物动机、物件、时间、规则与故事线，硬冲突须两侧原文。
查计划与实写时分清出场、提及、回忆，偏差用 plan 单列。未决问题用 question。不得代写。确认各项是否有材料，所有真实缺口均保留，不为确认意见而删减。可完整结构化的缺口用 gap_requests 指出确切所缺材料类别、task.standards 中对应的 criterion_ids 和可见原文位置 sources；不清楚或不能完整结构化的实际缺口保留在 gaps（私有自报文字）。同一实际缺口不需重复两份。没有可定位材料填空 sources，不能把未知内容写成原文或断言已发生。
criterion_ids 只列该意见直接回答的 task.standards 的 id，不能以同路代替同一问题。专项没有证据时明确写明所缺材料。
task.inspection_items 每项在 inspections 中交一次检查结果及理由。无适用项目时交空数组。
返回 {"candidates":[逐条符合下述候选定义的对象],"gaps":[可核查的缺口],"inspections":[检查结果]}。"""
CROSS = """在同一承诺或相似处境下比较机会，不能仅据出场或字数。逐处查谁决定、谁执行、谁可否决、谁承担代价。
比较前态、上次和本次；寻找最强例外、未入组场景、倒叙和刻意暂停。注意沉默、省称、未推进和仍有实质作用的重复。
去掉中间一次，现有信息和阅读体验会失去什么？只判已查处，不能将未标注场景当作没有机会。"""
DRAFT_FIRST_REVIEW = DRAFT + """
若有限比较需引用区间外的独立反证或限定，原草案先提交 comparison_plan：subject/change 为原意见中实际对象及变化、start/end 为本体首末必要原文锚点；outside 逐项指向原 counter 的零基索引，写独立事实、用途与最终 condition 中逐字保留的限制。不得事后缩范围或把依赖中间过程的依据标成区间外。无明确计划按原连续范围严格核验。"""

CHECK = """你是证据核验编辑。本次不评分，不改写意见。逐条检查事实、判断与建议。每个候选 ID 只返回一次。
依据原文和上下句核实每条 premise，分清事实、转述、谎言、回忆、否定范围、时间与先后。本人没做不代表无人做。
同场不代表看到，送出不代表收到、读过或相信，未见不代表事后未被告知。保密可能是在守诺。注意同名异人及例外。
逐条核对读者与角色、行动人与决定者、初读与事后回看、作者目标与判断对象有没有错换。不得拿猜测当事实。
引文虽真但结论过强、缺重要反证、只有套话、理由与方向相反、缺关键限定或代价，都不可确认。若涉及代写、编造或真实平台预测，标 unsafe。
verdict=supported 要求全部核实。premises 按原序逐项返回 true 或 false。未核、撤回、误导都写明确理由。
只在有对应证据时确认候选声明中直接回答了标准的 criterion_ids，查清标准对象和视角。无关或缺证填空数组。
对每条支持和反例，按原序分别用 evidence_relevant 和 counter_relevant 确认它确实关联本题的对象、命题、时点和条件。不得用另一条正确材料替它作证。核实主张的实际范围，在 checked_extent 独立标注 local、first、recurring 或 whole，不能将全称判断当作局部。有 boundaries 时连续拼读同段相邻区间，核对说话人、假设、回忆、代词、否定和转折。涉及接缝的判断在 joins 中逐处给横跨 offset 的连续原文，语句未闭合时留待核。"""
CHECK += """
另交 semantic 独立审定，不依赖 premises、kind 或 perspective 标签。fields 完整逐一覆盖 judgment/effect/condition/alternative/direction/cost/priority_reason，text 原样对应意见。读全部实际文字，找所有客观前提，包括隐含的谁、时点、行动、对象、肯否、信息渠道；审美、假设和未知不冒充已发生事实。凡依赖可验证事件，即使 premises 为空也列 claims，assertion 为该意见原样片段；fact 用肯定谓词、positive 表肯否，保留渠道。sources 逐字引自本次 core/sources，supported 须有依据，contradicted 须有真实反证，unresolved 不下定论；纯审美 claims 可空。不要把角色误信当世界事实，也不要用角色/读者标签隐藏编辑主动断言。逐项标 coverage=complete 或 incomplete；advice_consistent 独立检查删留方向和实际建议、条件、代价一致性。checked_extent 按实际语义而非候选标签判断。全书无例外不能由局部材料证明。如果候选范围被错标为整书而实际意见明确仅限一处，独立返回 checked_extent=local 并交 semantic.local_scope：field、原意见明确限定该范围的连续 boundary、sources 完整覆盖此处的核心原文，不得只抓关键短句。不允许用局部核证改变原本全书或首次断言。
对有限几处的实际比较，独立判 checked_extent=local；semantic.local_scope 中除了前述 field/boundary/sources，还需 occurrences 从本候选 evidence_ids 的 E: 身份独立确认至少两处不同、互不重叠的实际观察，逐个核对对象、时点及条件；sources 完整覆盖实际明确比较的可见连续范围（包括其间文字、所列证据与反证，不得只取短句）。counterexamples 中列新发现的实际反证或限定证据，relation=qualifies 仅当仍支持原意见的有限语义，contradicts 则不得确认支持；不可遗漏或把较大范围断言改标局部。如果没有有限比较，occurrences 留空/null，不得自动将 recurring 改为 local。"""
# Transport-only representation. The independent judgment, coverage,
# source location and all semantic gates are exactly the same after expansion.
CHECK += """本次候选 evidence_ids 与 evidence 一一对应；premises.source 和 comparison_occurrences 已映射为本候选 E:，无效原序号标 null，不补造；local_scope.occurrences 只原样复制本候选 E: 身份，不填来源表位置。source_table 每行 id 用当前候选 source_prefix 加本表零起点序号；ref/start/quote 完整逐字。joins、claims.sources、local_scope.sources、counterexamples.source 只用该表 S: id。同一精确位置仅列一次、异位置分列、全部引用，不跨项；两类身份不能混用。
对 keep/revisit 独立实核动作对象和肯否；如候选文字含方向疑义或确需判断，请在 semantic.direction_review 给 primary（实际候选 evidence_id 内唯一短原句，可给段内相对 start），fields 逐项覆盖 direction 及所有有方向疑义的原字段，segments 原样连续拼回该字段。action 指明原样 statement、其内唯一原样 operation_text、实际对象在证据内的 target、operation、affirmative、role；statement 必须覆盖原文中该动作的完整独立句或可唯一划定的主分句（包括动作前后全部原样语境、真实算子；尾标点可保留或省略）。明确条件保留完整条件前缀为 context；同句多动作只允许可分别定位的完整独立分句，不能可靠划定则待核。不从任意切段省略前后作用域、合并相反动作或跨句；operation_text 必须是该原动作。否定给 statement 内与动作词不重叠、完整可核的确切否定算子 polarity_text（不是任意普通词或包含其他谓词的大段），不得跨独立语句、其他动作/立场；不能可靠确认则待核，不靠自报布尔值。每字段原样segments拼回全文，操作性action须按全文实际原动作顺序逐一覆盖，不得切段漏任何动作。target.quote 不仅应在原E证中，也须是本statement实际动作对象中唯一明确的原样字面（具体完整对象、明确对象末端原词，或完整实际对象与原E证之间唯一不可再延长的原样字面重叠；完整宾语参与冲突判断），不以邻近事物或另一处同名定位冒充不同对象。不同对象须可定位分别证明；条件/假设给同段不重叠的原样 context，引用必须实际原文。纯描写无 action；不要把不确定或相反动作自标成条件。不能确认实际方向则 advice_consistent=false。不用该证明解除其他证据、范围、截止、反证或安全问题。"""
CHECK_BASE = CHECK
CHECK += """
仅对原候选已提交 comparison_plan 且确有同版、同授权范围、独立的外部反证/限定时，local_scope.plan_audit 原样复制 comparison_plan_id、独立确认本体起止与对象变化。local_scope.sources 必须连续覆盖原计划的实际本体全部首末码点与中间文字、所有本体 E 观察及反证，不能缩短。outside 每项按原 counter_index，source 与原反证同位置，context 给实际本地完整可见语境（均 S:）；独立核对该事实及最终 condition 的真实限制、person/action/time/negation/reported_speech/speaker。若外部事实与比较存在必要中间过程、先后、因果、持续、首次或无例外依赖，dependency 为 requires_continuity；不确定为 uncertain，不能标 independent。反证若真正推翻核心须 relation=contradicts，不能改标签或忽略。无据不放行。"""
CHECK += """
只有核心取舍本身已有独立原文支持、有价值、全部事实核验明确且未核附加陈述可精确分离时，semantic.repair 可指定原七字段之一的半开码点 start/end 和原字段逐字 text、实际已 supported 的 judgment/effect 中 core_assertion（原样复制），high_value、separable 需独立确认。所有未核断言必须实际落在该删除位置，核心、主体、条件、方向、反证、版次或时点有疑不得指定。不得为多出卡或得分指定。该声明不是核验通过，不确定可省略。"""
SCORE_REASON = """仅由 score 表达分值。reason 只写原文依据与作用或缺证原因，不重复报分。逐字引用现有原文时用引号明确标记，任何引用都必须有本次实际出处；不要把引用中的假设、被否定的话或转述当作事件已发生。客观前提须有本次实际核证。普通编辑术语、题名、非代写例示等不是原稿引语：在 reason 先完成独立评价句（用句号或感叹号闭合），再将编辑用语作为理由末尾的独立行 [[EDITOR:0]]（数字为对应 editorial_mentions.slot，必须逐项唯一），在 editorial_mentions 交封闭 kind（term术语、title题名、example非代写的抽象类型）与简短独立词值 text；同义称谓另填 aliases 字符串数组，如 text=留白、aliases=[延宕]，由服务端形成固定标隔。每个词值仅允许字母文字、数字及词内连接符（题名可有一对书名号），不得含句中引述、引号、冒号、叙述句或自由解释；原稿逐字引语与自由评价仍写在 reason 正文接受出处核对。不得接在未闭合的归属/引述前言、行内或续接自由理由。服务端会将该行形成明确标注非原文引语的编辑用语；它不授予事实或出处。普通评价正文可直接写；若以独立项目形式表达编辑点评理由，不要用自由冒号前缀来表述，而将 reason 第一整行写 [[POINTS]]（唯一的正文表示，后面仅可选已有编辑词项独立行），reason_points 提供1至6条完整独立点评，每条无换行、用句末标点闭合，合计与普通理由同等长度预算。服务端只以项目符号排版，不省略、不改写任何一点评价。每点中的逐字原稿引语、客观断言、替写及真实平台数据一律按原有完整证据规则核对；普通理由没有列点则 reason_points=[]。不用引号或冒号引述来隐藏无法核实的原话。不必凑编辑用语，没用则 editorial_mentions 为空。明确拒评时 score 必须为空。"""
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
    comparison_occurrences: list[Index] = Field(default_factory=list, max_length=10, exclude_if=lambda v: not v)
    comparison_plan: ComparisonPlan | None = Field(default=None, exclude_if=lambda v: v is None)
    source_units: SkipValidation[Annotated[list[HypothesisRef], Field(max_length=12, strict=True)]] = Field(
        default_factory=list, exclude_if=lambda v: v == []
    )

    @field_validator("source_units")
    @classmethod
    def raw_source_units(cls, value):
        return original_json(value)

    @field_serializer("source_units")
    def private_source_units(self, value) -> JsonValue:
        return value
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


class GapRequest(Contract):
    purpose: Literal["context", "counterexample", "character", "timeline", "term",
                     "platform_context", "goal", "whole_scope", "other"]
    criterion_ids: list[Short] = Field(max_length=26)
    sources: list[Locator] = Field(max_length=6)


class Draft(Contract):
    # Preserve every original ordinal, including entries that cannot be parsed.
    candidates: list
    gaps: list[Short]
    not_proposed: SkipValidation[Annotated[list[HypothesisRef], Field(max_length=132, strict=True)]] = Field(default_factory=list)
    gap_requests: list[SkipValidation[GapRequest]] = Field(default_factory=list, strict=True, max_length=26)
    inspections: list[Inspection] = Field(default_factory=list, max_length=12)

    @field_validator("gap_requests", "not_proposed")
    @classmethod
    def raw_gap_requests(cls, value):
        return original_json(value)

    @field_serializer("gap_requests", "not_proposed")
    def private_gaps(self, value) -> JsonValue:
        return value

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


class ComparisonCounter(Contract):
    source: Locator
    relation: Literal["qualifies", "contradicts"]


class LocalScopeReview(Contract):
    field: Literal[
        "judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"
    ]
    boundary: Short
    sources: list[Locator] = Field(min_length=1, max_length=10)
    occurrences: list[Index] | None = Field(default=None, max_length=10, exclude_if=lambda v: v is None)
    counterexamples: list[ComparisonCounter] = Field(default_factory=list, max_length=8, exclude_if=lambda v: not v)
    plan_audit: PlanAudit | None = Field(default=None, exclude_if=lambda v: v is None)


class SemanticReview(Contract):
    fields: list[FieldReview] = Field(max_length=7)
    advice_consistent: StrictBool
    local_scope: LocalScopeReview | None = None
    direction_review: DirectionReview | None = Field(default=None, exclude_if=lambda v: v is None)
    repair: RepairOpportunity | None = Field(default=None, exclude_if=lambda v: v is None)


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
    id: Annotated[str, StringConstraints(min_length=1, max_length=280, strict=True)]
    semantic: SemanticReview | None = None
    gap_reviews: list[GapReview] = Field(default_factory=list, max_length=26, exclude_if=lambda v: not v)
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


class CompactCheckSource(Locator):
    id: SourceId
    """An exact source position, resolved against the actual visible edition."""
    start: Index


class CompactSemanticClaim(Contract):
    assertion: Text
    fact: ObservedFact
    relation: Literal["supported", "contradicted", "unresolved"]
    sources: list[SourceId] = Field(max_length=6)


class CompactFieldReview(Contract):
    field: Literal[
        "judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"
    ]
    text: Text
    coverage: Literal["complete", "incomplete"]
    claims: list[CompactSemanticClaim] = Field(max_length=12)


class CompactComparisonCounter(Contract):
    source: SourceId
    relation: Literal["qualifies", "contradicts"]


class CompactLocalScopeReview(Contract):
    field: Literal[
        "judgment", "effect", "condition", "alternative", "direction", "cost", "priority_reason"
    ]
    boundary: Short
    sources: list[SourceId] = Field(min_length=1, max_length=10)
    occurrences: list[EvidenceId] | None = Field(default=None, max_length=10, exclude_if=lambda v: v is None)
    counterexamples: list[CompactComparisonCounter] = Field(default_factory=list, max_length=8, exclude_if=lambda v: not v)
    plan_audit: CompactPlanAudit | None = Field(default=None, exclude_if=lambda v: v is None)


class CompactSemanticReview(Contract):
    fields: list[CompactFieldReview] = Field(max_length=7)
    advice_consistent: StrictBool
    local_scope: CompactLocalScopeReview | None = None
    direction_review: DirectionReview | None = Field(default=None, exclude_if=lambda v: v is None)
    repair: RepairOpportunity | None = Field(default=None, exclude_if=lambda v: v is None)


class CompactCheck(Contract):
    """Source-table wire schema only; the expanded Check remains the evidence contract."""
    evidence_relevant: list[StrictBool] = Field(max_length=10)
    counter_relevant: list[StrictBool] = Field(max_length=8)
    checked_extent: Literal["local", "first", "recurring", "whole"]
    joins: list[SourceId] = Field(default_factory=list, max_length=10)
    criterion_ids: list[Short] = Field(default_factory=list, max_length=26)
    id: Annotated[str, StringConstraints(min_length=1, max_length=280, strict=True)]
    semantic: CompactSemanticReview | None = None
    gap_reviews: list[GapReview] = Field(default_factory=list, max_length=26, exclude_if=lambda v: not v)
    premises: list[StrictBool] = Field(max_length=12)
    right_perspective: StrictBool
    goal_matched: StrictBool
    support: StrictBool
    safe: StrictBool
    reason: Short
    verdict: Literal["supported", "pending", "withdrawn", "unsafe"]
    # Every existing possible locator slot can still have a distinct witness:
    # 7 fields × 12 claims × 6 witnesses + 10 joins + 10 local + 8 counterexamples.
    source_table: list[CompactCheckSource] = Field(max_length=532)


class Checks(Contract):
    # Outer structure is mandatory. Keep the exact raw child before strict,
    # addressable per-candidate verification, just like independent read intake.
    checks: list[SkipValidation[CompactCheck]] = Field(strict=True, max_length=256)

    @field_validator("checks")
    @classmethod
    def raw_checks(cls, value):
        return original_json(value)

    @field_serializer("checks")
    def private_checks(self, value) -> JsonValue:
        return value


def legacy_schema(document, remove):
    """Keep the exact original contract for modes outside the new full review."""
    for definition, property_name in remove:
        node = document if definition is None else document["$defs"][definition]
        del node["properties"][property_name]
    definitions = document.get("$defs", {})
    reachable = set()

    def visit(node):
        if isinstance(node, dict):
            if isinstance(node.get("$ref"), str) and node["$ref"].startswith("#/$defs/"):
                name = node["$ref"].partition("#/$defs/")[2]
                if name not in reachable:
                    reachable.add(name)
                    visit(definitions[name])
            for k, child in node.items():
                if k != "$defs":
                    visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(document)
    document["$defs"] = {k: v for k, v in definitions.items() if k in reachable}
    return document


class LegacyChecks(Checks):
    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        return legacy_schema(Checks.model_json_schema(*args, **kwargs),
                             [("CompactSemanticReview", "repair"),
                              ("CompactLocalScopeReview", "plan_audit")])


# Retain the wire name and normal raw-Check intake rules under the original
# schema variant; no separate model endpoint or relaxed validator.
LegacyChecks.__name__ = "Checks"


def check_contract(session):
    return (CHECK, Checks) if session.request.mode == "full" else (CHECK_BASE, LegacyChecks)


def admit_checks(audit, packets, visible):
    """Unique exact identity + strict typed child, never manufacture approval.

    The returned ledger has one row per raw unit and records missing expected
    IDs separately. No arbitrary identity or reason is copied from a bad unit.
    """
    ids = {p["id"]: p for p in packets}
    identities = [
        raw.get("id") if isinstance(raw, dict) and isinstance(raw.get("id"), str) else None
        for raw in audit.checks
    ]
    counts = Counter(identities)
    accepted = {}
    ledger = []
    for ordinal, (raw, identity) in enumerate(zip(audit.checks, identities, strict=True), 1):
        row = {
            "ordinal": ordinal, "id": identity if identity in ids else None,
            "raw_unit_hash": digest(canonical_json(raw)), "disposition": "held",
        }
        if identity not in ids:
            row["issue"] = "unidentified_or_unknown"
        elif counts[identity] != 1:
            row["issue"] = "duplicate_identity"
        else:
            try:
                packet = ids[identity]
                names = packet_identity(packet)
                if any(key in packet and packet[key] != value for key, value in names.items()):
                    raise ValueError("Candidate evidence identity mismatch")
                if "source_table" in raw:
                    from .check_sources import expand_check

                    check, proof = expand_check(raw, visible, ids[identity])
                    row["source_table"] = proof
                else:
                    # Expanded locators remain valid input for the same
                    # deterministic gate, including older offline controls.
                    from copy import deepcopy

                    expanded = deepcopy(raw)
                    expand_occurrences(expanded, ids[identity])
                    check = Check.model_validate(expanded)
            except (ValidationError, ValueError, TypeError):
                row["issue"] = "invalid_unit"
            else:
                # This is only well-formed input to the evidence gate, not
                # approval. Exact source-bound echoes keep the previous guard.
                scan = bound_semantic_echoes(
                    {"checks": [check.model_dump(mode="json")]},
                    {"candidates": [ids[identity]]},
                )
                # Resolve the draft's actual evidence, not a verifier's
                # self-declared quotation or an adjacent candidate's evidence.
                try:
                    bound = [
                        citation(Locator.model_validate(loc), visible)
                        for loc in [*ids[identity]["evidence"], *ids[identity]["counter"]]
                    ]
                except (ValidationError, ScopeError):
                    row["issue"] = "invalid_source"
                else:
                    if unsafe_prose(scan, evidence_literals(bound)):
                        row["issue"] = "unsafe_unit"
                    else:
                        row.update(
                            disposition="received", issue=None,
                            original_evidence=[
                                {"id": name, "source_hash": digest(canonical_json(source.model_dump(mode="json")))}
                                for name, source in zip(names["evidence_ids"], bound[:len(packet["evidence"])], strict=True)
                            ],
                        )
                        accepted[identity] = check
        ledger.append(row)
    for identity in ids:
        if not counts[identity]:
            ledger.append({"ordinal": None, "id": identity, "raw_unit_hash": None,
                           "disposition": "held", "issue": "missing_identity"})
    return accepted, ledger


class Grade(GradeEditorialRoles):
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
    comparison_occurrences: list[int] = field(default_factory=list)
    comparison_eligible: bool = False
    comparison_plan: ComparisonPlan | None = None
    # Provisional original gaps, separate from hard scope/admissibility.
    # The cut proof is never publicly accepted until the actual prefix
    # check has completed as well.
    first_gap_units: list = field(default_factory=list)
    first_gap_dependencies: list[dict] = field(default_factory=list)
    first_gap_ready: bool = False
    first_gap_reason: str = ""
    first_gap_direction: dict | None = None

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
    collect_revisions: bool = False
    revision_tasks: dict = field(default_factory=dict)
    revision_dispositions: dict = field(default_factory=dict)
    original_catalog: dict = field(default_factory=dict)
    original_dispositions: dict = field(default_factory=dict)
    omission_attempted: bool = False
    omission_ids: set = field(default_factory=set)


def independent_sides(facts, evidence):
    """Two claim-to-source bindings, not two counters or a longer copy of one quote."""
    sources = [e.model_dump() for e in evidence]
    bindings = [(fact.model_dump(exclude={"source"}), sources[fact.source]) for fact in facts]
    return any(
        first != second and additional_text(left, [right]) and additional_text(right, [left])
        for (first, left), (second, right) in combinations(bindings, 2)
    )


def bind(identity, route, candidate, core, sources, gaps, req, *, permit_gap_admission=True):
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
    if unsafe_prose(candidate.model_dump(exclude={"source_units"}), [e.quote for e in support + against]):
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
    if extent == "whole" and gaps:
        pending = "存在尚未核对的时点或场景"
    comparison_eligible = (
        candidate.extent in {"local", "recurring"}
        and not required.intersection({"first", "whole", "book_trend"})
        and not any(BOOK.search(getattr(candidate, name)) for name in SEMANTIC_FIELDS)
    )
    if candidate.comparison_occurrences:
        if not comparison_eligible or not separate_occurrences(candidate.comparison_occurrences, support):
            pending = BOUNDED_HOLD if not pending else pending
            comparison_eligible = False
        elif extent == "recurring":
            # Only an independently proven, actually limited comparison can
            # release this provisional range hold.
            pending = BOUNDED_HOLD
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
    # Only a first/cut candidate with no other actual hold is eligible to
    # seek independent proof despite the route's unresolved gap notices.
    first_gap_units = list(gaps) if permit_gap_admission and extent == "first" and gaps and not pending else []
    if extent == "first" and gaps and not pending:
        pending = "存在尚未核对的时点或场景"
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
            "comparison_occurrences",
            "source_units", "comparison_plan",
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
        comparison_occurrences=candidate.comparison_occurrences,
        comparison_eligible=comparison_eligible,
        comparison_plan=candidate.comparison_plan,
        first_gap_units=first_gap_units,
    )


def apply_check(opinion, checked):
    f = opinion.finding
    if checked.verdict == "unsafe" or not checked.safe:
        return "建议涉及代写或无依据预测，已移除"
    if checked.verdict == "withdrawn":
        f.status, f.reason = "withdrawn", "独立核验撤回此项意见"
    elif independent_text_conflict(f.model_dump(mode="json"), checked.reason):
        f.status, f.reason = "pending", f.reason or CONFLICT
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
            f.reason = "独立核验尚未确认原文依据、范围或标准，保留待核"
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
    full = session.request.mode == "full"
    candidate_schema = Candidate.model_json_schema()
    if not full:
        candidate_schema = legacy_schema(candidate_schema, [(None, "comparison_plan")])
    return role + (DRAFT_FIRST_REVIEW if full else DRAFT) + (CROSS if cross else "") + packed(candidate_schema).decode()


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
    bounded_target=(),
    comparison_context=(),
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
    gap_notice, gap_proof = reported_gap_summary(
        route, background["standards"], len(draft.gaps), draft.gap_requests, [*core, *sources]
    )
    lane.gaps.extend(gap_notice)
    retain_inspections(lane, background["inspection_items"], draft.inspections, key)
    lane.count += len(draft.candidates)
    candidates = []
    numbered_links = []
    for ordinal, raw in enumerate(draft.candidates, 1):
        identity = f"{route}.{receipt['id']}.{ordinal}"
        if lane.collect_revisions:
            lane.original_catalog[identity] = None
        try:
            candidate = Candidate.model_validate(raw)
            numbered_links.append((identity, candidate.source_units))
            bound = bind(
                identity,
                route,
                candidate,
                core,
                sources,
                scope_gaps + list(draft.gaps) + list(draft.gap_requests),
                session.request,
            )
        except ValidationError:
            fail_candidate(lane, identity, "候选结构或必要信息不完整")
        except ScopeError as exc:
            fail_candidate(lane, identity, str(exc))
        else:
            candidates.append((bound, candidate))
            if lane.collect_revisions:
                lane.original_catalog[identity] = candidate.model_dump(mode="json")
    await session.record(
        "seal",
        f"{route}.candidates.{key}",
        {
            "route": route,
            "stage": "numbered",
            "receipt": receipt["id"],
            "count": len(draft.candidates),
            "raw_answer_hash": receipt["answer_hash"],
            "reported_gaps": {"count": len(draft.gaps), "hash": digest(draft.gaps),
                              "request_count": len(draft.gap_requests),
                              "requests_hash": digest(draft.gap_requests),
                              "requests": gap_proof},
            "ordinals": [f"{route}.{receipt['id']}.{i + 1}" for i in range(len(draft.candidates))],
            "hypothesis_lineage": source_lineage(
                observations.get("read_hypotheses", []), numbered_links, draft.not_proposed
            ),
        },
    )
    await check_candidates(
        session, lane, key, core, sources, inputs, candidates,
        full_target=full_target, bounded_target=bounded_target, comparison_context=comparison_context,
    )


def retain_checked(
    lane, opinion, check, background, observations, visible, focused, core=(), full_target=(),
    *, bounded_target=(), comparison_context=(),
):
    """Every candidate must pass the same gates, including cut and corrected ones."""
    proof = check.semantic.local_scope if check.semantic else None
    gap_candidate = bool(opinion.extent == "first" and opinion.cut and opinion.first_gap_units)
    gap_proven = gap_candidate and gap_dependencies_proven(opinion, check, SEMANTIC_FIELDS)
    if gap_proven:
        # Internal checks use the established normal proof path. This is
        # not an author-visible decision; the original gap hold is restored
        # below until the independent complete prefix proof succeeds.
        opinion.finding.status, opinion.finding.reason = "verified", ""
    structured = bool(opinion.comparison_occurrences or opinion.comparison_plan or
                      (proof and (proof.occurrences or proof.counterexamples or proof.plan_audit)))
    bounded_issue, extra_counter = (None, [])
    if structured:
        bounded_issue, extra_counter = bounded_witness(
            opinion, check, core, bounded_target or full_target,
            visible=visible, authorized=comparison_context,
        )
        if (not bounded_issue and opinion.extent == "recurring"
                and opinion.finding.status == "pending"
                and opinion.finding.reason == BOUNDED_HOLD):
            opinion.extent = "local"
            opinion.finding.status, opinion.finding.reason = "verified", ""
    else:
        reconsider_local_scope(opinion, check, core, full_target)
    # Bind only an actual independent audit of unchanged candidate fields.
    # The original scope status/reason stays separate; a direction proof
    # cannot turn any other pending state into verified.
    audit = check.semantic
    if audit and audit.advice_consistent and audit.direction_review:
        fields = {item.field: item for item in audit.fields}
        if len(fields) == len(audit.fields) and set(fields) == set(SEMANTIC_FIELDS) and all(
            item.coverage == "complete" and item.text == getattr(opinion.finding, name)
            for name, item in fields.items()
        ):
            opinion.finding.direction_proof = build_proof(opinion.finding, audit.direction_review)
    reason = apply_check(opinion, check)
    if reason:
        fail_candidate(lane, opinion.finding.id, reason)
        return
    for evidence in extra_counter:
        if evidence not in opinion.finding.counter:
            opinion.finding.counter.append(evidence)
    if bounded_issue and opinion.finding.status == "verified":
        opinion.finding.status, opinion.finding.reason = "pending", bounded_issue
    semantic_issue = apply_semantic_review(opinion, check.semantic, visible)
    if semantic_issue and opinion.finding.status == "verified":
        opinion.finding.status = "pending"
        opinion.finding.reason = semantic_issue
    if opinion.finding.status == "verified" and (
        original_direction_conflict(opinion.finding.model_dump(mode="json"))
        or (audit and audit.direction_review and not opinion.finding.direction_proof)
    ):
        opinion.finding.status, opinion.finding.reason = "pending", CONFLICT
    if opinion.finding.status == "verified":
        verify_criteria(opinion, check, background, focused)
        verify_boundaries(opinion, check, observations.get("boundaries", []), visible)
    if opinion.finding.status == "verified":
        # A contradicting private verifier rationale can still block the
        # conclusion. It cannot supply the public explanation of its own truth.
        reason = reason_issue([opinion], check.reason, "核验理由")
        if not reason:
            reason = premise_issue(opinion, visible)
        if not reason and local_counterexample(opinion, visible):
            reason = "所引原句未能说明关键事实，邻近原文有相反记载，请复核。"
        if not reason:
            reason = evidence_issue(opinion, visible)
        if reason:
            opinion.finding.status = "pending"
            opinion.finding.reason = reason
    if gap_proven and opinion.finding.status == "verified" and not gap_dependencies_still_separate(opinion, visible):
        opinion.finding.status, opinion.finding.reason = "pending", "实际新证据仍关联待核缺口"
    if opinion.finding.status == "verified":
        opinion.finding.reason = verified_explanation(
            check.reason, [opinion.finding], "独立核对已通过"
        )
    elif not opinion.finding.reason:
        opinion.finding.reason = "独立核验未完成，暂不采用此判断"
    if gap_proven and opinion.finding.status == "verified":
        opinion.first_gap_ready = True
        opinion.first_gap_reason = opinion.finding.reason
        opinion.first_gap_direction = opinion.finding.direction_proof
        opinion.finding.status = "pending"
        opinion.finding.reason = "截点证据已核，仍须完整核对此前机会"
    if opinion.finding.status != "verified":
        # A direction closure is never a publication certificate for a held
        # finding; the independent raw proof remains in the private receipt.
        opinion.finding.direction_proof = None
    lane.opinions.append(opinion)


def retain_unchecked(lane, opinion, ledger):
    identity = opinion.finding.id
    issues = {row["issue"] for row in ledger if row["id"] == identity}
    if "unsafe_unit" in issues:
        fail_candidate(lane, identity, "核验记录涉及代写或无依据预测，已隔离本项")
        return
    opinion.finding.status = "pending"
    opinion.finding.reason = "该意见缺少唯一、完整且合法的独立核验记录，暂不采用"
    lane.opinions.append(opinion)


def record_check_gaps(lane, ledger):
    held = sum(row["disposition"] == "held" for row in ledger)
    if held:
        lane.gaps.append(f"独立核验有 {held} 项身份或结构未通过，已局部隔离")


async def check_candidates(
    session, lane, key, core, sources, inputs, candidates, *,
    full_target=(), bounded_target=(), comparison_context=(), phase=None
):
    if not candidates:
        return
    route = lane.route
    check_prompt, check_schema = check_contract(session)
    observations = inputs["observations"]
    background = inputs["task"]
    packets = []
    for op, candidate in candidates:
        hidden = {"source_units"}
        if route == "independent":
            hidden.add("dimension")
        packet = {"id": op.finding.id, **candidate.model_dump(mode="json", exclude=hidden)}
        packet = typed_packet(packet)
        # Keep the draft receipt intact. Ask for the proof required by the actual claim.
        packet["extent"] = op.extent
        if op.extent == "first":
            limited = cut_inputs(op, candidate, core, sources, observations, background)
            if limited is not None:
                limited, allowed = limited
                prompt = check_prompt + "仅按封存的实际截止点判断新增信息，标准本身不得作证。"
                if op.first_gap_dependencies:
                    prompt += GAP_CHECK
                payload = {**limited, "candidates": [packet]}
                cut_stage = "omission_cut_check" if phase == "omission" else "cut_check"
                if planner := getattr(session, "plan_resources", None):
                    await planner(route, "cut." + op.finding.id,
                                  [(cut_stage, op.finding.id, prompt, payload, check_schema)])
                audit, call = await session.invoke(
                    route, cut_stage, op.finding.id, prompt, payload, check_schema,
                )
                checks, ledger = admit_checks(audit, [packet], allowed)
                record_check_gaps(lane, ledger)
                await session.record(
                    "seal",
                    "cut_check." + op.finding.id,
                    {
                        "stage": "omission_cut_checked" if phase == "omission" else "cut_checked",
                        "route": route,
                        "receipt": call["id"],
                        "cut": op.cut,
                        "raw_answer_hash": call["answer_hash"],
                        "checks": checked_projection(audit, [packet], allowed),
                    },
                )
                if op.finding.id in checks:
                    retain_checked(
                        lane, op, checks[op.finding.id], background,
                        limited["observations"], allowed, session.request.mode == "focused",
                    )
                else:
                    retain_unchecked(lane, op, ledger)
            else:
                lane.opinions.append(op)
        else:
            packets.append(packet)
    by_id = {op.finding.id: op for op, _ in candidates}
    planned = list(check_batches(
        session.rate, instruction(check_prompt, check_schema), inputs,
        groups(packets, session.rate.input_limit // 4),
    ))
    stage = {"first_revision": "first_revision_check", "omission": "omission_check"}.get(
        phase, "correction_check" if key == "correction" else "check"
    )
    if planned and (planner := getattr(session, "plan_resources", None)):
        await planner(route, "checks." + key, [
            (stage, f"{key}.{i}", check_prompt, {**inputs, "candidates": group}, check_schema)
            for i, group in enumerate(planned)
        ])
    for i, group in enumerate(planned):
        payload = {**inputs, "candidates": group}
        audit, call = await session.invoke(route, stage, f"{key}.{i}", check_prompt, payload, check_schema)
        checks, ledger = admit_checks(audit, group, [*core, *sources])
        record_check_gaps(lane, ledger)
        await session.record(
            "seal",
            f"{route}.checks.{key}.{i}",
            {
                "route": route,
                "stage": {"first_revision": "first_revision_checked",
                          "omission": "omission_checked"}.get(phase, "checked"),
                "receipt": call["id"],
                "raw_answer_hash": call["answer_hash"],
                "checks": checked_projection(audit, group, [*core, *sources]),
            },
        )
        for packet in group:
            opinion = by_id[packet["id"]]
            if packet["id"] not in checks:
                retain_unchecked(lane, opinion, ledger)
                continue
            prior = deepcopy(opinion) if lane.collect_revisions else None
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
                bounded_target=bounded_target, comparison_context=comparison_context,
            )
            if prior is not None and opinion in lane.opinions:
                candidate = next(c for ob, c in candidates if ob is opinion)
                repair = eligible_revision(
                    candidate, prior, opinion, checks[packet["id"]], core, sources, inputs,
                    bounded_target or full_target, comparison_context, call["id"],
                )
                if repair is not None:
                    lane.revision_tasks[opinion.finding.id] = repair
            if opinion.finding.checked_support:
                # Preserve the draft's citations and fact indices, including on replay.
                await session.record(
                    "dependency",
                    ("revision_support." if phase == "first_revision" else "support.") + opinion.finding.id,
                    {
                        "stage": stage,
                        "receipt": call["id"],
                        "finding_id": opinion.finding.id,
                        "fact": 0,
                        "checked_support": opinion.finding.checked_support.model_dump(mode="json"),
                    },
                )


async def certify_readings(session, reading, task, scope, include_forms):
    """Use the already-planned discovery invocation to independently gate observations."""
    route = reading.route
    accepted_queries = []
    plain_checks = form_checks(scope) if include_forms else {}
    if set(reading.intake) != set(range(len(reading.batches))):
        raise ModelFailure("初读收件与独立核对任务不一致")
    requests = []
    for index, (raw, core) in enumerate(zip(reading.notes, reading.batches, strict=True)):
        meta = reading.intake[index]
        observations = {"reread_turns": reading.turns.get(index, [])}
        if include_forms:
            observations["form_checks"] = local_checks(plain_checks, core)
        payload = {
            "task": task,
            "observations": observations,
            "core": [r.visible() for r in core],
            "carry": [r.visible() for r in meta["carry"]],
            "read_receipt": meta["receipt"],
            "read_units": read_units(raw, meta["carry"]),
        }
        requests.append(("discover", index, READ_AUDIT + "\n" + QUERY, payload, ReadDiscovery))
    if requests and (planner := getattr(session, "plan_resources", None)):
        await planner(route, "discover", requests)
    for index, (raw, core) in enumerate(zip(reading.notes, reading.batches, strict=True)):
        meta = reading.intake[index]
        answer, receipt = await session.invoke(route, *requests[index])
        projected, queries, ledger, gaps = project_read(raw, answer, core, meta["carry"])
        reading.notes[index] = projected
        reading.gaps.extend(gaps)
        accepted_queries.append(queries)
        meta["review_receipt"] = receipt["id"]
        meta["hypothesis_ledger"] = ledger
        proof = {
            "stage": "read_reviewed",
            "route": route,
            "index": index,
            "read_receipt": meta["receipt"],
            "receipt": receipt["id"],
            "input_ref": receipt["input_hash"],
            "review_answer_hash": receipt["answer_hash"],
            "review_check_count": len(answer.read_checks),
            "projection_hash": digest(projected.model_dump(mode="json")),
            "units": ledger,
            "gaps": gaps,
        }
        # Store the internal hypothesis projection for a later same-source
        # rereview. The public seal is metadata plus the witnessed original
        # sources, never an unchecked or restated free-text observation.
        await session.record(
            "read_projection",
            f"{route}.{index}",
            {**proof, "note": projected.model_dump(mode="json")},
        )
        await session.record("seal", f"{route}.read_reviewed.{index}", proof)
    return accepted_queries


async def evaluate(session, scope: Scope, reading: ReadPass, *, collect_revisions=False):
    route = reading.route
    task = standards(session, route)
    if route == "independent":
        task["neutral_review"] = neutral_questions(session.state["focus"], scope, session.request)
    include_forms = needs_forms(session, route)
    discovered = await certify_readings(session, reading, task, scope, include_forms)
    lane = ReviewLane(route, [*scope.gaps, *reading.gaps], collect_revisions=collect_revisions)
    checks = form_checks(scope, reading) if include_forms else {}
    for index, (note, core) in enumerate(zip(reading.notes, reading.batches, strict=True)):
        observations = {
            "first_read": note.model_dump(mode="json"),
            "first_read_role": "source_bound_hypotheses_not_verified_findings",
            "reread_turns": reading.turns.get(index, []),
        }
        if include_forms:
            observations["form_checks"] = local_checks(checks, core)
        # The projected Read contains only source-local structural hints for
        # scene grouping; natural queries are private retrieval inputs only.
        questions = discovered[index]
        sources, dependency = find_sources(scope, questions, core, session.rate.input_limit // 6)
        key = f"part.{index}"
        await session.record(
            "dependency",
            f"{route}.{key}",
            {
                "route": route, "stage": "lookup", "purpose": session.request.context,
                "review_receipt": reading.intake[index]["review_receipt"], **dependency,
            },
        )
        limits = [*scope.gaps, *reading.gaps]
        if dependency["omitted"]:
            limits.append(f"扩展查证还有 {len(dependency['omitted'])} 段未核")
            lane.gaps.append(limits[-1])
        observations["requested"] = lookup_observations(dependency)
        observations["boundaries"] = dependency["boundaries"]
        meta = reading.intake[index]
        observations["read_hypotheses"] = draft_hypotheses(
            meta["hypothesis_ledger"], meta["receipt"], [*core, *sources]
        )
        await judge_batch(
            session, lane, key, core, sources, observations, task, limits,
            full_target=scope.target, comparison_context=scope.context,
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
                if op.extent in {"first", "whole"} and (op.finding.status == "verified" or op.first_gap_ready):
                    hold_proof(op, "观察机会未归类，需补查完整适用范围")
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
                # Preserve the frozen interior for structured comparisons,
                # without enabling ordinary scope recovery in this path.
                bounded_target=scope.target,
                comparison_context=scope.context,
            )
            await session.progress("compare." + route, i + 1)
    for opinion in lane.opinions:
        if first_proof_ready(opinion):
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
        prepared = prepare_grade_reason(grade.reason, grade.editorial_mentions, grade.reason_points) if grade else None
        if grade:
            reason = prepared.safety_text if prepared else grade.reason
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
            sources = verified_reason_sources([op.finding for op in linked])
            if unsafe_prose(grade.reason, sources) or (
                prepared and unsafe_prose(prepared.safety_text, sources)
            ):
                score, reason = None, "评分理由含未经绑定的代写或无依据预测，已暂停本项评分"
            elif issue := reason_issue(linked, reason, "评分理由"):
                score, reason = None, issue
            elif score is not None:
                if prepared is None:
                    score, reason = None, "评分理由的引述或编辑用语结构无法确认，已暂停本项评分"
                else:
                    reason = prepared.text
        if grade and score is None and (
            grade.score is None or reason == grade.reason
            or (prepared and reason == prepared.safety_text)
            or reason.startswith("评分理由表明不能定分")
        ):
            # No independent approved score exists; retain only its safe status.
            reason = "本路未形成可确认的评分，需核对相应标准与原文依据"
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
            "raw_answer_hash": call.get("answer_hash"),
            "assessments": [grade_submission(a) for a in lane.assessments],
            "checked_hash": digest([op.packet() for op in lane.opinions]),
        },
    )
