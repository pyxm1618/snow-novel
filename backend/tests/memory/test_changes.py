from uuid import uuid4

from .conftest import op


def quote(edition, n=0):
    para = edition["paragraphs"][n]
    return {
        "chapter_id": edition["id"],
        "version": edition["version"],
        "paragraph_id": para["id"],
        "start": 0,
        "end": len(para["text"]),
        "quote": para["text"],
    }


async def apply(book, kind, action, **fields):
    response = await book.post("correct", kind=kind, action=action, **fields)
    assert response.status_code == 200, response.text
    return await book.get("/memory")


async def test_merge_restore_and_cutoff(book):
    first = await book.append("赵策私下信任江桥。", "江桥看见一匹马。")
    await book.append("江桥本名陆吟。", "陆吟当众提防赵策。")
    await book.work()
    prefix = await book.get("/memory?through=" + first["id"])
    people = {p["name"]: p["id"] for p in prefix["people"]}
    assert set(people) == {"赵策", "江桥"}
    current = await book.get("/memory")
    full = {p["name"]: p for p in current["people"]}
    assert full["陆吟"]["aliases"] == ["江桥"]
    assert current["relations"][0]["source"] == people["赵策"]
    assert current["relations"][0]["target"] == full["陆吟"]["id"]
    current = await apply(book, "person", "split", id=full["陆吟"]["id"], ids=[people["江桥"]])
    assert current["relations"][0]["target"] == people["江桥"]
    assert current["knowledge"][0]["person_id"] == people["江桥"]
    current = await apply(book, "person", "merge", id=people["江桥"], ids=[full["陆吟"]["id"]])
    assert len(current["people"]) == 2
    assert {edge["visibility"] for edge in current["relations"]} == {"私下", "当众"}
    assert current["relations"][1]["source"] == people["江桥"]
    current = await apply(
        book, "person", "edit", id=people["江桥"], aliases=["隐藏信息"], name="江桥"
    )
    assert "隐藏信息" not in str(await book.get("/memory?through=" + first["id"]))
    assert (
        await book.post(
            "correct", kind="person", action="split", id=people["江桥"], ids=[str(uuid4())]
        )
    ).status_code == 422


async def test_hook_versions_and_idempotency(book):
    first = await book.append("灯亮了。", "门开了。")
    await book.work()
    original = quote(first)
    patch = op(kind="hook", action="create", title="门前", summary="等候", evidence=[original])
    assert (await book.post("correct", **patch)).status_code == 200
    retry = await book.post("correct", base_version=1, **patch)
    assert retry.status_code == 200
    assert (await book.post("correct", **patch)).status_code == 409
    hook = (await book.get("/memory"))["hooks"][0]
    assert hook["state"] == "planted"
    key = hook["id"]
    for action, reminder in [("open", "open"), ("restore", "normal"), ("defer", "defer")]:
        result = await apply(book, "hook", action, id=key)
        assert result["hooks"][0]["reminder"] == reminder
    for action in ["partial", "paid"]:
        result = await apply(book, "hook", action, id=key, evidence=[quote(first, 1)])
        assert result["hooks"][0]["state"] == action
        assert len(result["hooks"][0]["evidence"]) == 2
    await book.save(first, "她谎称灯亮了。")
    assert not (await book.get("/memory"))["hooks"]
    assert (await book.get("/memory/history"))["inactive"][0]["fields"]["evidence"][0][
        "quote"
    ] == "灯亮了。"
    assert (
        await book.post("correct", kind="hook", action="create", title="错版", evidence=[original])
    ).status_code == 409


async def test_author_objects_and_thread_lifecycle(book):
    chapter = await book.append("一座城。", "两座城。")
    await book.work()
    for kind, name in [("person", "小甲"), ("person", "小乙")]:
        result = await apply(book, kind, "create", name=name)
    a, b = result["people"]
    result = await apply(
        book,
        "relation",
        "create",
        source=a["id"],
        target=b["id"],
        label="照顾",
        evidence=[quote(chapter)],
    )
    assert result["relations"][0]["start_chapter_id"] == chapter["id"]
    for title in ("北上", "南下"):
        result = await apply(book, "thread", "create", title=title)
    north, south = result["threads"]
    for i, line in enumerate((north, south)):
        result = await apply(
            book,
            "thread_event",
            "create",
            thread_id=line["id"],
            title="启程",
            event_kind="action",
            evidence=[quote(chapter, i)],
        )
    merged = await apply(book, "thread", "merge", id=north["id"], ids=[south["id"]], title="出发")
    assert len(merged["threads"]) == 1
    moved = merged["threads"][0]["events"][1]
    split = await apply(
        book, "thread", "split", id=north["id"], event_ids=[moved["id"]], title="归来"
    )
    assert len(split["threads"]) == 2
    edited = await apply(
        book,
        "thread_event",
        "edit",
        id=moved["id"],
        thread_id=north["id"],
        event_kind="cross",
        summary="交错而过",
    )
    assert edited["threads"][0]["events"][1]["kind"] == "cross"
    assert (
        await book.post(
            "correct",
            kind="world",
            action="create",
            title="物品",
            evidence=[dict(quote(chapter), quote="虚构了。")],
        )
    ).status_code == 422


async def test_plan_pause_does_not_hide_stalled_counterpart(book):
    await book.append("余程发誓夺回水源。", "余程想要重修渡口。")
    await book.append("又提起夺回水源。", "又提起重修渡口。")
    await book.append("再次提起夺回水源。", "再次提起重修渡口。")
    saved = await book.client.put(
        book.path + "/profile",
        json=op(
            base_version=0, profile={"outline": "重修渡口本卷先暂停。", "goal": "保留等待的感受"}
        ),
    )
    assert saved.status_code == 200
    await book.work()
    state = await book.get("/memory")
    threads = {x["title"]: x for x in state["threads"]}
    alerts = {x["scope_id"]: x for x in state["alerts"] if x.get("scope_id")}
    assert alerts[threads["重修渡口"]["id"]]["kind"] == "plan"
    stall = alerts[threads["夺回水源"]["id"]]
    assert stall["kind"] == "doubt" and len(stall["evidence"]) == 3
    fixed = await apply(book, "thread", "edit", id=threads["夺回水源"]["id"], category="主线")
    assert next(x for x in fixed["threads"] if x["title"] == "夺回水源")["kind"] == "主线"


async def test_world_state_provenance_and_retries(book):
    await book.append("第一天，唯一的青铜鼎摔碎了。")
    await book.work()
    memory = await book.get("/memory")
    original = next(item for item in memory["world"] if item["state"] == "destroyed")
    key = original["id"]
    patch = op(
        kind="world",
        action="edit",
        id=key,
        state="destroyed",
        summary="仅校正说明",
        keep_state=True,
        base_version=memory["memory_version"],
    )
    for invalid in ({"state": "restored"}, {"state": None}, {"keep_state": 1}):
        assert (await book.post("correct", **(patch | invalid))).status_code == 422
    assert (
        await book.post("correct", kind="world", action="create", title="鼎", keep_state=True)
    ).status_code == 422
    for _ in range(2):
        assert (await book.post("correct", **patch)).status_code == 200
    assert (await book.post("correct", **(patch | {"keep_state": False}))).status_code == 409
    assert len((await book.get("/memory/history"))["active"]) == 1

    async def read():
        view = await book.get("/memory")
        return next(item for item in view["world"] if item["id"] == key)

    assert await read() == dict(
        original, summary="仅校正说明", system_state=True, author_corrected=True
    )
    # A legacy patch supplying even the identical code is ambiguous.
    await apply(book, "world", "edit", id=key, state="destroyed")
    assert not (await read())["system_state"]
    await apply(book, "world", "edit", id=key, state="destroyed", keep_state=True, summary="再改")
    current = await read()
    assert not current["system_state"]
    assert current["state"] == "destroyed"


def test_legacy_patch_receipt_excludes_new_default():
    from app.memory.contracts import Patch

    patch = Patch(
        kind="world", action="edit", id=uuid4(), operation_id=uuid4(), revision=1, base_version=1
    )
    assert "keep_state" not in patch.model_dump(mode="json")
