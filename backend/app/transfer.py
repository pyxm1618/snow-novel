"""Private immutable TXT chunks, restartable section staging and atomic publication."""

import hashlib
import io
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from starlette.concurrency import run_in_threadpool

from .auth import current_account
from .db import sessions
from .export_text import render_text
from .models import Head, Material, Staged, Upload, Volume
from .parser import PARSER_VERSION, InvalidText, parse, verify_section
from .platform import book_context, snapshot
from .schemas import Input, Operation
from .writing import Context, changed, check_catalog, receipt, record, upload_info

router = APIRouter(prefix="/books/{book_id}")


class Start(Operation):
    filename: str = Field(min_length=1, max_length=256, pattern=r"^[^/\\\x00\r\n]+$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size: int = Field(gt=0, le=64 * 1024 * 1024)
    encoding: Literal["utf-8", "gb18030"] = "utf-8"


class Publish(Input):
    catalog_version: int = Field(ge=0)


def directory(upload: Upload):
    root = Path(os.environ["PRIVATE_STORAGE"])
    return root / upload.owner_id.hex / upload.book_id.hex / upload.id.hex


def store(path: Path, content: bytes):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=path.parent) as staging:
        staging.write(content)
        staging.flush()
        os.fsync(staging.fileno())
        try:
            os.link(staging.name, path)
        except FileExistsError:
            if path.read_bytes() != content:
                raise HTTPException(409, "本片内容与已收片不符，请重新导入") from None
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def original(upload: Upload):
    total = (upload.size + upload.chunk_size - 1) // upload.chunk_size
    if upload.received != list(range(total)):
        raise HTTPException(409, "分片未全部上传，请补传缺片")
    try:
        raw = b"".join((directory(upload) / str(i)).read_bytes() for i in range(total))
    except FileNotFoundError:
        raise HTTPException(409, "原件分片缺失，请核对备份") from None
    if len(raw) != upload.size or hashlib.sha256(raw).hexdigest() != upload.sha256:
        raise InvalidText("原件大小或 SHA-256 校验失败")
    return raw


async def load_upload(ctx: Context, upload_id: UUID, lock=False):
    query = select(Upload).where(Upload.book_id == ctx.book_id, Upload.id == upload_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    upload = await ctx.db.scalar(query)
    if upload is None:
        raise HTTPException(404, "未找到导入记录")
    return upload


@router.post("/imports")
async def begin(ctx: Context, body: Start):
    op = await receipt(ctx, body, "import")
    if op.response:
        return upload_info(await load_upload(ctx, UUID(op.response["id"])))
    upload = Upload(
        **ctx.scope, **body.model_dump(exclude={"operation_id"}), parser_version=PARSER_VERSION
    )
    ctx.db.add(upload)
    return record(ctx, op, upload_info(upload))


@router.get("/imports/{upload_id}")
async def progress(ctx: Context, upload_id: UUID):
    return upload_info(await load_upload(ctx, upload_id))


@router.put("/imports/{upload_id}/chunks/{index}")
async def chunk(ctx: Context, upload_id: UUID, index: int, request: Request):
    upload = await load_upload(ctx, upload_id)
    if index < 0 or index * upload.chunk_size >= upload.size:
        raise HTTPException(422, "分片编号超出范围")
    size = min(upload.chunk_size, upload.size - index * upload.chunk_size)
    content = bytearray()
    async for part in request.stream():
        if len(content) + len(part) > size:
            raise HTTPException(422, "分片尺寸超出声明值")
        content.extend(part)
    if len(content) != size:
        raise HTTPException(422, "分片尺寸不足")
    upload = await load_upload(ctx, upload_id, lock=True)
    if upload.status == "failed":
        raise HTTPException(409, "原件校验失败，请重新导入")
    await run_in_threadpool(store, directory(upload) / str(index), bytes(content))
    upload.received = sorted({*upload.received, index})
    return upload_info(upload)


@asynccontextmanager
async def publication(request: Request, book_id: UUID):
    # Neither the request nor the parser holds a connection between batches.
    async with sessions().begin() as db:
        account = await current_account(request, db)
        yield await book_context(book_id, account, db)


async def stage_batch(request: Request, upload: Upload, batch: list[Staged], raw: bytes):
    async with publication(request, upload.book_id) as ctx:
        db = ctx.db
        window = (
            select(Staged)
            .where(
                Staged.upload_id == upload.id,
                Staged.position.between(batch[0].position, batch[-1].position),
            )
            .order_by(Staged.position)
        )
        existing = set(await db.scalars(window.with_only_columns(Staged.position)))
        missing = [row.model_dump() for row in batch if row.position not in existing]
        if missing:
            await db.execute(insert(Staged).on_conflict_do_nothing(), missing)
        stored = (await db.scalars(window)).all()
        for expected, row in zip(batch, stored, strict=True):
            if expected.model_dump() != row.model_dump():
                raise InvalidText(f"暂存段 {expected.position} 版本或内容不符")
            verify_section(raw, row, upload.encoding)


async def stage(request: Request, upload: Upload):
    raw = await run_in_threadpool(original, upload)
    warnings = []
    batch, chapters = [], []
    cursor = count = 0
    for row in parse(raw, upload, warnings):
        if row.start_byte != cursor or row.end_byte <= cursor:
            raise InvalidText(f"字节 {cursor} 附近重复或缺失")
        count += 1
        if row.chapter_id:
            chapters.append(row.chapter_id)
        cursor = row.end_byte
        batch.append(row)
        if len(batch) == 100 or cursor - batch[0].start_byte >= 1024 * 1024:
            await stage_batch(request, upload, batch, raw)
            batch = []
    if batch:
        await stage_batch(request, upload, batch, raw)
    if cursor != len(raw) or not chapters:
        raise InvalidText("未找到正文或原件区间未完整覆盖")
    return chapters, count, warnings


async def publish_rows(ctx: Context, upload: Upload, chapters: list[UUID], total: int):
    params = {"upload": upload.id, "revision": ctx.book.revision + 1}
    count = await ctx.db.scalar(
        select(func.count()).select_from(Staged).where(Staged.upload_id == upload.id)
    )
    if count != total:
        raise HTTPException(409, "暂存区间数不符")
    volumes = await ctx.db.execute(
        text("""
        INSERT INTO volume(owner_id,book_id,id,title,position)
        SELECT owner_id,book_id,volume_id,title,row_number() over (ORDER BY position)-1
        FROM staged WHERE upload_id=:upload AND chapter_id IS NULL
    """),
        params,
    )
    heads = await ctx.db.execute(
        text("""
        INSERT INTO head(owner_id,book_id,id,volume_id,title,position,version)
        SELECT owner_id,book_id,chapter_id,volume_id,title,row_number() over (ORDER BY position)-1,1
        FROM staged WHERE upload_id=:upload AND chapter_id IS NOT NULL
    """),
        params,
    )
    editions = await ctx.db.execute(
        text("""
        INSERT INTO edition(owner_id,book_id,chapter_id,title,version,revision,paragraphs,lineage,created_at)
        SELECT owner_id,book_id,chapter_id,title,1,:revision,paragraphs,'[]'::jsonb,now()
        FROM staged WHERE upload_id=:upload AND chapter_id IS NOT NULL
    """),
        params,
    )
    published = list(await ctx.db.scalars(select(Head.id).order_by(Head.position)))
    if (
        published != chapters
        or volumes.rowcount + heads.rowcount != total
        or editions.rowcount != len(chapters)
    ):
        raise HTTPException(409, "发布前后目录顺序、正文或数量不符")
    upload.status = "ready"
    upload.chapter_count = len(chapters)
    await changed(ctx, "import", chapters)


def existing_result(upload: Upload):
    if upload.status == "ready":
        return upload_info(upload)
    if upload.status == "failed":
        raise HTTPException(422, upload.warnings[0])
    if upload.status != "uploading":
        raise HTTPException(409, "导入记录状态异常，请刷新后重试")
    return None


@router.post("/imports/{upload_id}/publish")
async def publish(request: Request, book_id: UUID, upload_id: UUID, body: Publish):
    async with publication(request, book_id) as ctx:
        source = await load_upload(ctx, upload_id)
        if result := existing_result(source):
            return result
        check_catalog(ctx, body.catalog_version)

    failure = None
    try:
        chapters, total, warnings = await stage(request, source)
    except InvalidText as exc:
        failure = str(exc)

    async with publication(request, book_id) as ctx:
        await ctx.lock()
        upload = await load_upload(ctx, upload_id, lock=True)
        if result := existing_result(upload):
            return result
        check_catalog(ctx, body.catalog_version)
        if upload_info(upload) != upload_info(source):
            raise HTTPException(409, "原件信息已变更，请重新核对分片")
        if failure:
            upload.status, upload.warnings = "failed", [failure]
            return JSONResponse(status_code=422, content={"detail": failure})
        if await ctx.db.scalar(select(Head.id).limit(1)) or await ctx.db.scalar(
            select(Volume.id).limit(1)
        ):
            raise HTTPException(409, "请在空目录中导入，已写章节不会被覆盖")
        upload.warnings = warnings
        await publish_rows(ctx, upload, chapters, total)
        return upload_info(upload)


def download(content: bytes, filename: str):
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-SHA256": hashlib.sha256(content).hexdigest(),
        },
    )


@router.get("/imports/{upload_id}/original")
async def download_original(ctx: Context, upload_id: UUID):
    upload = await load_upload(ctx, upload_id)
    try:
        raw = await run_in_threadpool(original, upload)
    except InvalidText as exc:
        raise HTTPException(409, str(exc)) from None
    return download(raw, "original.txt")


def archive(view: dict, plain: bytes, profiles: list, reviews: list):
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as output:
        output.writestr("manuscript.txt", plain)
        for name, rows in (("snapshot", view), ("profiles", profiles), ("reviews", reviews)):
            output.writestr(f"{name}.json", json.dumps(rows, ensure_ascii=False, default=str))
    return stream.getvalue()


@router.get("/export")
async def export(ctx: Context, format: Literal["txt", "zip"] = "txt"):
    view = await snapshot(ctx)
    imported = await ctx.db.scalar(select(Upload).where(Upload.status == "ready"))
    if imported:
        try:
            raw = await run_in_threadpool(original, imported)
        except InvalidText as exc:
            raise HTTPException(409, str(exc)) from None
        rows = (
            await ctx.db.scalars(
                select(Staged).where(Staged.upload_id == imported.id).order_by(Staged.position)
            )
        ).all()
        if sum(row.chapter_id is not None for row in rows) != imported.chapter_count:
            raise HTTPException(409, "原件章节清单缺失")
        plain = await run_in_threadpool(render_text, view, rows, raw, imported.encoding)
    else:
        plain = render_text(view, [], b"", "utf-8")
    if format == "txt":
        return download(plain, "manuscript.txt")
    profiles = [
        m.model_dump(mode="json", exclude={"owner_id", "book_id"})
        for m in await ctx.db.scalars(select(Material).order_by(Material.version))
    ]
    reviews = (
        (
            await ctx.db.execute(
                text("""
        SELECT scope_id,kind,key,rev,payload,created_at FROM editorial_artifact
        WHERE owner_id=:owner_id AND book_id=:book_id AND kind IN ('feedback','report','decision')
        ORDER BY created_at
    """),
                ctx.scope,
            )
        )
        .mappings()
        .all()
    )
    content = await run_in_threadpool(
        archive, view, plain, profiles, [dict(row) for row in reviews]
    )
    return download(content, "manuscript.zip")
