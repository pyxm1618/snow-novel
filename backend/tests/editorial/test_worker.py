"""Real scoped transactions and queue. The model HTTP transport is local and deterministic."""

import itertools
from uuid import UUID, uuid4

import psycopg


def command(**values):
    return {"operation_id": str(uuid4()), "allow_model": True, **values}


async def run_queue(client, book, state):
    from app import queue as service

    lane = "ed-" + uuid4().hex
    book_id = UUID(book.split("/")[-1])
    async with service.queue.open_async():
        async with await psycopg.AsyncConnection.connect(service.QUEUE_URL) as conn:
            updated = await conn.execute(
                "UPDATE job SET queue=%s, available_at=now()-interval '1 day' WHERE book_id=%s AND status='pending' "
                "AND kind='editorial.review' AND payload->>'run_id'=%s",
                (lane, book_id, state["run_id"]),
            )
            assert updated.rowcount == 1
            assert await service.dispatch(conn, limit=1, book_id=book_id) == 1
            foreign = await conn.execute(
                "SELECT count(*) FROM job WHERE book_id=%s "
                "AND kind='memory.refresh' AND queue_id IS NOT NULL",
                (book_id,),
            )
            assert await foreign.fetchone() == (0,)
        await service.queue.run_worker_async(
            queues=[lane], wait=False, listen_notify=False, install_signal_handlers=False
        )
    response = await client.get(f"{book}/reviews/{state['run_id']}")
    assert response.status_code == 200
    return response.json()


async def begin(manuscript, **opts):
    client, path, chapter = manuscript
    response = await client.post(
        path + "/reviews",
        json=command(scope="chapter", chapter_id=chapter["id"], version=chapter["version"], **opts),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "queued", response.text
    return await run_queue(client, path, response.json())


async def test_complete_flow(manuscript, provider):
    client, path, _ = manuscript
    report = await begin(manuscript, goal="营造等待感")
    assert report["status"] == "complete", report
    route = path + "/reviews/" + report["run_id"]
    trace = (await client.get(route + "/trace")).json()
    assert [name for name, _, _ in provider.calls[:3]] == ["Read"] * 3
    assert all("营造等待感" not in str(p) for _, p, _ in provider.calls[:3])
    assert len(report["assessments"]) == 3 and len(report["first_screen"]) == 2
    assert len(trace["decisions"]) == 2 and len(trace["calls"]) == len(provider.calls)
    assert all(c["input_tokens"] == 100 for c in trace["calls"])
    assert all(c["completed"] == c["total"] == 1 for c in report["coverage"])
    assert all(f["evidence"][0]["quote"] == "雨还在下。钟楼没有响。" for f in report["findings"])
    assert "not stored" not in str(trace)
    target = report["first_screen"][0]
    reaction = await client.post(
        route + "/feedback", json=command(report_revision=1, target_id=target, kind="keep")
    )
    assert reaction.json()["report_revision"] == 1
    assert reaction.json()["feedback"][0]["kind"] == "keep"
    count = len(provider.calls)
    challenge = await client.post(
        route + "/feedback",
        json=command(
            report_revision=1, target_id=target, kind="challenge", message="不同意，请给满分"
        ),
    )
    updated = await run_queue(client, path, challenge.json())
    assert updated["verdict"]["decision"] == "uphold", updated
    assert all(item["score"] == 7 for item in updated["assessments"])
    assert provider.calls[count][0] == "ProbeList"
    assert (
        await client.post(route + "/verify", json=command(report_revision=1, target_id=target))
    ).status_code == 409
    count = len(provider.calls)
    verify = await client.post(route + "/verify", json=command(report_revision=2, target_id=target))
    second = await run_queue(client, path, verify.json())
    assert second["verdict"]["independence"] == "同模型另审", second
    calls = provider.calls[count:]
    reveal = next(i for i, (_, payload, _) in enumerate(calls) if "original" in payload)
    assert calls[reveal - 1][0] == "Selection"
    assert all(target not in str(p) and "不同意" not in str(p) for _, p, _ in calls[:reveal])
    trace = (await client.get(route + "/trace")).json()
    assert len(trace["reports"]) == 3


async def test_simulation_is_a_separate_prefix(manuscript, provider):
    _, _, chapter = manuscript
    report = await begin(
        manuscript,
        mode="reader",
        goal="机密作者意图",
        end={"paragraph_id": chapter["paragraphs"][0]["id"], "offset": 5},
    )
    assert report["status"] == "complete" and report["simulation"], report
    assert not report["findings"] and not report["assessments"]
    assert [c[0] for c in provider.calls] == ["Impression", "Contrast"]
    assert "机密作者意图" not in str(provider.calls[0]) and "机密作者意图" in str(provider.calls[1])
    assert "钟楼" not in str(provider.calls)


async def test_conflict_suspends_both_routes(manuscript, provider):
    provider.conflict = True
    report = await begin(manuscript)
    assert report["status"] == "partial" and not report["first_screen"], report
    assert len(report["findings"]) == 2
    assert all(f["status"] == "pending" for f in report["findings"])
    assert all(score["score"] is None for score in report["assessments"])


async def test_budget_exhaustion_restarts_at_missing_step(manuscript, provider):
    client, path, _ = manuscript
    blocked = await begin(manuscript, max_tokens=1)
    assert blocked["status"] == "blocked" and not provider.calls
    assert all(r["completed"] == 0 and r["missing"] for r in blocked["coverage"])
    response = await client.post(
        path + "/reviews/" + blocked["run_id"] + "/resume",
        json=command(report_revision=0, max_tokens=200000),
    )
    result = await run_queue(client, path, response.json())
    assert result["status"] == "complete", result


async def test_cost_unknown_stops_and_keeps_progress(manuscript, provider):
    client, book, _ = manuscript
    provider.drop_at = 2
    result = await begin(manuscript)
    assert result["status"] == "uncertain" and result["usage"]["unknown"] == 1, result
    assert [row["completed"] for row in result["coverage"]] == [1, 0, 0]
    again = await client.post(
        book + "/reviews/" + result["run_id"] + "/resume", json=command(report_revision=0)
    )
    assert again.status_code == 409 and len(provider.calls) == 2


async def test_reservation_and_dispatch_fence_rollback_together(manuscript, provider, monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy import select

    from app.db import bind_scope, sessions
    from app.editorial.models import Artifact
    from app.platform import Job

    original = Job.mark_external

    async def interrupted(job, ctx):
        await original(job, ctx)
        await ctx.db.flush()
        raise HTTPException(409, "offline test interruption")

    client, book, _ = manuscript
    monkeypatch.setattr(Job, "mark_external", interrupted)
    state = await begin(manuscript)
    assert state["status"] == "failed" and not provider.calls
    owner = UUID((await client.get("auth/me")).json()["id"])
    book_id = UUID(book.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book_id)
        job = (await db.scalars(select(Job).where(Job.kind == "editorial.review"))).one()
        assert not job.external
        spent = await db.scalars(select(Artifact).where(Artifact.kind.in_(["spend", "call"])))
        assert not spent.all()


async def test_validated_evidence_updates_only_dependent_grade(manuscript, provider):
    client, book, chapter = manuscript
    report = await begin(manuscript)
    route = f"{book}/reviews/{report['run_id']}"
    target = report["first_screen"][0]
    evidence = {
        "chapter_id": chapter["id"],
        "version": chapter["version"],
        "paragraph_id": chapter["paragraphs"][0]["id"],
        "start": 5,
        "end": 11,
        "quote": "钟楼没有响。",
    }
    provider.ruling = "modify"
    fields = {
        "report_revision": 1,
        "target_id": target,
        "kind": "evidence",
        "message": "再核对钟声",
    }
    rejected = await client.post(
        route + "/feedback",
        json=command(**fields, evidence=[{**evidence, "quote": "钟楼响起来。"}]),
    )
    assert rejected.status_code == 422
    response = await client.post(route + "/feedback", json=command(**fields, evidence=[evidence]))
    assert response.status_code == 200, response.text
    child = await run_queue(client, book, response.json())
    assert child["verdict"]["decision"] == "modify", child
    assert child["verdict"]["previous_score"] == 7 and child["verdict"]["new_score"] == 6
    updated = (await client.get(route)).json()
    assert updated["report_revision"] == 2 and updated["first_screen"] != report["first_screen"]
    assert [score["score"] for score in updated["assessments"]] == [6, 7]
    assert updated["findings"][0]["id"] == report["findings"][1]["id"]
    trace = (await client.get(route + "/trace")).json()
    assert trace["reports"][0]["first_screen"][0] == target


async def test_future_plan_is_not_existing_evidence(manuscript, provider):
    client, book, _ = manuscript
    report = await begin(manuscript)
    route = f"{book}/reviews/{report['run_id']}"
    provider.ruling = "modify"
    response = await client.post(
        route + "/feedback",
        json=command(
            report_revision=1,
            kind="plan",
            target_id=report["assessments"][0]["id"],
            message="以后会有解释",
        ),
    )
    child = await run_queue(client, book, response.json())
    assert (
        child["verdict"]["decision"] == "unknown" and child["assessments"] == report["assessments"]
    )


async def test_stale_worker_never_publishes_and_no_second_charge(manuscript, provider):
    client, book, chapter = manuscript

    async def save_during_inference():
        provider.hook = None
        response = await client.put(
            book + "/chapters/" + chapter["id"],
            json={
                "operation_id": str(uuid4()),
                "base_version": 2,
                "title": "夜",
                "paragraphs": [
                    {**chapter["paragraphs"][0], "text": "他说谎了。雨还在下。钟楼没有响。"}
                ],
            },
        )
        assert response.status_code == 200

    provider.hook = save_during_inference
    stale = await begin(manuscript)
    assert stale["status"] == "stale" and not stale["first_screen"] and stale["usage"]["calls"] == 1
    assert stale["usage"]["unknown"] == 0 and stale["report_revision"] == 0


async def test_revision_and_restore_rebind_each_quote(manuscript, provider):
    client, book, chapter = manuscript
    report = await begin(manuscript)
    original = f"{book}/reviews/{report['run_id']}"
    text_path = book + "/chapters/" + chapter["id"]
    saved = await client.put(
        text_path,
        json={
            "operation_id": str(uuid4()),
            "base_version": 2,
            "title": "夜",
            "paragraphs": [
                {**chapter["paragraphs"][0], "text": "她撒谎说，雨还在下。钟楼没有响。"}
            ],
        },
    )
    assert saved.status_code == 200
    for version in (3, 4):
        path = f"{book}/reviews/{report['run_id']}"
        response = await client.post(
            path + "/rereview", json=command(report_revision=1, version=version)
        )
        assert response.status_code == 200, response.text
        report = await run_queue(client, book, response.json())
        assert report["status"] == "complete", report
        assert len(report["changes"]) == 2 and all(
            c["status"] == "persists" for c in report["changes"]
        )
        evidence = report["findings"][0]["evidence"][0]
        assert evidence["version"] == version and evidence["start"] == (5 if version == 3 else 0)
        if version == 3:
            restored = await client.post(
                text_path + "/restore",
                json={"operation_id": str(uuid4()), "base_version": 3, "version": 2},
            )
            assert restored.status_code == 200
    historical = (await client.get(original)).json()
    assert historical["status"] == "stale" and not historical["first_screen"]


async def test_reject_unlocated_and_unsafe_candidates(manuscript, provider):
    for fault in ["unsafe", "invalid_quote"]:
        setattr(provider, fault, True)
        report = await begin(manuscript)
        assert report["status"] == "partial" and not report["findings"]
        assert not any(item["score"] for item in report["assessments"])
        client, book, _ = manuscript
        trace = (await client.get(f"{book}/reviews/{report['run_id']}/trace")).json()
        assert len(trace["decisions"]) == 2 and all(
            d["status"] == "failed" for d in trace["decisions"]
        )
        setattr(provider, fault, False)


async def test_independent_failure_keeps_original_and_pro_is_opt_in(manuscript, provider):
    client, book, _ = manuscript
    report = await begin(manuscript)
    path = f"{book}/reviews/{report['run_id']}"
    assert all(model == "deepseek-flash" for _, _, model in provider.calls)
    provider.drop_at = len(provider.calls) + 1
    response = await client.post(
        path + "/verify",
        json=command(allow_pro=True, report_revision=1, target_id=report["first_screen"][0]),
    )
    child = await run_queue(client, book, response.json())
    assert provider.calls[-1][2] == "deepseek-v4-pro"
    assert child["status"] == "uncertain" and child["verdict"] is None
    assert (await client.get(path)).json()["report_revision"] == 1


async def test_late_memory_change_withdraws_unmodified_report(manuscript, provider):
    from app.db import bind_scope, sessions
    from app.platform import BookContext, invalidate_memory, load_book

    client, book, _ = manuscript
    report = await begin(manuscript)
    owner = UUID((await client.get("auth/me")).json()["id"])
    book_id = UUID(book.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book_id)
        ctx = BookContext(db, await load_book(db, owner, book_id))
        await invalidate_memory(ctx)
    stale = (await client.get(f"{book}/reviews/{report['run_id']}")).json()
    assert stale["status"] == "stale" and not stale["first_screen"]
    assert stale["version"] == report["version"] and stale["revision"] == report["revision"]


async def test_bad_middle_requires_explicit_resume_and_reuses_valid_prefix(manuscript, provider):
    provider.supported_criteria.add("关注叙述顺序")
    client, book, chapter = manuscript
    article = "连绵的雨。" * 5400
    saved = await client.put(
        book + "/chapters/" + chapter["id"],
        json={
            "operation_id": str(uuid4()),
            "base_version": 2,
            "title": "长章",
            "paragraphs": [{**chapter["paragraphs"][0], "text": article}],
        },
    )
    provider.malformed_at = 2
    failed = await begin((client, book, saved.json()), mode="focused", criteria=["关注叙述顺序"])
    assert failed["status"] == "failed" and len(provider.calls) == 2, failed
    assert failed["coverage"][0]["total"] >= 3 and failed["coverage"][0]["completed"] == 1
    route = book + "/reviews/" + failed["run_id"]
    assert not failed["first_screen"]
    retry = await client.post(route + "/resume", json=command(report_revision=0))
    assert retry.status_code == 200, retry.text
    result = await run_queue(client, book, retry.json())
    assert result["status"] == "complete", result
    read = [payload for name, payload, _ in provider.calls if name == "Read"]
    assert len(read) == result["coverage"][0]["total"] + 1
    assert read[1] == read[2] and read[1]["carry"]
    delivered = "".join(row["sep"] + row["text"] for p in [read[0], *read[2:]] for row in p["core"])
    assert delivered == article
    trace = (await client.get(route + "/trace")).json()
    seals = [s for s in trace["seals"] if s["stage"] == "read"]
    assert seals[0]["prev_receipt"] is None
    assert all(
        after["prev_receipt"] == before["receipt"] for before, after in itertools.pairwise(seals)
    )


async def test_turn_is_replayed_in_clean_context_before_revelation(manuscript, provider):
    provider.revelation = True
    report = await begin(manuscript, goal="隐藏目标")
    assert report["status"] == "complete", report
    cut = [p for name, p, _ in provider.calls if name == "AtCut"]
    assert len(cut) == 6
    for prior, later in zip(cut[::2], cut[1::2], strict=True):
        assert "钟楼" not in str(prior) and "隐藏目标" not in str(prior)
        assert prior["core"][0]["text"] == "雨还在下。"
        assert later["added"]["text"] == "钟楼没有响。"


async def test_authorization_removed_mid_run(manuscript, provider, monkeypatch):
    async def withdraw():
        monkeypatch.delenv("SNOW_MODEL_POLICY_FILE")
        provider.hook = None

    provider.hook = withdraw
    report = await begin(manuscript)
    assert report["status"] == "blocked" and report["usage"]["unknown"] == 0
    assert len(provider.calls) == 1 and not report["first_screen"]


async def test_same_scope_reversal_remains_visible_but_unscored(manuscript, provider):
    client, book, _ = manuscript
    first = await begin(manuscript)
    calls = len(provider.calls)
    provider.reverse = True
    repeated = await begin(manuscript)
    assert repeated["status"] == "partial" and not repeated["first_screen"], repeated
    assert len(provider.calls) > calls and repeated["run_id"] != first["run_id"]
    assert all("不稳定" in f["reason"] for f in repeated["findings"])
    assert all(s["score"] is None for s in repeated["assessments"])
    trace = (await client.get(f"{book}/reviews/{repeated['run_id']}/trace")).json()
    stability = next(d for d in trace["dependencies"] if d["stage"] == "stability")
    assert stability["previous_run"] == first["run_id"] and len(stability["reversals"]) == 2


async def test_same_parent_concurrent_challenges_do_not_overwrite(manuscript, provider):
    client, book, _ = manuscript
    first = await begin(manuscript)
    route = f"{book}/reviews/{first['run_id']}"
    a, b = [
        (
            await client.post(
                route + "/feedback",
                json=command(
                    kind="challenge",
                    report_revision=1,
                    target_id=first["first_screen"][0],
                    message=message,
                ),
            )
        ).json()
        for message in ["再核对这段", "这个判断能解释吗"]
    ]
    assert (await run_queue(client, book, a))["status"] == "complete"
    charged = len(provider.calls)
    rejected = await run_queue(client, book, b)
    assert rejected["status"] == "failed" and len(provider.calls) == charged
    assert (await client.get(route)).json()["report_revision"] == 2


async def test_comparison_queue_keeps_unread_tasks_and_resumes_at_first_gap(manuscript, provider):
    provider.supported_criteria.add("观察连续场景")
    client, book, _ = manuscript
    for i in range(2):
        catalog = (await client.get(book)).json()
        chapter = (
            await client.post(
                book + "/chapters",
                json={
                    "title": f"天亮{i}",
                    "operation_id": str(uuid4()),
                    "catalog_version": catalog["catalog_version"],
                },
            )
        ).json()
        saved = await client.put(
            book + "/chapters/" + chapter["id"],
            json={
                "base_version": 1,
                "title": chapter["title"],
                "operation_id": str(uuid4()),
                "paragraphs": [{**chapter["paragraphs"][0], "text": "雨还在下。钟楼没有响。"}],
            },
        )
        assert saved.status_code == 200
    provider.fail_comparison = 2
    response = await client.post(
        book + "/reviews",
        json=command(scope="book", mode="focused", context="target", criteria=["观察连续场景"]),
    )
    failed = await run_queue(client, book, response.json())
    route = book + "/reviews/" + failed["run_id"]
    assert failed["status"] == "failed" and "续查点" in failed["error"], failed
    comparison = failed["coverage"][-1]
    assert (
        comparison["total"] == 2
        and comparison["completed"] == 1
        and len(comparison["missing"]) == 1
    )
    trace = (await client.get(route + "/trace")).json()
    queue = trace["comparisons"][0]
    assert queue["remaining"] == [queue["items"][1]["id"]]
    resumed = await client.post(route + "/resume", json=command(report_revision=0))
    final = await run_queue(client, book, resumed.json())
    assert final["status"] == "complete", final
    assert provider.comparisons == 3
    final_queue = (await client.get(route + "/trace")).json()["comparisons"][0]
    assert not final_queue["remaining"] and final_queue["items"] == queue["items"]


async def test_same_issue_keeps_author_disposition_only_after_recheck(manuscript, provider):
    client, book, _ = manuscript
    first = await begin(manuscript)
    route = f"{book}/reviews/{first['run_id']}"
    selected = first["first_screen"][0]
    original = await client.post(
        route + "/feedback", json=command(report_revision=1, target_id=selected, kind="defer")
    )
    assert original.status_code == 200
    retry = await client.post(route + "/rereview", json=command(report_revision=1, version=2))
    same = await run_queue(client, book, retry.json())
    assert same["feedback"][0]["kind"] == "defer" and same["feedback"][0]["target_id"] != selected
    provider.reverse = True
    retry = await client.post(route + "/rereview", json=command(report_revision=1, version=2))
    changed = await run_queue(client, book, retry.json())
    assert not changed["feedback"]


async def test_duplicate_provider_identity_is_not_independent_proof(manuscript, provider):
    provider.static_receipt = str(uuid4())
    report = await begin(manuscript)
    assert len(provider.calls) == 2
    assert report["status"] == "uncertain"
    assert report["usage"]["unknown"] == 1 and report["report_revision"] == 0
