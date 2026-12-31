from uuid import uuid4

import pytest

from app.editorial.policy import ModelBlocked, ModelFailure
from app.memory.editorial import sources
from app.platform import ExternalUncertain, Stale

from .conftest import op
from .test_changes import apply, quote


async def search(book, q, **fields):
    reply = await book.client.post(book.path + "/memory/search", json={"q": q, **fields})
    assert reply.status_code == 200, reply.text
    return reply.json()


async def test_exact_case_recall_alias_and_empty_before_processing(book):
    first = await book.append("🪶何川看见白玉。", "提起何川。", "回忆起何川。")
    result = await search(book, "何川")
    assert len(result["results"]) == 3
    assert {r["kind"] for r in result["results"]} == {"原文命中", "提及", "回忆"}
    assert result["results"][0]["evidence"][0]["start"] == 1
    assert not (await search(book, "无匹配"))["results"]
    assert (
        await book.client.post(book.path + "/memory/search", json={"q": " "})
    ).status_code == 422
    assert (await book.client.get(book.path + "/memory/search?q=hidden")).status_code == 405
    assert (await book.post("ask", question="在哪里？")).status_code == 403
    assert (await book.post("ask", question="在哪里？", allow_model=True)).status_code == 503
    await book.append("何川又名云书。", "云书听到马蹄。")
    await book.work()
    assert (await search(book, "云书"))["total"] == 5
    assert not (await search(book, "云书", through=first["id"]))["results"]
    async with book.context() as ctx:
        exported = await sources(ctx)
    person = next(i for i in exported["items"] if i["name"] == "何川" and i["kind"] == "character")
    assert "云书" in person["aliases"]
    assert sum(len(i["paragraphs"]) for i in exported["items"] if i["kind"] == "scene") == 5


async def test_no_suffix_or_author_metadata_crosses_cutoff(book, offline):
    first = await book.append("夏林看见雪。其实是白砂。", "夏林又名松鹿。")
    await book.append("松鹿已离开。")
    await book.work()
    cut = {"through": first["id"], "paragraph_id": first["paragraphs"][0]["id"], "offset": 6}
    result = await search(book, "雪", **cut)
    assert result["results"][0]["evidence"][0]["context"] == "夏林看见雪。"
    private = "此处埋线，不许暴露"
    await apply(book, "goals", "create", title="作者想法", summary=private)
    offline.response = {
        "answer": "只见雪。",
        "evidence": [{"ref": "p1", "quote": "看见雪"}],
        "counter": [],
        "gaps": [],
    }
    sent = await book.post("ask", question="夏林看见什么", allow_model=True, **cut)
    assert sent.status_code == 202, sent.text
    job = sent.json()["job_id"]
    pending = await book.client.get(book.path + "/memory/ask/" + job)
    assert pending.status_code == 202
    await book.work("memory.ask")
    complete = await book.get("/memory/ask/" + job)
    assert complete["status"] == "partial"
    assert complete["results"][0]["evidence"][0]["start"] == 2
    assert offline.inputs[0]["sources"] == [{"ref": "p1", "text": "夏林看见雪。", "start": 0}]
    assert all(x not in str(offline.inputs) for x in (private, "白砂", "松鹿", first["id"]))
    await apply(book, "events", "create", title="旁证", summary="作者标注", evidence=[quote(first)])
    stale = await book.client.get(book.path + "/memory/ask/" + job)
    assert stale.status_code == 409 and stale.json()["status"] == "stale"
    assert "只见雪" not in stale.text


async def test_knowledge_channel_filters_date_missed_and_observed_object(book, offline):
    chapter = await book.append(
        "第一天，韩雁看见青瓷瓶，屋里另有密钥。",
        "第二天，韩雁没听清撤退命令。",
        "第三天，韩雁听到归队命令。",
        "第四天，青瓷瓶已碎成两片。",
    )
    await book.work()
    current = await book.get("/memory")
    person = next(p for p in current["people"] if p["name"] == "韩雁")
    args = {"person_id": person["id"], "through": chapter["id"], "story_order": 3}
    result = await search(book, "青瓷瓶", **args)
    assert [r["summary"] for r in result["results"]] == ["韩雁看见青瓷瓶"]
    assert all(v not in str(result) for v in ["密钥", "撤退", "归队", "碎成"])
    offline.response = {
        "answer": "他见到瓷瓶。",
        "evidence": [{"ref": "p1", "quote": "韩雁看见青瓷瓶"}],
        "counter": [],
        "gaps": [],
    }
    queued = await book.post("ask", question="他看见了什么", allow_model=True, **args)
    assert queued.status_code == 202
    await book.work("memory.ask")
    assert offline.inputs[0]["sources"][0]["text"] == "韩雁看见青瓷瓶"
    assert all(v not in str(offline.inputs) for v in ["密钥", "撤退", "归队", "碎成"])
    assert (
        await book.post("ask", question="他知道吗", person_id=str(uuid4()), allow_model=True)
    ).status_code == 404


@pytest.mark.parametrize("mode", ["stale", "invalid", "blocked", "uncertain"])
async def test_ask_withdrawal_wrong_quote_or_unknown_usage(book, offline, mode):
    chapter = await book.append("季风到了。")
    await book.work()
    body = op(question="到了吗？", allow_model=True, max_tokens=1 if mode == "blocked" else 200000)
    reply = await book.post("ask", **body)
    assert reply.status_code == 202
    assert (await book.post("ask", **body)).json() == reply.json()
    offline.response = {
        "answer": "到了。",
        "evidence": [{"ref": "p1", "quote": "根本没写过"}],
        "counter": [],
        "gaps": [],
    }
    if mode == "uncertain":
        offline.response = None
    elif mode == "stale":
        await book.save(chapter, "还没到。")
    failure = {
        "stale": Stale,
        "invalid": ModelFailure,
        "blocked": ModelBlocked,
        "uncertain": ExternalUncertain,
    }[mode]
    with pytest.raises(failure):
        await book.work("memory.ask")
    poll = await book.client.get(book.path + "/memory/ask/" + reply.json()["job_id"])
    assert poll.status_code in {409, 502, 503}
    assert poll.json()["status"] == ("failed" if mode == "invalid" else mode)
    assert len(offline.inputs) == (0 if mode in {"stale", "blocked"} else 1)


async def test_prefix_identical_after_suffix_and_private_edits(book, offline):
    prefix = "白薇亲眼看见灯。"
    initial = await book.append(prefix + "实际是引诱。", "后文身份。")
    await book.work()
    offline.response = {
        "answer": "她看到了灯。",
        "evidence": [{"ref": "p1", "quote": "看见灯"}],
        "counter": [],
        "gaps": [],
    }
    args = {
        "through": initial["id"],
        "paragraph_id": initial["paragraphs"][0]["id"],
        "offset": len(prefix),
    }
    for i in range(2):
        if i:
            await book.save(initial, prefix + "另一种未揭晓的解释。", "白薇又名阿迟。")
            await book.client.put(
                book.path + "/profile",
                json=op(base_version=0, profile={"outline": "不能出现在模型的原始可见输入"}),
            )
            await book.work()
        reply = await book.post("ask", allow_model=True, question="当时看见什么", **args)
        assert reply.status_code == 202
        await book.work("memory.ask")
    assert len(offline.inputs) == 2 and offline.inputs[0] == offline.inputs[1]
    assert offline.inputs[0]["sources"][0]["text"] == prefix


async def test_story_plan_never_becomes_record_of_real_appearance(book):
    first = await book.append("提起江扬。")
    await book.client.put(
        book.path + "/profile",
        json=op(base_version=0, profile={"outline": "第一章江扬出场。", "goal": "保持神秘感"}),
    )
    await book.work()
    state = await book.get("/memory")
    assert {goal["kind"] for goal in state["goals"]} == {"作者目标", "作者计划"}
    assert any(a["kind"] == "plan" and "出场" in a["title"] for a in state["alerts"])
    restricted = await book.get("/memory?through=" + first["id"])
    assert restricted["goals"] == [] and not restricted["alerts"]
    assert "保持神秘感" not in str(restricted)
