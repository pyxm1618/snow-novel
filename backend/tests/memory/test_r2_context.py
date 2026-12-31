"""A later denial, a future condition and a repeated distraction change the reading."""

from .test_attribution import agency, setup_cross_volume
from .test_comparisons import volume
from .test_line_scope import alerts, plan


async def test_retraction_requires_a_visible_reference_to_the_actual_decision(book):
    await setup_cross_volume(book)
    claim = "宁洛拍板返航，于秋照办"
    passage = await book.append(claim + "。", volume=await volume(book, "余波"))
    await book.work()
    for suffix in (
        "，全是编出来的假话。",
        "，那只是一派谎话。",
        "。这是船工故意杜撰的谎言。",
        "。前述说法已被证实纯属虚构。",
        "。这些话都是水手捏造的。",
    ):
        passage = await book.save(passage, claim + suffix)
        await book.work()
        detailed = await book.get("/memory")
        assert not agency(detailed)["counter"], suffix
        prior = await book.get(
            f"/memory?through={passage['id']}&paragraph_id={passage['paragraphs'][0]['id']}&offset={len(claim)}"
        )
        assert [e["quote"] for e in agency(prior)["counter"]] == [claim]
    passage = await book.save(passage, claim + "。", "这一切都是船工编造的。")
    await book.work()
    assert not agency(await book.get("/memory"))["counter"]
    await book.save(passage, claim + "。另一位水手撒谎说看见灯塔。")
    await book.work()
    assert len(agency(await book.get("/memory"))["counter"]) == 1


async def test_pause_negation_is_directional_and_expiry_requires_evidence(book):
    await book.append(
        "季光开始寻找孤岛。",
        "又提起寻找孤岛。",
        "再提起寻找孤岛。",
        volume=await volume(book, "潮起"),
    )
    await book.work()
    for verb in ("搁置", "暂缓", "暂停"):
        for modifier in ("不再", "取消", "结束", "不必"):
            state = await plan(book, f"第一卷寻找孤岛{modifier}{verb}。")
            [alert] = alerts(state, "寻找孤岛")
            assert alert["kind"] == "doubt" and "多次提及" in alert["title"], (modifier, verb)
    for condition in ("七日后恢复", "第一卷末恢复", "待大雪结束后重启", "尚未恢复"):
        state = await plan(book, f"本卷寻找孤岛暂停，{condition}。")
        [alert] = alerts(state, "寻找孤岛")
        assert "条件" in alert["reason"] and "恢复" not in alert["summary"]
    ordinary = await plan(book, "本卷寻找孤岛暂缓。")
    assert alerts(ordinary, "寻找孤岛")[0]["kind"] == "plan"


async def test_question_reserves_evidence_for_implicit_rules_action_and_exception(book, offline):
    pact = "夏逐同葛云约定，若渡口熄灯就立刻折返。"
    exception = "葛云提醒夏逐，涨潮时灯会自行熄灭，可以例外。"
    end = "夏逐望见岸边一片漆黑，调转船头折返。"
    await book.append(pact, exception, volume=await volume(book, "签约"))
    await book.append(
        *[f"酒客反复咏唱第{i}遍《折返曲》。" for i in range(130)], volume=await volume(book, "歌台")
    )
    last = await book.append(end, volume=await volume(book, "归去"))
    after = await book.append("夏逐得知真正原因。", volume=await volume(book, "后记"))
    assert [c["id"] for c in (await book.get())["chapters"]][-2:] == [last["id"], after["id"]]
    await book.work()
    offline.response = {
        "answer": "只能确认约定。",
        "evidence": [{"ref": "p1", "quote": "约定"}],
        "counter": [],
        "gaps": [],
    }
    queued = await book.post("ask", through=last["id"], question="最后因何折返？", allow_model=True)
    assert queued.status_code == 202

    async def inspect_request():
        assert offline.inputs[-1]["sources"][0]["text"] == pact

    offline.after = inspect_request
    await book.work("memory.ask")
    materials = [r["text"] for r in offline.inputs[-1]["sources"]]
    assert {pact, exception, end} <= set(materials)
    assert len(materials) <= 80 and "真正原因" not in str(materials)
    assert len([s for s in materials if "酒客" in s]) == 3
    result = await book.get("/memory/ask/" + queued.json()["job_id"])
    assert result["status"] == "partial" and any("未" in g for g in result["gaps"])


async def test_agreement_retrieval_spans_aliases_and_multiple_volumes_of_noise(book):
    from app.memory.contracts import Search
    from app.memory.search import lookup

    pact = "桑渔同墨岚约定，若摆出木偶就连夜乘船。"
    await book.append(
        *[f"茶铺约定第{i}桌先入席。" for i in range(57)],
        pact,
        "桑渔又名曲石。",
        *[f"饭馆约定第{i}桌先入席。" for i in range(57)],
        volume=await volume(book, "岸边"),
    )
    await book.append(
        *[f"歌童又唱到第{i}段返航小调。" for i in range(120)],
        volume=await volume(book, "客栈"),
    )
    action = "曲石看见柜上人偶，天黑便乘船返航。"
    await book.append(action, volume=await volume(book, "归港"))
    await book.work()
    async with book.context() as ctx:
        result = await lookup(ctx, Search(q="他为何返航？"), question=True)
    texts = [r["summary"] for r in result["results"]]
    assert action in texts and pact in texts
    assert len(texts) <= 80 and any("候选待核" in g for g in result["gaps"])
