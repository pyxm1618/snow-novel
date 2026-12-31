"""A later correction is evidence only when the checker actually received it."""

from dataclasses import replace

import pytest
from test_adjudication import route_for
from test_boundaries import add_chapter
from test_dated_counterevidence import commercial_check, install
from test_reading import book, request
from test_revisions import edit, trigger
from test_worker import begin

from app.editorial.assessment import Fact
from app.editorial.premises import named_denial
from app.editorial.reading import Locator, assemble, citation
from benchmarks.review.trace import check_original

ACTION = "第五日早晨，林舟收到军令。"
DENIAL = "上一章写的林舟收到军令是假的。"


def inject(provider, anchor, *, channel="objective", predicate="收到"):
    install(
        provider,
        anchor,
        positive=True,
        time="第五日早晨",
        channel=channel,
        judgment=anchor["quote"] if predicate != "收到" else ACTION,
    )
    original = provider.answer

    def answer(name, payload, system):
        if name == "ProbeList":
            return {"queries": [{"terms": ["林舟", "军令"], "question": "核对军令送达记录"}]}
        reply = original(name, payload, system)
        if name == "Draft" and reply["candidates"] and "商业网文编辑。" in system:
            reply["candidates"][0]["premises"][0].update(predicate=predicate, object="军令")
        return reply

    provider.answer = answer


@pytest.mark.parametrize("correction", [DENIAL, f"上一章写的“{ACTION}”是假的。"])
async def test_denial_attaches_to_actual_edition_and_survives_challenge(
    manuscript, provider, correction
):
    m = await edit(manuscript, "风停了。" + ACTION)
    other = await add_chapter(m, "🦉天黑了。" + correction)
    anchor = {"ref": "p1", "quote": "收到军令"}
    inject(provider, anchor)
    first = await begin(m, context="book")
    check = commercial_check(provider)
    assert correction in check["sources"][0]["text"]
    literary, held = first["findings"]
    check_original(held, check["candidates"][0])
    assert first["status"] == "partial" and held["status"] == "pending"
    assert "更正" in held["reason"]
    assert first["first_screen"] == [literary["id"]]
    assert [item["id"] for item in first["front"]] == [literary["id"]]
    assert [grade["score"] for grade in first["assessments"]] == [7, None]
    assert all(held["id"] not in grade["finding_ids"] for grade in first["assessments"])
    assert all(
        held["id"] not in str(p) for n, p, _ in provider.calls if n in {"Grading", "Selection"}
    )
    (counter,) = held["counter"]
    para = other[2]["paragraphs"][0]
    assert counter["chapter_id"] == other[2]["id"] and counter["version"] == other[2]["version"]
    assert counter["paragraph_id"] == para["id"]
    assert para["text"][counter["start"] : counter["end"]] == correction == counter["quote"]
    original = provider.answer

    def uphold(name, payload, system):
        result = original(name, payload, system)
        if name == "Ruling":
            result.update(evidence=[anchor], decision="uphold", reason="保留待核状态。")
        return result

    provider.answer = uphold
    child = await trigger(m, first, kind="challenge", target_id=held["id"], message="请再核对。")
    assert child["verdict"]["decision"] == "uphold"
    assert child["findings"] == first["findings"]
    history = (await m[0].get(route_for(m, first) + "/history")).raise_for_status().json()
    assert len(history) == 2 and history[0]["findings"] == first["findings"]
    assert history[1]["assessments"] == first["assessments"]


@pytest.mark.parametrize(
    "later,context,changes",
    [
        (DENIAL, "prefix", {}),
        (DENIAL, "target", {}),
        (DENIAL, "book", {"channel": "belief"}),
        (DENIAL, "book", {"predicate": "寄出"}),
        ("上一章写的陆青收到军令是假的。", "book", {}),
        ("上一章写的林舟读到军令是假的。", "book", {}),
        ("上一章写的林舟收到密信是假的。", "book", {}),
        ("上一章写的第五日黄昏林舟收到军令是假的。", "book", {}),
        ("上一章写的林舟收到军令并非假话。", "book", {}),
        ("小贩喊道：“" + DENIAL + "”", "book", {}),
        (DENIAL + "上一句是假的。", "book", {}),
    ],
)
async def test_unseen_or_distinct_claims_are_left_alone(
    manuscript, provider, later, context, changes
):
    line = ACTION.replace("收到", changes.get("predicate", "收到"))
    m = await edit(manuscript, line)
    await add_chapter(m, later)
    inject(provider, {"ref": "p1", "quote": line}, **changes)
    report = await begin(m, context=context)
    if context == "book":
        assert later in str(commercial_check(provider)["sources"])
        # The editorial queue fixture deliberately leaves both memory jobs pending.
        assert report["status"] == "partial" and report["gaps"] == ["待整理 2 章，现稿原句仍可查。"]
    else:
        assert later not in str(provider.calls)
        assert report["status"] == "complete"
    assert len(report["front"]) == 2 and all(f["status"] == "verified" for f in report["findings"])
    assert [grade["score"] for grade in report["assessments"]] == [7, 7]
    assert all(not item["counter"] for item in report["findings"])


@pytest.mark.parametrize(
    "case,expected",
    [
        ("joined", True),
        ("present", True),
        ("clipped", False),
        ("gap", False),
        ("wrong_version", False),
        ("multiple", False),
        ("not_adjacent", False),
        ("numbered", True),
        ("duplicate_number", False),
        ("other_chapter", False),
        ("dialogue", False),
        ("plan", False),
    ],
)
def test_denial_requires_traceable_order_unique_source_and_complete_statement(case, expected):
    original = "林舟收到军令。" if case == "present" else ACTION
    first = [original]
    last = [DENIAL]
    if case == "multiple":
        first.append("第六日早晨，林舟收到军令。")
    if case == "dialogue":
        last = ["他说：“我在场。", DENIAL, "这是真的。”"]
    if case == "plan":
        last = ["大纲计划如下：", DENIAL]
    if case in {"numbered", "duplicate_number", "other_chapter"}:
        last = [DENIAL.replace("上一章", "第八章" if case == "other_chapter" else "第七章")]
    catalog = book([first, ["路上静悄悄。"], last])
    if case not in {"not_adjacent", "numbered", "duplicate_number", "other_chapter"}:
        catalog["chapters"].pop(1)
    catalog["chapters"][0]["title"] = "第七章 风起"
    if case == "duplicate_number":
        catalog["chapters"][1]["title"] = "第七章 风止"
    scope = assemble(request(catalog, context="book"), catalog, catalog["chapters"], {})
    rows = scope.context.copy()
    fact = Fact(
        subject="林舟",
        predicate="收到",
        object="军令",
        source=0,
        channel="objective",
        time="此刻" if case == "present" else "第五日早晨",
        positive=True,
    )
    source = citation(Locator(ref="p1", quote=original), rows)
    if case in {"joined", "gap", "clipped"}:
        tail = rows.pop()
        rows.append(tail.trim(0, 5))
        if case != "clipped":
            rows.append(tail.trim(5 if case == "joined" else 6, tail.end))
    if case == "wrong_version":
        rows[0] = replace(rows[0], version=1)
    if case == "not_adjacent":
        rows.pop(1)
    assert (named_denial(fact, source, rows) is not None) == expected
    assert all(set(row.visible()) == {"ref", "start", "sep", "text"} for row in rows)
