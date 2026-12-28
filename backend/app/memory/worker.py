"""Refresh locally on saves. Model work needs separate author and server grants."""

from datetime import timedelta

from sqlalchemy import select

from app.editorial.policy import ModelBlocked, ModelFailure, authorize, settings_ref
from app.models import Head
from app.platform import ExternalUncertain, Job, Stale, chapter, enqueue

from .local import local_batch
from .models import Batch
from .store import add_entry, consent, current, entry, publish, scoped

STABLE_SECONDS = 90


def available(source):
    return select(Batch.chapter_id).where(current(Batch), Batch.source == source).exists()


def due(ctx):
    ready = (
        select(Batch.chapter_id)
        .where(current(Batch), Batch.source == "local", Batch.coverage["scenes"].as_integer() > 0)
        .exists()
    )
    return (
        select(Head.id, Head.version)
        .where(scoped(ctx, Head), ready, ~available("model"))
        .order_by(Head.position)
    )


async def schedule(ctx, *, delay=STABLE_SECONDS):
    approval = await consent(ctx)
    if not approval or not await ctx.db.scalar(due(ctx).limit(1)):
        return
    failure = await entry(ctx, "extract_error")
    if failure and failure.payload["approval"] == str(approval.scope_id):
        # A save cannot grant a retry of an invalid or uncertain paid request.
        return
    job = await enqueue(
        ctx,
        kind="memory.extract",
        key=f"{ctx.book.revision}:{ctx.book.memory_version}",
        payload={"approval": str(approval.scope_id)},
        queue="batch",
    )
    if job.status == "pending":
        job.available_at = job.created_at + timedelta(seconds=delay)


async def refresh(job):
    async with job.context(publish=True, check_versions=False) as ctx:
        if job.revision != ctx.book.revision:
            raise Stale()
        missing = (
            await ctx.db.execute(
                select(Head.id, Head.version)
                .where(scoped(ctx, Head), ~available("local"))
                .order_by(Head.position)
            )
        ).all()
    # Catalog changes may supersede a queued sibling. Compute from the whole light
    # manifest, but read and publish only the missing editions, in bounded chunks.
    for start in range(0, len(missing), 16):
        work = []
        async with job.context() as ctx:
            if ctx.book.revision != job.revision:
                raise Stale()
            for item in missing[start : start + 16]:
                raw = await chapter(ctx, item.id, item.version)
                work.append(local_batch(raw, job.id))
        async with job.context(publish=True, check_versions=False) as ctx:
            if ctx.book.revision != job.revision:
                raise Stale()
            await publish(ctx, work)
    async with job.context(publish=True, check_versions=False) as ctx:
        if ctx.book.revision != job.revision:
            raise Stale()
        await schedule(ctx)


async def permission(ctx, job):
    grant = await consent(ctx)
    if not grant or str(grant.scope_id) != job.payload["approval"]:
        raise Stale()
    failure = await entry(ctx, "extract_error")
    if failure and failure.payload["approval"] == str(grant.scope_id):
        raise Stale()
    permit, rate = authorize(ctx.owner_id, ctx.book_id, "memory", True, False)
    ref = settings_ref(permit, rate)
    if grant.payload["policy_ref"] != ref:
        raise ModelBlocked("模型许可有变，请重新授权自动整理")
    return permit, rate, ref


async def extract(job):
    from .model import analyze

    async with job.context(publish=True) as ctx:
        permit, rate, ref = await permission(ctx, job)
        missing = (await ctx.db.execute(due(ctx).limit(2))).all()
    if not missing:
        return
    # One chapter per lease. Each continuation has a strictly smaller outstanding
    # set. A stale / failed / unknown-charge call never enqueues its own retry.
    item = missing[0]
    async with job.context() as ctx:
        raw = await chapter(ctx, item.id, item.version)
    result = await analyze(job, raw, permit.max_tokens, rate, ref)
    async with job.context(publish=True) as ctx:
        await permission(ctx, job)
        await publish(ctx, [result])
        if len(missing) > 1:
            await schedule(ctx, delay=0)


async def run(job: Job):
    if job.kind == "memory.refresh":
        return await refresh(job)
    if job.kind == "memory.ask":
        from .questions import answer

        return await answer(job)
    if job.kind != "memory.extract":
        raise ValueError("未知记忆任务")
    try:
        await extract(job)
    except (ModelBlocked, ModelFailure, ExternalUncertain) as exc:
        async with job.context(publish=True, check_versions=False) as ctx:
            add_entry(
                ctx,
                "extract_error",
                job.id,
                {
                    "approval": job.payload["approval"],
                    "reason": "外部调用费用待核，自动整理已暂停"
                    if isinstance(exc, ExternalUncertain)
                    else str(exc)
                    if isinstance(exc, ModelBlocked)
                    else "模型答卷或引文不符合要求，未计入整理覆盖",
                },
            )
        raise
