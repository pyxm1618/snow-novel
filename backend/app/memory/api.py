"""Author lookups and corrections."""

import gzip
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.editorial.policy import ModelBlocked, authorize, packed, settings_ref
from app.platform import BookContext, book_context, invalidate_memory
from app.writing import receipt, record

from .changes import prepare
from .contracts import Ask, Consent, Edit, Patch, Search
from .library import load, overview
from .panels import Section, chapter_panel, panel, status
from .questions import poll, submit
from .search import lookup, reader_library
from .store import add_entry, confirm_current, versions, window
from .worker import schedule

router = APIRouter(prefix="/books/{book_id}/memory")
Context = Annotated[BookContext, Depends(book_context)]


async def operation(ctx, body: Edit, name):
    op = await receipt(ctx, body, "memory/" + name)
    if not op.response and (body.revision, body.base_version) != (
        ctx.book.revision,
        ctx.book.memory_version,
    ):
        raise HTTPException(409, "稿件或整理版次已变更，请刷新后重试")
    return op


@router.post("/consent")
async def grant(ctx: Context, body: Consent):
    op = await operation(ctx, body, "consent")
    if op.response:
        return op.response
    config = None
    if body.enabled:
        try:
            config = settings_ref(*authorize(ctx.owner_id, ctx.book_id, "memory", True, False))
        except ModelBlocked as exc:
            raise HTTPException(503, str(exc)) from None
    await invalidate_memory(ctx)
    add_entry(ctx, "consent", body.operation_id, {"enabled": body.enabled, "policy_ref": config})
    if body.enabled:
        await ctx.db.flush()
        await schedule(ctx)
    return record(ctx, op, {"ok": True})


@router.get("/status")
async def status_view(ctx: Context):
    return await status(ctx)


def memory_response(request, projection):
    # The projection already contains JSON primitives. Do not deep-copy every
    # occurrence of an anchor on its way through a generic ORM encoder.
    body = packed(projection)
    headers = {"Vary": "Accept-Encoding"}
    encodings = {
        item.strip().lower() for item in request.headers.get("accept-encoding", "").split(",")
    }
    if "gzip" in encodings and len(body) > 4096:
        body = gzip.compress(body, compresslevel=2)
        headers["Content-Encoding"] = "gzip"
    return Response(body, media_type="application/json", headers=headers)


@router.get("")
async def memory(
    ctx: Context,
    request: Request,
    chapter_id: UUID | None = None,
    first: Annotated[UUID | None, Query(alias="from")] = None,
    through: UUID | None = None,
    paragraph_id: UUID | None = None,
    offset: int | None = None,
    revision: int | None = None,
    memory_version: int | None = None,
    section: Section | None = None,
    page: Annotated[int | None, Query(ge=1)] = None,
    page_size: Annotated[int | None, Query(ge=1, le=24)] = None,
):
    segmented = section is not None or page is not None or page_size is not None
    if (revision is None) != (memory_version is None) or (segmented and revision is None):
        raise HTTPException(422, "请同时指定稿件和整理版本")
    if revision is not None and (revision, memory_version) != (
        ctx.book.revision,
        ctx.book.memory_version,
    ):
        raise HTTPException(409, "书稿或整理版次已变更，请重新读取第一页")
    if (chapter_id or segmented) and (first or through or paragraph_id or offset is not None):
        raise HTTPException(422, "作者视图与阅读截止不能同时指定")
    if chapter_id:
        if segmented:
            raise HTTPException(422, "本章与分页不能同时指定")
        return memory_response(request, await chapter_panel(ctx, chapter_id))
    if segmented:
        return memory_response(
            request, await panel(ctx, section or "all", page or 1, page_size or 8)
        )
    expected = versions(ctx)
    view = await window(ctx, first, through, paragraph_id, offset)
    result = await overview(ctx, await load(ctx, view))
    await confirm_current(ctx, expected)
    return memory_response(request, result)


@router.get("/people")
async def reader_people(
    ctx: Context,
    request: Request,
    first: Annotated[UUID | None, Query(alias="from")] = None,
    through: UUID | None = None,
    paragraph_id: UUID | None = None,
    offset: int | None = None,
    story_order: Annotated[int | None, Query(ge=0, le=2_147_483_647)] = None,
    revision: int | None = None,
    memory_version: int | None = None,
):
    """Offer the exact identities accepted by a role lookup in the same window."""
    expected = versions(ctx)
    if (revision is None) != (memory_version is None):
        raise HTTPException(422, "请同时指定稿件和整理版本")
    if revision is not None and (revision, memory_version) != (
        ctx.book.revision,
        ctx.book.memory_version,
    ):
        raise HTTPException(409, "书稿或整理版次已变更，请重新选择人物")
    view = await window(ctx, first, through, paragraph_id, offset)
    lib = await reader_library(ctx, view, story_order)
    people = []
    for person in lib.bucket("person").values():
        # A model can propose an unverified name. Only offer names actually
        # present in this window, with no author biography or hidden context.
        name = person["name"]
        witness = next((e for e in person["evidence"] if name in e["quote"]), None)
        if witness:
            people.append(
                {
                    "id": person["id"],
                    "name": name,
                    "aliases": person["aliases"],
                    "chapter_id": witness["chapter_id"],
                    **{key: person[key] for key in ("ambiguous", "candidates") if key in person},
                }
            )
    await confirm_current(ctx, expected)
    return memory_response(request, {**expected, "people": people})


@router.get("/history")
async def history(ctx: Context):
    expected = versions(ctx)
    lib = await load(ctx, await window(ctx))
    await confirm_current(ctx, expected)
    return {
        **versions(ctx),
        "inactive": lib.history,
        "active": [c for c in lib.changes if c not in lib.history],
    }


@router.post("/correct")
async def correct(ctx: Context, body: Patch):
    op = await operation(ctx, body, "correct")
    if op.response:
        return op.response
    lib = await load(ctx, await window(ctx))
    change = await prepare(ctx, lib, body)
    await invalidate_memory(ctx)
    add_entry(ctx, "correct", body.operation_id, change)
    await schedule(ctx)
    return record(ctx, op, {"ok": True})


@router.post("/search")
async def search(ctx: Context, body: Search):
    expected = versions(ctx)
    result = await lookup(ctx, body)
    await confirm_current(ctx, expected)
    return {**versions(ctx), **result}


@router.post("/ask", status_code=202)
async def ask(ctx: Context, body: Ask):
    op = await operation(ctx, body, "ask")
    if op.response:
        return await poll(ctx, UUID(op.response["job_id"]))
    return record(ctx, op, await submit(ctx, body))


@router.get("/ask/{job_id}")
async def question_status(ctx: Context, job_id: UUID):
    return await poll(ctx, job_id)
