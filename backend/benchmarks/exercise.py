"""One author in-process via ASGI, plus the real outbox, dispatcher and worker."""

import asyncio
import hashlib
import io
import json
import math
import resource
import statistics
import sys
import time
from collections import Counter, defaultdict
from uuid import UUID, uuid4
from zipfile import ZipFile

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.db import bind_scope, sessions
from app.main import app

from .manuscript import COUNTER, DENIAL, RELIC, ROUTE, VOLUMES, Chapter, generate, render


def require(condition, check):
    if not condition:
        raise RuntimeError(check)


def sha(content):
    return hashlib.sha256(content).hexdigest()


def op(**fields):
    return {"operation_id": str(uuid4()), **fields}


def bodies(chapter):
    return tuple(p["text"] for p in chapter["paragraphs"])


def versions(obj):
    return {key: obj[key] for key in ("revision", "memory_version")}


def timing(samples):
    return {
        "n": len(samples),
        "p50_ms": round(statistics.median(samples), 3),
        "p95_ms": round(sorted(samples)[math.ceil(0.95 * len(samples)) - 1], 3),
        "max_ms": round(max(samples), 3),
    }


class Session:
    def __init__(self, client, emit):
        self.client = client
        self.emit = emit
        self.path = ""
        self.samples = defaultdict(list)

    async def request(self, method, path, label, expect=200, **kwargs):
        start = time.perf_counter()
        response = await self.client.request(method, self.path + path, **kwargs)
        ms = (time.perf_counter() - start) * 1000
        require(response.status_code == expect, f"{label}: HTTP {response.status_code}")
        self.samples[label].append(ms)
        return response

    async def get(self, path, label, **params):
        return (await self.request("GET", path, label, params=params)).json()

    async def write(self, method, path, label, **fields):
        return (await self.request(method, path, label, json=fields)).json()

    async def download(self, path, label):
        response = await self.request("GET", path, label)
        require(response.headers["X-Content-SHA256"] == sha(response.content), label)
        return response.content

    async def sign_in(self):
        author = await self.write(
            "POST", "auth/register", "register", username=uuid4().hex, password=uuid4().hex
        )
        self.client.headers["X-Snow-User"] = author["id"]
        self.owner = UUID(author["id"])
        book = await self.write("POST", "books", "new_book", title="河汊")
        self.book = UUID(book["id"])
        self.path = "books/" + book["id"]
        require(book["catalog_version"] == 0, "Book was not empty")

    async def upload(self, book):
        raw = render(book, upload=True)
        info = await self.write(
            "POST", "/imports", "begin", **op(filename="河汊.txt", size=len(raw), sha256=sha(raw))
        )
        path = "/imports/" + info["id"]
        size = info["chunk_size"]
        for index, offset in enumerate(range(0, len(raw), size)):
            route = path + f"/chunks/{index}"
            await self.request("PUT", route, "chunk", content=raw[offset : offset + size])
            if index == 0:
                progress = await self.get(path, "resume")
                require(progress["received"] == [0], "Resume cursor")
        ready = await self.write("POST", path + "/publish", "publish", catalog_version=0)
        require(
            ready["status"] == "ready"
            and ready["chapter_count"] == len(book)
            and not ready["warnings"]
            and ready["received"] == list(range(math.ceil(len(raw) / size))),
            "Unexpected import status, warnings or counts",
        )
        self.emit("published", bytes=len(raw), chunks=len(ready["received"]), sha256=sha(raw))
        require(await self.download(path + "/original", "original") == raw, "Original bytes")
        return raw

    async def append(self, chapter, volume_id, catalog_version, label="save"):
        draft = await self.write(
            "POST",
            "/chapters",
            "chapter",
            **op(title=chapter.title, catalog_version=catalog_version, volume_id=volume_id),
        )
        paragraphs = [
            {"id": str(uuid4()) if i else draft["paragraphs"][0]["id"], "text": value}
            for i, value in enumerate(chapter.paragraphs)
        ]
        saved = await self.write(
            "PUT",
            "/chapters/" + draft["id"],
            label,
            **op(base_version=draft["version"], title=chapter.title, paragraphs=paragraphs),
        )
        require(
            bodies(saved) == chapter.paragraphs
            and saved["version"] == 2
            and [p["id"] for p in saved["paragraphs"]] == [p["id"] for p in paragraphs],
            "Chapter receipt differs from request",
        )

    async def accumulate(self, book):
        version = 0
        volume = None
        for i, chapter in enumerate(book):
            if not volume or volume["title"] != chapter.volume:
                volume = await self.write(
                    "POST",
                    "/volumes",
                    "volume",
                    **op(title=chapter.volume, catalog_version=version),
                )
                version += 1
            await self.append(chapter, volume["id"], version)
            version += 1
            if (i + 1) % 200 == 0:
                self.emit("appended", chapters=i + 1, **timing(self.samples["save"][-200:]))

    async def progress(self, count):
        deadline = time.monotonic() + 120
        conflicts = 0
        while time.monotonic() < deadline:
            start = time.perf_counter()
            response = await self.client.get(self.path + "/memory/status")
            ms = (time.perf_counter() - start) * 1000
            if response.status_code == 409:
                conflicts += 1
                self.samples["progress_conflict"].append(ms)
                await asyncio.sleep(0.25)
                continue
            if conflicts:
                self.emit("progress_retry", conflicts=conflicts)
            require(response.status_code == 200, f"Status HTTP {response.status_code}")
            self.samples["progress_ok"].append(ms)
            status = response.json()
            ledger = status["progress"]
            require(
                ledger["total"] == count == sum(ledger[k] for k in ("done", "pending", "failed"))
                and ledger["model_done"] == ledger["failed"] == 0
                and not status["model_enabled"],
                "Local coverage does not reconcile",
            )
            return status
        raise TimeoutError(f"Coverage status stayed in conflict ({conflicts} retries)")

    async def wait(self, count):
        deadline = time.monotonic() + 600
        previous = None
        while time.monotonic() < deadline:
            status = await self.progress(count)
            done = status["progress"]["done"]
            if done == count:
                self.emit("indexed", done=done, **versions(status))
                return versions(status)
            if previous != done // 200:
                self.emit("indexing", done=done, total=count)
                previous = done // 200
            await asyncio.sleep(0.25)
        raise TimeoutError("Local indexing exceeded ten minutes")


def check_catalog(catalog, book):
    require(tuple(v["title"] for v in catalog["volumes"]) == VOLUMES, "Volume order")
    volumes = {v["id"]: v["title"] for v in catalog["volumes"]}
    entries = catalog["chapters"]
    require(len(entries) == len({c["id"] for c in entries}) == len(book), "Chapter count")
    for i, (entry, chapter) in enumerate(zip(entries, book, strict=True)):
        require(
            (entry["title"], volumes[entry["volume_id"]]) == (chapter.title, chapter.volume),
            f"Broken title or volume assignment at {i + 1}",
        )
    return entries


async def reread(session, book):
    catalog = await session.get("", "catalog")
    texts = {}
    for i, head in enumerate(check_catalog(catalog, book)):
        edition = await session.get("/chapters/" + head["id"], "read_chapter")
        require(
            all(edition[k] == head[k] for k in ("id", "title", "version", "volume_id"))
            and bodies(edition) == book[i].paragraphs,
            f"Read-back mismatch at chapter {i + 1}",
        )
        texts[head["id"]] = edition
    session.emit(
        "reread",
        chapters=len(texts),
        paragraphs=sum(len(c.paragraphs) for c in book),
        **timing(session.samples["read_chapter"]),
    )
    return texts


async def coverage(session, texts):
    """An independent, scoped read of the actual per-version worker receipts."""
    async with sessions().begin() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        await bind_scope(db, session.owner, session.book)
        rows = await db.execute(
            text("""
            SELECT chapter_id, memory_batch.version, source, coverage FROM memory_batch
            JOIN head ON (head.id,head.version)=(memory_batch.chapter_id,memory_batch.version)
        """)
        )
        seen = set()
        codepoints = scenes = 0
        for cid, version, source, meta in rows:
            edition = texts[str(cid)]
            paragraphs = [[p["id"], p["text"]] for p in edition["paragraphs"]]
            digest = sha(json.dumps(paragraphs, ensure_ascii=False, separators=(",", ":")).encode())
            require(
                cid not in seen
                and source == "local"
                and edition["version"] == version
                and digest == meta["source_hash"]
                and len(paragraphs) == meta["paragraphs"]
                and sum(len(t) for _, t in paragraphs) == meta["codepoints"]
                and sum(bool(t.strip()) for _, t in paragraphs) == meta["scenes"],
                "Local indexing receipt failed verification",
            )
            seen.add(cid)
            codepoints += meta["codepoints"]
            scenes += meta["scenes"]
        require(len(seen) == len(texts), "Incomplete local receipts")
        size = await db.scalar(text("SELECT pg_database_size(current_database())"))
    session.emit(
        "verified_index",
        chapters=len(seen),
        codepoints=codepoints,
        scenes=scenes,
        database_bytes=size,
    )


def check_quotes(item, texts):
    count = 0
    if isinstance(item, list):
        return sum(check_quotes(value, texts) for value in item)
    if not isinstance(item, dict):
        return count
    if "paragraph_id" in item and "quote" in item:
        chapter = texts[item["chapter_id"]]
        start, end = item["start"], item["end"]
        matches = [p["text"] for p in chapter["paragraphs"] if p["id"] == item["paragraph_id"]]
        require(
            chapter["version"] == item["version"]
            and len(matches) == 1
            and 0 <= start < end <= len(matches[0])
            and matches[0][start:end] == item["quote"],
            "Invalid, misplaced or obsolete quote",
        )
        return 1
    for value in item.values():
        count += check_quotes(value, texts)
    return count


async def panels(session, current, texts, full=False, *, counter=True, intact=True):
    ids = list(texts)
    size = 8
    total = math.ceil(len(ids) / size)
    quotes = 0
    choices = conflicts = paused = stalled = aliases = False
    events = set()
    for number in range(1, total + 1) if full else [1]:
        page = await session.get(
            "/memory",
            "first_page" if number == 1 else "next_page",
            **current,
            section="all",
            page=number,
            page_size=size,
        )
        info = page["page_info"]
        require(
            versions(page) == current
            and info["total_chapters"] == len(ids)
            and info["chapter_ids"] == ids[(number - 1) * size : number * size]
            and info["next_page"] == (number + 1 if number < total else None),
            f"Pagination drift on page {number}",
        )
        quotes += check_quotes(page, texts)
        aliases |= any("雁回" in question for question in page["questions"])
        for event in page["events"]:
            if event["kind"] == "choice":
                events.add((event["chapter_id"], event["decider"], event["executor"]))
        for alert in page["alerts"]:
            if "阮衡" in alert["title"] and "跨卷" in alert["title"]:
                samples = {q["chapter_id"] for q in alert["evidence"]}
                require({ids[0], ids[-2]} <= samples, "Missing first or last volume")
                require(
                    any(q["quote"] == COUNTER for q in alert["counter"]) == counter,
                    "Middle counterexample differs from current edition",
                )
                choices = True
            if "青鸾印" in alert["title"] and alert["kind"] == "conflict":
                conflicts = True
            paused |= "疏通暗渠" in alert["title"] and alert["kind"] == "plan"
            stalled |= "找回图册" in alert["title"] and alert["kind"] == "doubt"
    session.emit(
        "pages",
        pages=total if full else 1,
        checks=quotes,
        decision=choices,
        conflict=conflicts,
        ambiguity=aliases,
        pause=paused,
        mentions=stalled,
        cold_ms=round(session.samples["first_page"][-1], 3),
        **current,
    )
    require(choices and conflicts == intact, "Cross-volume choice or relic alert mismatch")
    if full:
        require(paused and stalled and aliases, "Expected pause, repeated goal and shared name")
        require(
            {
                (ids[0], "顾岚", "阮衡"),
                (ids[(len(ids) - 1) // 2], "阮衡", "顾岚"),
                (ids[-2], "顾岚", "阮衡"),
            }
            <= events,
            "Decision and execution not separated",
        )


async def search(session, current, texts, label, term):
    result = await session.write("POST", "/memory/search", label, q=term)
    require(versions(result) == current, "Search version drift")
    check_quotes(result["results"], texts)
    expected = {
        (cid, p["id"])
        for cid, edition in texts.items()
        for p in edition["paragraphs"]
        if term in p["text"]
    }
    found = {
        (q["chapter_id"], q["paragraph_id"])
        for hit in result["results"]
        for q in hit["evidence"]
        if q["quote"] == term
    }
    if label == "frequent" and len(expected) > 80:
        require(
            result["next_page"] == 2
            and result["total"] == len(expected)
            and len(found) == len(result["results"]) > 0
            and found < expected,
            "Frequent-name page or total does not match the manuscript",
        )
    else:
        require(expected and expected == found, "Exact hits differ from manuscript")
        require(not result["next_page"], "Rare-name or phrase lookup incomplete")
    session.emit(
        "query",
        category=label,
        total=result["total"],
        exact=len(found),
        ms=round(session.samples[label][-1], 3),
    )


async def query_names(session, current, texts):
    people = ("阮衡", "顾岚", "雁回", "南槐")
    mixed = []
    for i in range(20):
        cid = list(texts)[i * (len(texts) - 1) // 19]
        status = await session.get("/memory/status", "steady_status")
        require(versions(status) == current, "Status version drift")
        partial = await session.get("/memory", "chapter_panel", **current, chapter_id=cid)
        require(versions(partial) == current and partial["progress"]["done"] == 1, "Chapter panel")
        check_quotes(partial, texts)
        name = (*people, "青鸾印")[i % 5]
        category = "person" if name in people else "object"
        await search(session, current, texts, category, name)
        mixed.append(session.samples[category][-1])
    session.emit("lookup", **timing(mixed))
    for name in people:
        await search(session, current, texts, "person", name)
    session.emit("people", **timing(session.samples["person"]))
    await search(session, current, texts, "frequent", "沈铎")
    await search(session, current, texts, "phrase", "决定走北汊")
    await session.request(
        "POST",
        "/memory/ask",
        "ask_denied",
        expect=403,
        json=op(
            question="谁决定走北汊？",
            allow_model=False,
            revision=current["revision"],
            base_version=current["memory_version"],
        ),
    )


async def revisions(session, current, texts):
    ids = list(texts)
    middle, last = ids[(len(ids) - 1) // 2], ids[-2]
    versions_before = {cid: texts[cid]["version"] for cid in (middle, last)}
    for step, (cid, before, after) in enumerate(
        [
            (middle, COUNTER, ROUTE),
            (last, RELIC, DENIAL),
            (last, DENIAL, RELIC),
            (middle, ROUTE, COUNTER),
        ]
    ):
        path = "/chapters/" + cid
        previous = texts[cid]
        paragraphs = [
            dict(p, text=after if p["text"] == before else p["text"])
            for p in previous["paragraphs"]
        ]
        require(paragraphs != previous["paragraphs"], "Edit did not match the manuscript")
        if step < 2:
            change = await session.write(
                "PUT",
                path,
                "edit",
                **op(
                    title=previous["title"], paragraphs=paragraphs, base_version=previous["version"]
                ),
            )
        else:
            change = await session.write(
                "POST",
                path + "/restore",
                "restore",
                **op(version=versions_before[cid], base_version=previous["version"]),
            )
        require(
            change["paragraphs"] == paragraphs and change["version"] == previous["version"] + 1,
            "Change or undo failed",
        )
        texts[cid] = change
        await session.request(
            "GET", "/memory", "retired", expect=409, params=dict(current, section="all", page=1)
        )
        old = await session.get(path, "historical", version=previous["version"])
        require(old == previous, "Changed historical edition")
        new = await session.wait(len(texts))
        require(
            new["revision"] == current["revision"] + 1
            and new["memory_version"] > current["memory_version"],
            "Edition published without a new local projection",
        )
        current = new
        await panels(session, current, texts, counter=step == 3, intact=step != 1)
    for cid, initial_version in versions_before.items():
        history = await session.get("/chapters/" + cid + "/history", "history")
        require(
            [c["version"] for c in history] == list(range(initial_version + 2, 0, -1)),
            "History missing an edition",
        )


async def exports(session, book, texts):
    expected = render(book)
    require(await session.download("/export?format=txt", "txt") == expected, "Final TXT")
    archive = await session.download("/export?format=zip", "zip")
    with ZipFile(io.BytesIO(archive)) as package:
        require(package.read("manuscript.txt") == expected, "ZIP manuscript")
        require(json.loads(package.read("reviews.json")) == [], "Unexpected review")
        snapshot = json.loads(package.read("snapshot.json"))
        chapters = check_catalog(snapshot, book)
        require(chapters == list(texts.values()), "Snapshot differs from HTTP editions")
    session.emit("exported", sha256=sha(expected), zip_bytes=len(archive))


async def journey(session, size, route):
    book = generate(size)
    require(sum(len(t) for c in book for t in c.paragraphs) == size, "Unexpected corpus size")
    session.emit("generated", chapters=len(book), sha256=sha(render(book)))
    await session.sign_in()
    start = time.perf_counter()
    if route == "import":
        baseline = await session.upload(book)
    else:
        await session.accumulate(book)
        baseline = render(book)
    session.emit("ingested", seconds=round(time.perf_counter() - start, 3))
    require(await session.download("/export?format=txt", "initial_txt") == baseline, "Baseline TXT")
    catalog = await session.get("", "catalog")
    check_catalog(catalog, book)
    before = await session.progress(len(book))
    day = Chapter(VOLUMES[-1], f"第{len(book) + 1}章 渔火", generate(20000)[1].paragraphs)
    await session.append(day, catalog["volumes"][-1]["id"], catalog["catalog_version"], "daily")
    book.append(day)
    session.emit("daily", pending_before=before["progress"]["pending"])
    texts = await reread(session, book)
    current = await session.wait(len(book))
    await coverage(session, texts)
    await panels(session, current, texts, full=True)
    await query_names(session, current, texts)
    await revisions(session, current, texts)
    await coverage(session, texts)
    await exports(session, book, texts)
    jobs = await session.get("/jobs", "jobs")
    counts = Counter(j["status"] for j in jobs)
    session.emit("queue", counts=counts)
    require(
        all(j["kind"] == "memory.refresh" and j["status"] in {"complete", "stale"} for j in jobs)
        and len(jobs) == jobs[0]["revision"]
        and jobs[0]["status"] == "complete",
        "Unexpected, missing or unfinished worker receipts",
    )


async def run(size, route, emit):
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="https://localhost/api/",
            headers={"X-Snow-Novel": "1"},
            trust_env=False,
        ) as client,
    ):
        session = Session(client, emit)
        try:
            await journey(session, size, route)
        finally:
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            emit(
                "measurements",
                api_client_peak_bytes=rss if sys.platform == "darwin" else rss * 1024,
                requests={k: timing(v) for k, v in session.samples.items()},
            )
