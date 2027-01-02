"""Check the actual scope of a temporal or universal assertion before grading."""

from typing import Literal

from pydantic import Field, StrictBool

from .author_prose import UNSAFE, evidence_literals, unsafe_prose
from .contracts import Contract
from .first_read import Short
from .gap_dependencies import cut_gap_dependencies, gap_dependencies_still_separate
from .policy import ModelFailure, digest
from .reading import Locator, ScopeError, citation, reconcile, tail, windows


class Earlier(Contract):
    status: Literal["earlier", "not_established", "unknown"]
    checked_aliases: StrictBool
    checked_reports: StrictBool
    evidence: list[Locator] = Field(max_length=6)
    reason: Short


class Opportunity(Contract):
    status: Literal["supports", "counter", "none", "unknown"]
    evidence: list[Locator] = Field(max_length=6)
    reason: Short


def pending(opinion, reason):
    opinion.finding.status = "pending"
    opinion.finding.reason = reason
    opinion.first_gap_ready = False
    opinion.first_gap_reason = ""
    opinion.first_gap_direction = None
    opinion.first_gap_dependencies = []


def first_proof_ready(opinion):
    return opinion.extent == "first" and (
        opinion.finding.status == "verified" or opinion.first_gap_ready
    )


def clipped(rows, index, offset):
    result = []
    for row in rows:
        if row.index < index:
            result.append(row)
        elif row.index == index and row.start < offset:
            result.append(row.trim(row.start, min(row.end, offset)))
    return result


def cut_inputs(opinion, candidate, core, sources, observations, background):
    """Use an authenticated boundary, never the end of an arbitrary model batch."""
    opinion.first_gap_dependencies = []
    if not candidate.cut_id:
        pending(opinion, "首次或当时判断未绑定本路封存截止，无法确认")
        return
    turn = next(
        (
            item
            for item in observations.get("reread_turns", [])
            if item["cut_id"] == candidate.cut_id
        ),
        None,
    )
    if not turn:
        pending(opinion, "无法核对本路的截止回执")
        return
    if "added" in turn:
        sentence = turn["added"]
        ref, start = sentence["ref"], sentence["start"]
        end = start + len(sentence["text"])
    else:
        ref, end = turn["ref"], turn["offset"]
        ends = [
            e.start
            for loc, e in zip(candidate.evidence, opinion.finding.evidence, strict=True)
            if loc.ref == ref and e.end == end
        ]
        if not ends:
            pending(opinion, "未提供紧接作者截止处的揭晓原句")
            return
        start = turn.get("start", min(ends))
    row = next((s for s in core if s.ref == ref and s.start <= start and end <= s.end), None)
    if not row or not any(
        loc.ref == ref and start < e.end and e.start < end
        for loc, e in zip(candidate.evidence, opinion.finding.evidence, strict=True)
    ):
        pending(opinion, "首次判断的依据未指向实际揭晓处")
        return
    visible_core = clipped(core, row.index, end)
    visible_sources = clipped(sources, row.index, end)
    allowed = [*visible_core, *visible_sources]
    opinion.cut = {"ref": ref, "start": start, "offset": end}
    try:
        evidence = [citation(loc, allowed) for loc in candidate.evidence]
        counter = [citation(loc, allowed) for loc in candidate.counter]
    except ScopeError:
        pending(opinion, "支持或反例越过本路封存的实际截止点")
        return
    opinion.finding.evidence = evidence
    opinion.finding.counter = counter
    if opinion.finding.status != "verified" and not opinion.first_gap_units:
        return
    # A gap-only held candidate may seek proof, not enter publication.
    opinion.first_gap_dependencies = cut_gap_dependencies(opinion, allowed, background) if opinion.first_gap_units else []
    # No S2 summary, alias table, subsequent observation or private plan may
    # return to the check of what the prefix alone established.
    limits = {s.ref: s.end for s in visible_core}
    for s in visible_sources:
        if s.ref in limits:
            limits[s.ref] = max(limits[s.ref], s.end)
    boundaries = [
        {**edge, "end": min(edge["end"], limits[edge["ref"]])}
        for edge in observations.get("boundaries", [])
        if edge["ref"] in limits and edge["offset"] < limits[edge["ref"]]
    ]
    checked_observations = {"sealed_cut": turn, "boundaries": boundaries}
    if opinion.first_gap_dependencies:
        checked_observations["gap_dependencies"] = opinion.first_gap_dependencies
    return {
        "core": [s.visible() for s in visible_core],
        "sources": [s.visible() for s in visible_sources],
        "observations": checked_observations,
        "task": {
            "scope": background["scope"],
            "perspective": opinion.perspective,
            "standards": [{"id": i} for i in opinion.criterion_ids],
        },
        "gaps": [],
    }, allowed


async def check_prefix(session, scope, opinion, *, phase=None):
    """After the neutral read is sealed, search all earlier text for counterexamples."""
    cut = opinion.cut
    if opinion.first_gap_ready and (scope.missing_prefix or scope.missing_target):
        pending(opinion, "本次未核对完整前缀，不能确定首次")
        return
    if session.request.context == "target" and session.request.scope != "book":
        first = scope.context[0]
        if (
            first.chapter_id != session.catalog["chapters"][0]["id"]
            or first.start
            or session.request.start
            or session.request.scope in {"character", "storyline"}
        ):
            pending(opinion, "本次未核对完整前缀，不能确定首次")
            return
    row = scope.by_ref[cut["ref"]]
    prior = clipped(scope.context, row.index, cut["start"])
    batches = windows(prior, session.window)
    reconcile(prior, batches)
    checked = []
    previous = []
    for i, batch in enumerate(batches):
        check, call = await session.invoke(
            opinion.finding.route,
            "omission_earlier" if phase == "omission" else "earlier",
            f"{opinion.finding.id}.{i}",
            "核实这项已封存的当时判断。仅依据此前实际原文，查更早的明示、别名、转述和信息取得渠道。"
            "若已知，逐字提供证据。不能排除时填 unknown。不要推测未来或参考书级资料。",
            {
                "perspective": opinion.perspective,
                "claim": opinion.finding.judgment,
                "core": [s.visible() for s in batch],
                "carry": [s.visible() for s in previous],
            },
            Earlier,
        )
        evidence = [citation(loc, [*batch, *previous]) for loc in check.evidence]
        if unsafe_prose(check.reason, evidence_literals(evidence)):
            raise ModelFailure(UNSAFE)
        if check.status == "earlier" and not evidence:
            raise ModelFailure("较早获知的判断没有可核实的原文")
        checked.append(
            {
                "receipt": call["id"],
                "ranges": [s.anchor() for s in batch],
                "raw_answer_hash": call["answer_hash"],
                "status": check.status,
                "checked_aliases": check.checked_aliases,
                "checked_reports": check.checked_reports,
                "evidence": [e.model_dump(mode="json") for e in evidence],
                "reason_hash": digest(check.reason),
            }
        )
        if check.status == "earlier":
            opinion.finding.counter.extend(e for e in evidence if e not in opinion.finding.counter)
            pending(opinion, "前缀发现更早依据，首次判断不能成立")
        elif check.status == "unknown" or not check.checked_aliases or not check.checked_reports:
            pending(opinion, "前文别名、转述或较早机会尚未核全")
        elif opinion.first_gap_ready and evidence and not gap_dependencies_still_separate(
            opinion, clipped(scope.context, row.index, cut["offset"]),
            additional_witnesses=evidence,
        ):
            # An actual cited prefix witness can reintroduce a dependency
            # after the cut review. Rebind the known gap in the same edition
            # at its original location; scanning past it does not count.
            # No independent exclusion in this receipt means hold the
            # candidate, without inventing an earlier counterclaim.
            pending(opinion, "此前机会的新核证证据仍关联待核缺口")
        previous = tail(batch)
    # Even a successful independent cut review is private/provisional
    # until the original full prefix check (aliases, reports, earlier
    # opportunities) has actually succeeded. Any pending() above removed
    # readiness so a gap-only closure cannot override a hard new failure.
    if opinion.first_gap_ready:
        opinion.finding.status = "verified"
        opinion.finding.reason = opinion.first_gap_reason
        opinion.finding.direction_proof = opinion.first_gap_direction
        opinion.first_gap_ready = False
        opinion.first_gap_reason = ""
        opinion.first_gap_direction = None
    await session.record(
        "dependency",
        "prefix." + opinion.finding.id,
        {
            "stage": "first_proof",
            "route": opinion.finding.route,
            "id": opinion.finding.id,
            "cut": cut,
            "windows": checked,
            "verified": opinion.finding.status == "verified",
        },
    )


def opportunities(reading):
    """A scene is an observation, not a paragraph pair. Retain co-located topics."""
    items = []
    for index, (batch, note) in enumerate(zip(reading.batches, reading.notes, strict=True)):
        positions = {s.ref: n for n, s in enumerate(batch)}
        seen = set()
        for ordinal, scene in enumerate(note.scenes):
            rows = batch[positions[scene.first] : positions[scene.last] + 1]
            seen.update(s.ref for s in rows)
            identity = f"{index}.{ordinal}"
            items.append((identity, rows, scene.model_dump(mode="json")))
        for row in batch:
            if row.text.strip() and row.ref not in seen:
                items.append((f"{index}.{row.ref}", [row], None))
    return items


async def check_whole(session, reading, opinion, incomplete, *, phase=None):
    all_rows = opportunities(reading)
    reviewed = []
    chapters = set()
    for identity, rows, scene in all_rows:
        item = {"id": identity, "ranges": [s.anchor() for s in rows], "scene": scene}
        if not scene or scene["opportunity"] == "unknown":
            reviewed.append({**item, "status": "unknown" if scene else "unclassified"})
            continue
        verdict, call = await session.invoke(
            reading.route,
            "omission_opportunity" if phase == "omission" else "opportunity",
            f"{opinion.finding.id}.{identity}",
            "只查给定命题在本场景是否有适用机会。逐字指出成立依据或最强反例，核对别名、角色、"
            "行动顺序、决定者和执行者。无机会用 none，也须举证。不能判定用 unknown。",
            {"claim": opinion.packet(), "scene": scene, "core": [r.visible() for r in rows]},
            Opportunity,
        )
        evidence = [citation(loc, rows) for loc in verdict.evidence]
        if unsafe_prose(verdict.reason, evidence_literals(evidence)):
            raise ModelFailure(UNSAFE)
        status = verdict.status
        if not evidence or (scene["opportunity"] == "none") != (status == "none"):
            status = "unknown"
        if status == "counter":
            opinion.finding.counter.extend(e for e in evidence if e not in opinion.finding.counter)
        if status == "supports":
            chapters.update(e.chapter_id for e in evidence)
        reviewed.append(
            {
                **item,
                "receipt": call["id"],
                "status": status,
                "evidence": [e.model_dump(mode="json") for e in evidence],
                "raw_answer_hash": call["answer_hash"],
                "reason_hash": digest(verdict.reason),
            }
        )
    if len(reviewed) != len(all_rows) or len({x["id"] for x in reviewed}) != len(all_rows):
        raise ModelFailure("全称判断与逐场景核查清单不一致")
    counts = {
        s: sum(i["status"] == s for i in reviewed)
        for s in ("supports", "counter", "none", "unknown", "unclassified")
    }
    if counts["counter"]:
        pending(opinion, "其他场景存在直接反例，不能维持全称判断")
    elif incomplete or counts["unknown"] or counts["unclassified"] or len(chapters) < 2:
        pending(opinion, "有未决或未检的适用机会，证据不足以支持全书判断")
    await session.record(
        "dependency",
        "whole." + opinion.finding.id,
        {
            "stage": "whole_proof",
            "route": reading.route,
            "id": opinion.finding.id,
            "opportunities": reviewed,
            "counts": counts,
            "coverage_gap": incomplete,
            "verified": opinion.finding.status == "verified",
        },
    )
