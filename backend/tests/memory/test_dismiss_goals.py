"""Only author-dismissed inferences from this edition disappear from the working view."""

from uuid import uuid4

from .conftest import op
from .test_changes import apply
from .test_panels import suffix
from .test_r2_panels import panel_states


async def inferred_goals(book, offline):
    text = "景秋决定等船。"
    chapter = await book.append(text)
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    offline.response["observations"] = [
        {
            "kind": "goal",
            "name": name,
            "summary": summary,
            "evidence": [{"ref": "p1", "quote": text}],
        }
        for name, summary in (("等船", "可能想写等待"), ("决定", "可能想写主动的选择"))
    ]
    await book.work("memory.extract")
    state = await book.get("/memory")
    goals = {g["title"]: g["id"] for g in state["goals"] if g["kind"] == "实写推断"}
    assert set(goals) == {"等船", "决定"}
    return chapter, goals


async def test_dismiss_edited_inference_persists_only_for_its_source_edition(book, offline):
    chapter, goals = await inferred_goals(book, offline)
    key = goals["等船"]
    before = await apply(book, "goals", "edit", id=key, summary="这是角色的想法。")
    await book.get(suffix(before))
    dismissal = op(
        kind="goals",
        action="dismiss",
        id=key,
        base_version=before["memory_version"],
        revision=before["revision"],
    )
    path = book.path + "/memory/correct"
    assert (await book.client.post(path, json=dismissal)).status_code == 200
    assert (await book.client.post(path, json=dismissal)).status_code == 200
    assert (
        await book.client.post(path, json={**dismissal, "id": goals["决定"]})
    ).status_code == 409
    assert (
        await book.client.post(path, json={**dismissal, "operation_id": str(uuid4())})
    ).status_code == 409
    after = await book.get("/memory")
    assert (after["revision"], after["memory_version"]) == (
        before["revision"],
        before["memory_version"] + 1,
    )
    assert (await book.client.get(book.path + suffix(before))).status_code == 409
    for state in [
        *await panel_states(book, chapter),
        await book.get(suffix(after)),
        await book.get("/memory?through=" + chapter["id"]),
    ]:
        assert [g["id"] for g in state["goals"]] == [goals["决定"]]
    assert (await book.get("/chapters/" + chapter["id"]))["paragraphs"] == chapter["paragraphs"]
    history = await book.get("/memory/history")
    assert [c["action"] for c in history["active"]] == ["edit", "dismiss"]
    assert history["active"][-1]["dependencies"] == [
        {"chapter_id": chapter["id"], "version": chapter["version"]}
    ]
    # A new chapter with the same words and a re-extraction after an edit are distinct.
    await book.append(chapter["paragraphs"][0]["text"])
    await book.work()
    await book.work("memory.extract")
    current = await book.get("/memory")
    assert len(current["goals"]) == 3 and key not in {g["id"] for g in current["goals"]}
    revised = await book.save(chapter, "景秋决定等船。寒潮来了。")
    await book.work()
    await book.work("memory.extract")
    history = await book.get("/memory/history")
    assert not history["active"] and {c["action"] for c in history["inactive"]} == {
        "edit",
        "dismiss",
    }
    for state in await panel_states(book, revised):
        [replacement] = [
            g for g in state["goals"] if g["chapter_id"] == chapter["id"] and g["title"] == "等船"
        ]
        assert replacement["id"] != key and replacement["summary"] == "可能想写等待"
    assert (await book.post("correct", kind="goals", action="dismiss", id=key)).status_code == 404


async def test_dismiss_cannot_change_author_materials_or_other_books_or_accounts(book, offline):
    chapter, goals = await inferred_goals(book, offline)
    profile = {"goal": "让等待显得漫长", "outline": "私下计划让船晚到"}
    saved = await book.client.put(
        book.path + "/profile",
        json=op(base_version=(await book.get())["profile_version"], profile=profile),
    )
    assert saved.status_code == 200
    state = await apply(
        book, "goals", "create", title="等船", summary="命运的转折", chapter_id=chapter["id"]
    )
    authored = [g for g in state["goals"] if g["kind"] != "实写推断"]
    assert len(authored) == 3
    for goal in authored:
        assert (
            await book.post("correct", kind="goals", action="dismiss", id=goal["id"])
        ).status_code == 422
    key = goals["等船"]
    assert (
        await book.post("correct", kind="goals", action="dismiss", id=key, title="替换")
    ).status_code == 422
    assert (await book.post("correct", kind="world", action="dismiss", id=key)).status_code == 422
    assert (await book.post("correct", kind="goals", action="dismiss")).status_code == 422
    other = (await book.client.post("books", json={"title": "新书"})).json()
    request = op(
        kind="goals",
        action="dismiss",
        id=key,
        base_version=other["memory_version"],
        revision=other["revision"],
    )
    assert (
        await book.client.post("books/" + other["id"] + "/memory/correct", json=request)
    ).status_code == 404
    after = await apply(book, "goals", "dismiss", id=key)
    assert [g for g in after["goals"] if g["kind"] != "实写推断"] == authored
    unchanged = (await book.get())["profile"]
    assert {field: unchanged[field] for field in profile} == profile
    prefix = await book.get("/memory?through=" + chapter["id"])
    assert [g["id"] for g in prefix["goals"]] == [goals["决定"]]
    assert profile["outline"] not in str(prefix)
    registered = await book.client.post(
        "auth/register", json={"username": "writer-" + uuid4().hex, "password": uuid4().hex}
    )
    assert registered.status_code == 200
    assert (await book.client.post(book.path + "/memory/correct", json=request)).status_code == 404
