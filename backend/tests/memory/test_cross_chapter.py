"""Cross-chapter corrections belong to one visible assertion and two exact editions."""

from uuid import uuid4

import pytest
from sqlalchemy import event, select

from app.memory.boundaries import visible_pairs
from app.memory.editorial import sources
from app.memory.local import local_batch
from app.memory.models import Observation
from app.memory.store import publish, window

from .conftest import op
from .test_attribution import agency, setup_cross_volume
from .test_comparisons import volume
from .test_lookup import search
from .test_panels import suffix
from .test_r2_panels import panel_states
from .test_r3_world import object_events


def verify(record, original, correction, quote):
    assert record["modality"] == "negated"
    for witness, chapter in zip(
        [record["evidence"][0], *record["counter"]], [original, correction], strict=True
    ):
        assert (witness["chapter_id"], witness["version"]) == (chapter["id"], chapter["version"])
        [para] = [p for p in chapter["paragraphs"] if p["id"] == witness["paragraph_id"]]
        assert para["text"][witness["start"] : witness["end"]] == witness["quote"]
    assert record["counter"][0]["quote"] == quote


@pytest.mark.parametrize(
    "denial",
    [
        "上一句是假的。",
        "上面那句话是我故意写错的。",
        "前一句与事实不符。",
        "上一章提到的那只杯子安然无恙，纯属虚构。",
        "前章所说的第六天白瓷杯完好无损是假的。",
        "前章所说的“白瓷杯完好无损”是假的。",
    ],
)
async def test_conflict_replaced_by_a_located_correction_only_after_reading_it(book, denial):
    await book.append("第一天，唯一的白瓷杯摔碎了。")
    first = await book.append("风停了。第六天，唯一的白瓷杯完好无损。　", "", "　")
    quote = "　" + denial
    last = await book.append("", "\u200b", quote + "门外密信到了。")
    await book.work()
    for chapter in (first, last):
        for state in await panel_states(book, chapter):
            [item] = object_events(state, first["id"])
            verify(item, first, last, quote)
            assert item["state"] == "待核" and not state["alerts"]
    full = await book.get("/memory")
    for page in (2, 3):
        state = await book.get(suffix(full, page=page))
        [item] = object_events(state, first["id"])
        verify(item, first, last, quote)
    for offset in (0, 3, len(quote) - 1, len(quote)):
        path = f"/memory?through={last['id']}&paragraph_id={last['paragraphs'][2]['id']}&offset={offset}"
        state = await book.get(path)
        assert "密信" not in str(state)
        [item] = object_events(state, first["id"])
        if offset == len(quote):
            verify(item, first, last, quote)
            assert not state["alerts"]
        else:
            assert item["state"] == "intact" and not item["counter"]
            assert state["alerts"][0]["kind"] == "conflict"
    prefix = await book.get("/memory?through=" + first["id"])
    assert prefix["alerts"][0]["kind"] == "conflict" and denial not in str(prefix)
    assert not (await book.get("/memory?from=" + last["id"]))["alerts"]


@pytest.mark.parametrize(
    "reply",
    [
        "上一句并不是假的。",
        "前一句并非与事实不符。",
        "“上一句是假的。”那是台词。",
        "如果上一句是假的，谁该负责？",
        "上一句是假的？",
        "这句话是假的。",
        "上一句里的信是假的。",
        "有人声称上一句是假的。",
        "天亮了。上一句是假的。",
        "前章所说的韩旭下令筑堤是假的。",
        "前章所说的宋棠下令停船是假的。",
        "上章提到的韩旭决定停船不是假的。",
        "上章提到的第三天韩旭下令停船是假的。",
    ],
)
async def test_ambiguous_or_competing_claims_do_not_remove_a_decision(book, reply):
    chapter = await book.append("第二天，韩旭决定停船，孔越执行抛锚。")
    await book.append(reply)
    await book.work()
    view = await book.get("/memory")
    [choice] = [r for r in view["events"] if r["chapter_id"] == chapter["id"]]
    assert (choice["decider"], choice["executor"], choice["counter"]) == ("韩旭", "孔越", [])
    assert all(p["name"] not in ("前章所", "上章所", "上章") for p in view["people"])


async def test_named_denial_within_a_compound_sentence_only_targets_one_receipt(book):
    original = await book.append(
        "凌霞听见笛音。凌霞听见梆子响了，凌霞听见铜钟响了，梁羽听见铜钟响了。"
    )
    reply = "上一章写的凌霞听到了钟声，纯属捏造。"
    last = await book.append(reply)
    await book.work()
    state = await book.get("/memory")
    records = [r for r in state["knowledge"] if r["chapter_id"] == original["id"]]
    assert [r["state"] for r in records] == ["heard", "heard", "uncertain", "heard"]
    verify(records[2], original, last, reply)
    assert all(not r["counter"] for r in [records[0], records[1], records[3]])


async def test_cross_volume_choice_replays_after_an_edit_and_restore(book):
    await setup_cross_volume(book)
    decision = await book.append("宁洛决定返航，于秋执行。", volume=await volume(book, "秋水"))
    denial = "前章所说的宁洛下令返航是假的。"
    last = await book.append(denial, volume=await volume(book, "初雪"))
    await book.work()
    previous = await book.get("/memory?through=" + decision["id"])
    assert agency(previous)["counter"][0]["chapter_id"] == decision["id"]
    full, cold, warm = await panel_states(book, decision)
    assert not agency(full)["counter"]
    for state in (full, cold, warm):
        [item] = [
            r
            for r in state["events"]
            if r["kind"] == "choice" and r["chapter_id"] == decision["id"]
        ]
        verify(item, decision, last, denial)
        assert item["decider"] == "" and item["executor"] == "于秋"
        assert not any(r["counter"] for r in state["alerts"] if r["kind"] == "personality")
    original = await book.get("/memory")
    changed = await book.save(last, "上一句并不是谎话。")
    assert (await book.client.get(book.path + suffix(original))).status_code == 409
    await book.work()
    for state in await panel_states(book, decision):
        assert agency(state)["counter"][0]["chapter_id"] == decision["id"]
        assert denial not in str(state)
    response = await book.client.post(
        book.path + "/chapters/" + last["id"] + "/restore",
        json=op(base_version=changed["version"], version=last["version"]),
    )
    assert response.status_code == 200
    restored = response.json()
    assert restored["version"] > changed["version"]
    for indexed in (False, True):
        if indexed:
            await book.work()
        state = await book.get("/memory")
        [item] = [
            r
            for r in state["events"]
            if r["kind"] == "choice" and r["chapter_id"] == decision["id"]
        ]
        verify(item, decision, restored, denial)
    assert (await book.get("/memory?through=" + decision["id"]))["events"] == previous["events"]


async def test_dated_role_search_and_answer_exclude_the_retracted_channel(book, offline):
    original = await book.append("第三天，秋远听见檐铃响了。")
    denial = "前章所说的秋远听到了铃声，纯属捏造。"
    last = await book.append(denial + "另一处暗门才是入口。")
    await book.work()
    [role] = (await book.get("/memory/people"))["people"]
    early = {"person_id": role["id"], "story_order": 4, "through": original["id"]}
    full = {**early, "through": last["id"]}
    assert [r["summary"] for r in (await search(book, "檐铃", **early))["results"]] == [
        "秋远听见檐铃响了"
    ]
    assert not (await search(book, "檐铃", **full))["results"]
    failed = await book.post("ask", question="何时听到檐铃？", allow_model=True, **full)
    assert failed.status_code == 404 and not offline.inputs
    offline.response = {
        "answer": "听见檐铃。",
        "evidence": [{"ref": "p1", "quote": "檐铃"}],
        "counter": [],
        "gaps": [],
    }
    for i in range(2):
        if i:
            await book.save(last, "上一句是真的。另一处暗门已关。")
            await book.work()
        sent = await book.post("ask", question="何时听到檐铃？", allow_model=True, **early)
        assert sent.status_code == 202
        await book.work("memory.ask")
    assert len(offline.inputs) == 2 and offline.inputs[0] == offline.inputs[1]
    assert "暗门" not in str(offline.inputs) and denial not in str(offline.inputs)
    assert (await search(book, "檐铃", **full))["results"][0]["state"] == "heard"


async def test_search_and_author_question_pair_the_exact_original_and_counter(book, offline):
    await book.append(*["远山落雪。"] * 90)
    origin = await book.append("明舟听见檐铃响了。")
    correction = await book.append("上一句是假的。远处的天亮了。")
    await book.work()
    [hit] = (await search(book, "檐铃"))["results"]
    assert hit["kind"] == "后文已更正"
    assert hit["evidence"][0]["chapter_id"] == origin["id"]
    assert hit["counter"][0]["chapter_id"] == correction["id"]
    assert (await search(book, "檐铃", through=origin["id"]))["results"][0]["counter"] == []
    async with book.context() as ctx:
        items = (await sources(ctx))["items"]
    assert any(
        r["kind"] == "event"
        and [q["chapter_id"] for q in r["paragraphs"]] == [origin["id"], correction["id"]]
        for r in items
    )
    offline.response = {
        "answer": "叙述已更正。",
        "evidence": [{"ref": "p79", "quote": "檐铃"}],
        "counter": [{"ref": "p80", "quote": "上一句是假的。"}],
        "gaps": [],
    }
    sent = await book.post("ask", question="檐铃", allow_model=True)
    assert sent.status_code == 202
    await book.work("memory.ask")
    result = await book.get("/memory/ask/" + sent.json()["job_id"])
    assert [p["text"] for p in offline.inputs[0]["sources"][-2:]] == [
        "明舟听见檐铃响了。",
        "上一句是假的。",
    ]
    assert result["results"][0]["counter"][0]["chapter_id"] == correction["id"]


async def test_legacy_and_model_short_quotes_keep_current_witnesses_without_writes(book, offline):
    left = await book.append("第三天，唯一的石像完整无缺。", "  ")
    right = await book.append("上一句是假的。")
    batches = [local_batch(c, uuid4()) for c in [left, right]]
    for b in batches:
        del b.coverage["boundary"]
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, batches)
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "石像",
            "state": "intact",
            "summary": "石像完好。",
            "story_order": 3,
            "modality": "fact",
            "evidence": [{"ref": "p1", "quote": "石像完整无缺"}],
        }
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, left):
        objects = object_events(state, left["id"])
        assert {r["source"] for r in objects} == {"model", "local"}
        for item in objects:
            verify(item, left, right, "上一句是假的。")
    async with book.context() as ctx:
        records = list(
            await ctx.db.scalars(select(Observation.detail).where(Observation.kind == "object"))
        )
        assert len(records) == 2 and not any(r.get("counter") for r in records)


async def test_indexed_boundaries_need_one_query_for_a_whole_visible_window(book):
    for i in range(12):
        await book.append(f"第三天，千淮听见钟声{i}。")
        await book.append("上一句是假的。")
    await book.work()
    async with book.context() as ctx:
        view = await window(ctx)
        connection = (await ctx.db.connection()).sync_connection
        statements = []

        def capture(conn, cursor, statement, *args):
            statements.append(statement)

        event.listen(connection, "before_cursor_execute", capture)
        try:
            assert len(await visible_pairs(ctx, view)) == 12
        finally:
            event.remove(connection, "before_cursor_execute", capture)
        assert len(statements) == 1 and "edition.paragraphs" not in statements[0]


async def numbered(book, title, *lines):
    chapter = await book.append(*lines)
    return await book.save(dict(chapter, title=title), *lines)


@pytest.mark.parametrize("scope", ["前章", "第二章", "第2章"])
async def test_a_named_reference_can_find_one_event_before_an_unrelated_ending(book, scope):
    await numbered(book, "第一章 潮声", "第一天，唯一的青铜镜摔碎了。")
    original = await numbered(
        book, "第2章 长堤", "第五天，唯一的青铜镜完整无缺。", "此后水声渐远。"
    )
    through = original
    if scope != "前章":
        for title in ("第三章 舟行", "第四章 初冬", "第五章 暗道"):
            through = await numbered(book, title, "雪停了。")
    denial = scope + "所说的第五天青铜镜安然无恙，纯属捏造。"
    lead = "从头核对过手稿。"
    correction = await numbered(book, "第六章 更正", lead + denial + "另一个秘密。")
    await book.work()
    earlier = await book.get("/memory?through=" + through["id"])
    assert earlier["alerts"][0]["kind"] == "conflict" and denial not in str(earlier)
    for chapter in (original, correction):
        for state in await panel_states(book, chapter):
            [item] = object_events(state, original["id"])
            verify(item, original, correction, denial)
            assert not state["alerts"]
    for end in (len(lead), len(lead + denial) - 1, len(lead + denial)):
        visible = await book.get(
            f"/memory?through={correction['id']}&paragraph_id={correction['paragraphs'][0]['id']}&offset={end}"
        )
        assert "另一个秘密" not in str(visible)
        [item] = object_events(visible, original["id"])
        assert bool(item["counter"]) == (end == len(lead + denial))
    # Rewriting the referenced witness cannot migrate the denial to another event.
    await book.save(original, "第四天，唯一的青铜镜完整无缺。", "此后水声渐远。")
    await book.work()
    fresh = await book.get("/memory")
    assert fresh["alerts"][0]["kind"] == "conflict"
    assert not object_events(fresh, original["id"])[0]["counter"]


async def test_numbered_claim_requires_one_current_title_not_a_catalog_slot(book):
    await numbered(book, "第一章 山河", "凌瑜看见潮汐。")
    event = "高原决定撤兵，周纾执行。"
    second = await numbered(book, "第七章 晨光", event)
    third = await numbered(book, "第八章 暮色", "日落。")
    correction = await numbered(book, "第九章 新信", "第二章所说的高原下令撤兵是假的。")

    async def read():
        await book.work()
        state = await book.get("/memory")
        [row] = [r for r in state["events"] if r["chapter_id"] == second["id"]]
        return row

    assert (await read())["decider"] == "高原"
    second = await book.save(dict(second, title="第二章 晨光"), event)
    verify(await read(), second, correction, correction["paragraphs"][0]["text"])
    third = await book.save(dict(third, title="第2章 暮色"), "日落。")
    assert (await read())["decider"] == "高原"
    second = await book.save(dict(second, title="第七章 晨光"), event)
    assert (await read())["decider"] == "高原"


@pytest.mark.parametrize(
    "reply,expected",
    [
        ("第二章所说的辛夷听到鼓声是假的。", ["heard", "heard"]),
        ("第二章所说的第三天辛夷听到鼓声是假的。", ["uncertain", "heard"]),
        ("第二章所说的第五天辛夷听到鼓声是假的。", ["heard", "uncertain"]),
        ("第二章所说的第六天辛夷听到鼓声是假的。", ["heard", "heard"]),
        ("第二章所说的辛夷看到鼓声是假的。", ["heard", "heard"]),
        ("第二章所说的第三天辛夷听到琴声是假的。", ["heard", "heard"]),
        ("“第二章所说的第三天辛夷听到鼓声是假的。”", ["heard", "heard"]),
        ("据说第二章所说的第三天辛夷听到鼓声是假的。", ["heard", "heard"]),
        ("第二章所说的第三天辛夷听到鼓声并非谎言。", ["heard", "heard"]),
    ],
)
async def test_numbered_receipt_requires_the_correct_time_channel_and_source(book, reply, expected):
    original = await numbered(
        book, "第二章 初闻", "第三天，辛夷听见铜鼓响了。", "第五天，辛夷听见铜鼓响了。"
    )
    await numbered(book, "第三章 帘幕", "暮色深了。")
    last = await numbered(book, "第四章 回看", reply)
    await book.work()
    state = await book.get("/memory")
    records = [r for r in state["knowledge"] if r["chapter_id"] == original["id"]]
    assert [r["state"] for r in records] == expected
    for r in records:
        if r["state"] == "uncertain":
            verify(r, original, last, reply)
        else:
            assert not r["counter"]


async def test_numbered_denials_are_not_new_facts_and_cannot_cancel_a_misbelief(book):
    initial = await numbered(book, "第二章 初遇", "梅林误以为铜钟响了。", "林烟听见铜钟响了。")
    await numbered(book, "第三章 夜雨", "风已停。")
    await numbered(
        book, "第四章 澄清", "第二章所说的梅林听到钟声是假的。", "第二章所说的林烟听到钟声是假的。"
    )
    await book.work()
    full = await book.get("/memory")
    records = [r for r in full["knowledge"] if r["chapter_id"] == initial["id"]]
    assert [r["state"] for r in records] == ["misbelief", "uncertain"]
    assert not records[0]["counter"] and len(records[1]["counter"]) == 1
    before = await book.get("/memory?through=" + initial["id"])
    assert [r["state"] for r in before["knowledge"]] == ["misbelief", "heard"]


async def test_a_repeated_date_in_the_denial_does_not_create_a_new_receipt(book):
    original = await numbered(book, "第二章 灯火", "第三天，古河听见钟声。")
    later = await numbered(book, "第三章 夜雨", "第二章所说的第三天，古河听见钟声是假的。")
    await book.work()
    full = await book.get("/memory")
    [person] = [p for p in full["people"] if p["name"] == "古河"]
    assert all(r["state"] != "heard" for r in full["knowledge"])
    [receipt] = [r for r in full["knowledge"] if r["chapter_id"] == original["id"]]
    verify(receipt, original, later, later["paragraphs"][0]["text"])
    assert not (await search(book, "钟声", person_id=person["id"], story_order=4))["results"]


@pytest.mark.parametrize(
    "denial",
    [
        "那是戏里的台词：\n“前章所说的宋原决定撤兵是假的。”",
        "信中写道：\n前章所说的宋原决定撤兵是假的。",
        "“密报上说。\n前章所说的宋原决定撤兵是假的。\n我看不是。”",
        "前章所说的宋原决定渡江是假的。",
        "上一句是假的。",
    ],
)
async def test_an_unrelated_last_sentence_or_an_embedded_denial_cannot_erase_a_choice(book, denial):
    original = await book.append("宋原决定撤兵，卫平执行。", "天明了。")
    await book.append(*denial.splitlines())
    await book.work()
    state = await book.get("/memory")
    [choice] = [r for r in state["events"] if r["chapter_id"] == original["id"]]
    assert choice["decider"] == "宋原" and not choice["counter"]


async def test_withdrawing_one_claim_does_not_remove_a_different_real_conflict(book):
    await book.append("第一天，唯一的青玉瓶摔碎了。", "第一天，唯一的白玉瓶摔碎了。")
    original = await book.append("第三天，唯一的青玉瓶完好无损。", "第三天，唯一的白玉瓶完好无损。")
    last = await book.append("前章所说的那只瓶子安然无恙，纯属虚构。")
    await book.work()
    state = await book.get("/memory")
    assert len([r for r in state["alerts"] if r["kind"] == "conflict"]) == 2
    assert not any(r["counter"] for r in object_events(state, original["id"]))
    last = await book.save(last, "前章所说的青玉瓶安然无恙，纯属虚构。")
    await book.work()
    for state in await panel_states(book, original):
        [conflict] = [r for r in state["alerts"] if r["kind"] == "conflict"]
        assert "白玉瓶" in conflict["title"]
        green, white = object_events(state, original["id"])
        verify(green, original, last, last["paragraphs"][0]["text"])
        assert white["state"] == "intact" and not white["counter"]


async def test_old_previews_recover_later_references_and_identify_unread_ranges(book):
    original = await numbered(book, "第一章 寒川", "魏石决定回城，石蕊执行。")
    untouched = await numbered(book, "第二章 远山", "晚霞映照长河。" * 35)
    correction = await numbered(
        book, "第三章 另一种说法", "风向已经变了。", "第一章所说的魏石下令回城是假的。"
    )
    work = [local_batch(c, uuid4()) for c in [original, untouched, correction]]
    for batch in work:
        del batch.coverage["boundary"]
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, work)
    await book.work()
    for state in await panel_states(book, original):
        [record] = [r for r in state["events"] if r["chapter_id"] == original["id"]]
        verify(record, original, correction, correction["paragraphs"][1]["text"])
        assert any("第 2 章" in g and "旧索引" in g for g in state["progress"]["gaps"])
    prefix = await book.get("/memory?through=" + original["id"])
    assert not any("旧索引" in g for g in prefix["progress"]["gaps"])
    assert prefix["events"][0]["decider"] == "魏石"
    await book.save(untouched, "雨停了。" * 35)
    await book.work()
    fresh = await book.get("/memory")
    assert not any("旧索引" in g for g in fresh["progress"]["gaps"])
    [record] = [r for r in fresh["events"] if r["chapter_id"] == original["id"]]
    verify(record, original, correction, correction["paragraphs"][1]["text"])


@pytest.mark.parametrize(
    "later, denial, count",
    [
        ("铜鼓", "辛夷听到鼓声", 1),
        ("战鼓", "辛夷听到鼓声", 1),
        ("战鼓", "辛夷听到铜鼓声", 0),
        ("铜钟", "辛夷听到鼓声", 0),
        ("铜鼓", "第三天辛夷听到鼓声", 0),
        ("铜鼓", "第五天辛夷听到鼓声", 1),
    ],
)
async def test_story_filter_does_not_make_a_named_correction_unique(book, later, denial, count):
    original = await numbered(
        book, "第二章 初闻", "第三天，辛夷听见铜鼓响了。", f"第五天，辛夷听见{later}响了。"
    )
    await numbered(book, "第三章 帘幕", "暮色深了。")
    last = await numbered(book, "第四章 回看", f"第二章所说的{denial}是假的。")
    await book.work()
    [person] = (await book.get("/memory/people"))["people"]
    scope = {"person_id": person["id"], "story_order": 4}
    first = await search(book, "铜鼓", through=original["id"], **scope)
    assert first["results"][0]["evidence"][0]["paragraph_id"] == original["paragraphs"][0]["id"]
    current = await search(book, "铜鼓", through=last["id"], **scope)
    assert len(current["results"]) == count
    if count:
        assert current["results"] == first["results"]
    assert "第五天" not in str(current) and "第四章" not in str(current)


async def test_old_dated_receipts_cannot_be_disambiguated_by_hiding_the_later_day(book):
    original = await book.append("第三天，江舟听见弦声。", "第五天，江舟听见弦声。")
    denial = await book.append("前章所说的江舟听到弦声，纯属虚构。")
    work = [local_batch(chapter, uuid4()) for chapter in [original, denial]]
    for batch in work:
        del batch.coverage["boundary"]
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, work)
    await book.work()
    [person] = (await book.get("/memory/people"))["people"]
    role = await search(book, "弦声", person_id=person["id"], story_order=4)
    assert len(role["results"]) == 1
    assert role["results"][0]["evidence"][0]["paragraph_id"] == original["paragraphs"][0]["id"]
    assert "第五天" not in str(role) and "纯属" not in str(role)
