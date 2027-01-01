"""S3/S4. A model may select checked IDs, never rewrite an approved judgment."""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field

from .assessment import ReviewLane
from .author_prose import CONFLICT, opposite_direction
from .contracts import Contract
from .events import reason_issue, shared_event
from .first_read import Short
from .models import Artifact
from .policy import ModelBlocked, ModelFailure, digest, packed
from .session import groups
from .store import in_book, latest
from .verification import additional_text, coordinates, known_evidence, proposition, same_passage

COMPARE = """意见已经逐条核实，现在只决定已核 ID 的去向，不得改写或新增意见。不要投票、平均分或按长度、位置、重复次数排序。
先查事实前提与建议方向。跨路对同一事同一时刻，发出、收到、读到、相信要分清。角色得知与读者得知是不同命题。
相同事实肯否相反、同一行为被当作守诺又当成无依据变节、评分理由与意见方向相反，列入 disputes，给具体 ID 和原因。
同一事实下有条件的审美或商业分歧可以并列，不作为事实冲突。
比较哪处直接改变本次核心目标或容易造成重要误改，其次才是场景、润色与校对。按优先级选一至三项放在 first，
优先保住最值得留和最该重看之处。不强求两侧。对每个 ID 给一个取舍理由，说明为何在首屏或详情。
独立核对每条 entries.grades：以当前稿、同一标准、十分制为范围，不把引用、假设、其他维度或旧稿分值当成本项结论。
核查数值是否与理由主张及这个已核意见相容，理由明示数值上限或无分条件时不得认可相反的数字；纯审美不要求唯一正确分数。
每个 grade 与关联 opinion ID 分别返回 score_reviews，compatible 表示未发现矛盾而非真人校准通过；contradicted 或 insufficient 只暂停该分，
不要把评分矛盾自动当成原有意见的事实错误。多个关联意见需逐个核。没有 grades 的条目不返回 score_reviews。"""


class Dispute(Contract):
    ids: list[Short] = Field(min_length=1)
    reason: Short


class Placement(Contract):
    id: Short
    reason: Short


class ScoreReview(Contract):
    grade_id: Short
    opinion_id: Short
    verdict: Literal["compatible", "contradicted", "insufficient"]
    reason: Short


class Selection(Contract):
    disputes: list[Dispute]
    placements: list[Placement]
    first: list[Short] = Field(max_length=3)
    score_reviews: list[ScoreReview] = Field(default_factory=list)


@dataclass
class Ranking:
    first: list[str]
    choices: dict[str, str]
    disputes: list[Dispute]
    held_scores: dict[str, str] = field(default_factory=dict)


def conflicting_facts(opinions):
    """Group by the claim, excluding its polarity and editorial discipline."""
    buckets = defaultdict(lambda: defaultdict(set))
    for op in opinions:
        if op.finding.status != "verified":
            continue
        for fact in op.facts:
            claim = (fact.subject, fact.predicate, fact.object, fact.channel)
            buckets[claim, fact.time][fact.positive].add(op.finding.id)
            event = shared_event(fact, op.finding.evidence[fact.source])
            if event:
                buckets[claim, event][fact.positive].add(op.finding.id)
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


def reconcile_selection(answer, group, *, final=True, opinions=None):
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
    ):
        raise ModelFailure("排序遗漏、重复或引用了未提交的意见")
    # A placement cannot reverse the candidate it nominates, even if no
    # dispute was declared. Let the usual suspension logic pause its grades.
    conflicts = [
        Dispute(ids=[p["id"]], reason=CONFLICT)
        for p in group
        if p["id"] not in disputed and opposite_direction(p.get("kind"), reasons[p["id"]])
    ]
    held = disputed | {d.ids[0] for d in conflicts}
    eligible = [p for p in group if p["id"] not in held]
    first = [identity for identity in first if identity not in held]
    if final and answer.first and (item := retained_nomination(eligible, first, reasons)):
        first.append(item["id"])
        reasons[item["id"]] = "保留已核实的核心提名。" + item["priority_reason"]
    if eligible and not answer.first:
        raise ModelFailure("存在有效意见但没有选出主判断")
    if (
        first
        and any(p["impact"] == "core" for p in eligible)
        and not any(p["impact"] == "core" and p["id"] in first for p in eligible)
    ):
        raise ModelFailure("影响核心取舍的意见全部被降到详情，首屏待核")
    # A new factual error in the placement does not disprove the checked
    # opinion. Keep the original response in the receipt, not as its rationale.
    if opinions:
        for identity, reason in reasons.items():
            if issue := reason_issue([opinions[identity]], reason, "排序理由"):
                reasons[identity] = issue
    expected = {(g["id"], p["id"]) for p in group for g in p.get("grades", [])}
    seen = {}
    for check in answer.score_reviews:
        pair = (check.grade_id, check.opinion_id)
        if pair not in expected or pair in seen:
            raise ModelFailure("评分复核重复或引用了未提交的标准与意见")
        seen[pair] = check
    held_scores = {}
    for grade_id, opinion_id in sorted(expected):
        check = seen.get((grade_id, opinion_id))
        if not check:
            held_scores[grade_id] = "评分与理由尚未完成逐项复核，暂停评分"
        elif check.verdict != "compatible":
            held_scores[grade_id] = "评分与理由未能相互支持，暂停评分：" + check.reason
    return Ranking(first, reasons, [*answer.disputes, *conflicts], held_scores)


async def rank(session, route, opinions, nominated=(), scores=()):
    """Reduce only after a complete, addressable ledger entry for each proposal."""
    available = [op for op in opinions if op.finding.status == "verified"]
    if not available:
        return Ranking([], {}, [])
    by_identity = {op.finding.id: op for op in available}
    packets = []
    for op in available:
        packet = op.packet()
        packet["nominated"] = op.finding.id in nominated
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
    chosen = {}
    disputes = []
    held_scores = {}
    level = 0
    while packets:
        chunks = list(groups(packets, session.rate.input_limit * 2 // 3))
        advanced = []
        for i, chunk in enumerate(chunks):
            response, receipt = await session.invoke(
                route,
                "priority",
                f"{level}.{i}",
                COMPARE,
                {
                    "goal": session.request.goal,
                    "criteria": session.request.criteria,
                    "entries": chunk,
                },
                Selection,
            )
            result = reconcile_selection(
                response, chunk, final=len(chunks) == 1, opinions=by_identity
            )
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
                    "placement": response.model_dump(mode="json"),
                },
            )
            by_id = {p["id"]: p for p in chunk}
            advanced.extend(by_id[identity] for identity in result.first)
        if len(chunks) == 1:
            return Ranking([p["id"] for p in advanced], chosen, disputes, held_scores)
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
                op.finding.model_dump(mode="json", exclude={"id"}),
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
                {"id": a.id, "old": old_scores.get(a.id), "current": a.score} for a in scores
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
        },
    )
    return report
