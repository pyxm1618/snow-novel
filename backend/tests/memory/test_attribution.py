"""Rebuild cross-volume comparisons without turning a claim into a decision."""

from .test_comparisons import volume
from .test_lookup import search


def agency(state):
    return next(
        a for a in state["alerts"] if a["kind"] == "personality" and "宁洛 · " in a["title"]
    )


async def setup_cross_volume(book):
    await book.append("于秋决定卖船，宁洛执行。", volume=await volume(book, "微雨"))
    await book.append("于秋决定离港，宁洛出手。", volume=await volume(book, "春汛"))


async def test_qualified_choices_preserve_anchors_without_counting_as_fact(book):
    await setup_cross_volume(book)
    current = await book.append("宁洛定计，于秋执行。", volume=await volume(book, "秋水"))
    await book.work()
    assert [e["quote"] for e in agency(await book.get("/memory"))["counter"]] == [
        "宁洛定计，于秋执行。"
    ]
    for line in (
        "这是传言：宁洛定计，于秋执行。",
        "谣言说，宁洛决定停航，于秋照办。",
        "信使谎称：宁洛拍板，于秋出手。",
        "并非宁洛决定离开，于秋执行。",
        "实际上不是由宁洛定计，于秋执行。",
        "宁洛不曾下令，于秋出手。",
        "如果宁洛拍板，于秋出手呢？",
        "宁洛决定出海，于秋执行，这只是流言。",
        "有人否认，宁洛选择西行，于秋执行。",
        "会是宁洛定计，于秋执行吗？",
    ):
        current = await book.save(current, line)
        await book.work()
        state = await book.get("/memory")
        alert = agency(state)
        assert not alert["counter"] and "处由宁洛决断" not in alert["summary"], line
        assert len(alert["evidence"]) == 2
        row = next(
            r for r in state["events"] if r["kind"] == "choice" and r["chapter_id"] == current["id"]
        )
        assert row["modality"] != "fact" and row["reason"], line
        assert not row["decider"] and not row["executor"]
        assert row["evidence"][0]["quote"] == line
    current = await book.save(current, "宁洛决定不进山，于秋执行。")
    await book.work()
    counter = agency(await book.get("/memory"))["counter"]
    assert [e["quote"] for e in counter] == ["宁洛决定不进山，于秋执行。"]


async def test_excluded_claims_are_neither_support_nor_counterexamples(book):
    await setup_cross_volume(book)
    lines = [
        "据传，于秋决定改道，宁洛出手。",
        "原来是宁洛拍板，于秋执行。",
        "旁人假称：宁洛决定回乡，于秋执行。",
        "于秋决定返城，宁洛照办。",
    ]
    await book.append(*lines, volume=await volume(book, "晚潮"))
    await book.work()
    alert = agency(await book.get("/memory"))
    assert len(alert["evidence"]) == 3 and alert["evidence"][-1]["quote"] == lines[-1]
    assert [e["quote"] for e in alert["counter"]] == [lines[1]]
    assert "2 处不明" in alert["reason"]


async def test_knowledge_distinguishes_speaker_hearer_and_unwitnessed_clauses(book):
    await book.append(
        "凌瑜说自己看见虎符。",
        "凌瑜谎称听到号角。",
        "传闻，凌瑜读到雪令。",
        "据说凌瑜知道兵册下落。",
        "凌瑜没有看见灯塔。",
        "凌瑜并不相信纸条。",
        "有人撒谎说：凌瑜知道水井的秘密。",
        "凌瑜听说桥断了。",
        "凌瑜误以为木筏已到。",
        "凌瑜看见白帆，殊不知渔船已经换人。",
    )
    await book.work()
    state = await book.get("/memory")
    person = next(p for p in state["people"] if p["name"] == "凌瑜")
    assert {"claim", "lie", "uncertain", "missed"} <= {
        r["state"] for r in state["knowledge"] if r["person_id"] == person["id"]
    }
    result = await search(book, "知道什么", person_id=person["id"])
    assert {r["summary"]: r["state"] for r in result["results"]} == {
        "凌瑜听说桥断了": "heard",
        "凌瑜误以为木筏已到": "misbelief",
        "凌瑜看见白帆": "witnessed",
    }
    assert all(e["context"] == "" for r in result["results"] for e in r["evidence"])


async def test_model_short_quotes_cannot_drop_reporting_frame(book, offline):
    await setup_cross_volume(book)
    await book.append(
        "谣传：宁洛决定回乡，于秋执行。",
        "谎称：宁洛看见落星。",
        "宁洛拍板过桥，于秋执行。",
        "宁洛下令撤退，于秋执行。",
        volume=await volume(book, "雪停"),
    )
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "choice",
            "name": "选择",
            "decider": "宁洛",
            "executor": "于秋",
            "summary": "决定行动。",
            "modality": modality,
            "evidence": [{"ref": ref, "quote": quote}],
        }
        for ref, quote, modality in (
            ("p1", "宁洛决定回乡", "fact"),
            ("p3", "宁洛拍板过桥", "claim"),
            ("p4", "宁洛下令撤退", "fact"),
        )
    ] + [
        {
            "kind": "knowledge",
            "name": "看见",
            "subject": "宁洛",
            "channel": "看见",
            "state": "witnessed",
            "modality": "fact",
            "summary": "看见落星。",
            "evidence": [{"ref": "p2", "quote": "宁洛看见落星"}],
        }
    ]
    await book.work("memory.extract")
    state = await book.get("/memory")
    alert = agency(state)
    assert "另有 2 处由宁洛决断" in alert["summary"]
    assert len(alert["counter"]) == 2
    assert not any("回乡" in e["quote"] for e in alert["counter"])
    model = {e["evidence"][0]["quote"]: e for e in state["events"] if e["source"] == "model"}
    assert not model["宁洛决定回乡"]["decider"]
    assert not model["宁洛拍板过桥"]["decider"]
    person = next(p for p in state["people"] if p["name"] == "宁洛")
    assert not (await search(book, "落星", person_id=person["id"]))["results"]


async def test_legacy_observations_are_rechecked_without_rewriting_chapter_batches(book):
    from uuid import uuid4

    from app.memory.local import local_batch
    from app.memory.store import observations, publish, window

    await setup_cross_volume(book)
    chapter = await book.append(
        "传言：宁洛定计，于秋执行。",
        "谣传，宁洛看见破船。",
        "据传，宁洛本名苏泉。",
        volume=await volume(book, "鸣蝉"),
    )
    legacy = local_batch(chapter, uuid4())
    for item in legacy.records:
        if item["kind"] == "choice":
            item.update(state="appearance", decider="宁洛", executor="于秋")
        if item["kind"] == "knowledge":
            item.update(state="witnessed")
        if item["kind"] == "alias":
            item.update(state="explicit")
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [legacy])
    await book.work()
    state = await book.get("/memory")
    assert not agency(state)["counter"]
    person = next(p for p in state["people"] if p["name"] == "宁洛")
    assert person["aliases"] == []
    assert not (await search(book, "破船", person_id=person["id"]))["results"]
    async with book.context() as ctx:
        view = await window(ctx, first=chapter["id"])
        original = [r async for r in observations(ctx, view)]
    assert next(r for r in original if r["kind"] == "choice")["decider"] == "宁洛"
    assert next(r for r in original if r["kind"] == "knowledge")["state"] == "witnessed"
    assert next(r for r in original if r["kind"] == "alias")["state"] == "explicit"
