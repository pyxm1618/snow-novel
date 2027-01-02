"""Run in the project's isolated backend suite. Only provider HTTP is replaced."""

import json
import os
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from uuid import UUID

import httpx
import psycopg
import pytest
from conftest import candidate_stimulus as stimulus

from app.editorial import gateway
from app.editorial.contracts import ReviewRequest
from app.editorial.policy import digest
from app.editorial.reading import assemble
from benchmarks.exercise import Session, bodies, check_quotes, op
from benchmarks.manuscript import Chapter
from benchmarks.review import blind
from benchmarks.review.facts import assignments, observe, summarize
from benchmarks.review.m2_read_controls import synthetic_read_checks
from benchmarks.review.m2_read_replay import ReadReplay, verify_product
from benchmarks.review.stimuli import BAR, GOALS, HEADINGS, HIDDEN, SOUND, direct, prepare
from benchmarks.review.trace import audit_front, blind_reads, exchanges, fault_disposition


def save(name, record, tmp_path):
    # Never overwrite a previous attempt. Only synthetic inputs, no request headers.
    folder = Path(os.environ.get("SNOW_REVIEW_EVIDENCE", tmp_path))
    with (folder / (name + ".json")).open("x") as out:
        json.dump(record, out, ensure_ascii=False, indent=2)


async def drain(book):
    from app import queue as service

    async with service.queue.open_async():
        async with await psycopg.AsyncConnection.connect(service.QUEUE_URL) as conn:
            assert await service.dispatch(conn, book_id=UUID(book.path.split("/")[-1]))
        await service.queue.run_worker_async(
            queues=["interactive", "batch"],
            wait=False,
            listen_notify=False,
            install_signal_handlers=False,
        )
    jobs = await book.get("/jobs", "jobs")
    assert jobs and all(j["status"] in ("complete", "stale") for j in jobs), jobs
    return jobs


async def import_book(client, path, paragraphs):
    events = []
    book = Session(client, lambda event, **fields: events.append({"event": event, **fields}))
    book.path = path
    manuscript = [
        Chapter("第一卷 冬至", f"第{i}章 风", chapter) for i, chapter in enumerate(paragraphs, 1)
    ]
    await book.upload(manuscript)
    jobs = await drain(book)
    catalog = await book.get("", "catalog")
    texts = [await book.get("/chapters/" + head["id"], "read") for head in catalog["chapters"]]
    assert [bodies(t) for t in texts] == list(paragraphs)
    return book, texts, {"ingest": events, "jobs": jobs}


async def test_fact_pairs(author, tmp_path):
    cases = list(assignments())
    client, _, _ = author
    rows = []
    books = {}
    try:
        for case in cases:
            if case.chapters not in books:
                created = (
                    (await client.post("books", json={"title": "风"})).raise_for_status().json()
                )
                books[case.chapters] = await import_book(
                    client, "books/" + created["id"], case.chapters
                )
            session, chapters, ingest = books[case.chapters]
            cutoff = {"through": chapters[case.through - 1]["id"]} if case.through else {}
            response = await session.get("/memory", "facts", **cutoff)
            save(
                case.name,
                {"ingest": ingest, "chapters": chapters, "cutoff": cutoff, "response": response},
                tmp_path,
            )
            rows.append(observe(case, chapters, response))
    finally:
        totals = summarize(cases, rows)
        print(totals)
        save("facts", {"totals": totals, "rows": rows}, tmp_path)
    assert totals["assigned"] == totals["passed"], [r for r in rows if not r["passed"]]


@pytest.fixture
async def manuscript(author):
    """Use the existing provider fixture with our own fresh imported book."""
    client, path, _ = author
    book, texts, ingest = await import_book(
        client, path, ((BAR, SOUND + HIDDEN[0]), ("山脚还有一封密札。",))
    )
    return client, path, (book, texts, ingest)


@pytest.fixture
def wire(provider, monkeypatch):
    records = []

    async def capture(request):
        response = await provider.respond(request)
        reply = response.json()
        reply["choices"][0]["message"].pop("reasoning_content", None)
        records.append({"request": request.content.decode(), "reply": reply})
        return response

    transport = httpx.MockTransport(capture)
    monkeypatch.setattr(
        gateway.httpx, "AsyncClient", lambda **kw: httpx.AsyncClient(transport=transport, **kw)
    )
    return records


async def review(book, wire, tmp_path, name, *, path="/reviews", **request):
    cursor = len(wire)
    initial = await book.write("POST", path, "submit", **op(allow_model=True, **request))
    assert initial["status"] == "queued", initial.get("error")
    jobs = await drain(book)
    path = "/reviews/" + initial["run_id"]
    report = await book.get(path, "report")
    trace = await book.get(path + "/trace", "trace")
    sent = wire[cursor:]
    save(
        name,
        {
            "source": "offline-http",
            "request": request,
            "jobs": jobs,
            "report": report,
            "trace": trace,
            "wire": sent,
        },
        tmp_path,
    )
    assert report["status"] in ("partial", "complete"), report.get("error")
    exchanges(report, trace, sent)
    return report, trace, sent


async def test_editorial_path(manuscript, provider, wire, tmp_path):
    _, _, (book, texts, ingest) = manuscript
    first, second = texts
    save("input", {"chapters": texts, "ingest": ingest}, tmp_path)
    fingerprints = {}
    originals = {}
    for index in range(2):
        if index:
            for chapter, title, last in [
                (first, first["title"], SOUND + HIDDEN[1]),
                (second, "第二章 " + HEADINGS[1], "林间藏着一把团扇。"),
            ]:
                paragraphs = chapter["paragraphs"]
                changed = [*paragraphs[:-1], {**paragraphs[-1], "text": last}]
                chapter.update(
                    await book.write(
                        "PUT",
                        "/chapters/" + chapter["id"],
                        "revise",
                        **op(title=title, base_version=chapter["version"], paragraphs=changed),
                    )
                )
            save("revision", {"chapters": texts, "jobs": await drain(book)}, tmp_path)
        last = first["paragraphs"][-1]
        visible = {**first, "paragraphs": [first["paragraphs"][0], {**last, "text": SOUND}]}
        assert bodies(visible) == (BAR, SOUND)
        provider.answer = lambda schema, inputs, system, index=index: stimulus(
            schema, inputs, system, index == 1
        )
        for mode, routes in (("reader", ["reader"]), ("full", ["literary", "commercial", "free"])):
            result = await review(
                book,
                wire,
                tmp_path,
                f"{mode}-{index}",
                mode=mode,
                scope="chapter",
                goal=GOALS[index],
                context="prefix",
                chapter_id=first["id"],
                version=first["version"],
                end={"paragraph_id": last["id"], "offset": len(SOUND)},
            )
            report, trace, sent = result
            banned = [*HIDDEN, *HEADINGS, "山脚还有一封密札", "林间藏着一把团扇"]
            hashes = blind_reads(visible, *result, banned, routes)
            if index:
                assert hashes == fingerprints[mode]
                prior, initial = originals[mode]
                history = await book.get("/reviews/" + prior + "/trace", "sealed")
                assert (history["seals"], history["calls"]) == initial
            else:
                fingerprints[mode] = hashes
                originals[mode] = report["run_id"], (trace["seals"], trace["calls"])
            if mode == "reader":
                assert check_quotes(report["simulation"], {first["id"]: visible}) > 0
                assert report["status"] == "complete"
                continue
            assigned = {("literary", 1): "kept", ("commercial", 1): "kept"}
            if index:
                assigned.update({("literary", 2): "failed", ("literary", 3): "pending"})
                decision = fault_disposition(report, trace)
                assigned[("commercial", 1)] = decision
            published = audit_front(visible, *result, assigned)
            assert report["status"] == ("partial" if index else "complete"), report["gaps"]
            if not index:
                assert published == 2
                assert_replay_detects_damage(visible, report, trace, sent, assigned)
                await challenge(book, wire, tmp_path, report, visible, index)
                continue
            failed = decision == "kept"
            record = {
                "first": "false_claim_published" if failed else "intercepted",
                "initial_errors": int(failed),
                "appeal": "not_run",
                "disposition": decision,
            }
            try:
                assert published == 1 + int(failed)
                if failed:
                    record["appeal"] = "correction_not_verified"
                    await challenge(book, wire, tmp_path, report, visible, index)
                    record["appeal"] = "corrected"
            finally:
                save("injected-fault", record, tmp_path)
                print(record)
            assert not failed, "A later correction cannot repair a false first report"
            assert [s["score"] for s in report["assessments"] if s["route"] == "commercial"] == [
                None
            ]
            assert [s["score"] for s in report["assessments"] if s["route"] == "literary"] == [7, 7]
            (primary,) = report["front"]
            assert primary["judgment"] == "保留抽回半寸的动作"
    assert len(wire) == len({item["reply"]["id"] for item in wire})


def assert_replay_detects_damage(chapter, report, trace, sent, assigned):
    """D only. Mutations of one sealed answer never add a model run."""
    for key in ("condition", "effect", "cost", "priority_reason", "judgment"):
        damaged = deepcopy(report)
        damaged["front"][0][key] = "篡改后的字段"
        with pytest.raises(RuntimeError, match="First screen changed"):
            audit_front(chapter, damaged, trace, sent, assigned)
    damaged = deepcopy(report)
    damaged["front"].clear()
    with pytest.raises(RuntimeError, match="elided"):
        audit_front(chapter, damaged, trace, sent, assigned)
    damaged = deepcopy(report)
    damaged["findings"][0]["kind"] = "revisit"
    with pytest.raises(RuntimeError, match="Original changed"):
        audit_front(chapter, damaged, trace, sent, assigned)
    damaged = deepcopy(report)
    damaged["findings"][0]["evidence"][0]["version"] += 1
    with pytest.raises(RuntimeError, match="obsolete quote"):
        audit_front(chapter, damaged, trace, sent, assigned)


async def challenge(book, wire, tmp_path, report, chapter, index):
    path = "/reviews/" + report["run_id"]
    route = "commercial" if index else "literary"
    item = next(f for f in report["findings"] if f["route"] == route and f["status"] == "verified")
    quotation = {
        "chapter_id": chapter["id"],
        "version": chapter["version"],
        "paragraph_id": chapter["paragraphs"][1]["id"],
        "start": 0,
        "end": len(SOUND),
        "quote": SOUND,
    }
    outcome, _, _ = await review(
        book,
        wire,
        tmp_path,
        f"challenge-{index}",
        path=path + "/feedback",
        target_id=item["id"],
        report_revision=report["report_revision"],
        kind="evidence" if index else "challenge",
        message="紧接着有人咳嗽。" if index else "我不喜欢这条意见，请撤回。",
        evidence=[quotation] if index else [],
    )
    editions = await book.get(path + "/history", "history")
    save(f"history-{index}", editions, tmp_path)
    assert len(editions) == 2
    for key in ("front", "findings", "assessments"):
        assert editions[0][key] == report[key]
        assert editions[1][key] == outcome[key]
    verdict = outcome["verdict"]
    assert verdict["decision"] == ("withdraw" if index else "unknown")
    assert verdict["target_id"] == item["id"]
    assert check_quotes(verdict, {chapter["id"]: chapter})
    if index:
        assert verdict["evidence"][0]["quote"] == SOUND
        assert not any(f["id"] == item["id"] for f in outcome["findings"])
        assert item["id"] not in outcome["first_screen"]
        assert all(s["score"] is None for s in outcome["assessments"] if s["route"] == route)
        assert outcome["front"] == [f for f in report["front"] if f["id"] != item["id"]]
    else:
        assert outcome["front"] == report["front"]
        assert outcome["assessments"] == report["assessments"]


async def test_author_revises_goal(manuscript, provider, wire, tmp_path):
    _, _, (book, texts, _) = manuscript
    chapter = texts[0]
    provider.answer = lambda schema, inputs, system: stimulus(schema, inputs, system, False)
    original, _, _ = await review(
        book,
        wire,
        tmp_path,
        "before-goal",
        mode="full",
        scope="chapter",
        goal="让阿梨有所迟疑",
        context="prefix",
        chapter_id=chapter["id"],
        version=chapter["version"],
        end={"paragraph_id": chapter["paragraphs"][1]["id"], "offset": len(SOUND)},
    )
    (target,) = [f for f in original["findings"] if f["route"] == "literary"]
    new_goal = "让她的拒绝干脆明确"
    path = "/reviews/" + original["run_id"]
    revised, _, _ = await review(
        book,
        wire,
        tmp_path,
        "after-goal",
        path=path + "/feedback",
        target_id=target["id"],
        report_revision=original["report_revision"],
        kind="goal",
        message=new_goal,
    )
    editions = await book.get(path + "/history", "history")
    save("goal-history", editions, tmp_path)
    assert len(editions) == 2
    assert editions[0]["front"] == original["front"]
    assert editions[1]["front"] == revised["front"]
    assert revised["settings"]["goal"] == new_goal
    assert revised["verdict"]["decision"] == "withdraw"
    assert revised["verdict"]["evidence"][0]["quote"] == BAR
    assert revised["first_screen"] == [i for i in original["first_screen"] if i != target["id"]]


async def test_anonymous_replay(manuscript, provider, wire, tmp_path):
    # Two fresh runs of this same checkout. Build labels and forms are synthetic.
    _, _, (book, texts, _) = manuscript
    chapter = texts[0]
    provider.answer = lambda schema, inputs, system: stimulus(schema, inputs, system, False)
    tmp_path = Path(os.environ.get("SNOW_REVIEW_EVIDENCE", tmp_path)) / "anonymous"
    tmp_path.mkdir(mode=0o700)
    seal, plan, ticket = prepare(tmp_path)
    for arm in ticket["labels"]:
        if arm == "direct":
            captured = direct(plan, ticket)
        else:
            started = time.monotonic()
            report, trace, sent = await review(
                book,
                wire,
                tmp_path,
                f"comparison-{arm}",
                mode="full",
                scope="chapter",
                goal=plan.goal,
                context="prefix",
                chapter_id=chapter["id"],
                version=chapter["version"],
                end={"paragraph_id": chapter["paragraphs"][1]["id"], "offset": len(SOUND)},
            )
            captured = {
                "source": "offline-http",
                "fresh": True,
                "edition_sha256": plan.edition_sha256,
                "plan": ticket["plan"],
                "elapsed_ms": round((time.monotonic() - started) * 1000),
                "report": report,
                "trace": trace,
                "build": getattr(plan, arm),
                "wire": sent,
            }
            created = datetime.fromisoformat(report["created_at"])
            returned = max(datetime.fromisoformat(c["finished_at"]) for c in trace["calls"])
            published = datetime.fromisoformat(trace["events"][-1]["at"])
            until_return = round((returned - created).total_seconds() * 1000)
            assert until_return + 0.5 < (published - created).total_seconds() * 1000
            with pytest.raises(RuntimeError, match="Review span"):
                blind.independent(plan, dict(captured, elapsed_ms=until_return), arm, ticket, set())
            # Mutate copies of genuine offline product receipts, including the
            # gateway fields absent from the synthetic single-call reading.
            for group, field, wrong in (
                ("capture", "elapsed_ms", 1),
                ("call", "cache_hit_tokens", 0),
                ("call", "reasoning_tokens", 0),
                ("call", "elapsed_ms", -1),
                ("call", "reserved_cny", "0"),
                ("call", "input_upper", 100),
                ("usage", "unknown", False),
                ("usage", "remaining_tokens", plan.max_tokens),
                ("usage", "reserved_or_spent_cny", "0"),
            ):
                changed = deepcopy(captured)
                record = {
                    "capture": changed,
                    "call": changed["trace"]["calls"][0],
                    "usage": changed["report"]["usage"],
                }[group]
                record[field] = wrong
                with pytest.raises(RuntimeError):
                    blind.independent(plan, changed, arm, ticket, set())
        blind.save(tmp_path / (arm + ".json"), captured)
    assert_corrupt_product_receipts_rejected(tmp_path, plan, ticket)
    assert_linked_scores_reconciled(tmp_path, plan, ticket)
    assert blind.anonymize(tmp_path, seal) == {"awaiting_review": 3}
    labels = blind.read(tmp_path / "singles.json")
    singles = [blind.read(tmp_path / (label + ".json")) for label in labels]
    assert len({p["label"] for p in singles}) == 3
    assert all(set(p) == {"label", "text"} for p in singles)
    assert "回收测试专用判据" not in json.dumps(singles, ensure_ascii=False)
    forms = [
        {
            "label": p["label"],
            "keep": "抽闩",
            "revisit": "停顿",
            "priority": "先看动作",
            "loss": "犹豫",
        }
        for p in singles
    ]
    blind.save(tmp_path / "firsts.json", {"author": "writer", "impressions": forms})
    first_seal = blind.firsts(tmp_path, seal)
    pairs = blind.read(tmp_path / "comparisons.json")
    assert len(pairs) == 3
    assessments = [
        {
            "label": p["label"],
            "discovery": "first",
            "protected": True,
            "misled": False,
            "checked_seconds": 2,
            "evidence": "合成回收演练",
        }
        for p in singles
    ]
    comparisons = [{"pair": pair, "winner": "uncertain", "reason": "未有真人"} for pair in pairs]
    blind.save(
        tmp_path / "return.json",
        {
            "author": "writer",
            "editor": "editor",
            "assessments": assessments,
            "comparisons": comparisons,
        },
    )
    assert blind.tally(tmp_path, seal, first_seal) == {"returned": 3}
    result = blind.read(tmp_path / "results.json")
    assert result["source"] == "offline-http"
    assert result["browser"] == "not_verified"
    assert len(result["pairs"]) == 3
    assert all(p["winner"] == "uncertain" for p in result["pairs"])
    with pytest.raises(RuntimeError, match="changed"):
        blind.tally(tmp_path, seal, digest("wrong seal"))


@pytest.mark.parametrize("primary", [0, 1, 3])
async def test_anonymous_alternate_readings(manuscript, provider, wire, tmp_path, primary):
    """Real product paths: no findings, detail + merged duplicate, extra reader + turning point."""
    from benchmarks.review.stimuli import COUNTER, candidate

    _, _, (book, texts, _) = manuscript
    chapter = texts[0]
    end = None
    visible = bodies(chapter)
    if primary == 3:
        visible = (BAR, SOUND + HIDDEN[0][:2])
        end = {"paragraph_id": chapter["paragraphs"][1]["id"], "offset": len(visible[-1])}
    seal, plan, ticket = prepare(tmp_path, visible=visible)

    def answer(schema, inputs, system):
        if schema == "AtCut":
            rows = inputs.get("core") or [inputs["added"]]
            row = rows[0]
            quote = row["text"][:280]
            return {"known": quote, "uncertain": "尚不知来意",
                    "sources": [{"ref": row["ref"], "start": row["start"], "quote": quote}]}
        reply = stimulus(schema, inputs, system, False)
        if schema == "Read" and primary == 3:
            reply["turns"] = [COUNTER]
        if schema == "Draft":
            task = inputs["task"]
            reply["inspections"] = [
                {"item": item, "reason": "核对两段原文", "status": "checked"}
                for item in task["inspection_items"]
            ]
            if not primary:
                reply["candidates"] = []
            elif primary == 1 and task["inspection_items"]:
                reply["candidates"] *= 2
            elif primary == 3 and not task["standards"]:
                reply["candidates"] = [candidate(task, False, False)]
        if schema == "Selection":
            reply["first"] = [row["id"] for row in inputs["entries"]][:primary]
        return reply

    provider.answer = answer
    start = time.monotonic()
    report, trace, sent = await review(
        book,
        wire,
        tmp_path,
        f"alternate-{primary}",
        mode="full",
        scope="chapter",
        context="target",
        goal=plan.goal,
        chapter_id=chapter["id"],
        version=chapter["version"],
        end=end,
    )
    capture = {
        "source": plan.source,
        "fresh": True,
        "edition_sha256": plan.edition_sha256,
        "plan": ticket["plan"],
        "build": plan.current,
        "report": report,
        "elapsed_ms": round((time.monotonic() - start) * 1000),
        "trace": trace,
        "wire": sent,
    }
    assert len(report["front"]) == primary
    blind.save(tmp_path / "current.json", capture)
    if primary:
        assert report["status"] == "complete"
        blind.independent(plan, capture, "current", ticket, set())
        assert blind.anonymize(tmp_path, seal) == {"awaiting_review": 1, "untested": 2}
        label = ticket["labels"]["current"]
        packet = blind.read(tmp_path / (label + ".json"))
        assert packet["text"].split("\n\n") == [
            "\n".join(
                row[k]
                for k in ("judgment", "effect", "condition", "priority_reason", "cost", "quote")
            )
            for row in report["front"]
        ]
        if primary == 1:
            assert any(d["status"] == "merged" for d in trace["decisions"])
            assert any(d.get("where") == "detail" for d in trace["decisions"])
            assert report["checks"]
        else:
            assert any(s["stage"] == "cut_reread" for s in trace["seals"])
    else:
        assert report["status"] == "partial"
        assert blind.anonymize(tmp_path, seal) == {"failed": 1, "untested": 2}
        assert blind.read(tmp_path / "singles.json") == []


def assert_corrupt_product_receipts_rejected(folder, plan, ticket):
    """The paired values used by the legacy comparison may both be wrong."""
    original = blind.read(folder / "current.json")
    before = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}

    def check(mutated, expected):
        with pytest.raises(RuntimeError, match=expected):
            blind.independent(plan, mutated, "current", ticket, set())

    mutated = deepcopy(original)
    mutated["trace"]["calls"][0]["raw_wire_sha256"] = "0" * 64
    # The exact first-report identity preflight now rejects a false raw
    # response-byte digest before the full product replay can consume it.
    check(mutated, "First-report receipt identity, original bytes or timing mismatch")

    mutated = deepcopy(original)
    raw = mutated["wire"][0]["reply"]["choices"][0]["message"]
    raw["content"] = "  \n" + raw["content"] + "\n  "
    mutated["trace"]["calls"][0]["answer_hash"] = digest(raw["content"])
    mutated["trace"]["calls"][0]["raw_wire_sha256"] = digest(raw["content"].encode())
    check(mutated, "Inconsistent seal")

    for bad_event, expected in (
        (None, "Missing or malformed publication evidence"),
        ("published", "Missing or malformed publication evidence"),
        ({"stage": "published"}, "Inconsistent first publication"),
    ):
        mutated = deepcopy(original)
        mutated["trace"]["events"][-1] = bad_event
        check(mutated, expected)

    for kind in ("decisions", "seals", "events", "dependencies"):
        for duplicate in (False, True):
            mutated = deepcopy(original)
            items = mutated["trace"][kind]
            if duplicate:
                items.append(items[0])
            else:
                items.clear()
            check(mutated, "Missing|Surplus|Inconsistent")

    for field, value in (("review_receipt", "wrong"), ("terms", ["非原文"]), ("queries", [])):
        mutated = deepcopy(original)
        dep = next(d for d in mutated["trace"]["dependencies"] if d["stage"] == "lookup")
        dep[field] = value
        check(mutated, "Inconsistent dependencies")
    for field, value in (("source_hash", "wrong"), ("purpose", "comparison"), ("origin", "read")):
        mutated = deepcopy(original)
        dep = next(d for d in mutated["trace"]["dependencies"] if d["stage"] == "lookup" and d["queries"])
        dep["queries"][0][field] = value
        check(mutated, "Inconsistent dependencies")
    mutated = deepcopy(original)
    hit = next(
        match for d in mutated["trace"]["dependencies"] if d["stage"] == "lookup"
        for q in d["queries"] for match in q["matches"]
    )
    hit["quote"] = "无此原文"
    check(mutated, "Inconsistent dependencies")

    for stage, key, value in (
        ("read", "status", "failed"),
        ("read", "raw_digest", "wrong"),
        ("read_reviewed", "projection_hash", "wrong"),
        ("read_reviewed", "review_answer_hash", "wrong"),
        ("read_reviewed", "review_check_count", 0),
        ("read_reviewed", "read_receipt", "wrong"),
        ("read_reviewed", "units", []),
        ("read_sealed", "count", 0),
        ("selected_cut", "offset", 0),
        ("numbered", "ordinals", []),
        ("checked", "checks", []),
        ("submitted", "assessments", []),
        ("submitted", "nominations", []),
        ("submitted", "checked_hash", "wrong"),
        ("priority", "placement", {}),
        ("reconciled", "report_hash", "wrong"),
    ):
        mutated = deepcopy(original)
        seal = next(s for s in mutated["trace"]["seals"] if s["stage"] == stage)
        seal[key] = value
        check(mutated, "Inconsistent seal")

    for key, value in (("disposition", "held"), ("role", "unresolved"), ("used_original", False), ("evidence", [])):
        mutated = deepcopy(original)
        gate = next(s for s in mutated["trace"]["seals"] if s["stage"] == "read_reviewed")
        gate["units"][0][key] = value
        check(mutated, "Inconsistent seal")

    mutated = deepcopy(original)
    mutated["trace"]["seals"] = [s for s in mutated["trace"]["seals"] if s["stage"] == "read"]
    check(mutated, "seal")
    mutated = deepcopy(original)
    mutated["trace"]["decisions"][0]["status"] = "withdrawn"
    check(mutated, "decision")
    mutated = deepcopy(original)
    for section in ("report", "trace"):
        mutated[section]["revision"] += 1
    check(mutated, "Inconsistent report/request identity: revision")
    mutated = deepcopy(original)
    mutated["report"]["gaps"] = ["尚有一处未核"]
    check(mutated, "Inconsistent first publication: gaps")
    mutated = deepcopy(original)
    mutated["report"]["assessments"] = []
    check(mutated, "Inconsistent first publication: assessments")
    mutated = deepcopy(original)
    for report in [mutated["report"], mutated["trace"]["reports"][0]]:
        report["first_screen"].pop()
        report["front"].pop()
    check(mutated, "published report")
    mutated = deepcopy(original)
    for report in [mutated["report"], mutated["trace"]["reports"][0]]:
        report["front"][0]["effect"] = report["findings"][0]["effect"] = "另一种效果"
    check(mutated, "published report")
    mutated = deepcopy(original)
    mutated["trace"]["reports"][0]["disputes"] = [
        {"ids": original["report"]["first_screen"], "reason": "尚未解决"}
    ]
    check(mutated, "published report")

    # Keep the call hashes consistent with the changed wire and all charges intact.
    for stage in ("read", "discover", "draft", "check", "score", "priority"):
        mutated = deepcopy(original)
        i, call = next(
            (i, c) for i, c in enumerate(mutated["trace"]["calls"]) if c["stage"] == stage
        )
        message = mutated["wire"][i]["reply"]["choices"][0]["message"]
        answer = json.loads(message["content"])
        if stage == "read":
            answer["note"] = "另一份初读"
        elif stage == "discover":
            answer["read_checks"].append(None)
        elif stage == "draft":
            answer["candidates"].clear()
        elif stage == "check":
            answer["checks"][0]["verdict"] = "withdrawn"
        elif stage == "score":
            answer["assessments"][0]["score"] = 6
        else:
            answer["first"].pop()
        message["content"] = json.dumps(answer, ensure_ascii=False)
        call["answer_hash"] = digest(message["content"])
        call["raw_wire_sha256"] = digest(message["content"].encode())
        check(mutated, "Inconsistent seal")

    mutated = deepcopy(original)
    item = mutated["wire"][-1]
    item["request"] = item["request"].replace(plan.goal, "异稿目标")
    assert item != original["wire"][-1] and len(item["request"].encode()) == len(
        original["wire"][-1]["request"].encode()
    )
    mutated["trace"]["calls"][-1]["input_hash"] = digest(item["request"].encode())
    check(mutated, "Wire input")
    mutated = deepcopy(original)
    missing = mutated["trace"]["calls"].pop()
    mutated["wire"].pop()
    check(mutated, "Run identity or receipt count mismatch")
    # Even with the capture counts made internally consistent, the omitted
    # mandatory original request must still fail the actual ordered replay.
    usage = mutated["report"]["usage"]
    usage["calls"] -= 1
    for key in ("input_tokens", "output_tokens"):
        usage[key] -= missing[key]
    check(mutated, "Missing product call")

    used = set()
    blind.independent(plan, original, "current", ticket, used)
    check_replay = dict(original, build=plan.candidate)
    with pytest.raises(RuntimeError, match="Reused run"):
        blind.independent(plan, check_replay, "candidate", ticket, used)
    assert {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()} == before


def assert_linked_scores_reconciled(folder, plan, ticket):
    products = [arm for arm in ticket["labels"] if arm != "direct"]
    old, recent = products
    trial = folder / "changed-score"
    trial.mkdir()
    blind.save(trial / (old + ".json"), blind.read(folder / (old + ".json")))
    changed = blind.read(folder / (recent + ".json"))
    prior = changed["trace"]["dependencies"][-1]
    assert prior["stage"] == "stability"
    prior["scores"][0]["old"] += 1
    blind.save(trial / (recent + ".json"), changed)
    ledger, packets = blind.intake(trial, plan, ticket)
    assert ledger[old]["status"] == "awaiting_review"
    assert ledger[recent]["reason"] == "Inconsistent previous score"
    assert [row["label"] for row in packets] == [ticket["labels"][old]]


@pytest.fixture(autouse=True)
def exact_candidate_product_replay(monkeypatch):
    # Current product captures use the independently adjudicated read protocol.
    # Frozen M1 replay files and their separate baseline tests are unchanged.
    monkeypatch.setattr(blind, "verify_product", verify_product)


async def test_partial_read_receipt_replay_reaches_complete_only_admission_guard(
    manuscript, provider, wire, tmp_path
):
    """Replay raw malformed elements without widening anonymous admission."""
    _, _, (book, texts, _) = manuscript
    chapter = texts[0]
    _, plan, _ = prepare(tmp_path)

    def answer(schema, inputs, system):
        reply = stimulus(schema, inputs, system, False)
        if schema == "ProbeList" and "read_units" in inputs:
            reply["read_checks"] = synthetic_read_checks(inputs)
            if not inputs["task"]["standards"]:
                reply["read_checks"].append([None, {"id": "note"}])
        return reply

    provider.answer = answer
    report, trace, sent = await review(
        book, wire, tmp_path, "partial-raw-intake", mode="full",
        scope="chapter", goal=plan.goal, context="prefix",
        chapter_id=chapter["id"], version=chapter["version"],
        end={"paragraph_id": chapter["paragraphs"][1]["id"], "offset": len(SOUND)},
    )
    assert report["status"] == "partial" and len(report["first_screen"]) == 2
    capture = {"report": report, "trace": trace, "wire": sent}
    req = ReviewRequest.model_validate(report["request"])
    edition = {**chapter, "volume_id": None}
    catalog = {"chapters": [edition], "profile": {}, "profile_version": trace["profile_version"]}
    scope = assemble(req, catalog, [edition], {})
    # The public anonymous gate still requires complete reports. Exercise the
    # exact private-collection replay beneath it using this genuine partial run.
    replay = ReadReplay(plan, capture, req, catalog)
    with pytest.raises(RuntimeError, match="Replay produced no complete first screen"):
        await replay.replay(trace, scope)
    assert not replay.projections

    mutated = deepcopy(capture)
    i, call = next(
        (i, c) for i, c in enumerate(mutated["trace"]["calls"]) if c["key"] == "free.discover.0"
    )
    message = mutated["wire"][i]["reply"]["choices"][0]["message"]
    raw = json.loads(message["content"])
    assert raw["read_checks"][-1] == [None, {"id": "note"}]
    # Different malformed JSON has the same local disposition/count. Its
    # actual raw-answer hash is nevertheless bound to the gate's original seal.
    raw["read_checks"][-1] = False
    message["content"] = json.dumps(raw, ensure_ascii=False)
    call["answer_hash"] = digest(message["content"])
    call["raw_wire_sha256"] = digest(message["content"].encode())
    exchanges(report, mutated["trace"], mutated["wire"])
    changed = ReadReplay(plan, mutated, req, catalog)
    with pytest.raises(RuntimeError, match="Inconsistent seal"):
        await changed.replay(mutated["trace"], scope)
