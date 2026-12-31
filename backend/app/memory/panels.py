"""Author-only, book-versioned panels. Prefix and character reads never use this cache."""

import json
import time
import zlib
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from math import ceil
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import text

from app.editorial.policy import digest, packed

from .boundaries import KINDS, in_chapters, visible_pairs
from .library import load, overview
from .projection import BUCKET, Library, anchors
from .store import confirm_current, versions, window

Section = Literal[
    "all",
    "people",
    "relations",
    "threads",
    "hooks",
    "world",
    "knowledge",
    "events",
    "alerts",
    "goals",
]
LINKS = {
    "people": {"knowledge", "relations"},
    "knowledge": {"people", "relations"},
    "relations": {"people", "knowledge"},
    "threads": {"hooks"},
    "hooks": {"threads"},
}
CACHE_SECONDS = 180
CACHE_BYTES = 64 * 1024 * 1024
MAX_BOOKS = 6


async def status(ctx):
    # All fields share one statement snapshot, including permission and job
    # transitions. Never hold the writer lock or race an advancing memory version.
    stats = await ctx.db.execute(
        text("""
        WITH catalog AS MATERIALIZED (
            SELECT count(*) AS total,jsonb_object_agg(id::text,version) AS versions
              FROM head WHERE owner_id=:owner_id AND book_id=:book_id
        )
        SELECT b.revision,b.memory_version,catalog.total,
            batches.done,batches.semantic,
            (SELECT jsonb_build_object('id',scope_id,'enabled',payload->'enabled')
             FROM memory_entry WHERE owner_id=:owner_id AND book_id=:book_id AND kind='consent'
             ORDER BY memory_version DESC, created_at DESC LIMIT 1) AS grant_record,
            (SELECT payload FROM memory_entry
             WHERE owner_id=:owner_id AND book_id=:book_id AND kind='extract_error'
             ORDER BY memory_version DESC,created_at DESC LIMIT 1) AS failure,
            (SELECT jsonb_build_array(id,status,attempt) FROM job
             WHERE owner_id=:owner_id AND book_id=:book_id AND revision=b.revision
                AND kind='memory.refresh' ORDER BY created_at DESC LIMIT 1) AS refresh,
            (SELECT jsonb_build_array(id,status,attempt) FROM job
             WHERE owner_id=:owner_id AND book_id=:book_id AND revision=b.revision
                AND kind='memory.extract' ORDER BY created_at DESC LIMIT 1) AS extraction
        FROM book b CROSS JOIN catalog CROSS JOIN LATERAL (
            SELECT count(*) FILTER (WHERE source='local') AS done,
                   count(*) FILTER (WHERE source='model') AS semantic
            FROM memory_batch m WHERE m.owner_id=:owner_id AND m.book_id=:book_id
                AND m.version=(catalog.versions->>m.chapter_id::text)::int
        ) AS batches
        WHERE b.id=:book_id AND b.owner_id=:owner_id AND NOT b.revoked
    """),
        ctx.scope,
    )
    row = stats.one_or_none()
    if not row:
        raise HTTPException(404, "未找到作品")
    done = row.done
    failed = (
        row.total - done
        if row.refresh and row.refresh[1] in {"failed", "cancelled", "uncertain"}
        else 0
    )
    pending = row.total - done - failed
    gaps = []
    if pending:
        gaps.append(f"尚有 {pending} 章正在等待本地整理。")
    if failed:
        gaps.append(f"有 {failed} 章索引失败，请核查任务。")
    enabled = bool(row.grant_record and row.grant_record["enabled"])
    if enabled and row.failure and row.failure["approval"] == row.grant_record["id"]:
        gaps.append(row.failure["reason"])
    if done > row.semantic:
        gaps.append("部分章节仅有本地提取线索。")
    progress = {
        "total": row.total,
        "done": done,
        "failed": failed,
        "pending": pending,
        "model_done": row.semantic,
        "gaps": gaps,
    }
    return {
        "revision": row.revision,
        "memory_version": row.memory_version,
        "model_enabled": enabled,
        "progress": progress,
        "etag": digest(
            [row.revision, row.memory_version, progress, enabled, row.refresh, row.extraction]
        ),
    }


@dataclass(slots=True)
class Panels:
    expires: float
    pages: list[bytes]
    links: bytes
    size: int


# Only compressed JSON projections, never provider credentials, prompts or raw chapters.
# A cold process can rebuild them from indexed editions and the author operation stream.
cache: OrderedDict[tuple, Panels] = OrderedDict()


def cached(key):
    now = time.monotonic()
    for candidate, value in list(cache.items()):
        if value.expires <= now or (candidate[:2] == key[:2] and candidate[2:4] != key[2:4]):
            cache.pop(candidate)
    if key in cache:
        cache.move_to_end(key)
        return cache[key]
    return None


def remember(key, pages, projection, reference_gap):
    # A page contains only the witnesses on that page and two representatives.
    # Keep the complete comparisons and incoming edges under the same version key.
    endpoints = {r[k] for r in projection["relations"] for k in ("source", "target")}
    context = packed(
        {
            "alerts": projection["alerts"],
            "goals": projection["goals"],
            "reference_gap": reference_gap,
            "relations": projection["relations"],
            "endpoints": [
                dict(p, analysis=[], evidence=[])
                for p in projection["people"]
                if p["id"] in endpoints
            ],
        }
    )
    # If this graph alone would be a large read, use the selective SQL
    # path for a chapter. Paged author reads retain their normal cache.
    links = zlib.compress(context, level=2) if len(context) <= 2 * 1024 * 1024 else b""
    size = sum(len(page) for page in pages) + len(links)
    result = Panels(time.monotonic() + CACHE_SECONDS, pages, links, size)
    if size <= CACHE_BYTES:
        cache[key] = result
        while len(cache) > MAX_BOOKS or sum(p.size for p in cache.values()) > CACHE_BYTES:
            cache.popitem(last=False)
    return result


def fragments(item, location):
    """Partition a globally resolved object, retaining the same state and identifiers."""
    keys = [k for k in ("evidence", "counter", "events", "analysis") if k in item]
    base = {k: v for k, v in item.items() if k not in keys}
    pieces = defaultdict(lambda: {**base, **{k: [] for k in keys}})
    for key in keys:
        for value in item[key]:
            if key in {"events", "analysis"}:
                for page, fragment in fragments(value, location).items():
                    pieces[page][key].append(fragment)
            else:
                pieces[location[value["chapter_id"]]][key].append(value)
    for field in ("chapter_id", "planned_chapter_id", "start_chapter_id", "end_chapter_id"):
        if item.get(field) in location:
            pieces.setdefault(location[item[field]], {**base, **{k: [] for k in keys}})
    if not pieces:
        pieces[0] = {**base, **{k: [] for k in keys}}
    if len(pieces) > 1 and (
        item.get("kind") in {"personality", "conflict", "doubt", "plan"}
        or any(e["chapter_id"] != item.get("chapter_id") for e in item.get("counter", []))
        or (item.get("modality") == "negated" and item.get("counter"))
    ):
        for fragment in pieces.values():
            for name in ("evidence", "counter"):
                if quotes := item.get(name):
                    fragment[name] = anchors([quotes[0], *fragment[name], quotes[-1]])
    return pieces


def partition(result, chapters, size):
    ids = [c["id"] for c in chapters]
    location = {cid: i // size for i, cid in enumerate(ids)}
    count = max(1, ceil(len(ids) / size))
    buckets = tuple(BUCKET.values()) + ("outlines",)
    shared = {k: v for k, v in result.items() if k not in buckets}
    pages = [{**shared, **{bucket: [] for bucket in buckets}} for _ in range(count)]
    people = {p["id"]: p for p in result["people"]}
    threads = {t["id"]: t for t in result["threads"]}
    for bucket in buckets:
        for item in result[bucket]:
            for page, fragment in fragments(item, location).items():
                pages[page][bucket].append(fragment)
    serialized = []
    for i, page in enumerate(pages):
        # Links to another page keep a short endpoint, independent of evidence on that page.
        linked = {e[k] for e in page["relations"] for k in ("source", "target")}
        linked.update(e.get("person_id") for e in page["knowledge"])
        present = {p["id"] for p in page["people"]}
        for pid in sorted((linked & people.keys()) - present):
            page["people"].append(dict(people[pid], analysis=[], evidence=[]))
        linked = {h.get("thread_id") for h in page["hooks"]}
        present = {t["id"] for t in page["threads"]}
        for tid in sorted((linked & threads.keys()) - present):
            page["threads"].append(dict(threads[tid], events=[]))
        page["page_info"] = {
            "page": i + 1,
            "page_size": size,
            "total_chapters": len(ids),
            "chapter_ids": ids[i * size : (i + 1) * size],
            "next_page": i + 2 if i + 1 < count else None,
        }
        serialized.append(zlib.compress(packed(page), level=2))
    return serialized


async def panel(ctx, section, page, size):
    expected = versions(ctx)
    key = (ctx.owner_id, ctx.book_id, ctx.book.revision, ctx.book.memory_version, size)
    deck = cached(key)
    if not deck:
        view = await window(ctx)
        result = await overview(ctx, await load(ctx, view))
        pages = partition(result, view.chapters, size)
        await confirm_current(ctx, expected)
        deck = remember(key, pages, result, view.reference_gap)
    else:
        await confirm_current(ctx, expected)
    if page > len(deck.pages):
        raise HTTPException(404, "请求页超出目录范围")
    result = json.loads(zlib.decompress(deck.pages[page - 1]))
    result["page_info"]["section"] = section
    if section != "all":
        selected = {section} | LINKS.get(section, set())
        for name in BUCKET.values():
            if name not in selected:
                result[name] = []
        result["outlines"] = []
    return result


def warm_chapter(ctx, local):
    prefix = (ctx.owner_id, ctx.book_id, ctx.book.revision, ctx.book.memory_version)
    for key in reversed(cache):
        if key[:4] != prefix:
            continue
        deck = cached(key)
        if not deck or not deck.links:
            return None
        page = json.loads(zlib.decompress(deck.pages[local.chapters[0]["position"] // key[4]]))
        if local.chapters[0]["id"] not in page["page_info"]["chapter_ids"]:
            return None
        links = json.loads(zlib.decompress(deck.links))
        endpoints = links.pop("endpoints")
        gap = links.pop("reference_gap")
        page.update(links)
        items = {k: {item["id"]: item for item in page[k]} for k in BUCKET.values()}
        for p in endpoints:
            items["people"].setdefault(p["id"], p)
        return Library(local, [], [], items, [gap] if gap else [], [], [])
    return None


async def cold_chapter(ctx, full, local):
    from sqlalchemy import and_, func, or_, tuple_

    from .models import Observation
    from .projection import participants, projection
    from .store import corrections, observations

    cid = local.chapters[0]["id"]
    pairs = await visible_pairs(ctx, full)
    own = [r async for r in observations(ctx, local, include_scenes=False)]
    origins = [
        previous
        for previous, refs in pairs.items()
        if any(e["chapter_id"] == cid for _, _, e in refs)
    ]
    if origins:
        condition = and_(in_chapters(Observation.chapter_id, origins), Observation.kind.in_(KINDS))
        own.extend([r async for r in observations(ctx, full, condition=condition)])
    changes = await corrections(ctx, full)
    actors = {name for r in own for name in participants(r)}
    bound_names = set()
    for change in changes:
        fields = change["fields"]
        bound_names.update(s["name"] for s in change.get("person_sources", {}).values())
        if change["kind"] == "person":
            bindings = set(change.get("bindings", {}).values())
            if actors & bindings or any(e["chapter_id"] == cid for e in fields.get("evidence", [])):
                actors.update(bindings)
                if fields.get("name"):
                    actors.add(fields["name"])
    actors.update(bound_names)
    kinds = {r["kind"] for r in own}
    names = {r["name"] for r in own if r["kind"] in {"object", "thread", "hook"}}
    linked = []

    async def link_aliases(frontier):
        while frontier:
            alias = and_(
                Observation.kind == "alias",
                or_(Observation.target.in_(frontier), Observation.name.in_(frontier)),
            )
            aliases = [r async for r in observations(ctx, full, condition=alias)]
            linked.extend(aliases)
            actors.update(frontier)
            frontier = {name for row in aliases for name in participants(row)} - actors

    await link_aliases(actors.copy())
    related = []
    if actors:
        related.append(
            and_(
                Observation.kind == "relation",
                or_(Observation.subject.in_(actors), Observation.target.in_(actors)),
            )
        )
    moments = {(r["subject"], r["event_point"]) for r in own if r.get("event_point")}
    if moments:
        # Extend the existing related-row fetch, not the chapter or manuscript scan.
        related.append(
            and_(
                Observation.kind == "knowledge",
                tuple_(Observation.subject, Observation.detail["event_point"].astext).in_(moments),
            )
        )
    if bound_names:
        related.extend([Observation.name.in_(bound_names), Observation.subject.in_(bound_names)])
    if kinds & {"choice", "contact"}:
        related.append(Observation.kind.in_(["choice", "contact", "alias"]))
    if names:
        related.append(
            and_(Observation.kind.in_(["object", "thread", "hook"]), Observation.name.in_(names))
        )
    if pairs and "object" in kinds:
        # A generic noun can match another object in the cited chapter.
        # The selective view must see the same competing candidates as the full view.
        related.append(
            and_(Observation.kind == "object", in_chapters(Observation.chapter_id, pairs))
        )
    if kinds & {"object", "rule"}:
        related.append(Observation.kind == "rule")
    if "rule" in kinds:
        descriptions = " ".join(
            e["quote"] for r in own if r["kind"] == "rule" for e in r["evidence"]
        )
        related.append(
            and_(Observation.kind == "object", func.strpos(descriptions, Observation.name) > 0)
        )
    if any(c["kind"] in {"thread", "thread_event"} for c in changes):
        related.append(Observation.kind == "thread")
    if related:
        linked.extend([r async for r in observations(ctx, full, condition=or_(*related))])
    # A related person can have another canonical name outside the chapter.
    # Resolve both endpoints without traversing further relationship edges.
    neighbors = {name for r in linked if r["kind"] == "relation" for name in participants(r)}
    await link_aliases(neighbors - actors)
    order = {c["id"]: i for i, c in enumerate(full.chapters)}
    rows = {r["id"]: r for r in [*own, *linked]}
    ordered = sorted(
        rows.values(),
        key=lambda r: (
            order[r["chapter_id"]],
            r["position"],
            r["evidence"][0]["start"],
            r["source"],
            r["id"],
        ),
    )
    return projection(full, ordered, changes, pairs=pairs, partial=True)


async def chapter_panel(ctx, chapter_id):
    """Resolve the author's current identities before narrowing to one chapter."""
    from dataclasses import replace

    expected = versions(ctx)
    full = await window(ctx)
    cid = str(chapter_id)
    local = replace(full, chapters=[c for c in full.chapters if c["id"] == cid])
    if not local.chapters:
        raise HTTPException(404, "指定章节不在本书中")
    lib = warm_chapter(ctx, local) or await cold_chapter(ctx, full, local)

    def here(item):
        return (
            item.get("chapter_id") == cid
            or item.get("planned_chapter_id") == cid
            or any(e["chapter_id"] == cid for e in item.get("evidence", []))
            or any(e["chapter_id"] == cid for e in item.get("counter", []))
        )

    selected = {p["id"] for p in lib.bucket("person").values() if here(p)}
    for name in ("knowledge", "world", "events", "alerts", "goals", "hook"):
        records = lib.bucket(name)
        lib.items[BUCKET[name]] = {
            key: r
            for key, r in records.items()
            if here(r) or (name == "goals" and not r.get("chapter_id"))
        }
    selected.update(k.get("person_id") for k in lib.bucket("knowledge").values())
    relations = {
        key: r
        for key, r in lib.bucket("relation").items()
        if here(r) or selected & {r["source"], r["target"]}
    }
    lib.items["relations"] = relations
    selected.update(end for edge in relations.values() for end in (edge["source"], edge["target"]))
    lib.items["people"] = {
        key: dict(
            p,
            evidence=[e for e in p["evidence"] if e["chapter_id"] == cid],
            analysis=[r for r in p["analysis"] if here(r)],
        )
        for key, p in lib.bucket("person").items()
        if key in selected
    }
    thread_ids = {h.get("thread_id") for h in lib.bucket("hook").values()}
    threads = {}
    for key, thread in lib.bucket("thread").items():
        events = [e for e in thread["events"] if here(e)]
        if events or key in thread_ids:
            threads[key] = dict(thread, events=events)
    lib.items["threads"] = threads
    lib.view = local
    incomplete = False
    if any(r["kind"] == "conflict" for r in lib.bucket("alerts").values()):
        progress = (await status(ctx))["progress"]
        incomplete = progress["done"] != progress["total"]
    result = await overview(ctx, lib, incomplete=incomplete)
    await confirm_current(ctx, expected)
    return result
