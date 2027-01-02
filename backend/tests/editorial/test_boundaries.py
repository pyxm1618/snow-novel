"""Scope, cut and budget regressions with synthetic text and local delivery only."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from test_reading import book, request
from test_revisions import edit, trigger
from test_worker import begin, command, run_queue

from app.editorial.anchors import partition, rebind
from app.editorial.reading import Locator, assemble, citation


async def add_chapter(manuscript, text):
    client, path, _ = manuscript
    catalog = (await client.get(path)).json()
    response = await client.post(
        path + "/chapters",
        json={
            "operation_id": str(uuid4()),
            "catalog_version": catalog["catalog_version"],
            "title": "桥",
        },
    )
    assert response.status_code == 200
    return await edit((client, path, response.json()), text)


async def selection(manuscript, start, end, context="prefix"):
    client, path, chapter = manuscript
    pid = chapter["paragraphs"][0]["id"]
    response = await client.post(
        path + "/reviews",
        json=command(
            scope="selection",
            chapter_id=chapter["id"],
            version=chapter["version"],
            context=context,
            start={"paragraph_id": pid, "offset": start},
            end={"paragraph_id": pid, "offset": end},
        ),
    )
    assert response.status_code == 200, response.text
    return await run_queue(client, path, response.json())


def test_clip_intersections_and_join_citation_without_changing_target():
    catalog = book([["他否认。扉页藏有印章。其后另有证词。"]])
    rows = catalog["chapters"][0]["paragraphs"]
    pid = rows[0]["id"]
    req = request(
        catalog,
        scope="selection",
        context="book",
        start={"paragraph_id": pid, "offset": 4},
        end={"paragraph_id": pid, "offset": 11},
    )
    scope = assemble(req, catalog, catalog["chapters"], {})
    core, sources = partition(scope.context, scope.target)
    assert [s.text for s in core] == ["扉页藏有印章。"]
    assert [s.text for s in sources] == ["他否认。", "其后另有证词。"]
    assert citation(Locator(ref="p1", quote="否认。扉页"), core + sources).start == 1


@pytest.mark.parametrize("selection_only", [True, False])
def test_ambiguous_changed_or_deleted_target_and_cut_are_never_guessed(selection_only):
    catalog = book([["桥下无人。渡口封了。"]])
    rows = catalog["chapters"][0]["paragraphs"]
    pid = rows[0]["id"]
    opts = (
        {"scope": "selection", "start": {"paragraph_id": pid, "offset": 0}}
        if selection_only
        else {}
    )
    req = request(catalog, **opts, end={"paragraph_id": pid, "offset": 5})
    moved = [{"id": pid, "text": "他撒谎说，" + rows[0]["text"]}]
    assert rebind(req, rows, moved)["end"].offset == 10
    assert rebind(req, rows, rows)["end"].offset == 5
    for new in ["桥下无人。桥下无人。渡口封了。", "只有三人。渡口封了。", "渡口封了。"]:
        with pytest.raises(HTTPException, match="重新选择"):
            rebind(req, rows, [{"id": pid, "text": new}])
    with pytest.raises(HTTPException):
        rebind(req, rows, [{"id": str(uuid4()), "text": rows[0]["text"]}])


async def test_rereview_relocates_selected_text_and_rejects_repeat(manuscript, provider):
    previous = provider.answer

    def selected(name, payload, system):
        answer = previous(name, payload, system)
        if name == "Draft" and answer["candidates"]:
            answer["candidates"][0]["evidence"] = [{"ref": "p1", "quote": "钟楼没有响。"}]
        return answer

    provider.answer = selected
    first = await selection(manuscript, 5, 11)
    modified = await edit(manuscript, "街灯忽明忽暗。雨还在下。钟楼没有响。")
    provider.calls.clear()
    second = await trigger(modified, first, "rereview", version=modified[2]["version"])
    assert second["status"] == "complete", second
    assert [p["core"][0]["text"] for n, p, _ in provider.calls if n == "Read"] == [
        "街灯忽明忽暗。雨还在下。",
        "钟楼没有响。",
    ] * 3
    repeated = await edit(modified, "街灯忽明忽暗。雨还在下。钟楼没有响。钟楼没有响。")
    client, path, ch = repeated
    provider.calls.clear()
    response = await client.post(
        f"{path}/reviews/{first['run_id']}/rereview",
        json=command(report_revision=1, version=ch["version"]),
    )
    assert response.status_code == 409 and "重新选择" in response.text and not provider.calls
    assert response.headers["X-Review-Reselect"] == "required"


async def test_no_charge_for_permanently_oversized_material(manuscript, provider):
    client, path, _ = manuscript
    response = await client.put(
        path + "/profile",
        json={
            "operation_id": str(uuid4()),
            "base_version": 0,
            "profile": {"outline": "远行。" * 7000},
        },
    )
    assert response.status_code == 200
    first = await begin(manuscript)
    assert first["status"] == "blocked" and "大纲" in first["error"] and not provider.calls
    again = await trigger(manuscript, first, "resume", max_tokens=300000)
    assert again["status"] == "blocked" and again["usage"]["calls"] == 0 and not provider.calls
    response = await client.put(
        path + "/profile",
        json={
            "operation_id": str(uuid4()),
            "base_version": 1,
            "profile": {"outline": "远行。" * 60},
        },
    )
    assert response.status_code == 200
    assert (await begin(manuscript))["status"] == "complete"


async def test_prefix_resume_retains_exact_previous_receipts(manuscript, provider):
    second = await add_chapter(manuscript, "码头响了两声。")
    last = await add_chapter(second, "河面吹来海风。")
    result = await begin(last, mode="reader", max_tokens=8100)
    assert result["status"] == "blocked", result
    resumed = await trigger(last, result, "resume", max_tokens=200000)
    assert resumed["status"] == "complete", resumed
    assert [(c["route"], c["completed"], c["total"]) for c in resumed["coverage"]] == [
        ("reader", 1, 1),
        ("reader.prefix", 2, 2),
    ]
    assert [p["core"][0]["ref"] for n, p, _ in provider.calls if n == "Impression"] == [
        "p1",
        "p2",
        "p3",
    ]
    provider.calls.clear()
    editor = await begin(last)
    assert editor["status"] == "complete", editor
    assert [p["core"][0]["ref"] for n, p, _ in provider.calls if n == "Read"] == [
        "p1",
        "p2",
        "p3",
    ] * 3


async def test_reader_keeps_prefix_gap_and_hides_private_suffix(manuscript, provider):
    last = await add_chapter(await edit(manuscript, ""), "桥上有雾。只有船夫知道真相。")
    pid = last[2]["paragraphs"][0]["id"]
    first = await begin(
        last, mode="reader", goal="核实视角", end={"paragraph_id": pid, "offset": 5}
    )
    assert first["status"] == "partial" and any("为空" in g for g in first["gaps"])
    prefix = next(c for c in first["coverage"] if c["route"] == "reader.prefix")
    assert prefix["completed"] == 0 and prefix["total"] == 1 and "为空" in prefix["missing"][0]
    assert "船夫" not in str(provider.calls)
    one = next(p for n, p, _ in provider.calls if n == "Impression")
    provider.calls.clear()
    newer = await edit(last, "桥上有雾。后来出现了新人物。")
    second = await begin(newer, mode="reader", goal="留白", end={"paragraph_id": pid, "offset": 5})
    assert (
        second["status"] == "partial"
        and next(p for n, p, _ in provider.calls if n == "Impression") == one
    )
    assert "新人物" not in str(provider.calls)


async def test_focused_settings_distinguish_missing_and_explicit_clear(manuscript, provider):
    client, path, ch = manuscript
    opts = {"scope": "chapter", "chapter_id": ch["id"], "version": ch["version"], "mode": "focused"}
    empty = await client.post(path + "/reviews", json=command(**opts))
    assert empty.status_code == 422 and "书级" in empty.text
    assert (
        await client.put(
            path + "/profile",
            json={
                "operation_id": str(uuid4()),
                "base_version": 0,
                "profile": {"criteria": "叙述距离"},
            },
        )
    ).status_code == 200
    cleared = await client.post(path + "/reviews", json=command(**opts, criteria=[]))
    assert cleared.status_code == 422 and not provider.calls
    report = await begin(manuscript, mode="focused")
    assert report["status"] == "complete" and report["settings"]["criteria_source"] == "book"
    assert report["assessments"][0]["dimension"] == "叙述距离"


async def test_long_approved_prefix_has_a_real_cursor_and_resumes_without_duplicate_reads(
    manuscript, provider
):
    previous = "候车厅里渐渐安静。" * 3100
    source = await edit(manuscript, previous)
    target = await add_chapter(source, "河口亮起了灯。")
    import os
    from pathlib import Path
    from types import SimpleNamespace

    from app.editorial.first_read import ReadIntake, read_instruction
    from app.editorial.gateway import serialize
    from app.editorial.policy import Policy
    from app.editorial.reading import Span, windows
    from app.editorial.session import instruction

    config = Policy.model_validate_json(Path(os.environ["SNOW_MODEL_POLICY_FILE"]).read_bytes())
    rate = config.permits[0].models[0]
    row = Span(
        "p1",
        source[2]["id"],
        source[2]["version"],
        source[2]["paragraphs"][0]["id"],
        None,
        0,
        0,
        previous,
    )
    first = windows([row], rate.input_limit * 3 // 5)[0]
    body = serialize(
        rate,
        instruction(
            read_instruction(SimpleNamespace(request=SimpleNamespace(scope="chapter")), "focused"), ReadIntake
        ),
        {"core": [s.visible() for s in first], "carry": [], "notes": []},
    )
    first_budget = len(body) + 1024 + rate.output_tokens
    blocked = await begin(target, mode="focused", criteria=["叙述距离"], max_tokens=first_budget)
    assert blocked["status"] == "blocked" and blocked["usage"]["calls"] >= 1, blocked
    prefix = next(c for c in blocked["coverage"] if c["route"] == "focused.prefix")
    assert prefix["total"] >= 3 and prefix["completed"] > 0
    resumed = await trigger(target, blocked, "resume", max_tokens=200000)
    assert resumed["status"] == "complete", resumed
    reads = [p for name, p, _ in provider.calls if name == "Read"]
    assert len(reads) == prefix["total"] + 1
    assert "".join(r["text"] for part in reads[:-1] for r in part["core"]) == previous
    assert reads[-1]["core"][0]["text"] == "河口亮起了灯。"
