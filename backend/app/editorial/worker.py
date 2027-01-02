"""The only entry point for review inference. Fences are checked at every write."""

from importlib.util import find_spec
from uuid import UUID

from fastapi import HTTPException

from app.platform import ExternalUncertain, Job, Stale

from .assessment import evaluate, score
from .author_prose import check_report
from .contracts import Review, ReviewRequest
from .discussion import adjudicate, compare_editions
from .editions import public_front
from .first_read import plan, read_route, revisit_turns, simulate
from .first_review import first_review_lanes
from .policy import (
    REVIEW_TEMPLATE,
    ModelBlocked,
    ModelFailure,
    authorize,
    check_sources,
    digest,
    once_step,
    settings_ref,
)
from .preflight import preflight
from .publication import preview, publish, shortlist
from .reading import ScopeError, assemble, load_editions
from .runs import (
    ADJUDICATION_KINDS,
    EMPTY_REPORT,
    PROTOCOL_RESELECT,
    adjudication_protocol_matches,
    change,
    lookup,
    purpose_for,
)
from .session import Session
from .store import append, latest, now, records
from .verification import verify_submission


async def begin(job, run_id):
    async with job.context(publish=True) as ctx:
        row = await lookup(ctx, run_id)
        state = row.payload
        if (
            state["job_id"] != str(job.id)
            or state["status"] not in {"queued", "running"}
            or (state["revision"], state["memory_version"]) != (job.revision, job.memory_version)
        ):
            raise Stale()
        frozen = await latest(ctx, run_id, "snapshot")
        if not frozen:
            raise ModelFailure("缺少冻结快照")
        req = ReviewRequest.model_validate(state["request"])
        catalog = frozen.payload["catalog"]
        if (catalog["revision"], catalog["memory_version"]) != (
            job.revision,
            job.memory_version,
        ) or (
            req.revision not in (None, job.revision)
            or req.memory_version not in (None, job.memory_version)
        ):
            raise Stale()
        permit, rate = authorize(
            ctx.owner_id, ctx.book_id, purpose_for(state["kind"]), req.allow_model, req.allow_pro
        )
        if state.get("template") != REVIEW_TEMPLATE:
            raise ModelBlocked("审阅协议已更新，请另建运行，旧版仍可查看")
        if state["kind"] in ADJUDICATION_KINDS:
            base = await lookup(ctx, UUID(state["parent_id"]))
            if not adjudication_protocol_matches(base.payload, state["kind"]):
                raise ModelBlocked(PROTOCOL_RESELECT)
        if settings_ref(permit, rate) != state["policy_ref"]:
            raise ModelBlocked("模型配置或授权发生变化，请另建运行")
        await change(ctx, run_id, row, status="running", stage="preparing")
        return Session(job, run_id, state, req, rate, frozen.payload["catalog"])


async def material(session):
    req = session.request
    editions = await load_editions(session.job, session.catalog, req)
    memory = {}
    if req.context == "book" and req.scope != "outline" and req.mode != "reader":
        if find_spec("app.memory") is not None and find_spec("app.memory.editorial") is not None:
            from app.memory.editorial import sources

            async with session.job.context() as ctx:
                if (
                    ctx.book.revision != session.job.revision
                    or ctx.book.memory_version != session.job.memory_version
                ):
                    raise Stale()
                memory = await sources(ctx)
        else:
            memory = {"items": [], "gaps": ["全书记忆未接入，仅按获准原文回查"]}
    return assemble(req, session.catalog, editions, memory)


async def review(session, scope):
    if session.state["kind"] == "challenge":
        return await adjudicate(session, scope)
    batches, routes = await plan(session, scope)
    await preflight(session, scope, batches, routes)
    # Every mandatory observation must be durably sealed before opening the goals.
    readings = []
    for route in routes:
        readings.append(await read_route(session, scope, batches, route))
    if routes == ["reader"]:
        simulation = await simulate(session, readings[0])
        return {**EMPTY_REPORT, "simulation": simulation, "gaps": [*scope.gaps, *readings[0].gaps]}
    if session.state["kind"] == "review" and session.request.mode == "full":
        async def first_preview(lanes):
            await session.preview(preview(lanes))

        lanes = await first_review_lanes(session, scope, readings, preview_sink=first_preview)
    else:
        lanes = []
        for reading in readings:
            await revisit_turns(session, scope, reading)
            lane = await evaluate(session, scope, reading)
            await score(session, lane, await shortlist(session, lane))
            lanes.append(lane)
            if len(lanes) < len(routes):
                await session.preview(preview(lanes))
    report = await publish(session, lanes, routes)
    if session.state["kind"] == "verify":
        await session.record(
            "seal",
            "independent.blind",
            {
                "stage": "blind_submission",
                "route": "independent",
                "model": session.rate.alias,
                "report": report,
                "fingerprint": digest(report),
                "job_id": str(session.job.id),
            },
        )
        report["matched"] = verify_submission(session.state["focus"], report)
        return await adjudicate(session, scope, report)
    if session.state["kind"] == "rereview":
        report["changes"] = await compare_editions(session, scope, report)
    return report


async def carry_choices(ctx, session, report):
    """Only carry a disposition for a semantically rechecked, unchanged finding."""
    parent_id = UUID(session.state["parent_id"])
    previous = await lookup(ctx, parent_id)
    if previous.payload["report_revision"] != session.state["parent_revision"]:
        raise Stale()
    prior = await latest(ctx, parent_id, "report")
    if not prior:
        return
    known = {f["id"]: f for f in prior.payload["findings"]}
    fresh = {f["id"]: f for f in report["findings"]}
    active = {}
    for action in await records(ctx, parent_id, "feedback"):
        if action["kind"] in {"adopt", "keep", "intentional", "defer", "reopen"}:
            active[action["target_id"]] = action

    def basis(finding):
        # References must still bind to the same paragraph and context. Their
        # version changes after an unrelated edit to another part of the chapter.
        original = {k: v for k, v in finding.items() if k not in {"id", "evidence", "counter"}}
        if support := finding.get("checked_support"):
            original["checked_support"] = {k: v for k, v in support.items() if k != "version"}
        return {
            **original,
            **{
                kind: [{k: v for k, v in e.items() if k != "version"} for e in finding[kind]]
                for kind in ("evidence", "counter")
            },
        }

    for item in report["changes"]:
        before, after = item["previous_id"], item["current_id"]
        if (
            item["status"] == "persists"
            and before in active
            and after in fresh
            and fresh[after]["status"] == "verified"
            and basis(known[before]) == basis(fresh[after])
        ):
            await append(
                ctx,
                session.run_id,
                "feedback",
                {
                    **active[before],
                    "target_id": after,
                    "source_run": str(parent_id),
                    "source_id": before,
                    "report_revision": 1,
                },
                key="carried." + after,
            )


async def commit(session, report):
    state = session.state
    run_id = session.run_id
    report["settings"] = state["settings"]
    report["source_run_id"] = str(run_id)
    permissions = list(state.get("source_permissions", []))
    access = {
        "purpose": purpose_for(state["kind"]),
        "policy_ref": state["policy_ref"],
        "allow_pro": session.request.allow_pro,
    }
    if access not in permissions:
        permissions.append(access)
    report["source_permissions"] = permissions
    report["verification"] = "complete" if state["kind"] == "verify" else "none"
    public_front(report)
    check_report(report)
    result = "partial" if report["gaps"] else "complete"
    # Enforce the same public contract here as at the HTTP boundary.
    Review.model_validate(
        {**state, **report, "status": result, "coverage": [], "feedback": [], "usage": {}}
    )
    async with session.job.context(publish=True) as ctx:
        current = await session.active(ctx)
        check_sources(ctx.owner_id, ctx.book_id, permissions)
        if state["kind"] == "rereview":
            await carry_choices(ctx, session, report)
        if state["kind"] in ADJUDICATION_KINDS:
            base_id = UUID(state["parent_id"])
            base = await lookup(ctx, base_id)
            if not adjudication_protocol_matches(base.payload, state["kind"]):
                raise ModelBlocked(PROTOCOL_RESELECT)
        if state["kind"] in ADJUDICATION_KINDS and not state.get("widened"):
            if base.payload["report_revision"] != state["parent_revision"]:
                raise Stale()
            next_revision = state["parent_revision"] + 1
            await append(ctx, base_id, "report", report, rev=next_revision)
            await append(
                ctx,
                base_id,
                "event",
                {
                    "stage": "adjudication",
                    "child": str(run_id),
                    "at": now(),
                    "report_revision": next_revision,
                },
                key=str(run_id),
            )
            updated = {
                **base.payload["request"],
                "goal": state["request"]["goal"],
                "criteria": state["request"]["criteria"],
            }
            await change(
                ctx,
                base_id,
                base,
                report_revision=next_revision,
                status=result,
                settings=state["settings"],
                request=updated,
            )
        await append(ctx, run_id, "report", report)
        await change(
            ctx, run_id, current, report_revision=1, status=result, stage="published", error=None
        )
        await append(
            ctx,
            run_id,
            "event",
            {"stage": "published", "seq": current.rev + 1, "at": now(), "report_revision": 1},
            rev=current.rev + 1,
        )


async def stop(job, run_id, status, message, failed_step=None):
    async with job.context(publish=True, check_versions=False) as ctx:
        row = await lookup(ctx, run_id)
        if row.payload["job_id"] != str(job.id) or row.payload["status"] not in {
            "queued",
            "running",
        }:
            raise Stale()
        await change(ctx, run_id, row, status=status, error=message, failed_step=failed_step)


async def run(job: Job):
    if job.kind != "editorial.review":
        raise ModelFailure("未知审阅任务")
    run_id = UUID(job.payload["run_id"])
    session = None
    try:
        session = await begin(job, run_id)
        scope = await material(session)
        report = await review(session, scope)
        await commit(session, report)
    except ExternalUncertain:
        await stop(job, run_id, "uncertain", "模型用量或费用未知，已停止自动重试")
        raise
    except (ModelFailure, ModelBlocked, ScopeError) as exc:
        blocked = isinstance(exc, ModelBlocked)
        step = session.last_step if session and (not blocked or once_step(session.last_step)) else None
        message = str(exc)
        if session and session.last_step:
            message += f"。续查点 {session.last_step}"
        await stop(job, run_id, "blocked" if blocked else "failed", message, step)
        raise HTTPException(409, "本轮审阅未完成") from None
