import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import select

from app.db import bind_scope, sessions
from app.platform import BookContext, Job, Stale, load_book


async def make_job(author):
    client, path, _ = author
    owner_id = UUID((await client.get("auth/me")).json()["id"])
    book_id = UUID(path.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner_id, book_id)
        ctx = BookContext(db, await load_book(db, owner_id, book_id))
        job = Job(
            **ctx.scope,
            kind="memory.refresh",
            queue="test-" + uuid4().hex,
            key=uuid4().hex,
            revision=ctx.book.revision,
            memory_version=ctx.book.memory_version,
            payload={"private_note": "仅留在业务待办中"},
        )
        db.add(job)
    return job


async def test_dispatch_rollback_and_worker(author, monkeypatch):
    from app import queue as service

    job = await make_job(author)
    observed = []

    async def run(active):
        async with active.context(publish=True) as ctx:
            observed.append((ctx.owner_id, ctx.book_id, active.attempt))

    monkeypatch.setattr(service, "run_module", run)
    async with service.queue.open_async():
        async with await psycopg.AsyncConnection.connect(service.QUEUE_URL) as conn:
            assert await service.dispatch(conn, book_id=job.book_id) == 1
            await conn.rollback()
            count = await (
                await conn.execute(
                    "SELECT count(*) FROM procrastinate_jobs WHERE queue_name=%s", (job.queue,)
                )
            ).fetchone()
            assert count == (0,)
            assert await service.dispatch(conn, book_id=job.book_id) == 1
            assert await service.dispatch(conn, book_id=job.book_id) == 0
            args = await (
                await conn.execute(
                    "SELECT args FROM procrastinate_jobs WHERE queue_name=%s", (job.queue,)
                )
            ).fetchone()
            assert args == ({"job_id": str(job.id)},)
        await service.queue.run_worker_async(
            queues=[job.queue], wait=False, listen_notify=False, install_signal_handlers=False
        )
    assert observed == [(job.owner_id, job.book_id, 1)]
    client, path, _ = author
    assert (await client.get(path + "/jobs")).json()[0]["status"] == "complete"


# The only test double is the slow external stage. The worker process, Procrastinate queue,
# database transactions, SIGKILL and loss of eligibility are real.
CRASH_WORKER = """
import asyncio, sys
from pathlib import Path
from app import queue as service

async def stage(job):
    if sys.argv[2] in ('external','before_publish'):
        await job.mark_external()
    if sys.argv[2] == 'before_publish':
        await job.clear_external()
    Path(sys.argv[3]).write_text(str(job.attempt))
    await asyncio.sleep(60)

service.run_module=stage
asyncio.run(service.main(sys.argv[1]))
"""


@pytest.mark.parametrize("stage", ["claim", "external", "before_publish"])
async def test_interrupted_worker_never_publishes_late(author, stage, tmp_path):
    from app import queue as service

    job = await make_job(author)
    async with (
        service.queue.open_async(),
        await psycopg.AsyncConnection.connect(service.QUEUE_URL) as conn,
    ):
        assert await service.dispatch(conn, book_id=job.book_id) == 1
    marker = tmp_path / "claimed"
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        CRASH_WORKER,
        job.queue,
        stage,
        str(marker),
        cwd=Path(__file__).parents[1],
    )
    try:
        for _ in range(150):
            if marker.exists() or child.returncode is not None:
                break
            await asyncio.sleep(0.1)
        assert marker.read_text() == "1"
    finally:
        if child.returncode is None:
            child.kill()
        await asyncio.wait_for(child.wait(), 5)
    assert child.returncode < 0
    await asyncio.sleep(1.2)
    async with await psycopg.AsyncConnection.connect(service.QUEUE_URL, autocommit=True) as conn:
        async with asyncio.timeout(5):
            while True:
                async with conn.transaction():
                    await service.recover(conn, stale_seconds=1, job_ids=[job.id])
                    state = await (
                        await conn.execute("SELECT status,external FROM job WHERE id=%s", (job.id,))
                    ).fetchone()
                if state[0] != "running":
                    break
                await asyncio.sleep(0.1)
        assert state == (("uncertain", True) if stage == "external" else ("pending", False))
        if stage == "external":
            assert await service.dispatch(conn, book_id=job.book_id) == 0
        else:
            await conn.execute(
                "UPDATE job SET status='cancelled' WHERE id=%s AND status='pending' AND attempt=1",
                (job.id,),
            )
    job.attempt = 1
    with pytest.raises(Stale):
        async with job.context(publish=True):
            pytest.fail("obsolete attempt retained its publication lease")


@asynccontextmanager
async def simulated_attempts(author):
    created = []

    async def running():
        job = await make_job(author)
        created.append(job)
        async with sessions().begin() as db:
            await bind_scope(db, job.owner_id, job.book_id)
            job.status = "running"
            job.attempt = 1
            db.add(job)
        return job

    try:
        yield running
    finally:
        if created:
            first = created[0]
            ids = {job.id for job in created}
            async with sessions().begin() as db:
                await bind_scope(db, first.owner_id, first.book_id)
                rows = (
                    await db.scalars(
                        select(Job).where(Job.id.in_(ids), Job.queue_id.is_(None)).with_for_update()
                    )
                ).all()
                assert {row.id for row in rows} == ids
                for row in rows:
                    if row.status in {"pending", "running"}:
                        row.status = "cancelled"
                await db.flush()
                assert all(row.status in {"cancelled", "uncertain"} for row in rows)


async def test_saved_text_restored_text_and_new_evidence_fence_results(author):
    from app.platform import invalidate_memory

    client, book, _ = author
    chapter = (
        await client.post(
            book + "/chapters",
            json={"operation_id": str(uuid4()), "catalog_version": 0, "title": "最初版本"},
        )
    ).json()
    path = book + "/chapters/" + chapter["id"]

    async with simulated_attempts(author) as running:
        pre_edit = await running()
        saved = await client.put(
            path,
            json={
                "operation_id": str(uuid4()),
                "base_version": 1,
                "title": "新版本",
                "paragraphs": [{"id": chapter["paragraphs"][0]["id"], "text": "她故意说了反话。"}],
            },
        )
        assert saved.json()["version"] == 2
        pre_restore = await running()
        restored = await client.post(
            path + "/restore", json={"operation_id": str(uuid4()), "base_version": 2, "version": 1}
        )
        assert restored.json()["paragraphs"] == chapter["paragraphs"]
        for old in [pre_edit, pre_restore]:
            with pytest.raises(Stale):
                async with old.context(publish=True):
                    pytest.fail("restoration accidentally reactivated an old result")
        before_evidence = await running()
        async with before_evidence.context(publish=True) as ctx:
            await invalidate_memory(ctx)
        with pytest.raises(Stale):
            async with before_evidence.context(publish=True):
                pytest.fail("late evidence did not invalidate a stale result")


async def test_recovery_drains_more_than_two_batches_without_touching_other_work(author):
    from app import queue as service

    async with simulated_attempts(author) as running:
        unrelated = await running()
        jobs = [await running() for _ in range(65)]
        await jobs[-1].mark_external()
        ids = [job.id for job in jobs]
        async with await psycopg.AsyncConnection.connect(
            service.QUEUE_URL, autocommit=True
        ) as conn:
            counts = []
            for _ in range(4):
                async with conn.transaction():
                    counts.append(await service.recover(conn, job_ids=ids))
            assert counts == [32, 32, 1, 0]
            rows = dict(
                await (
                    await conn.execute(
                        "SELECT id,status FROM job WHERE id=ANY(%s::uuid[])",
                        ([*ids, unrelated.id],),
                    )
                ).fetchall()
            )
            assert rows[unrelated.id] == "running"
            assert rows[ids[-1]] == "uncertain"
            assert all(rows[key] == "pending" for key in ids[:-1])
        for job in (jobs[0], jobs[-1]):
            with pytest.raises(Stale):
                async with job.context(publish=True):
                    pytest.fail("a reclaimed attempt was still eligible")
