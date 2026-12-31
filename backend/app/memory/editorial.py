"""Return only navigational anchors. Reviewers must read their authorized originals."""

from collections import defaultdict

from sqlalchemy import select

from app.models import Head
from app.platform import BookContext, Stale

from .library import load, progress
from .models import Observation
from .store import current, scoped, versions, window


def pointers(quotes):
    return [
        {"chapter_id": cid, "version": v, "paragraph_id": pid}
        for cid, v, pid in dict.fromkeys(
            (e["chapter_id"], e["version"], e["paragraph_id"]) for e in quotes
        )
    ]


async def sources(ctx: BookContext):
    expected = versions(ctx)
    view = await window(ctx)
    lib = await load(ctx, view)
    report = await progress(ctx, lib)
    items = []

    def add(kind, name, quotes, summary="", aliases=()):
        if refs := pointers(quotes):
            items.append(
                {
                    "kind": kind,
                    "name": name,
                    "aliases": list(aliases),
                    "paragraphs": refs,
                    "summary": summary,
                }
            )

    people = lib.bucket("person")
    for p in people.values():
        add("character", p["name"], p["evidence"], p["summary"], p["aliases"])
    for t in lib.bucket("thread").values():
        add(
            "storyline",
            t["title"],
            [e for event in t["events"] for e in event["evidence"]],
            t["summary"],
        )
    for h in lib.bucket("hook").values():
        add("foreshadow", h["title"], h["evidence"], h["summary"])
    for k in ("knowledge", "world", "events", "alerts", "relation"):
        for row in lib.bucket(k).values():
            kind = (
                "rule" if row["kind"] == "rule" else "alias" if row["kind"] == "别称" else "event"
            )
            aliases = [row["after"]] if kind == "alias" and row.get("state") == "explicit" else []
            add(
                kind,
                row.get("title") or row["label"],
                row["evidence"] + row.get("counter", []),
                row["summary"],
                aliases,
            )
    # Untagged passages enter the reference ledger too. A scene pointer cannot
    # become an assertion of character knowledge or a quote in an editorial opinion.
    scenes = defaultdict(list)
    query = (
        select(Head.id, Head.version, Observation.detail["evidence"][0]["paragraph_id"].astext)
        .join(Head, current(Observation))
        .where(scoped(ctx, Observation), Observation.kind == "scene")
        .order_by(Head.position, Observation.position)
    )
    for cid, version, pid in await ctx.db.execute(query):
        scenes[str(cid)].append({"chapter_id": str(cid), "version": version, "paragraph_id": pid})
    for rows in scenes.values():
        add("scene", "场景原文", rows)
    await ctx.lock()
    if expected != versions(ctx):
        raise Stale()
    return {"items": items, "gaps": report["gaps"]}
