"""Exercise the real durable queue on test-only lanes, without consuming another suite's work."""

import hashlib
from uuid import UUID, uuid4

import psycopg
from sqlalchemy import select

from app.memory.models import Batch
from app.platform import Job

from .conftest import Book, op


async def dispatch(book, kind):
    from app import queue as service

    lane = "m-" + uuid4().hex
    async with book.context() as ctx:
        target = (
            await ctx.db.scalars(
                select(Job).where(
                    Job.book_id == book.key, Job.status == "pending", Job.kind == kind
                )
            )
        ).one()
        target.queue = lane
    async with service.queue.open_async():
        async with await psycopg.AsyncConnection.connect(service.QUEUE_URL) as conn:
            assert await service.dispatch(conn, book_id=book.key) == 1
        await service.queue.run_worker_async(
            queues=[lane], wait=False, listen_notify=False, install_signal_handlers=False
        )
    async with book.context() as ctx:
        job = await ctx.db.get(Job, target.id)
        assert job.status == "complete" and job.attempt == 1
        assert job.queue_id is not None and not job.external


async def test_import_and_daily_share_real_queue_and_versioned_evidence(book, offline):
    # 20,000 synthetic codepoints and two distinct, widely separated source anchors.
    one = "杨岚决定出发，孟深执行。"
    two = "孟深听见回城信号。"
    padding = ("水声潺潺。" * 4000)[: 20000 - len(one) - len(two)]
    assert len(one + padding + two) == 20000
    raw = ("第一卷 山\n第一章 出发\n" + one + "\n" + padding + "\n第二章 归来\n" + two).encode()
    response = await book.client.post(
        book.path + "/imports",
        json=op(filename="test.txt", size=len(raw), sha256=hashlib.sha256(raw).hexdigest()),
    )
    assert response.status_code == 200
    route = book.path + "/imports/" + response.json()["id"]
    assert (await book.client.put(route + "/chunks/0", content=raw)).status_code == 200
    result = await book.client.post(route + "/publish", json={"catalog_version": 0})
    assert result.json()["chapter_count"] == 2
    before = await book.get("/memory")
    assert before["progress"]["pending"] == 2
    await dispatch(book, "memory.refresh")
    imported = await book.get("/memory")
    assert imported["progress"]["done"] == 2
    assert not offline.inputs
    other = (await book.client.post("books", json={"title": "日更对照"})).json()
    daily = Book(book.client, "books/" + other["id"], book.owner, UUID(other["id"]))
    await daily.append(one, padding)
    await dispatch(daily, "memory.refresh")
    await daily.append(two)
    await dispatch(daily, "memory.refresh")
    accumulated = await daily.get("/memory")

    def facts(view):
        return sorted(
            (e["title"], e["summary"], e.get("state"))
            for e in [*view["events"], *view["knowledge"]]
        )

    assert facts(imported) == facts(accumulated) and len(facts(imported)) == 2
    async with daily.context() as ctx:
        editions = (await ctx.db.scalars(select(Batch))).all()
        assert len(editions) == 2 and sum(x.coverage["codepoints"] for x in editions) == 20000
    assert not offline.inputs
    offline.response = {
        "answer": "只证实他听见。",
        "evidence": [{"ref": "p3", "quote": "孟深听见回城信号"}],
        "counter": [],
        "gaps": [],
    }
    submitted = await book.post("ask", allow_model=True, question="孟深听见什么？")
    assert submitted.status_code == 202
    await dispatch(book, "memory.ask")
    answered = await book.get("/memory/ask/" + submitted.json()["job_id"])
    assert answered["results"][0]["evidence"][0]["quote"] == "孟深听见回城信号"
    assert len(offline.inputs) == 1
