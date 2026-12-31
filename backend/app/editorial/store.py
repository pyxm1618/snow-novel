"""Queries include both book and account even with PostgreSQL row policies enabled."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from .models import Artifact


def now() -> str:
    return datetime.now(UTC).isoformat()


def in_book(ctx, kind: str):
    return select(Artifact).where(
        Artifact.owner_id == ctx.owner_id,
        Artifact.book_id == ctx.book_id,
        Artifact.kind == kind,
    )


async def latest(ctx, run_id: UUID, kind: str, key: str = "main") -> Artifact | None:
    statement = (
        in_book(ctx, kind)
        .where(Artifact.scope_id == run_id, Artifact.key == key)
        .order_by(Artifact.rev.desc())
        .limit(1)
    )
    return (await ctx.db.scalars(statement)).first()


async def records(ctx, run_id: UUID, kind: str, *, with_time=False) -> list[dict]:
    statement = (
        in_book(ctx, kind)
        .where(Artifact.scope_id == run_id)
        .order_by(Artifact.created_at, Artifact.key, Artifact.rev)
    )
    return [
        ({**row.payload, "recorded_at": row.created_at.isoformat()} if with_time else row.payload)
        for row in await ctx.db.scalars(statement)
    ]


async def append(ctx, run_id: UUID, kind: str, payload: dict, key: str = "main", rev: int = 1):
    row = Artifact(
        owner_id=ctx.owner_id,
        book_id=ctx.book_id,
        scope_id=run_id,
        kind=kind,
        key=key,
        rev=rev,
        payload=payload,
    )
    ctx.db.add(row)
    await ctx.db.flush()
    return row
