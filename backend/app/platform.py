"""Shared book authorization, frozen reads and durable job contract."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import BigInteger, DateTime, Index, UniqueConstraint, and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import Field

from .auth import Current
from .db import Session, bind_scope, sessions
from .models import Book, Edition, Head, Scoped, Volume, book_fk, json_field, timestamp


class Stale(Exception):
    """The transaction no longer has authority to publish."""


class ExternalUncertain(Exception):
    """An external request may have been billed. Do not replay."""


class Retryable(Exception):
    """Only a transient failure known to be safe to repeat."""


@dataclass
class BookContext:
    db: AsyncSession
    book: Book

    @property
    def owner_id(self) -> UUID:
        return self.book.owner_id

    @property
    def book_id(self) -> UUID:
        return self.book.id

    @property
    def scope(self):
        return {"owner_id": self.owner_id, "book_id": self.book_id}

    async def lock(self):
        self.book = await load_book(self.db, self.owner_id, self.book_id, lock=True)


async def load_book(db: AsyncSession, owner_id: UUID, book_id: UUID, lock=False):
    query = select(Book).where(Book.owner_id == owner_id, Book.id == book_id, ~Book.revoked)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    book = await db.scalar(query)
    if not book:
        raise HTTPException(404, "未找到作品")
    return book


async def book_context(book_id: UUID, account: Current, db: AsyncSession = Session):
    await bind_scope(db, account.id, book_id)
    return BookContext(db, await load_book(db, account.id, book_id))


def book_info(book: Book):
    fields = {"id", "title", "revision", "catalog_version", "profile_version", "memory_version"}
    return book.model_dump(mode="json", include=fields)


def chapter_info(head: Head, edition: Edition | None = None):
    result = head.model_dump(mode="json", include={"id", "volume_id", "title", "version"})
    if edition:
        result.update(
            edition.model_dump(
                mode="json", include={"title", "version", "paragraphs", "created_at"}
            )
        )
    return result


def edition_join(version=None):
    return and_(
        Head.owner_id == Edition.owner_id,
        Head.book_id == Edition.book_id,
        Head.id == Edition.chapter_id,
        Edition.version == (Head.version if version is None else version),
    )


async def chapter(ctx: BookContext, chapter_id: UUID, version: int | None = None):
    query = (
        select(Head, Edition)
        .join(Edition, edition_join(version))
        .where(Head.book_id == ctx.book_id, Head.id == chapter_id)
    )
    row = (await ctx.db.execute(query)).one_or_none()
    if row is None:
        raise HTTPException(404, "未找到章节或版本")
    return chapter_info(*row)


async def _read(ctx: BookContext, include_body: bool):
    # The book lock also guards catalog reorders and profile edits between statements.
    await ctx.lock()
    volumes = await ctx.db.scalars(
        select(Volume).where(Volume.book_id == ctx.book_id).order_by(Volume.position)
    )
    query = select(Head).where(Head.book_id == ctx.book_id).order_by(Head.position)
    if include_body:
        query = query.add_columns(Edition).outerjoin(Edition, edition_join())
    rows = (await ctx.db.execute(query)).all()
    if include_body and any(row[1] is None for row in rows):
        raise HTTPException(409, "章节清单缺版，无法生成完整快照")
    return dict(
        **book_info(ctx.book),
        profile=ctx.book.profile,
        volumes=[{"id": str(v.id), "title": v.title} for v in volumes],
        chapters=[chapter_info(*row) for row in rows],
    )


async def manifest(ctx: BookContext):
    return await _read(ctx, False)


async def snapshot(ctx: BookContext):
    return await _read(ctx, True)


async def invalidate_memory(ctx: BookContext):
    await ctx.lock()
    ctx.book.memory_version += 1
    await ctx.db.flush()


class Job(Scoped, table=True):
    __table_args__ = (
        book_fk(),
        UniqueConstraint("owner_id", "book_id", "kind", "key"),
        Index("job_dispatch", "status", "available_at"),
        Index("job_history", "owner_id", "book_id", "created_at"),
    )
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    revision: int
    memory_version: int
    kind: str
    key: str
    queue: str
    payload: dict = json_field()
    attempt: int = 0
    status: str = "pending"
    queue_id: int | None = Field(default=None, sa_type=BigInteger)
    external: bool = False
    error: str | None = None
    created_at: datetime = timestamp()
    available_at: datetime = timestamp()
    heartbeat: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    async def _current(self, ctx: BookContext):
        current = await ctx.db.scalar(
            select(Job)
            .where(Job.id == self.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if not current or current.status != "running" or current.attempt != self.attempt:
            raise Stale()
        return current

    @asynccontextmanager
    async def context(self, publish=False, check_versions=True):
        async with sessions().begin() as db:
            await bind_scope(db, self.owner_id, self.book_id)
            book = await load_book(db, self.owner_id, self.book_id, lock=publish)
            ctx = BookContext(db, book)
            if publish:
                await self._current(ctx)
                if check_versions and (
                    book.revision != self.revision or book.memory_version != self.memory_version
                ):
                    raise Stale()
            else:
                active = await db.scalar(
                    select(Job.id).where(
                        Job.id == self.id, Job.status == "running", Job.attempt == self.attempt
                    )
                )
                if not active:
                    raise Stale()
            yield ctx

    async def mark_external(self, ctx: BookContext | None = None):
        if ctx is None:
            async with self.context(
                publish=True, check_versions=not self.kind.startswith("memory.")
            ) as tx:
                current = await self._current(tx)
                if current.external:
                    raise ExternalUncertain()
                current.external = True
            return
        if (ctx.owner_id, ctx.book_id, ctx.book.revision, ctx.book.memory_version) != (
            self.owner_id,
            self.book_id,
            self.revision,
            self.memory_version,
        ):
            raise Stale()
        current = await self._current(ctx)
        if current.external:
            raise ExternalUncertain()
        current.external = True

    async def clear_external(self, ctx: BookContext | None = None):
        if ctx is None:
            async with self.context(publish=True, check_versions=False) as tx:
                await self.clear_external(tx)
        else:
            current = await self._current(ctx)
            current.external = False


async def enqueue(ctx: BookContext, kind: str, payload: dict, key: str, queue="interactive"):
    if queue not in {"interactive", "batch"}:
        raise ValueError("未知任务队列")
    await ctx.lock()
    existing = await ctx.db.scalar(
        select(Job).where(Job.book_id == ctx.book_id, Job.kind == kind, Job.key == key)
    )
    if existing:
        if existing.payload != payload or existing.queue != queue:
            raise HTTPException(409, "同一任务号的内容不一致")
        return existing
    job = Job(
        **ctx.scope,
        kind=kind,
        key=key,
        payload=payload,
        queue=queue,
        revision=ctx.book.revision,
        memory_version=ctx.book.memory_version,
    )
    ctx.db.add(job)
    await ctx.db.flush()
    return job
