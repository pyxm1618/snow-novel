"""A story-day search cannot present a corrected sentence as a second fact."""

from types import SimpleNamespace

import pytest

from app.editorial.policy import ModelBlocked, packed
from app.memory.questions import SYSTEM, package

from .conftest import op
from .test_lookup import search
from .test_perspective import people

EVENT = "第二天，周岳听见驼铃响了。"
CORRECTION = "前章所说的第二天周岳听见驼铃响了是假的。"
SCOPE = {"story_order": 3}


async def test_visible_dated_correction_survives_search_and_question(book, offline):
    original = await book.append(EVENT + "第五天，周岳听见暗语。")
    later = await book.append(CORRECTION + "此刻无人知道入口。")
    await book.work()
    [role] = await people(book, **SCOPE)
    cut = {"through": later["id"], "paragraph_id": later["paragraphs"][0]["id"]}
    for scope in ({"through": original["id"]}, {**cut, "offset": len(CORRECTION) - 3}):
        [early] = (await search(book, "驼铃", **scope, **SCOPE))["results"]
        assert early["summary"] == EVENT and not early["counter"]
        assert early["kind"] == "已知故事时点"
    for scope in ({}, {**cut, "offset": len(CORRECTION)}):
        found = await search(book, "驼铃", **scope, **SCOPE)
        [hit] = found["results"]
        assert hit["kind"] == "后文已更正" and hit["state"] == "uncertain"
        assert hit["summary"] == EVENT and hit["evidence"][0]["chapter_id"] == original["id"]
        [counter] = hit["counter"]
        assert counter["quote"] == CORRECTION and counter["chapter_id"] == later["id"]
        assert "暗语" not in str(found) and "入口" not in str(found)
    assert not (await search(book, "驼铃", story_order=2))["results"]
    scope = {**SCOPE, "person_id": role["id"]}
    assert not (await search(book, "驼铃", **scope))["results"]
    denied = await book.post("ask", question="听到什么？", allow_model=True, **scope)
    assert denied.status_code == 404 and not offline.inputs
    offline.response = {
        "answer": "后文否定了这次听闻。",
        "evidence": [{"ref": "p1", "quote": EVENT}],
        "counter": [{"ref": "p2", "quote": CORRECTION}],
        "gaps": [],
    }
    sent = await book.post("ask", question="听到什么？", allow_model=True, **SCOPE)
    assert sent.status_code == 202
    await book.work("memory.ask")
    result = await book.get("/memory/ask/" + sent.json()["job_id"])
    assert result["results"][0]["counter"][0]["chapter_id"] == later["id"]
    [payload] = offline.inputs
    assert [p["text"] for p in payload["sources"]] == [EVENT, CORRECTION]
    assert "暗语" not in str(payload) and "入口" not in str(payload)
    changed = await book.save(later, "门关了。")
    await book.work()
    assert (await search(book, "驼铃", **SCOPE))["results"] == [early]
    restored = await book.client.post(
        book.path + "/chapters/" + later["id"] + "/restore",
        json=op(base_version=changed["version"], version=later["version"]),
    )
    assert restored.status_code == 200
    await book.work()
    [again] = (await search(book, "驼铃", **SCOPE))["results"]
    assert again["counter"][0]["version"] == restored.json()["version"]


@pytest.mark.parametrize("correction", ["上一句是假的。", "前章所说的周岳听见驼铃响了是假的。"])
async def test_undated_counter_is_not_a_dated_source(book, offline, correction):
    await book.append(EVENT)
    await book.append(correction + "石阶上有金印。")
    await book.work()
    result = await search(book, "驼铃", **SCOPE)
    assert not result["results"] and any("反证日期" in gap for gap in result["gaps"])
    assert "假的" not in str(result) and "金印" not in str(result)
    assert (await search(book, "驼铃"))["results"][0]["counter"]
    refused = await book.post("ask", question="驼铃", allow_model=True, **SCOPE)
    assert refused.status_code == 404 and "反证日期" in refused.text and not offline.inputs


async def test_day_filter_does_not_resolve_ambiguous_denial(book):
    await book.append(EVENT, EVENT.replace("第二天", "第四天"))
    await book.append("前章所说的周岳听见驼铃响了是假的。")
    await book.work()
    [hit] = (await search(book, "驼铃", **SCOPE))["results"]
    assert hit["summary"] == EVENT and not hit["counter"] and "第四天" not in str(hit)


def test_budget_never_separates_a_dated_claim_and_counter():
    question = {"request": {"question": "驼铃", "person_id": None, **SCOPE}, "gaps": []}
    selection = {"priority": 0, "state": "uncertain", "start": 0}
    rows = [(selection, (0,), EVENT), (selection, (1,), CORRECTION)]
    base = len(SYSTEM.encode()) + len(packed("驼铃")) + 1200
    cost = len(packed({"text": EVENT, "state": "uncertain", "start": 0})) * 2 + 40
    rate = SimpleNamespace(input_limit=base + cost)
    with pytest.raises(ModelBlocked):
        package(question, rows, rate)
    other = dict(selection, priority=1, chapter_id="c", paragraph_id="p", version=1, state="")
    payload, _, gaps = package(question, [*rows, (other, (2,), "第一天，白鹭飞过。")], rate)
    assert [p["text"] for p in payload["sources"]] == ["第一天，白鹭飞过。"]
    assert gaps and payload["limited"]


async def test_cited_event_is_not_indexed_again_as_a_new_statement(book, offline):
    await book.append(EVENT)
    corrected = CORRECTION.replace("第二天", "第二天，")
    await book.append(corrected)
    await book.work()
    [hit] = (await search(book, "驼铃", **SCOPE))["results"]
    assert hit["summary"] == EVENT and hit["counter"][0]["quote"] == corrected
    offline.response = {
        "answer": "已更正。",
        "evidence": [{"ref": "p1", "quote": EVENT}],
        "counter": [{"ref": "p2", "quote": corrected}],
        "gaps": [],
    }
    sent = await book.post("ask", question="驼铃", allow_model=True, **SCOPE)
    assert sent.status_code == 202
    await book.work("memory.ask")
    assert [p["text"] for p in offline.inputs[0]["sources"]] == [EVENT, corrected]


async def test_missing_counter_date_does_not_cancel_other_evidence(book, offline):
    other = "第一天，周岳听见驼铃从南面传来。"
    first = await book.append(other, EVENT)
    await book.append("上一句是假的。石阶上有金印。")
    await book.work()
    assert len((await search(book, "驼铃", through=first["id"], **SCOPE))["results"]) == 2
    [hit] = (await search(book, "驼铃", **SCOPE))["results"]
    assert hit["summary"] == other
    offline.response = {
        "answer": "第一天听见。",
        "evidence": [{"ref": "p1", "quote": other}],
        "counter": [],
        "gaps": [],
    }
    sent = await book.post("ask", question="驼铃", allow_model=True, **SCOPE)
    assert sent.status_code == 202
    await book.work("memory.ask")
    assert [p["text"] for p in offline.inputs[0]["sources"]] == [other]
    result = await book.get("/memory/ask/" + sent.json()["job_id"])
    assert any("反证日期" in gap for gap in result["gaps"])
