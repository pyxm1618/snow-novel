"""The catalog is the sole authority for what is current. Never join by quote alone."""

from dataclasses import dataclass
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import Integer, Text, and_, cast, false, func, insert, select

from app.models import Edition, Head, Volume
from app.platform import BookContext, Stale, edition_join, invalidate_memory

from .actors import recheck_local_actor
from .models import Batch, Entry, Observation


def identity(book_id, *parts):
    return str(uuid5(UUID(str(book_id)), repr(parts)))


def scoped(ctx, model):
    return and_(model.owner_id == ctx.owner_id, model.book_id == ctx.book_id)


def versions(ctx):
    return {"revision": ctx.book.revision, "memory_version": ctx.book.memory_version}


def add_entry(ctx, kind, scope_id, payload):
    row = Entry(**ctx.scope, **versions(ctx), kind=kind, scope_id=scope_id, payload=payload)
    ctx.db.add(row)
    return row


async def entry(ctx, kind, scope_id=None):
    query = select(Entry).where(scoped(ctx, Entry), Entry.kind == kind)
    if scope_id:
        query = query.where(Entry.scope_id == scope_id)
    return await ctx.db.scalar(
        query.order_by(Entry.memory_version.desc(), Entry.created_at.desc()).limit(1)
    )


async def consent(ctx):
    row = await entry(ctx, "consent")
    return row if row and row.payload["enabled"] else None


async def model_mentions(ctx, chapters, earliest):
    """Reuse exact distinguished identities, without asking for a new reading."""
    from .projection import participant_keys

    query = (
        select(Observation)
        .join(Head, Head.id == Observation.chapter_id)
        .where(
            scoped(ctx, Observation),
            scoped(ctx, Head),
            Observation.source == "model",
            Observation.chapter_id.in_(chapters),
            Observation.version > earliest,
            Observation.version < Head.version,
        )
    )
    verified = {}
    async for row in await ctx.db.stream_scalars(query.execution_options(yield_per=128)):
        item = dict(
            row.detail, kind=row.kind, name=row.name, subject=row.subject, target=row.target
        )
        for key, name in participant_keys(ctx.book_id, item):
            for e in item["evidence"]:
                if name in e["quote"]:
                    place = (str(row.chapter_id), row.version, e["paragraph_id"])
                    verified.setdefault(place, {})[key] = name
    return verified


async def corrections(ctx, view):
    """Check only intervening saves of changed, bound identity sources."""
    entries = await ctx.db.execute(
        select(Entry.payload, Entry.revision)
        .where(scoped(ctx, Entry), Entry.kind == "correct")
        .order_by(Entry.memory_version)
    )
    changes = []
    current_versions = view.versions
    inspect = {}
    legacy = []
    manual = set()
    for change, revision in entries:
        changes.append(change)
        if change["kind"] == "person" and change["action"] == "create":
            manual.add(change["id"])
        if "person_sources" not in change and revision != ctx.book.revision:
            fields = change["fields"]
            ids = {fields[k] for k in ("source", "target", "person_id") if fields.get(k)}
            if change["kind"] == "person":
                ids.update((change["id"], *fields.get("ids", [])))
            if ids - manual:
                legacy.append((change, revision, ids - manual))
        for person_id, source in change.get("person_sources", {}).items():
            if any(current_versions.get(cid) == version for cid, _, version in source["mentions"]):
                continue
            for cid, pid, origin in source["mentions"]:
                if current_versions.get(cid, 0) > origin + 1:
                    key = (pid, person_id, origin)
                    inspect.setdefault(cid, {}).setdefault(key, []).append(change)
    if legacy:
        # A pre-binding edit has no original paragraph list. Only unchanged
        # witnesses that were already current at edit time can support it.
        query = (
            select(Edition.chapter_id, Edition.revision)
            .join(Head, edition_join())
            .where(scoped(ctx, Edition), scoped(ctx, Head))
        )
        revisions = {str(cid): rev for cid, rev in await ctx.db.execute(query)}
        for change, revision, ids in legacy:
            change["legacy_sources"] = {
                key: [cid for cid, rev in revisions.items() if rev <= revision] for key in ids
            }
    if inspect:
        from .local import SENTENCE, cues
        from .objects import local_passage
        from .projection import namesake_denial, participant_keys

        chapters = [UUID(cid) for cid in inspect]
        earliest = min(v for witnesses in inspect.values() for _, _, v in witnesses)
        labeled = await model_mentions(ctx, chapters, earliest)
        query = (
            select(Edition.chapter_id, Edition.version, Edition.paragraphs)
            .join(Head, Head.id == Edition.chapter_id)
            .where(
                scoped(ctx, Edition),
                scoped(ctx, Head),
                Edition.chapter_id.in_(chapters),
                Edition.version < Head.version,
                Edition.version > earliest,
            )
        )
        async for chapter, version, paragraphs in await ctx.db.stream(
            query.execution_options(yield_per=8)
        ):
            cid = str(chapter)
            texts = {p["id"]: p["text"] for p in paragraphs}
            actors = {}
            for (pid, person_id, origin), bindings in inspect[cid].items():
                if origin >= version:
                    continue
                # A superseded save need never have been indexed. Reparse
                # the bound paragraph once with the ordinary mention rules.
                if pid not in actors:
                    paragraph = texts.get(pid, "")
                    local = {
                        key: name
                        for sentence in SENTENCE.finditer(paragraph)
                        for row in cues(
                            sentence[0], object_lead=local_passage(paragraph, sentence.start())
                        )
                        for key, name in participant_keys(ctx.book_id, row)
                    }
                    actors[pid] = set(local)
                    # A cropped model label cannot overrule a longer name
                    # positively identified in the same source paragraph.
                    for key, name in labeled.get((cid, version, pid), {}).items():
                        if name in local.values() or not any(name in n for n in local.values()):
                            actors[pid].add(key)
                for change in bindings:
                    source = change["person_sources"][person_id]
                    if person_id not in actors[pid] or (
                        [cid, pid] not in source.get("distinguished", [])
                        and namesake_denial(texts.get(pid, ""), source["name"])
                    ):
                        change.setdefault("interrupted", []).append([cid, pid, origin])
    return changes


def current(model):
    return and_(
        model.owner_id == Head.owner_id,
        model.book_id == Head.book_id,
        model.chapter_id == Head.id,
        model.version == Head.version,
    )


def edition_key(chapter_id, version):
    return cast(chapter_id, Text) + "/" + cast(version, Text)


def current_position(ctx, model, view=None):
    """One bounded current-edition lookup per statement, not a head scan per observation.

    Before autovacuum sees a new import, a join or a correlated head lookup can
    choose a nested scan. Build the small chapter/version -> position map once,
    inside the authorized SQL snapshot. No chapter IDs are sent back as parameters.
    """
    catalog = select(
        func.jsonb_object_agg(edition_key(Head.id, Head.version), Head.position)
    ).where(scoped(ctx, Head))
    if view is not None and (view.restricted or view.cut):
        size = len(view.chapters) - int(view.cut is not None)
        if size <= 0:
            catalog = catalog.where(false())
        else:
            catalog = catalog.where(
                Head.position.between(
                    view.chapters[0]["position"], view.chapters[size - 1]["position"]
                )
            )
    lookup = func.jsonb_extract_path_text(
        catalog.scalar_subquery(), edition_key(model.chapter_id, model.version)
    )
    return cast(lookup, Integer)


def indexed_scope(ctx, model, view):
    size = len(view.chapters) - int(view.cut is not None)
    if size <= 0:
        return false()
    if size == 1:
        first = view.chapters[0]
        return and_(
            model.chapter_id == UUID(first["id"]),
            model.version == first["version"],
            select(Head.id).where(current(model)).exists(),
        )
    return current_position(ctx, model, view).is_not(None)


async def coverage(ctx, ids=None, *, view=None):
    query = select(Batch.chapter_id, Batch.source, Batch.coverage).where(
        scoped(ctx, Batch),
        indexed_scope(ctx, Batch, view) if view else current_position(ctx, Batch).is_not(None),
    )
    if ids is not None:
        query = query.where(Batch.chapter_id.in_(ids))
    return {(str(key), source): meta for key, source, meta in await ctx.db.execute(query)}


@dataclass
class Extraction:
    chapter_id: str
    version: int
    source: str
    run_id: UUID
    records: list[dict]
    coverage: dict


async def publish(ctx: BookContext, work: list[Extraction]):
    """Call under the book and task lease locks. Duplicate delivery does not age reviews."""
    if not work:
        return
    ids = {UUID(item.chapter_id) for item in work}
    versions = {
        str(k): v
        for k, v in await ctx.db.execute(
            select(Head.id, Head.version).where(scoped(ctx, Head), Head.id.in_(ids))
        )
    }
    processed = await coverage(ctx, ids)
    rows = []
    changed = False
    for batch in work:
        cid = batch.chapter_id
        if versions.get(cid) != batch.version:
            raise Stale()
        key = (cid, batch.source)
        if key in processed:
            continue
        processed[key] = batch.coverage
        changed = True
        scope = dict(**ctx.scope, chapter_id=UUID(cid), version=batch.version, source=batch.source)
        ctx.db.add(Batch(**scope, run_id=batch.run_id, coverage=batch.coverage))
        for i, item in enumerate(batch.records):
            fields = {k: item.get(k, "") for k in ("kind", "name", "subject", "target")}
            rows.append(
                dict(
                    **scope,
                    **fields,
                    id=UUID(identity(ctx.book_id, cid, batch.version, batch.source, i)),
                    position=item["position"],
                    story_order=item.get("story_order"),
                    detail={
                        k: v
                        for k, v in item.items()
                        if k not in (*fields, "position", "story_order")
                    },
                )
            )
    if not changed:
        return
    await ctx.db.flush()
    for i in range(0, len(rows), 1000):
        await ctx.db.execute(insert(Observation.__table__), rows[i : i + 1000])
    await invalidate_memory(ctx)


@dataclass
class Window:
    book_id: UUID
    chapters: list[dict]
    profile: dict
    restricted: bool
    cut: dict | None = None
    current_volume: int | None = None
    reference_gap: str = ""

    @property
    def versions(self):
        return {c["id"]: c["version"] for c in self.chapters}


async def window(ctx, first=None, through=None, paragraph_id=None, offset=None):
    from app.platform import chapter

    heads = await ctx.db.execute(
        select(Head.id, Head.version, Head.position, Head.volume_id)
        .where(scoped(ctx, Head))
        .order_by(Head.position)
    )
    chapters = [
        {
            "id": str(h.id),
            "version": h.version,
            "position": h.position,
            "volume_id": str(h.volume_id) if h.volume_id else None,
        }
        for h in heads
    ]
    index = {c["id"]: i for i, c in enumerate(chapters)}
    if any(cid and str(cid) not in index for cid in [first, through]):
        raise HTTPException(404, "指定章节不在本书中")
    if (paragraph_id is not None) != (offset is not None) or (paragraph_id and not through):
        raise HTTPException(422, "段内截止须同时指定末章、段号和码点位置")
    left = index[str(first)] if first else 0
    right = index[str(through)] + 1 if through else len(index)
    if left >= right and (first or through):
        raise HTTPException(422, "章节范围顺序错误")
    restricted = bool(first or through)
    view = Window(
        ctx.book_id, chapters[left:right], {} if restricted else ctx.book.profile, restricted
    )
    if view.profile.get("outline") and view.chapters and (vid := view.chapters[-1]["volume_id"]):
        # Empty volumes count in the author's numbering. Inferring a rank
        # from distinct chapter owners would silently drop them.
        view.current_volume = await ctx.db.scalar(
            select(Volume.position + 1).where(scoped(ctx, Volume), Volume.id == UUID(vid))
        )
    if paragraph_id:
        raw = await chapter(ctx, through, view.chapters[-1]["version"])
        visible = []
        for para in raw["paragraphs"]:
            if para["id"] == str(paragraph_id):
                if not 0 <= offset <= len(para["text"]):
                    raise HTTPException(422, "截止码点超出指定段落")
                visible.append({"id": para["id"], "text": para["text"][:offset]})
                break
            visible.append({"id": para["id"], "text": para["text"]})
        else:
            raise HTTPException(404, "指定段落不在本章当前版本")
        view.cut = {"id": str(through), "version": raw["version"], "paragraphs": visible}
    return view


async def confirm_current(ctx, expected):
    # Do not hold a book lock during a long search. Check every dependency again
    # under the same short lock used for saves, consent and evidence publication.
    await ctx.lock()
    if expected != versions(ctx):
        raise HTTPException(409, "查阅期间书稿或证据已更新，请按最新版本重查")


async def manuscript(ctx, view):
    """Stream original paragraphs in authorized order, without titles or private plans."""
    count = len(view.chapters) - int(view.cut is not None)
    if count > 0:
        paragraphs = (
            select(Edition.paragraphs).where(edition_join()).correlate(Head).scalar_subquery()
        )
        query = (
            select(Head.id, Head.version, paragraphs)
            .where(scoped(ctx, Head))
            .order_by(Head.position)
            .execution_options(yield_per=64)
        )
        if view.restricted or view.cut:
            query = query.where(
                Head.position.between(
                    view.chapters[0]["position"], view.chapters[count - 1]["position"]
                )
            )
        async for cid, version, paragraphs in await ctx.db.stream(query):
            if paragraphs is None:
                raise HTTPException(409, "检索章版缺失，请核查当前书稿")
            yield {"id": str(cid), "version": version, "paragraphs": paragraphs}
    if view.cut:
        yield view.cut


async def observations(ctx, view, *, include_scenes=True, condition=None, before_day=None):
    from .local import complete_frame, extract, followup_locator, needs_frame

    if len(view.chapters) > int(view.cut is not None):
        query = (
            select(Observation)
            .where(scoped(ctx, Observation), indexed_scope(ctx, Observation, view))
            .order_by(
                current_position(ctx, Observation, view),
                Observation.position,
                Observation.detail["evidence"][0]["start"].as_integer(),
                Observation.source,
                Observation.id,
            )
        )
        if condition is not None:
            query = query.where(condition)
        if before_day is not None:
            query = query.where(Observation.story_order < before_day)
        if not include_scenes:
            query = query.where(Observation.kind != "scene")
        original = None
        async for row in await ctx.db.stream_scalars(query.execution_options(yield_per=256)):
            payload = dict(
                row.detail,
                id=str(row.id),
                name=row.name,
                kind=row.kind,
                subject=row.subject,
                target=row.target,
                position=row.position,
                chapter_id=str(row.chapter_id),
                source=row.source,
            )
            if row.story_order is not None:
                payload["story_order"] = row.story_order
            if needs_frame(payload):
                # Old batches predate the sentence frame. Recheck only the
                # affected visible editions, at most once per chapter here.
                if original is None or original["id"] != payload["chapter_id"]:
                    from app.platform import chapter

                    original = await chapter(ctx, row.chapter_id, row.version)
                    locate = followup_locator(original)
                complete_frame(payload, original, locate)
            if (current := recheck_local_actor(payload)) is not None:
                yield current
    if view.cut:
        # Even a model note anchored before the cutoff may have read the rest of the sentence.
        # Discard all such derivatives and reconstruct only from the physically clipped body.
        for i, row in enumerate(extract(view.cut, clipped=True)):
            if not include_scenes and row["kind"] == "scene":
                continue
            if before_day is not None and row.get("story_order", before_day) >= before_day:
                continue
            yield dict(
                row,
                id=identity(ctx.book_id, "cut", view.cut["id"], i),
                source="local",
                chapter_id=view.cut["id"],
            )
