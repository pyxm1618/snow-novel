"""Counterevidence must survive a partial or misleading model citation."""

import pytest

from .test_perspective import people

CLAIM = "第二天，宋宁听见陶笛响了。"
CORRECTION = "前章所说的第二天宋宁听见陶笛响了是假的。"


async def ask(book, offline, evidence, counter, **scope):
    offline.response = {
        "answer": "原答内容。",
        "evidence": [{"ref": ref, "quote": quote} for ref, quote in evidence],
        "counter": [{"ref": ref, "quote": quote} for ref, quote in counter],
        "gaps": [],
    }
    sent = await book.post("ask", question="陶笛", allow_model=True, **scope)
    assert sent.status_code == 202, sent.text
    await book.work("memory.ask")
    return await book.get("/memory/ask/" + sent.json()["job_id"])


@pytest.mark.parametrize("dated", [True, False])
@pytest.mark.parametrize(
    ("evidence", "counter"),
    [
        ([("p1", "陶笛")], []),
        ([("p2", "宋宁听见陶笛")], []),
        ([("p1", "陶笛")], [("p2", "听见陶笛")]),
    ],
)
async def test_uncited_or_fragmentary_counter_replaces_unverified_answer(
    book, offline, dated, evidence, counter
):
    first = await book.append(CLAIM)
    last = await book.append(CORRECTION + "第五天，宋宁听见松涛。")
    await book.work()
    result = await ask(book, offline, evidence, counter, **({"story_order": 3} if dated else {}))
    assert result["status"] == "partial" and "原答内容" not in str(result)
    assert "更正" in result["answer"] and any("关联反证" in gap for gap in result["gaps"])
    [record] = result["results"]
    [original] = record["evidence"]
    [change] = record["counter"]
    assert original["chapter_id"] == first["id"] and "听见陶笛" in original["quote"]
    assert change["chapter_id"] == last["id"] and change["quote"] == CORRECTION
    assert "松涛" not in str(result)
    if dated:
        assert "松涛" not in str(offline.inputs)


async def test_correct_citations_unrelated_sentences_and_early_reader_are_preserved(book, offline):
    original = await book.append(CLAIM + "远处青松常在。")
    later = await book.append(CORRECTION)
    await book.work()
    for evidence, counter, scope in [
        ([("p1", "陶笛")], [("p2", CORRECTION)], {}),
        ([("p1", "青松")], [], {}),
        ([("p1", "陶笛")], [], {"through": original["id"]}),
        (
            [("p1", "陶笛")],
            [],
            {"through": later["id"], "paragraph_id": later["paragraphs"][0]["id"], "offset": 3},
        ),
    ]:
        result = await ask(book, offline, evidence, counter, **scope)
        assert result["answer"] == "原答内容。"
        if scope:
            assert CORRECTION not in str(offline.inputs[-1])
    [role] = await people(book, through=original["id"])
    result = await ask(
        book, offline, [("p1", "陶笛")], [], through=original["id"], person_id=role["id"]
    )
    assert result["answer"] == "原答内容。" and CORRECTION not in str(offline.inputs[-1])


async def test_same_chapter_correction_and_unrelated_counter(book, offline):
    await book.append(CLAIM, "上一句是假的。", "青石仍在。")
    await book.work()
    result = await ask(book, offline, [("p1", "陶笛")], [("p3", "青石")])
    assert "原答内容" not in str(result)
    assert result["results"][0]["counter"][0]["quote"] == "上一句是假的。"
