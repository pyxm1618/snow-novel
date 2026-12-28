"""A reporting or hypothetical frame is not lost when the receiving actor changes."""

from uuid import uuid4

from app.memory.local import local_batch
from app.memory.store import publish

from .test_lookup import search
from .test_perspective import people


async def test_split_recipients_keep_shared_conditions_and_local_negation_distinct(book, offline):
    lines = [
        "辎重官谎称：寒柏听到鸟鸣而明川才知道桥已断。",
        "听闻，寒柏看见白帆但明川得知银库失窃。",
        "假如寒柏听见锣声而明川知道藏药地，众人就危险了。",
        "众人只是猜测，寒柏读到火签而明川知道了追兵人数。",
        "并非寒柏看见夜灯而明川得知门锁失踪。",
        "倘若寒柏听见更鼓而明川听见脚步，可就糟了。",
        "寒柏没有看见星火，明川却听到风声。",
        "寒柏听见舟歌而明川才知道水位上涨。",
        "寒柏谎称自己已到。明川亲眼看见白露。",
        "寒柏没有听到鼓点而明川听见清笛。",
    ]
    chapter = await book.append(*lines)
    await book.work()
    recipients = {p["name"]: p["id"] for p in await people(book)}
    role = recipients["明川"]
    state = await book.get("/memory")
    rows = [k for k in state["knowledge"] if k["person_id"] == role]
    restricted = {p["id"] for p in chapter["paragraphs"][:6]}
    doubtful = [k for k in rows if k["evidence"][0]["paragraph_id"] in restricted]
    assert len(doubtful) == 6 and all(k["state"] == "uncertain" for k in doubtful)
    expected = {"明川却听到风声", "明川才知道水位上涨", "明川亲眼看见白露", "明川听见清笛"}
    hits = await search(book, "知道什么", person_id=role, through=chapter["id"])
    assert {h["summary"] for h in hits["results"]} == expected
    for item in hits["results"]:
        [quote] = item["evidence"]
        paragraph = next(p for p in chapter["paragraphs"] if p["id"] == quote["paragraph_id"])
        assert paragraph["text"][quote["start"] : quote["end"]] == quote["quote"]
        assert not quote["context"]
    queued = await book.post("ask", question="他知道什么", person_id=role, allow_model=True)
    assert queued.status_code == 202
    offline.response = {
        "answer": "听到了风声。",
        "evidence": [{"ref": "p1", "quote": "明川却听到风声"}],
        "counter": [],
        "gaps": [],
    }
    await book.work("memory.ask")
    assert {s["text"] for s in offline.inputs[-1]["sources"]} == expected


async def test_qualifier_before_quote_window_survives_cut_old_batches_and_short_model_quotes(
    book, offline
):
    clause = "苏鹭才知道小楼无人"
    text = "说书人假称：" + "穿过十里芦苇丛以后" * 16 + "，白泉听见渔歌而" + clause
    chapter = await book.append(text + "。", "苏鹭看见新瓦。")
    old = local_batch(chapter, uuid4())
    for item in old.records:
        if item["kind"] == "knowledge" and item["subject"] == "苏鹭":
            for field in list(item):
                if field not in {
                    "kind",
                    "name",
                    "subject",
                    "state",
                    "channel",
                    "position",
                    "evidence",
                }:
                    item.pop(field)
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    offline.response["observations"] = [
        {
            "kind": "knowledge",
            "name": "小楼",
            "subject": "苏鹭",
            "state": "knows",
            "summary": "知晓屋内无人。",
            "channel": "知道",
            "modality": "fact",
            "evidence": [{"ref": "p1", "quote": clause}],
        }
    ]
    await book.work("memory.extract")
    actor = next(p for p in await people(book) if p["name"] == "苏鹭")
    full = await search(book, "知道什么", person_id=actor["id"])
    assert [r["summary"] for r in full["results"]] == ["苏鹭看见新瓦"]
    cut = {
        "through": chapter["id"],
        "paragraph_id": chapter["paragraphs"][0]["id"],
        "offset": len(text),
    }
    assert (await search(book, "小楼", person_id=actor["id"], **cut))["results"] == []
