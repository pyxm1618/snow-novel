"""Run with python -m app.queue dispatch|interactive|batch."""

import argparse
import asyncio
import logging
import os
from importlib import import_module
from uuid import UUID

import procrastinate
import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row

from .access import verify_database_role, verify_queue_role
from .platform import ExternalUncertain, Job, Retryable, Stale

logger = logging.getLogger(__name__)
QUEUE_URL = os.environ["QUEUE_URL"]
queue = procrastinate.App(connector=procrastinate.PsycopgConnector(conninfo=QUEUE_URL))
MAX_ATTEMPTS = 3
STALE_SECONDS = 60


async def dispatch(conn: psycopg.AsyncConnection, limit: int = 32, *, book_id: UUID | None = None):
    """Caller owns the transaction. The defer receipt commits with the enqueue."""
    rows = await conn.execute(
        """
        WITH ready AS (
            SELECT id,row_number() OVER (PARTITION BY book_id, queue ORDER BY available_at,id) AS turn
            FROM job WHERE status='pending' AND available_at <= now()
              AND (%s::uuid IS NULL OR book_id=%s)
        )
        SELECT j.id,j.queue FROM job j JOIN ready r ON r.id=j.id
        WHERE j.status='pending'
        ORDER BY turn,j.available_at,j.id
        LIMIT %s FOR UPDATE OF j SKIP LOCKED
    """,
        (book_id, book_id, limit),
    )
    batch = await rows.fetchall()
    for job_id, lane in batch:
        queue_id = await perform.configure(connection=conn, queue=lane).defer_async(
            job_id=str(job_id)
        )
        result = await conn.execute(
            """
            UPDATE job SET status='queued',queue_id=%s,attempt=attempt+1,error=NULL
            WHERE id=%s AND status='pending'
        """,
            (queue_id, job_id),
        )
        if result.rowcount != 1:
            raise RuntimeError("Lost outbox lease during dispatch")
    return len(batch)


async def claim(job_id: UUID, queue_id: int):
    async with await psycopg.AsyncConnection.connect(QUEUE_URL, row_factory=dict_row) as conn:
        row = await (
            await conn.execute(
                """
            UPDATE job SET status='running',heartbeat=now()
            WHERE id=%s AND queue_id=%s AND status='queued'
            RETURNING *
        """,
                (job_id, queue_id),
            )
        ).fetchone()
        return Job(**row) if row else None


async def finish(conn, job_id: UUID, attempt: int, status: str, error: str | None = None):
    """Fence obsolete attempts and never replay an unaccounted external call."""
    await conn.execute(
        """
        UPDATE job SET
           status=CASE WHEN external THEN 'uncertain'
                       WHEN %s='pending' AND attempt >= %s THEN 'failed'
                       ELSE %s END,
           error=CASE WHEN external THEN '外部调用费用待核，请勿重复发送'
                      WHEN %s='pending' AND attempt >= %s THEN '达到重试上限，请核查任务'
                      ELSE %s END,
           available_at=now() + make_interval(secs => power(2,attempt))
        WHERE id=%s AND attempt=%s AND status IN ('running','queued')
    """,
        (status, MAX_ATTEMPTS, status, status, MAX_ATTEMPTS, error, job_id, attempt),
    )


async def recover(conn, stale_seconds=STALE_SECONDS, *, job_ids: list[UUID] | None = None):
    """Recover dead workers, including a crash between queue fetch and claim."""
    rows = await conn.execute(
        """
        SELECT j.id,j.attempt,j.queue_id,q.status
        FROM job j
        LEFT JOIN procrastinate_jobs q ON q.id=j.queue_id
        LEFT JOIN procrastinate_workers w ON w.id=q.worker_id
        WHERE j.status IN ('running','queued')
          AND (%s::uuid[] IS NULL OR j.id = ANY(%s::uuid[])) AND (
            q.id IS NULL OR q.status IN ('failed','cancelled','aborted','succeeded')
            OR (q.status='doing' AND
                (w.last_heartbeat IS NULL OR w.last_heartbeat < now()-make_interval(secs=>%s)))
        )
        ORDER BY j.created_at,j.id LIMIT 32 FOR UPDATE OF j SKIP LOCKED
    """,
        (job_ids, job_ids, stale_seconds),
    )
    stalled = await rows.fetchall()
    for job_id, attempt, queue_id, state in stalled:
        if state == "doing":
            await conn.execute("SELECT procrastinate_finish_job_v1(%s,'failed',false)", (queue_id,))
        await finish(conn, job_id, attempt, "pending", "工作进程已中断，等待重试")
    return len(stalled)


async def run_module(job: Job):
    package = job.kind.partition(".")[0]
    if package not in {"memory", "editorial"}:
        raise ValueError("未知任务类型")
    async with job.context(publish=True, check_versions=package != "memory") as ctx:
        if job.kind == "memory.refresh" and ctx.book.revision > job.revision:
            # The later refresh must fill all still-missing chapter editions.
            raise Stale()
    module = import_module(f"app.{package}.worker")
    await module.run(job)


@queue.task(name="snow.work", pass_context=True)
async def perform(context, job_id: str):
    job = await claim(UUID(job_id), context.job.id)
    if job is None:
        return
    status, error = "complete", None
    try:
        await run_module(job)
    except Stale:
        status, error = "stale", "输入版本已变更，请按新稿核查"
    except ExternalUncertain:
        status, error = "uncertain", "外部调用费用待核，请勿重复发送"
    except Retryable:
        status, error = "pending", "暂时不可用，等待重试"
    except HTTPException as exc:
        status, error = "failed", f"服务拒绝请求（{exc.status_code}）"
    except Exception as exc:  # noqa: BLE001 - the task boundary records a sanitized terminal failure
        # Do not propagate provider response bodies or SQL parameters to worker logs.
        logger.error("Job %s stopped (%s)", job.id, type(exc).__name__)
        status, error = "failed", "处理未完成，请核查服务配置和运行记录"
    async with await psycopg.AsyncConnection.connect(QUEUE_URL) as conn:
        await finish(conn, job.id, job.attempt, status, error)


async def main(mode: str):
    async with await psycopg.AsyncConnection.connect(QUEUE_URL) as check:
        await verify_queue_role(check)
    if mode != "dispatch":
        await verify_database_role()
    async with queue.open_async():
        if mode != "dispatch":
            await queue.run_worker_async(
                queues=[mode],
                concurrency=2 if mode == "interactive" else 1,
                update_heartbeat_interval=10,
                stalled_worker_timeout=STALE_SECONDS,
            )
            return
        async with await psycopg.AsyncConnection.connect(QUEUE_URL) as conn:
            while True:
                async with conn.transaction():
                    await recover(conn)
                    dispatched = await dispatch(conn)
                if not dispatched:
                    await asyncio.sleep(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("dispatch", "interactive", "batch"))
    asyncio.run(main(parser.parse_args().mode))
