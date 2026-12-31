"""Author-facing review endpoints. Only the worker can contact the model."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.platform import BookContext, book_context, manifest

from .anchors import rebound_endpoints
from .contracts import (
    Cancel,
    Edition,
    Feedback,
    Followup,
    Rereview,
    Review,
    ReviewRequest,
    StandardPreview,
    Summary,
    Verify,
)
from .models import Artifact
from .runs import (
    IN_PROGRESS,
    change,
    comparison_queues,
    create,
    current_report,
    detail,
    lookup,
    receipts,
    remember,
    replay,
    require_consented_snapshot,
    require_current,
    status,
    target_of,
)
from .standards import (
    available_people,
    goal_parts,
    resolve_standards,
    suggestions,
    validate_identity,
)
from .store import append, in_book, latest, now, records

router = APIRouter(prefix="/books/{book_id}/reviews", tags=["审阅"])
Context = Annotated[BookContext, Depends(book_context)]


@router.get("", response_model=list[Summary])
async def history(ctx: Context):
    statement = (
        in_book(ctx, "state")
        .distinct(Artifact.scope_id)
        .order_by(Artifact.scope_id, Artifact.rev.desc())
    )
    states = [await status(ctx, row) for row in await ctx.db.scalars(statement)]
    return sorted(states, key=lambda s: s["created_at"], reverse=True)


@router.get("/{run_id}", response_model=Review)
async def get_review(ctx: Context, run_id: UUID):
    return await detail(ctx, run_id)


@router.get("/{run_id}/history", response_model=list[Edition])
async def editions(ctx: Context, run_id: UUID):
    await ctx.lock()
    state = await lookup(ctx, run_id)
    report_rows = list(
        await ctx.db.scalars(
            in_book(ctx, "report").where(Artifact.scope_id == run_id).order_by(Artifact.rev)
        )
    )
    if [r.rev for r in report_rows] != list(range(1, state.payload["report_revision"] + 1)):
        raise HTTPException(409, "历史报告版次不连续，无法还原反馈来源")
    feedback = await records(ctx, run_id, "feedback")
    return [
        {
            **row.payload,
            "report_revision": row.rev,
            "recorded_at": row.created_at.isoformat(),
            "source_run_id": row.payload.get("source_run_id", str(run_id)),
            "feedback": [f for f in feedback if f.get("report_revision") == row.rev],
        }
        for row in report_rows
    ]


@router.get("/{run_id}/trace")
async def trace(ctx: Context, run_id: UUID):
    state = await lookup(ctx, run_id)
    snapshot = await latest(ctx, run_id, "snapshot")
    plan = await latest(ctx, run_id, "plan")
    budget = await latest(ctx, run_id, "budget")
    return {
        "calls": await receipts(ctx, run_id),
        "budget": budget.payload if budget else None,
        "decisions": await records(ctx, run_id, "decision"),
        "seals": await records(ctx, run_id, "seal", with_time=True),
        "target": plan.payload["target"]
        if plan
        else [
            {"chapter_id": entry["id"], "version": entry["version"]}
            for entry in snapshot.payload["catalog"]["chapters"]
            if entry["id"] in snapshot.payload["target"]
        ],
        "profile_version": snapshot.payload["catalog"]["profile_version"],
        "catalog_version": snapshot.payload["catalog"]["catalog_version"],
        "context": snapshot.payload["context"],
        "comparisons": await comparison_queues(ctx, run_id),
        "revision": state.payload["revision"],
        "memory_version": state.payload["memory_version"],
        "dependencies": await records(ctx, run_id, "dependency"),
        "events": await records(ctx, run_id, "event"),
        "reports": await records(ctx, run_id, "report"),
    }


def require_profile(ctx, options):
    if options and options.profile_version != ctx.book.profile_version:
        raise HTTPException(
            409, "标准所依据的资料版本已变化，请重新核对", headers={"X-Review-Reselect": "required"}
        )


@router.post("/standards-preview")
async def preview_standards(ctx: Context, request: StandardPreview):
    require_consented_snapshot(request, ctx.book.revision, ctx.book.memory_version)
    require_profile(ctx, request.standard_options)
    profile = ctx.book.profile
    catalog = {"profile": profile, "profile_version": ctx.book.profile_version}
    people = (
        await available_people(ctx, request.subject.strip()) if request.scope == "character" else []
    )
    await ctx.lock()
    require_consented_snapshot(request, ctx.book.revision, ctx.book.memory_version)
    require_profile(ctx, request.standard_options)
    await validate_identity(ctx, request.standard_options.person, people)
    goal = request.goal if request.goal is not None else profile.get("goal", "")
    intent = goal_parts(
        goal,
        ctx.book.profile_version,
        request.standard_options.intent,
        "book" if request.goal is None else "override" if goal else "cleared",
    )
    return {
        **resolve_standards(request, catalog, intent["effective"], request.criteria),
        "profile_version": ctx.book.profile_version,
        "intent": intent,
        "people": people,
        "suggestions": suggestions(request, profile, intent["effective"]),
    }


@router.post("", response_model=Review)
async def start(ctx: Context, request: ReviewRequest):
    previous = await replay(ctx, "new", request)
    if previous:
        return await detail(ctx, previous)
    require_profile(ctx, request.standard_options)
    if request.standard_options:
        await validate_identity(ctx, request.standard_options.person)
    run_id = await create(ctx, request, kind="reader" if request.mode == "reader" else "review")
    return await remember(ctx, "new", request, run_id)


def updated_request(base, command, **overrides):
    return ReviewRequest.model_validate(
        {
            **base["request"],
            "allow_model": command.allow_model,
            "allow_pro": command.allow_pro,
            "operation_id": command.operation_id,
            "max_tokens": command.max_tokens,
            **overrides,
        }
    )


async def respond(ctx, run_id, command: Feedback | Verify):
    feedback = isinstance(command, Feedback)
    path = f"{run_id}/" + ("feedback" if feedback else "verify")
    previous = await replay(ctx, path, command)
    if previous:
        return await detail(ctx, previous)
    row = await require_current(ctx, run_id, command.report_revision)
    base = row.payload
    if base["status"] not in {"complete", "partial"} or not base["report_revision"]:
        raise HTTPException(409, "当前审阅尚未交卷")
    target_of(await current_report(ctx, run_id), command.target_id)
    result = run_id
    if not feedback or command.needs_review:
        if base["mode"] == "reader":
            raise HTTPException(422, "模拟体验不能当作正式编辑意见复核")
        context = command.context if feedback and command.context else base["request"]["context"]
        req = updated_request(base, command, context=context)
        result = await create(
            ctx,
            req,
            kind="challenge" if feedback else "verify",
            parent_id=run_id,
            base=base,
            action=command,
        )
    entry = {
        "target_id": command.target_id,
        "kind": command.kind if feedback else "verify",
        "message": command.message if feedback else "",
        "created_at": now(),
        "run_id": str(result) if result != run_id else None,
        "report_revision": command.report_revision,
    }
    await append(ctx, run_id, "feedback", entry, str(command.operation_id))
    return await remember(ctx, path, command, result)


@router.post("/{run_id}/feedback", response_model=Review)
async def feedback(ctx: Context, run_id: UUID, command: Feedback):
    return await respond(ctx, run_id, command)


@router.post("/{run_id}/verify", response_model=Review)
async def verify(ctx: Context, run_id: UUID, command: Verify):
    return await respond(ctx, run_id, command)


@router.post("/{run_id}/rereview", response_model=Review)
async def rereview(ctx: Context, run_id: UUID, command: Rereview):
    path = f"{run_id}/rereview"
    previous = await replay(ctx, path, command)
    if previous:
        return await detail(ctx, previous)
    row = await require_current(ctx, run_id, command.report_revision, historical=True)
    base = row.payload
    catalog = await manifest(ctx)
    version = command.version
    if base["chapter_id"] and version is None:
        version = next(
            (c["version"] for c in catalog["chapters"] if c["id"] == base["chapter_id"]), None
        )
        if version is None:
            raise HTTPException(409, "原章已不在目录内")
    endpoints = await rebound_endpoints(ctx, base, version)
    req = updated_request(
        base,
        command,
        version=version,
        revision=catalog["revision"],
        memory_version=catalog["memory_version"],
        **endpoints,
    )
    if req.standard_options:
        await validate_identity(ctx, req.standard_options.person)
        req.standard_options.profile_version = catalog["profile_version"]
    result = await create(
        ctx, req, kind="reader" if req.mode == "reader" else "rereview", parent_id=run_id, base=base
    )
    return await remember(ctx, path, command, result)


@router.post("/{run_id}/resume", response_model=Review)
async def resume(ctx: Context, run_id: UUID, command: Followup):
    path = f"{run_id}/resume"
    previous = await replay(ctx, path, command)
    if previous:
        return await detail(ctx, previous)
    row = await require_current(ctx, run_id, command.report_revision)
    state = await status(ctx, row)
    if state["status"] not in {"blocked", "failed", "cancelled"}:
        raise HTTPException(409, "当前状态不能续跑，未知费用须先核实")
    if any(call["status"] == "reserved" for call in await receipts(ctx, run_id)):
        raise HTTPException(409, "存在未核实费用，已阻止重复调用")
    if await latest(ctx, run_id, "model_drift"):
        raise HTTPException(409, "模型修订号变化，已禁止续跑，请另建审阅")
    from .runs import schedule

    updated = await schedule(ctx, run_id, state, command)
    await change(ctx, run_id, row, **updated)
    return await remember(ctx, path, command, run_id)


@router.post("/{run_id}/cancel", response_model=Review)
async def cancel(ctx: Context, run_id: UUID, command: Cancel):
    path = f"{run_id}/cancel"
    previous = await replay(ctx, path, command)
    if previous:
        return await detail(ctx, previous)
    row = await require_current(ctx, run_id, command.report_revision)
    state = await status(ctx, row)
    if state["status"] not in IN_PROGRESS:
        raise HTTPException(409, "本轮没有可取消的任务")
    await change(
        ctx,
        run_id,
        row,
        status="cancelled",
        stage="cancelled",
        error="已停止后续调用，已发请求仍须等待计费回执",
    )
    return await remember(ctx, path, command, run_id)
