"""Perspective is a visibility constraint at both retrieval and delivery."""

from .test_lookup import search
from .test_perspective import people


async def test_receipt_clause_has_one_subject_and_one_polarity(book, offline):
    chapter = await book.append(
        "许月听见乌啼却没听见船笛。",
        "许月收到木盒而虞笙才知道密室入口。",
        "许月看到苇草但杜青读到雪令。",
        "许月不再相信旧账本。",
        "许月从未相信讹传。",
        "许月听见浪声然而虞笙却没听见求援。",
        "许月声称看见古桥。",
    )
    await book.work()
    state = await book.get("/memory")
    roles = {p["name"]: p["id"] for p in await people(book)}
    assert "旧账本" not in roles
    assert any(k["state"] == "withdrawn" for k in state["knowledge"])
    expected = {
        "许月": {"许月听见乌啼", "许月看到苇草", "许月听见浪声"},
        "虞笙": {"虞笙才知道密室入口"},
        "杜青": {"杜青读到雪令"},
    }
    for name, clauses in expected.items():
        result = await search(book, "当时获知什么", person_id=roles[name])
        assert {r["summary"] for r in result["results"]} == clauses
        for r in result["results"]:
            [e] = r["evidence"]
            para = next(p for p in chapter["paragraphs"] if p["id"] == e["paragraph_id"])
            assert not e["context"] and para["text"][e["start"] : e["end"]] == e["quote"]
    reply = await book.post(
        "ask", question="他当时了解什么", person_id=roles["许月"], allow_model=True
    )
    assert reply.status_code == 202
    offline.response = {
        "answer": "听到乌啼。",
        "evidence": [{"ref": "p1", "quote": "许月听见乌啼"}],
        "counter": [],
        "gaps": [],
    }
    await book.work("memory.ask")
    assert {s["text"] for s in offline.inputs[0]["sources"]} == expected["许月"]
    await book.save(chapter, "许月看见冰雪。")
    poll = await book.client.get(book.path + "/memory/ask/" + reply.json()["job_id"])
    assert poll.status_code == 409 and poll.json()["results"] == []


async def test_ambiguous_alias_does_not_pool_across_people_or_extend_backwards(book, offline):
    first = await book.append("沈柔别名画师。", "画师看见松针。")
    await book.work()
    initial = await people(book, through=first["id"])
    await book.append("东野又名画师。", "画师看见芦花。", "东野听见江声。")
    await book.work()
    shared = next(p for p in await people(book) if p["name"] == "画师")
    assert shared["ambiguous"] and {p["name"] for p in shared["candidates"]} == {"沈柔", "东野"}
    state = await book.get("/memory")
    item = next(p for p in state["people"] if p["id"] == shared["id"])
    assert item["candidates"] == shared["candidates"]
    assert (await people(book, through=first["id"])) == initial
    visible = await search(book, "看见什么", through=first["id"], person_id=initial[0]["id"])
    assert [r["summary"] for r in visible["results"]] == ["画师看见松针"]
    unknown = await search(book, "看见什么", person_id=shared["id"])
    assert not unknown["results"] and any("身份" in gap for gap in unknown["gaps"])
    request = await book.post("ask", question="看见什么", person_id=shared["id"], allow_model=True)
    assert request.status_code == 409 and not offline.inputs
    assert (await search(book, "画师"))["total"] == 4
    clear = next(p for p in await people(book) if p["name"] == "东野")
    own = await search(book, "听到什么", person_id=clear["id"])
    assert [r["summary"] for r in own["results"]] == ["东野听见江声"]


async def test_old_broad_and_model_knowledge_quotes_get_the_same_guard(book, offline):
    from uuid import uuid4

    from app.memory.local import local_batch
    from app.memory.store import publish

    text = "初原听到林涛却没听见危险信号"
    chapter = await book.append(text + "。")
    batch = local_batch(chapter, uuid4())
    legacy = next(r for r in batch.records if r["kind"] == "knowledge")
    legacy["evidence"][0].update(quote=text, end=len(text))
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [batch])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    offline.response["observations"] = [
        {
            "kind": "knowledge",
            "name": "消息",
            "summary": "听见信号。",
            "subject": "初原",
            "channel": "听到",
            "state": "heard",
            "modality": "fact",
            "evidence": [{"ref": "p1", "quote": text}],
        }
    ]
    await book.work("memory.extract")
    role = next(p for p in await people(book) if p["name"] == "初原")
    result = await search(book, "听见什么", person_id=role["id"])
    assert [r["summary"] for r in result["results"]] == ["初原听到林涛"]
