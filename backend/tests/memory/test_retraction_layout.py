"""Layout gaps do not separate a claim from its direct correction or qualification."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.memory.local import local_batch
from app.memory.models import Observation
from app.memory.store import publish

from .conftest import op
from .test_panels import suffix
from .test_r2_panels import panel_states
from .test_r3_world import object_events

EARLY = "第一天，唯一的青铜鼎摔碎了。"
LATE = "第六天，唯一的青铜鼎完好无损。"
DENIAL = "这话是假的。"


async def views(book, chapter):
    full, cold, warm = await panel_states(book, chapter)
    page = await book.get(suffix(full, page=2, size=1))
    return full, cold, warm, page


def check_counter(record, chapter, paragraph, quote, modality):
    assert (record["state"], record["modality"]) == ("待核", modality)
    [counter] = record["counter"]
    assert (counter["chapter_id"], counter["version"]) == (chapter["id"], chapter["version"])
    assert counter["paragraph_id"] == paragraph["id"]
    assert paragraph["text"][counter["start"] : counter["end"]] == counter["quote"] == quote


@pytest.mark.parametrize(
    ("lines", "quote", "modality"),
    [
        ([LATE, DENIAL], DENIAL, "negated"),
        ([LATE, "", DENIAL], DENIAL, "negated"),
        ([LATE, "　　" + DENIAL], "　　" + DENIAL, "negated"),
        ([LATE + "  \t", DENIAL], DENIAL, "negated"),
        ([LATE, "", "　 \t", "\u00a0", "", DENIAL + "风停了。"], DENIAL, "negated"),
        ([LATE + "　", "\ufeff\u200b", "\u2060", "　这只是传言。"], "　这只是传言。", "claim"),
        ([LATE, "   ", "", "那只是一种猜测。"], "那只是一种猜测。", "hypothesis"),
        ([LATE + " " * 180 + DENIAL], " " * 180 + DENIAL, "negated"),
        ([LATE + "\u200b", "　", "这番话纯属虚构。"], "这番话纯属虚构。", "negated"),
    ],
)
async def test_direct_next_claim_keeps_exact_source_through_layout(book, lines, quote, modality):
    await book.append(EARLY)
    last = await book.append(*lines)
    await book.work()
    for state in await views(book, last):
        [item] = object_events(state, last["id"])
        check_counter(item, last, last["paragraphs"][-1], quote, modality)
        assert item["evidence"][0]["quote"] == LATE
        assert not state["alerts"]


@pytest.mark.parametrize(
    "lines",
    [
        [LATE, "", "驿站已经关门。", "", DENIAL],
        [LATE + "驿站已经关门。", "　", DENIAL],
        [LATE, "", "驿站已经关门。" + DENIAL],
        [LATE, "", "天黑", "", DENIAL],
        [LATE, "", "这话并不是假的。"],
        [LATE, "", "这封信是假的。"],
        [LATE, "", "这不是传闻。"],
    ],
)
async def test_real_intervening_words_or_denied_reversal_preserve_the_claim(book, lines):
    first = await book.append(EARLY)
    last = await book.append(*lines)
    await book.work()
    for state in await views(book, last):
        [item] = object_events(state, last["id"])
        assert (item["state"], item["modality"], item["counter"]) == ("intact", "fact", [])
        [alert] = state["alerts"]
        assert alert["kind"] == "conflict"
        assert [e["chapter_id"] for e in alert["evidence"]] == [first["id"], last["id"]]


async def test_a_later_object_owns_its_correction_even_across_multiple_blanks(book):
    await book.append(EARLY)
    last = await book.append(LATE, "　", "红砂壶摔碎了。", "", "", DENIAL)
    await book.work()
    for state in await views(book, last):
        bronze, pottery = object_events(state, last["id"])
        assert bronze["modality"] == "fact" and not bronze["counter"]
        check_counter(pottery, last, last["paragraphs"][-1], DENIAL, "negated")
        assert state["alerts"][0]["kind"] == "conflict"


async def test_followup_never_crosses_a_chapter_boundary(book):
    await book.append(EARLY)
    last = await book.append(LATE, " ", "")
    await book.append("", DENIAL)
    await book.work()
    for state in await views(book, last):
        [item] = object_events(state, last["id"])
        assert item["modality"] == "fact" and not item["counter"]
        assert state["alerts"][0]["kind"] == "conflict"


async def test_short_quote_and_already_checked_legacy_observation_use_only_visible_paragraphs(
    book, offline
):
    await book.append(EARLY)
    last = await book.append(LATE + "  ", "", "　", DENIAL)
    old = local_batch(last, uuid4())
    [obj] = [r for r in old.records if r["kind"] == "object"]
    previous = {
        k: obj[k]
        for k in (
            "kind",
            "name",
            "state",
            "modality",
            "position",
            "evidence",
            "story_order",
            "sentence_prefix",
            "sentence_suffix",
        )
    }
    old.records[old.records.index(obj)] = dict(previous, retraction_checked=True)
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "青铜鼎",
            "summary": "鼎完好。",
            "modality": "fact",
            "state": "intact",
            "story_order": 6,
            "evidence": [{"ref": "p1", "quote": "青铜鼎完好无损"}],
        }
    ]
    await book.work("memory.extract")
    for state in await views(book, last):
        items = object_events(state, last["id"])
        assert {r["source"] for r in items} == {"local", "model"}
        for item in items:
            check_counter(item, last, last["paragraphs"][-1], DENIAL, "negated")
        assert not state["alerts"]
    for pos, end in [(0, len(LATE)), (1, 0), (2, 1), (3, 3), (3, len(DENIAL))]:
        para = last["paragraphs"][pos]
        prefix = await book.get(
            f"/memory?through={last['id']}&paragraph_id={para['id']}&offset={end}"
        )
        [item] = object_events(prefix, last["id"])
        if end == len(DENIAL) and pos == 3:
            check_counter(item, last, para, DENIAL, "negated")
            assert not prefix["alerts"]
        else:
            assert item["modality"] == "fact" and not item["counter"]
            assert prefix["alerts"][0]["kind"] == "conflict" and DENIAL not in str(prefix)
    async with book.context() as ctx:
        detail = await ctx.db.scalar(
            select(Observation.detail).where(
                Observation.chapter_id == UUID(last["id"]),
                Observation.kind == "object",
                Observation.source == "local",
            )
        )
    assert (
        detail["retraction_checked"] is True
        and "retracted" not in detail
        and "counter" not in detail
    )


async def test_intervening_edit_and_restore_rebuild_the_counter_for_the_current_version(book):
    await book.append(EARLY)
    original = await book.append(LATE, "", DENIAL)
    await book.work()
    first = await book.get("/memory")
    [item] = object_events(first, original["id"])
    check_counter(item, original, original["paragraphs"][-1], DENIAL, "negated")
    edited = await book.save(original, LATE, "茶铺关了。", DENIAL)
    assert (await book.client.get(book.path + suffix(first))).status_code == 409
    await book.work()
    for state in await views(book, edited):
        assert state["alerts"][0]["kind"] == "conflict"
        assert not object_events(state, edited["id"])[0]["counter"]
    response = await book.client.post(
        book.path + "/chapters/" + edited["id"] + "/restore",
        json=op(base_version=edited["version"], version=original["version"]),
    )
    assert response.status_code == 200
    restored = response.json()
    assert restored["version"] > edited["version"]
    await book.work()
    for state in await views(book, restored):
        [item] = object_events(state, restored["id"])
        check_counter(item, restored, restored["paragraphs"][-1], DENIAL, "negated")
        assert not state["alerts"]


@pytest.mark.parametrize("ending", ["！！　　", "。\t", "  ", "　" * 1100])
async def test_cropped_model_claim_uses_the_same_sentence_end_as_the_local_claim(
    book, offline, ending
):
    line = LATE.rstrip("。") + ending
    last = await book.append(line, "", DENIAL)
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "青铜鼎",
            "summary": "鼎完好。",
            "modality": "fact",
            "state": "intact",
            "story_order": 6,
            "evidence": [{"ref": "p1", "quote": "青铜鼎完好无损"}],
        }
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, last):
        items = object_events(state, last["id"])
        assert {r["source"] for r in items} == {"local", "model"}
        for item in items:
            check_counter(item, last, last["paragraphs"][-1], DENIAL, "negated")


def test_many_claims_sharing_a_long_gap_do_not_rescan_blanks_per_claim():
    class Paragraphs(list):
        blank_lookups = 0

        def __getitem__(self, index):
            if 0 < index < len(self) - 1:
                self.blank_lookups += 1
            return super().__getitem__(index)

    blank_count = 3000
    paragraphs = Paragraphs(
        {"id": str(i), "text": text}
        for i, text in enumerate(
            [
                "，".join(["银杯摔碎了"] * 45) + "。",
                *(["　"] * blank_count),
                DENIAL,
            ]
        )
    )
    chapter = {"id": str(uuid4()), "version": 1, "paragraphs": paragraphs}
    records = [r for r in local_batch(chapter, uuid4()).records if r["kind"] == "object"]
    assert len(records) == 45
    assert all(r["counter"][0]["paragraph_id"] == str(blank_count + 1) for r in records)
    assert paragraphs.blank_lookups <= blank_count


async def test_model_counter_omitting_indent_is_still_one_correction_at_its_original_offset(
    book, offline
):
    last = await book.append(LATE, " ", "　　" + DENIAL + "雨歇了。")
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "青铜鼎",
            "summary": "鼎完好。",
            "modality": "fact",
            "state": "intact",
            "story_order": 6,
            "evidence": [{"ref": "p1", "quote": "青铜鼎完好无损"}],
            "counter": [{"ref": "p3", "quote": DENIAL}],
        }
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, last):
        items = object_events(state, last["id"])
        assert {r["source"] for r in items} == {"local", "model"}
        for item in items:
            quote = DENIAL if item["source"] == "model" else "　　" + DENIAL
            check_counter(item, last, last["paragraphs"][-1], quote, "negated")
