"""Revision-bound disputes, a blind second opinion and evidence-based manuscript diffs."""

from copy import deepcopy
from typing import Literal
from uuid import UUID

from pydantic import Field

from .anchors import adjoining_text, partition
from .assessment import (
    SCORE_REASON,
    Candidate,
    Fact,
    Opinion,
    ProbeList,
    ReviewLane,
    bind,
    check_candidates,
)
from .author_prose import (
    UNSAFE,
    check_ruling,
    check_ruling_score,
    checked_score,
    evidence_literals,
    grade_reason_sources,
    unsafe_prose,
    verified_reason_sources,
)
from .contracts import Contract, Evidence, Finding, Verdict
from .discovery import find_sources, standards
from .editions import differences
from .events import reason_issue
from .evidence_projection import grade_submission, verified_explanation
from .first_read import Read, ReadPass, Short
from .grade_quotes import GradeEditorialRoles, prepare_grade_reason
from .grounding import in_scope, restrict_to_cut, verify_ruling
from .policy import ModelBlocked, ModelFailure, digest, packed
from .proofs import check_prefix, check_whole
from .publication import (
    REVERSAL_REASON,
    Dispute,
    conflicting_facts,
    publish,
    reversal_records,
    suspend,
)
from .reading import Locator, ScopeError, citation, reconcile
from .rubric import align_goal, expected_route_scores
from .runs import EMPTY_REPORT, PROTOCOL_RESELECT, adjudication_protocol_matches, target_of
from .store import latest, records
from .verification import additional_text, known_evidence

OBJECTION = """逐项对照原判断与查得的反证，说明哪个前提改变了，哪些批评仍成立，不能用票数或模型身份定事实。
用 decision 明确本轮裁定，reason 解释依据，分清原判、各方意见和本轮决定。给出建议时只谈原文与取舍，不提供代写正文。
作者态度不是证据，未来计划不能当作已写事实。不同目标可以重新评价，需说明标准变化。若仅表示不服，主动寻找反证，查无新依据维持。
先列当前稿核实的逐字引文，保留共识、审美分歧、各自条件和代价，再裁定。有效反证必须来自本次提供的原文。
modify 时必须附一条 replacement 新判断和被更正的 affected_ids。只修改所问路别，不能替别路作答。拆成数条时其余列入 additional_replacements，每条分别标直接支持的 criterion_ids。此阶段不评分。
首次或当时判断须沿用 task.reread_turns 中对应的 cut_id 和同一截止，只能按截止处的正文作证。涉及全书范围须明确 extent=whole。
无依据裁定时填 unknown，合理异读用 disagree。不同意作者时具体说明理由，禁止创作正文和按投票定结论。"""
PROBE = """针对所指对象提出能推翻原判断和另一读法的问题，分开别名、消息传递、时间、接收和反例，列出可在原文回查的短词。
作者的异议不等于已发生的事实。不能因为未来会解释就视为已兑现。"""
DIFF = """比较旧意见和当前稿已独立核实的新意见。核对同一问题的对象、事件、语义和条件，不能只按字面相同或位置相同。
每个旧 ID 和每个新 ID 必须各出现一次。仍在用 persists，新出现用 new，曾经解决而本次再次出现用 recurred。
只有当前可见原文明确推翻旧问题、能逐字引用且范围已核实才用 resolved。没再提到、缺证、失败或覆盖不齐一律 unverified。
不要沿用旧稿作新证据。"""


class Ruling(Contract):
    evidence: list[Locator] = Field(max_length=12)
    affected_ids: list[Short]
    common: Short
    difference: Short
    basis: Literal["new_text", "misreading", "goal", "none"]
    reason: Short
    replacement: Candidate | None
    additional_replacements: list[Candidate] = Field(default_factory=list, max_length=5)
    decision: Literal["uphold", "modify", "withdraw", "disagree", "unknown"]


class Regrade(GradeEditorialRoles):
    reason: Short
    score: int | None = Field(strict=True, ge=1, le=10)


class Difference(Contract):
    previous_id: Short | None
    current_id: Short | None
    evidence: list[Locator]
    reason: Short
    status: Literal["resolved", "persists", "new", "recurred", "unverified"]


class Deltas(Contract):
    changes: list[Difference]


async def parent(session):
    run_id = UUID(session.state["parent_id"])
    async with session.job.context() as ctx:
        prior = await latest(ctx, run_id, "state")
        edition = session.state["parent_revision"]
        if not prior or prior.payload["report_revision"] != edition:
            raise ModelFailure("原意见已收到较新的裁定，本次结果不得覆盖")
        if not adjudication_protocol_matches(prior.payload, session.state["kind"]):
            raise ModelBlocked(PROTOCOL_RESELECT)
        report = await latest(ctx, run_id, "report")
        return prior.payload, report.payload if report else EMPTY_REPORT


def related(report, target_id):
    target = target_of(report, target_id)
    ids = set(target.get("finding_ids", [target_id]))
    if target.get("status") == "pending":
        dependencies = report.get("dependencies", {})
        affected = set(dependencies.get(target_id, []))
        ids.update(
            f["id"]
            for f in report["findings"]
            if f["status"] == "pending" and affected.intersection(dependencies.get(f["id"], []))
        )
    for dispute in report.get("disputes", []):
        if ids.intersection(dispute["ids"]):
            ids.update(dispute["ids"])
    findings = [f for f in report["findings"] if f["id"] in ids]
    scores = [
        s for s in report["assessments"] if s["id"] == target_id or ids & set(s["finding_ids"])
    ]
    return target, findings, scores


def source_rows(scope, evidence):
    located = [scope.locate(Evidence.model_validate(e)) for e in evidence]
    wanted = {(str(e.chapter_id) if e.chapter_id else None, e.paragraph_id) for e in located}
    refs = set()
    for i, row in enumerate(scope.context):
        if (row.chapter_id, row.paragraph_id) in wanted:
            refs.update(
                s.ref
                for s in scope.context[max(0, i - 1) : i + 2]
                if s.chapter_id == row.chapter_id
            )
    return [s for s in scope.context if s.ref in refs]


def official_change(ruling, action, support, prior, independent, missed):
    """A change of score needs a changed premise, not a different user's preference."""
    if ruling.decision not in {"modify", "withdraw"}:
        return False
    if not support or ruling.basis == "none" or not ruling.affected_ids:
        return False
    if not set(ruling.affected_ids) <= {item["id"] for item in prior}:
        return False
    if ruling.basis == "goal":
        return action.get("kind") == "goal"
    if ruling.basis == "misreading":
        return independent or action.get("kind") == "evidence"
    if action.get("kind") == "plan" or missed:
        return False
    known = [e for f in prior for e in known_evidence(f)]
    return any(additional_text(item.model_dump(mode="json"), known) for item in support)


async def sealed_reading(session, scope, route, origin):
    if not origin:
        raise ModelFailure("原版缺少顺读来源，无法核对所有适用机会")
    async with session.job.context() as ctx:
        prior = await records(ctx, UUID(origin), "seal")
        projections = await records(ctx, UUID(origin), "read_projection")
    route_seals = [s for s in prior if s.get("route") == route]
    completed = next((s for s in route_seals if s["stage"] == "read_sealed"), None)
    parts = sorted((s for s in route_seals if s["stage"] == "read"), key=lambda s: s["index"])
    if not completed or completed["count"] != len(parts) or not parts:
        raise ModelFailure("原审顺读回执不完整，旧版保留")
    batches = []
    notes = []
    for index, part in enumerate(parts):
        rows = []
        if part["index"] != index:
            raise ModelFailure("原审顺读回执顺序不一致")
        for anchor in part["core_ranges"]:
            row = scope.by_ref.get(anchor["ref"])
            if not row:
                raise ModelFailure("原审材料不在本次查证范围")
            source = row.trim(anchor["start"], anchor["end"])
            if source.anchor() != anchor:
                raise ModelFailure("原审材料与当前授权稿版不一致")
            rows.append(source)
        batches.append(rows)
        if part.get("status") == "collected":
            verified = [
                entry for entry in projections
                if entry["route"] == route and entry["index"] == index
                and entry["read_receipt"] == part["receipt"]
            ]
            seals = [
                entry for entry in route_seals
                if entry["stage"] == "read_reviewed" and entry["index"] == index
            ]
            if len(verified) != 1 or len(seals) != 1:
                raise ModelFailure("原版初读观察独立核对缺失，旧版保留")
            projection = verified[0]
            note = Read.model_validate(projection["note"])
            if (
                digest(note.model_dump(mode="json")) != projection["projection_hash"]
                or {k: v for k, v in projection.items() if k != "note"} != seals[0]
            ):
                raise ModelFailure("原版初读观察投影与核对封存不一致，旧版保留")
            notes.append(note)
        else:
            notes.append(Read.model_validate(part["note"]))
    reconcile(scope.target, batches)
    gaps = [*completed["gaps"]]
    for entry in route_seals:
        if entry["stage"] == "read_reviewed":
            gaps.extend(entry["gaps"])
    return ReadPass(route, batches, notes, gaps, {})


def prior_cuts(report, findings, route):
    cuts = []
    for finding in findings:
        if finding["route"] != route:
            continue
        cut = report.get("basis", {}).get(finding["id"], {}).get("cut")
        if cut and cut not in cuts:
            cuts.append(cut)
    return [{"cut_id": f"saved.{i}", **c} for i, c in enumerate(cuts)]


async def verify_replacements(session, scope, ruling, inputs, rows, receipt, target, old):
    if ruling.replacement is None:
        raise ModelFailure("改判未提供新的可核实判断")
    candidates = [ruling.replacement, *ruling.additional_replacements]
    core, sources = partition(rows, scope.target)
    _, boundaries = adjoining_text(scope, core)
    lane = ReviewLane(target["route"], [])
    pairs = []
    for index, candidate in enumerate(candidates, 1):
        identity = f"correction.{receipt['id']}.{index}"
        item = bind(identity, lane.route, candidate, core, sources, scope.gaps, session.request, permit_gap_admission=False)
        pairs.append((item, candidate))
    material = {
        "core": [s.visible() for s in core],
        "sources": [s.visible() for s in sources],
        "task": inputs["task"],
        "observations": {"boundaries": boundaries, "reread_turns": inputs["task"]["reread_turns"]},
        "gaps": scope.gaps,
    }
    await check_candidates(
        session, lane, "correction", core, sources, material, pairs,
        bounded_target=scope.target, comparison_context=scope.context
    )
    if lane.failures or len(lane.opinions) != len(candidates):
        raise ModelFailure("改判候选未通过核验，旧结论未更改")
    reading = None
    for revised in lane.opinions:
        if revised.finding.status == "verified" and revised.extent == "first":
            await check_prefix(session, scope, revised)
        if revised.finding.status == "verified" and revised.extent == "whole":
            if not reading:
                reading = await sealed_reading(
                    session, scope, lane.route, old.get("reading_origin")
                )
            await check_whole(
                session, reading, revised, bool(scope.gaps or reading.gaps or inputs["omitted"])
            )
        if revised.finding.status != "verified":
            raise ModelFailure("新意见未通过证据和含义核实，旧结论未更改")
    return lane.opinions


def original_opinion(report, item):
    proof = report.get("basis", {}).get(item["id"])
    if proof is None:
        raise ModelFailure("旧版缺少分路核验依据，请重新审阅后再改判")
    return Opinion(
        finding=Finding.model_validate(item),
        facts=[Fact.model_validate(f) for f in proof["facts"]],
        impact=proof["impact"],
        extent=proof["extent"],
        perspective=proof["perspective"],
        source=item["id"],
        criterion_ids=proof["criterion_ids"],
        cut=proof.get("cut"),
    )


async def regrade(session, assessment, opinions, task):
    linked = [
        op
        for op in opinions
        if op.finding.status == "verified"
        and op.finding.route == assessment.route
        and assessment.criterion_id in op.criterion_ids
        and op.finding.id in assessment.finding_ids
    ]
    if not linked or len(linked) != len(assessment.finding_ids):
        assessment.score = None
        assessment.reason = "原先依赖的前提已更正，此维度缺少本路同一标准的已核判断"
        return
    grade, receipt = await session.invoke(
        "ruling",
        "rescore",
        assessment.id,
        SCORE_REASON
        + "只依据本路更正后直接回答该标准的有效意见，先解释证据和变化，再给一至十分整数。6基本完成、8有明确长处、10说明不可替代性。若不适用或缺证填 null。",
        {
            "dimension": assessment.dimension,
            "criterion_id": assessment.criterion_id,
            "route": assessment.route,
            "verified": [op.finding.model_dump(mode="json") for op in linked],
            "task": task,
        },
        Regrade,
    )
    prepared = prepare_grade_reason(grade.reason, grade.editorial_mentions, grade.reason_points)
    assessment.score, assessment.reason = checked_score(
        grade.score, prepared.safety_text if prepared else grade.reason,
        {op.finding.kind for op in linked}, assessment.dimension
    )
    sources = verified_reason_sources([op.finding for op in linked])
    if unsafe_prose(grade.reason, sources) or (prepared and unsafe_prose(prepared.safety_text, sources)):
        assessment.score, assessment.reason = None, "复评理由含未经绑定的代写或无依据预测，已暂停本项评分"
    elif issue := reason_issue(linked, assessment.reason, "复评理由"):
        assessment.score, assessment.reason = None, issue
    elif assessment.score is not None:
        if prepared is None:
            assessment.score, assessment.reason = None, "复评理由的引述或编辑用语结构无法确认，已暂停本项评分"
        else:
            assessment.reason = prepared.text
    if assessment.score is None and (
        grade.score is None or assessment.reason == grade.reason
        or (prepared and assessment.reason == prepared.safety_text)
        or assessment.reason.startswith("评分理由表明不能定分")
    ):
        assessment.reason = "本次复评未形成可确认分数，需核对相应标准及原文依据"
    await session.record(
        "seal",
        "ruling.rescore." + assessment.id,
        {
            "stage": "rescore",
            "route": assessment.route,
            "receipt": receipt["id"],
            "raw_answer_hash": receipt["answer_hash"],
            "assessment": grade_submission(assessment),
        },
    )


async def confirmed_reversals(session, subjects, independent, supported):
    """Only a grounded, matching blind submission can confirm a suspended direction."""
    pending = [f for f in subjects if f["status"] == "pending"]
    if not pending:
        return set()
    async with session.job.context() as ctx:
        holds = await reversal_records(ctx, UUID(session.state["parent_id"]))
    directions = {f["id"]: f["kind"] for f in independent["findings"]}
    confirmed = set()
    for f in pending:
        if f["id"] not in holds:
            continue
        submitted = {directions[m["source"]] for m in independent["matched"][f["id"]]}
        if f["id"] not in supported or submitted != {f["kind"]}:
            raise ModelFailure("另审判断或引文不支持维持该方向，保留原争议")
        confirmed.add(f["id"])
    return confirmed


async def revise(session, report, ruling, replacements, task, target, *, amend, confirmed):
    """Only the reviewed discipline may replace its own answers. Reconcile all lanes."""
    route = target["route"]
    requested = set(ruling.affected_ids) if amend else set()
    selected = set(target.get("finding_ids", [target["id"]]))
    affected = {f["id"] for f in report["findings"] if f["id"] in requested and f["route"] == route}
    if amend and not selected.intersection(affected):
        raise ModelFailure("裁定没有指向所问路别的意见，原判保留")
    survivors = [original_opinion(report, f) for f in report["findings"] if f["id"] not in affected]
    for op in survivors:
        if op.finding.id in confirmed:
            op.finding.status = "verified"
            op.finding.reason = verified_explanation(
                ruling.reason, [op.finding], "独立复核支持原判断"
            )
    opinions = [*survivors, *replacements]
    scores = expected_route_scores(session, report["assessments"])
    held = []
    for entry in report.get("disputes", []):
        if entry["reason"] == REVERSAL_REASON and set(entry["ids"]) <= confirmed:
            continue
        remaining = [i for i in entry["ids"] if i not in affected]
        if remaining:
            held.append(Dispute(ids=remaining, reason=entry["reason"]))
    held.extend(conflicting_facts(opinions))
    suspend(opinions, held, scores)
    for assessment in scores:
        if (
            session.state["action"].get("kind") == "goal"
            and assessment.route == "literary"
            and assessment.dimension == "作者意图达成"
        ):
            await align_goal(session, assessment, opinions, replacements)
            if assessment.finding_ids:
                await regrade(session, assessment, opinions, standards(session, "literary"))
            continue
        replacement_ids = [
            op.finding.id
            for op in replacements
            if op.finding.route == assessment.route and assessment.criterion_id in op.criterion_ids
        ]
        newly_supported = (
            assessment.score is None and not assessment.finding_ids and replacement_ids
        )
        if not (affected | confirmed).intersection(assessment.finding_ids) and not newly_supported:
            continue
        assessment.finding_ids = [i for i in assessment.finding_ids if i not in affected]
        assessment.finding_ids.extend(replacement_ids)
        await regrade(session, assessment, opinions, task)
    # Retain every surviving ID and each withdrawn destination in the revision ledger.
    routes = list(
        dict.fromkeys([item["route"] for item in report["findings"]] + [s.route for s in scores])
    )
    lanes = {key: ReviewLane(key, []) for key in routes}
    for op in opinions:
        lane = lanes[op.finding.route]
        lane.opinions.append(op)
        lane.count += 1
        if op.finding.id in report["first_screen"] or op in replacements:
            lane.nominations.append(op.finding.id)
    for score in scores:
        lanes[score.route].assessments.append(score)
    for check in report.get("checks", []):
        lanes[check["route"]].inspections.append(check)
    lanes[route].gaps.extend(report.get("lane_gaps", report["gaps"]))
    if not any(op.finding.route == route and op.finding.status == "verified" for op in opinions):
        lanes[route].gaps.append("本路改判后缺少可确认的意见，相关分数保留空缺")
    for identity in sorted(affected):
        await session.record(
            "decision",
            identity,
            {
                "id": identity,
                "status": "withdrawn",
                "reason": "独立裁定已核准撤回此项或改用经核验意见",
                "target_id": replacements[0].finding.id if len(replacements) == 1 else None,
                "current_ids": [op.finding.id for op in replacements],
            },
        )
    revised = await publish(
        session,
        list(lanes.values()),
        routes,
        revision_order=[o.finding.id for o in opinions],
        suspended=held,
    )
    revised["changes"] = report.get("changes", [])
    revised["reading_origin"] = report.get("reading_origin")
    return revised


async def adjudicate(session, scope, independent=None):
    # The caller cannot disclose the parent until the independent submission is durable.
    base, old = await parent(session)
    action = session.state["action"]
    target, findings, scores = related(old, action["target_id"])
    selected = set(target.get("finding_ids", [target["id"]]))
    subjects = [f for f in findings if f["id"] in selected and f["route"] == target["route"]]
    original_scope = scope
    scope = restrict_to_cut(scope, old, subjects)
    temporal = scope is not original_scope
    if temporal:
        findings = subjects
    supplied = [s for s in action.get("evidence", []) if in_scope(scope, s)]
    later = len(action.get("evidence", [])) - len(supplied)
    evidence = [e for item in findings for e in known_evidence(item)]
    if independent:
        evidence.extend(
            entry["evidence"] for entries in independent["matched"].values() for entry in entries
        )
    core = source_rows(scope, [*evidence, *supplied])
    if not core:
        core = scope.target
    task = standards(session, target["route"])
    task["reread_turns"] = prior_cuts(old, findings, target["route"])
    if action.get("kind") == "goal":
        task["previous_intention"] = base["request"]["goal"]
        task["intention"] = action["message"]
        task["intention_source"] = "本次异议更新"
    if temporal:
        task.pop("plan_only", None)
        task.pop("author_character_notes", None)
    responses = {
        "original": findings,
        "scores": scores,
        "task": task,
        "objection": {
            "kind": action.get("kind"),
            "message": "" if later else action.get("message", ""),
        },
        "independent": (
            {
                "findings": [
                    f
                    for f in independent["findings"]
                    if f["id"]
                    in {
                        link["source"]
                        for links in independent["matched"].values()
                        for link in links
                    }
                ],
                "assessments": independent["assessments"],
                "gaps": independent["gaps"],
            }
            if independent
            else None
        ),
    }
    query, _ = await session.invoke("ruling", "counter", 0, PROBE, responses, ProbeList)
    sources, lookup = find_sources(scope, query.queries, core, session.rate.input_limit // 5)
    await session.record("dependency", "ruling.counter", {"stage": "counter", **lookup})
    rows = core + sources
    targets, extra = partition(rows, scope.target)
    inputs = {
        **responses,
        "core": [s.visible() for s in targets],
        "sources": [s.visible() for s in extra],
        "omitted": len(lookup["omitted"]),
    }
    ruling, receipt = await session.invoke("ruling", "verdict", 0, OBJECTION, inputs, Ruling)
    kinds = {f["kind"] for f in subjects}
    if ruling.decision == "modify" and ruling.replacement:
        kinds = {c.kind for c in [ruling.replacement, *ruling.additional_replacements]}
    check_ruling(ruling.decision, ruling.reason, kinds)
    try:
        support = [citation(loc, rows) for loc in ruling.evidence]
    except ScopeError:
        if not temporal:
            raise
        raise ModelFailure("裁定引文越出原判断的封存截止，后文仅可回看，原判保留") from None
    if unsafe_prose(
        [ruling.reason, ruling.common, ruling.difference], evidence_literals(support)
    ):
        raise ModelFailure(UNSAFE)
    supported = official_change(
        ruling, action, support, findings, bool(independent), lookup["omitted"]
    )
    decision = ruling.decision
    reason = ruling.reason
    if decision in {"modify", "withdraw"} and not supported:
        decision = "unknown"
        reason = "未核实能改变原判断的前提，原意见及分数保留。" + reason
    if not support and decision != "unknown":
        decision = "unknown"
        reason = "缺少已核实原句，保留争议。" + reason
    if independent and (decision == "unknown" or lookup["omitted"]):
        raise ModelFailure("另审裁定缺少同题依据或反证尚未核全，原判保留")
    if independent and (not base["model"] or not session.state["model"]):
        raise ModelFailure("缺少实际模型身份，未完成独立复核")
    label = "原观点查证"
    if independent:
        label = (
            "同模型另审"
            if session.state["model"] == base["model"]
            else f"{session.state['model']} 独立另审（初评 {base['model']}）"
        )
    result = deepcopy(old)
    replacements = []
    if decision in {"modify", "withdraw"}:
        if not set(ruling.affected_ids).intersection(selected):
            raise ModelFailure("裁定没有关联被质疑的原题，原判保留")
        if decision == "modify":
            replacements = await verify_replacements(
                session, scope, ruling, inputs, rows, receipt, target, old
            )
    if decision in {"uphold", "modify"}:
        supported_opinions = replacements or [original_opinion(old, f) for f in subjects]
        for field_label, prose in (("裁定理由", reason), ("共识", ruling.common)):
            if issue := reason_issue(supported_opinions, prose, field_label):
                raise ModelFailure(issue + "本次裁定未生效，保留原判")
    confirmed = set()
    if decision != "unknown":
        required = subjects
        if decision in {"modify", "withdraw"}:
            required = [
                f
                for f in findings
                if f["id"] in ruling.affected_ids and f["route"] == target["route"]
            ]
        supported_ids = await verify_ruling(
            session, old, required, independent, ruling, support, replacements, lookup
        )
        if independent and decision == "uphold":
            confirmed = await confirmed_reversals(session, subjects, independent, supported_ids)
    amend = decision in {"modify", "withdraw"}
    if amend or confirmed or action.get("kind") == "goal":
        result = await revise(
            session, old, ruling, replacements, task, target, amend=amend, confirmed=confirmed
        )
    if later:
        result["gaps"].append("提交的截止后材料仅作回看，未用于判断此前读者或角色已知的内容")
    score_changes = differences(
        old["assessments"],
        result["assessments"],
        {target["id"]}
        if "finding_ids" in target
        else {s["id"] for s in scores if s["route"] == target["route"]},
    )
    selected = next((item for item in score_changes if item["id"] == target["id"]), None)
    direct = [
        s["id"]
        for s in scores
        if s["route"] == target["route"] and target["id"] in s["finding_ids"]
    ]
    if not selected and len(direct) == 1:
        selected = next(item for item in score_changes if item["id"] == direct[0])
    if selected and decision in {"uphold", "modify"}:
        check_ruling_score(selected, reason)
    previous, updated = (
        (selected["previous_score"], selected["new_score"]) if selected else (None, None)
    )
    before = [item["id"] for item in findings]
    after = [
        item["id"]
        for item in result["findings"]
        if item["id"] in before or item["id"] not in {olditem["id"] for olditem in old["findings"]}
    ]
    if decision == "modify":
        approved = [op.finding for op in replacements if op.finding.status == "verified"]
    elif decision in {"uphold", "disagree"}:
        approved = [Finding.model_validate(f) for f in subjects if f["status"] == "verified"]
    else:
        approved = []
    labels = {
        "modify": "原判断已改由本次经核意见替代",
        "withdraw": "已核验撤回原意见",
        "uphold": "本次原文核验支持维持",
        "disagree": "本次保留有据异读，不替作者作取舍",
        "unknown": "未核实足以改变原判断的依据，争议保留",
    }
    public_reason = verified_explanation(ruling.reason, approved, labels[decision])
    common = verified_explanation(ruling.common, approved, "共识限于已核意见和本次有效原文")
    alternatives = list(dict.fromkeys(f.alternative for f in approved))
    difference = ruling.difference if ruling.difference in alternatives else (
        "保留原有不同读法：" + "；".join(alternatives) if alternatives
        else "尚无足够独立依据确认新增分歧"
    )
    verdict = Verdict(
        score_changes=score_changes,
        previous_ids=before,
        current_ids=after,
        parent_revision=session.state["parent_revision"],
        target_id=target["id"],
        decision=decision,
        reason=public_reason,
        common=common,
        difference=difference,
        independence=label,
        previous_score=previous,
        new_score=updated,
        evidence=support,
    )
    result["verdict"] = verdict.model_dump(mode="json")
    # The final report guard receives only service-assembled source bindings.
    # Old/new grade explanations must not borrow one another's evidence.
    old_grades = {g["id"]: g for g in old["assessments"]}
    current_grades = {g["id"]: g for g in result["assessments"]}
    result["verdict_source_projection"] = {
        "rationale": list(verified_reason_sources(approved)),
        "score_changes": {
            change["id"]: {
                "previous": list(grade_reason_sources(old_grades[change["id"]], old))
                if change["id"] in old_grades else [],
                "new": list(grade_reason_sources(current_grades[change["id"]], result))
                if change["id"] in current_grades else [],
            }
            for change in score_changes
        },
    }
    if session.state.get("widened"):
        result["gaps"] = [*result["gaps"], "本轮扩大了查证范围，单列结果，不覆盖原范围报告"]
    if decision == "unknown":
        result["gaps"] = [*result["gaps"], "反证不足，争议保留"]
    await session.record(
        "seal",
        "ruling.final",
        {
            "stage": "adjudicated",
            "route": "ruling",
            "receipt": receipt["id"],
            "raw_answer_hash": receipt["answer_hash"],
            "old": digest(old),
            "new": digest(result),
            "independent": bool(independent),
            "decision": decision,
        },
    )
    return result


def uncertain_changes(prior, fresh, reason):
    return [
        {"previous_id": f["id"], "current_id": None, "status": "unverified", "reason": reason}
        for f in prior["findings"]
    ] + [
        {"previous_id": None, "current_id": f["id"], "status": "unverified", "reason": reason}
        for f in fresh["findings"]
    ]


def checked_changes(rows, previous_ids, current_ids, resolved, changes, partial):
    seen_old = set()
    seen_new = set()
    output = []
    for item in changes:
        old, new = item.previous_id, item.current_id
        if old and (old in seen_old or old not in previous_ids | resolved):
            raise ModelFailure("重审对照含重复或未授权的旧意见")
        if new and (new in seen_new or new not in current_ids):
            raise ModelFailure("重审对照含重复或未授权的新意见")
        if old:
            seen_old.add(old)
        if new:
            seen_new.add(new)
        possible = {
            "new": bool(new and not old and not partial),
            "persists": bool(new and old in previous_ids),
            "resolved": bool(old in previous_ids and not new and item.evidence and not partial),
            "recurred": bool(new and old in resolved and not partial),
            "unverified": bool(old or new),
        }
        status = item.status if possible[item.status] else "unverified"
        evidence = [citation(e, rows).model_dump(mode="json") for e in item.evidence]
        output.append(
            {
                "previous_id": old,
                "current_id": new,
                "status": status,
                "reason": {
                    "new": "当前已有核意见与上版核对为新项",
                    "persists": "已核意见的对象与当前范围仍相连",
                    "resolved": "本次有实际原文支持变化，原意见不再延续",
                    "recurred": "当前已核意见与原已解决项重新对应",
                    "unverified": "当前证据不足以确认变化",
                }[status],
                "evidence": evidence,
            }
        )
    if not previous_ids <= seen_old or seen_new != current_ids:
        raise ModelFailure("未逐条对照上次与本次意见")
    return output


async def compare_editions(session, scope, current):
    state, prior = await parent(session)
    if not state["report_revision"]:
        reason = "前次审阅未形成已核报告，无法区分新增、仍在与复发"
        current["gaps"].append(reason)
        return uncertain_changes(prior, current, reason)
    resolved = {}
    node = state
    visited = set()
    while node.get("parent_id") and node["kind"] == "rereview":
        if node["parent_id"] in visited:
            raise ModelFailure("历史审稿关系异常")
        visited.add(node["parent_id"])
        async with session.job.context() as ctx:
            ancestor = UUID(node["parent_id"])
            earlier = await latest(ctx, ancestor, "report")
            old = await latest(ctx, ancestor, "state")
        if not earlier or not old:
            break
        resolved_ids = {e["previous_id"] for e in prior["changes"] if e["status"] == "resolved"}
        for f in earlier.payload["findings"]:
            if f["id"] in resolved_ids:
                resolved[f["id"]] = f
        node = old.payload
        prior = earlier.payload
    previous_state, prior = await parent(session)
    legacy = previous_state.get("template") != session.state.get("template")
    immediate = {f["id"] for f in prior["findings"]}
    fresh = {f["id"] for f in current["findings"]}
    if not immediate and not fresh:
        return []
    inherited = {
        (e["chapter_id"], e["paragraph_id"]) for f in prior["findings"] for e in known_evidence(f)
    }
    rows = [r for r in scope.context if (r.chapter_id, r.paragraph_id) in inherited]
    if len(packed([r.visible() for r in scope.target])) < session.window:
        rows = scope.target
    try:
        result, _ = await session.invoke(
            "revision",
            "changes",
            0,
            DIFF,
            {
                "previous": [
                    {**f, "reason": "旧协议解释仅供历史查阅"} if legacy else f
                    for f in prior["findings"]
                ],
                # Ancestor provenance may differ even with same immediate
                # policy. The old prose reason is not necessary for matching.
                "formerly_resolved": [
                    {**f, "reason": "历史解释仅供查阅"} for f in resolved.values()
                ],
                "current": current["findings"],
                "present_text": [s.visible() for s in rows],
                "gaps": current["gaps"],
            },
            Deltas,
        )
        changes = checked_changes(
            rows, immediate, fresh, set(resolved), result.changes, bool(current["gaps"])
        )
        earlier = {f["id"]: f for f in prior["findings"]}
        latest_items = {f["id"]: f for f in current["findings"]}
        for change in changes:
            if change["status"] != "persists":
                continue
            before = earlier[change["previous_id"]]
            after = latest_items[change["current_id"]]
            if (
                before["route"] != after["route"]
                or after["status"] != "verified"
                or {before["kind"], after["kind"]} == {"keep", "revisit"}
            ):
                change.update(
                    status="unverified", reason="路别、原文依据或判断方向有变化，不能判定为持续"
                )
        return changes
    except (ModelBlocked, ScopeError) as exc:
        current["gaps"].append(f"改稿对照未完成。{exc}")
        return uncertain_changes(prior, current, str(exc))
