import hashlib
import json
from difflib import SequenceMatcher
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import Current
from .db import Session
from .editorial.standards import versioned_profile
from .models import Book, Edition, Head, Material, Receipt, Upload, Volume
from .platform import (
    BookContext,
    Job,
    book_context,
    book_info,
    chapter,
    chapter_info,
    enqueue,
    manifest,
)
from .schemas import (
    CatalogChange,
    NewBook,
    NewChapter,
    NewVolume,
    Operation,
    Paragraph,
    Profile,
    Reorder,
    Restore,
    Save,
    UpdateProfile,
)

router = APIRouter(prefix="/books")
Context = Annotated[BookContext, Depends(book_context)]


async def receipt(ctx: BookContext, body: Operation, action: str):
    await ctx.lock()
    encoded = json.dumps([action, body.model_dump(mode="json")], sort_keys=True).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    previous = await ctx.db.get(Receipt, (ctx.book_id, body.operation_id))
    if previous:
        if previous.fingerprint != digest:
            raise HTTPException(409, "操作号已用于其他内容，请核对本机记录")
        return previous
    return Receipt(**ctx.scope, operation_id=body.operation_id, fingerprint=digest)


def record(ctx: BookContext, operation: Receipt, result: dict):
    operation.response = result
    ctx.db.add(operation)
    return result


def check_catalog(ctx: BookContext, version: int):
    if ctx.book.catalog_version != version:
        raise HTTPException(409, "目录已变更，请刷新后重新确认顺序")


async def changed(ctx: BookContext, reason: str, chapters=()):
    ctx.book.revision += 1
    if reason in {"catalog", "import"}:
        ctx.book.catalog_version += 1
    await ctx.db.flush()
    # A newer edition supersedes undispatched refresh requests. Existing chapter
    # versions stay immutable and the next worker checks all missing editions.
    pending = await ctx.db.scalars(
        select(Job)
        .where(
            Job.book_id == ctx.book_id,
            Job.kind == "memory.refresh",
            Job.revision < ctx.book.revision,
            Job.status == "pending",
        )
        .with_for_update()
    )
    for previous in pending:
        previous.status = "stale"
        previous.error = "已有新版本，随新任务补齐未整理的章节"
    await enqueue(
        ctx,
        kind="memory.refresh",
        queue="batch",
        key=str(ctx.book.revision),
        payload={"chapter_ids": [str(i) for i in chapters], "reason": reason},
    )


def upload_info(upload: Upload):
    return upload.model_dump(mode="json", exclude={"owner_id", "book_id"})


async def catalog(ctx: BookContext):
    view = await manifest(ctx)
    uploads = await ctx.db.scalars(select(Upload).order_by(Upload.created_at.desc()))
    return dict(**view, imports=[upload_info(u) for u in uploads])


@router.get("")
async def books(account: Current, db: AsyncSession = Session):
    rows = await db.scalars(
        select(Book).where(Book.owner_id == account.id).order_by(Book.created_at.desc())
    )
    return [book_info(book) for book in rows]


@router.post("")
async def create_book(body: NewBook, account: Current, db: AsyncSession = Session):
    book = Book(owner_id=account.id, title=body.title, profile=Profile().model_dump())
    db.add(book)
    await db.flush()
    return book_info(book)


@router.get("/{book_id}")
async def get_catalog(ctx: Context):
    return await catalog(ctx)


@router.put("/{book_id}/profile")
async def update_profile(body: UpdateProfile, ctx: Context):
    op = await receipt(ctx, body, "profile")
    if op.response:
        return op.response
    if body.base_version != ctx.book.profile_version:
        return JSONResponse(
            status_code=409,
            content={
                "detail": "作者资料已变更，请核对两份内容",
                "profile": ctx.book.profile,
                "profile_version": ctx.book.profile_version,
            },
        )
    ctx.book.profile = await versioned_profile(ctx, body.profile)
    ctx.book.profile_version += 1
    ctx.db.add(Material(**ctx.scope, version=ctx.book.profile_version, profile=ctx.book.profile))
    await changed(ctx, "profile")
    return record(ctx, op, book_info(ctx.book))


@router.get("/{book_id}/profiles")
async def profiles(ctx: Context):
    rows = await ctx.db.scalars(select(Material).order_by(Material.version.desc()))
    return [item.model_dump(exclude={"owner_id", "book_id"}) for item in rows]


async def catalog_operation(ctx: BookContext, body: CatalogChange, action: str):
    op = await receipt(ctx, body, action)
    if not op.response:
        check_catalog(ctx, body.catalog_version)
    return op


@router.post("/{book_id}/volumes")
async def create_volume(body: NewVolume, ctx: Context):
    op = await catalog_operation(ctx, body, "volume")
    if op.response:
        return op.response
    position = await ctx.db.scalar(select(func.count()).select_from(Volume))
    volume = Volume(**ctx.scope, title=body.title, position=position)
    ctx.db.add(volume)
    await changed(ctx, "catalog")
    return record(ctx, op, {"id": str(volume.id), "title": volume.title})


@router.post("/{book_id}/chapters")
async def create_chapter(body: NewChapter, ctx: Context):
    op = await catalog_operation(ctx, body, "chapter")
    if op.response:
        return op.response
    volume = await ctx.db.get(Volume, body.volume_id) if body.volume_id else None
    if body.volume_id and not volume:
        raise HTTPException(404, "卷不存在")
    # The book lock protects this insertion point and the following renumbering.
    # Unassigned chapters precede every volume, just as in the author's directory.
    later = select(func.min(Head.position)).join(Volume, Volume.id == Head.volume_id)
    if volume:
        later = later.where(Volume.position > volume.position)
    position = await ctx.db.scalar(later)
    if position is None:
        position = await ctx.db.scalar(select(func.count()).select_from(Head))
    else:
        await ctx.db.execute(
            update(Head)
            .where(
                Head.owner_id == ctx.owner_id,
                Head.book_id == ctx.book_id,
                Head.position >= position,
            )
            .values(position=Head.position + 1)
        )
    head = Head(**ctx.scope, title=body.title, position=position, volume_id=body.volume_id)
    ctx.db.add(head)
    await ctx.db.flush()
    edition = Edition(
        **ctx.scope,
        chapter_id=head.id,
        version=1,
        revision=ctx.book.revision + 1,
        title=head.title,
        paragraphs=[Paragraph(id=uuid4(), text="").model_dump(mode="json")],
    )
    ctx.db.add(edition)
    await changed(ctx, "catalog", [head.id])
    return record(ctx, op, chapter_info(head, edition))


def verify_order(original: dict, ordered: list):
    if len(original) != len(ordered) or original.keys() != {item.id for item in ordered}:
        raise HTTPException(409, "新目录存在缺项、重复项或未知项")


@router.put("/{book_id}/catalog")
async def reorder(body: Reorder, ctx: Context):
    op = await catalog_operation(ctx, body, "order")
    if op.response:
        return op.response
    volumes = {v.id: v for v in await ctx.db.scalars(select(Volume))}
    heads = {h.id: h for h in await ctx.db.scalars(select(Head))}
    verify_order(volumes, body.volumes)
    verify_order(heads, body.chapters)
    for index, volume in enumerate(body.volumes):
        volumes[volume.id].position = index
        volumes[volume.id].title = volume.title
    ranks = {None: -1, **{v.id: index for index, v in enumerate(body.volumes)}}
    if any(entry.volume_id not in ranks for entry in body.chapters):
        raise HTTPException(404, "卷不存在")
    # Retain the submitted order within each volume, including moves across volumes.
    ordered = sorted(body.chapters, key=lambda entry: ranks[entry.volume_id])
    for index, entry in enumerate(ordered):
        heads[entry.id].position = index
        heads[entry.id].volume_id = entry.volume_id
    await changed(ctx, "catalog")
    return record(ctx, op, await catalog(ctx))


@router.get("/{book_id}/chapters/{chapter_id}")
async def get_chapter(ctx: Context, chapter_id: UUID, version: int | None = None):
    return await chapter(ctx, chapter_id, version)


@router.get("/{book_id}/chapters/{chapter_id}/history")
async def history(ctx: Context, chapter_id: UUID):
    query = (
        select(Edition.version, Edition.title, Edition.created_at)
        .where(Edition.chapter_id == chapter_id)
        .order_by(Edition.version.desc())
    )
    rows = (await ctx.db.execute(query)).mappings().all()
    if not rows:
        raise HTTPException(404, "未找到章节")
    return rows


def paragraph_changes(before: list[dict], after: list[dict]):
    """Record changed runs including retained neighbors for split and merge inspection."""
    old = [p["id"] for p in before]
    new = [p["id"] for p in after]
    operations = SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    return [
        {"before": old[max(i - 1, 0) : j + 1], "after": new[max(k - 1, 0) : l + 1]}
        for tag, i, j, k, l in operations
        if tag != "equal"
    ]


async def append_edition(ctx: BookContext, chapter_id: UUID, body: Save | Restore):
    op = await receipt(ctx, body, f"{type(body).__name__}/{chapter_id}")
    if op.response:
        return op.response
    head = await ctx.db.get(Head, chapter_id, with_for_update=True)
    if not head:
        raise HTTPException(404, "未找到章节")
    current = await chapter(ctx, chapter_id)
    if body.base_version != head.version:
        base = (
            await chapter(ctx, chapter_id, body.base_version)
            if body.base_version < head.version
            else None
        )
        return JSONResponse(
            status_code=409,
            content={
                "detail": "云端版本已变更，请核对后选择要保留的内容",
                "base": base,
                "current": current,
                "local": body.model_dump(mode="json"),
            },
        )
    if isinstance(body, Restore):
        source = await chapter(ctx, chapter_id, body.version)
        restored_from = body.version
    else:
        source = body.model_dump(mode="json")
        restored_from = None
    head.version += 1
    head.title = source["title"]
    edition = Edition(
        **ctx.scope,
        chapter_id=head.id,
        version=head.version,
        revision=ctx.book.revision + 1,
        title=head.title,
        paragraphs=source["paragraphs"],
        restored_from=restored_from,
        lineage=paragraph_changes(current["paragraphs"], source["paragraphs"]),
    )
    ctx.db.add(edition)
    await changed(ctx, "save", [head.id])
    return record(ctx, op, chapter_info(head, edition))


@router.put("/{book_id}/chapters/{chapter_id}")
async def save(ctx: Context, chapter_id: UUID, body: Save):
    return await append_edition(ctx, chapter_id, body)


@router.post("/{book_id}/chapters/{chapter_id}/restore")
async def restore(ctx: Context, chapter_id: UUID, body: Restore):
    return await append_edition(ctx, chapter_id, body)


@router.get("/{book_id}/jobs")
async def jobs(ctx: Context):
    query = select(Job).order_by(Job.created_at.desc())
    return [
        job.model_dump(
            include={"id", "kind", "status", "attempt", "error", "revision", "created_at"}
        )
        for job in await ctx.db.scalars(query)
    ]
