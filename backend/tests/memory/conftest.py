"""Offline, isolated PG fixtures. No provider credentials or imported manuscript."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db import bind_scope, sessions
from app.memory.worker import run
from app.platform import BookContext, ExternalUncertain, Job, Stale, load_book


def op(**kwargs):
    return {"operation_id": str(uuid4()), **kwargs}


@dataclass
class Book:
    client: object
    path: str
    owner: UUID
    key: UUID

    @asynccontextmanager
    async def context(self):
        async with sessions().begin() as db:
            await bind_scope(db, self.owner, self.key)
            yield BookContext(db, await load_book(db, self.owner, self.key))

    async def get(self, route=""):
        response = await self.client.get(self.path + route)
        assert response.status_code == 200, response.text
        return response.json()

    async def append(self, *lines, volume=None):
        catalog = await self.get()
        response = await self.client.post(
            self.path + "/chapters",
            json=op(
                title=f"章{len(catalog['chapters']) + 1}",
                catalog_version=catalog["catalog_version"],
                volume_id=volume,
            ),
        )
        assert response.status_code == 200, response.text
        return await self.save(response.json(), *lines)

    async def save(self, chapter, *lines):
        current = chapter["paragraphs"][0]["id"]
        body = op(
            title=chapter["title"],
            base_version=chapter["version"],
            paragraphs=[
                {"id": str(uuid4()) if n else current, "text": s} for n, s in enumerate(lines)
            ],
        )
        response = await self.client.put(self.path + "/chapters/" + chapter["id"], json=body)
        assert response.status_code == 200, response.text
        return response.json()

    async def start(self, kind="memory.refresh"):
        async with self.context() as ctx:
            job = await ctx.db.scalar(
                select(Job)
                .where(Job.kind == kind, Job.status == "pending")
                .order_by(Job.created_at.desc())
                .limit(1)
            )
            assert job
            job.status = "running"
            job.attempt += 1
            return job

    async def perform(self, job):
        status = "failed"
        try:
            await run(job)
            status = "complete"
        except Stale:
            status = "stale"
            raise
        except ExternalUncertain:
            status = "uncertain"
            raise
        finally:
            async with self.context() as ctx:
                current = await ctx.db.get(Job, job.id)
                if current.status == "running" and current.attempt == job.attempt:
                    current.status = "uncertain" if current.external else status
        return job

    async def work(self, kind="memory.refresh"):
        return await self.perform(await self.start(kind))

    async def post(self, route, **fields):
        catalog = await self.get()
        body = op(base_version=catalog["memory_version"], revision=catalog["revision"])
        return await self.client.post(self.path + "/memory/" + route, json={**body, **fields})


@pytest.fixture
async def book(author, monkeypatch):
    monkeypatch.delenv("SNOW_MODEL_POLICY_FILE", raising=False)
    monkeypatch.delenv("SNOW_MODEL_KEY_FILE", raising=False)
    client, path, _ = author
    return Book(
        client, path, UUID((await client.get("auth/me")).json()["id"]), UUID(path.split("/")[-1])
    )


@pytest.fixture
async def offline(book, monkeypatch, tmp_path):
    """Intercept only the provider transport. Authorization, budgeting and receipts stay real."""
    import json
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    import httpx

    from app.editorial import gateway

    policy = tmp_path / "local-approval.json"
    entry = {
        "authorization_id": str(uuid4()),
        "owner_id": str(book.owner),
        "book_id": str(book.key),
        "purposes": ["memory", "cognition"],
        "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "agreement_ref": "offline-test",
        "manuscript_authorized": True,
        "domestic_processing_verified": True,
        "retention_verified": True,
        "deletion_verified": True,
        "no_training_verified": True,
        "access_controls_verified": True,
        "max_cny": "1",
        "max_tokens": 500000,
        "endpoint": gateway.ENDPOINT,
        "models": [
            {
                "alias": "deepseek-flash",
                "tokenizer_bound_checked": True,
                "context_tokens": 65536,
                "output_tokens": 4096,
                "input_cny_per_million": "1",
                "output_cny_per_million": "2",
            }
        ],
    }
    policy.write_text(json.dumps({"permits": [entry]}))
    monkeypatch.setenv("SNOW_MODEL_POLICY_FILE", str(policy))
    calls = SimpleNamespace(
        inputs=[],
        response={"summary": "只见本人做出决定。", "observations": [], "questions": [], "gaps": []},
        after=None,
    )

    async def respond(request):
        assert str(request.url) == gateway.ENDPOINT
        body = json.loads(request.content)
        calls.inputs.append(json.loads(body["messages"][1]["content"]))
        if calls.after:
            await calls.after()
        if calls.response is None:
            raise httpx.ReadTimeout("offline fault injection")
        return httpx.Response(
            200,
            json={
                "id": str(uuid4()),
                "model": body["model"],
                "usage": {"prompt_tokens": 300, "completion_tokens": 80, "total_tokens": 380},
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(calls.response, ensure_ascii=False),
                        },
                    }
                ],
            },
        )

    monkeypatch.setattr(gateway, "api_key", lambda: uuid4().hex)
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(
        gateway,
        "httpx",
        SimpleNamespace(
            HTTPError=httpx.HTTPError,
            Timeout=httpx.Timeout,
            AsyncClient=lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs),
        ),
    )
    return calls
