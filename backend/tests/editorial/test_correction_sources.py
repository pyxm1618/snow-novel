"""A verified correction may say more than the disputed original claim."""

import pytest
from test_adjudication import route_for
from test_revisions import edit, trigger
from test_worker import begin, command, run_queue

from tests.memory import conftest as memory

book = memory.book
offline = memory.offline
CASES = ["matched", "shared", "new", "mixed", "author", "retrieved", "unbound", "counter"]


@pytest.fixture
async def manuscript(book):
    return book.client, book.path, await book.append("站台。")


def premise(subject, predicate, obj, source, positive=True):
    return {
        "subject": subject,
        "predicate": predicate,
        "object": obj,
        "time": "昨夜",
        "channel": "objective",
        "positive": positive,
        "source": source,
    }


def station_lines(source):
    lines = [
        "检票员说，昨夜旅客没登上列车。",
        "录像拍到旅客昨夜登上了列车。",
        "清洁工昨夜擦亮了站牌。",
        "站台逐渐空了。",
        "夜巡员说，站长昨夜锁了门。",
    ]
    if source == "shared":
        lines[1] += lines[2]
    return lines


def station_review(provider, lines, source, *, selected):
    valid = source in {"matched", "shared"}
    denial, recording, sign, _, door = [
        {"ref": f"p{n}", "quote": line} for n, line in enumerate(lines, 1)
    ]
    boarding = premise("旅客", "登上", "列车", 0, False)
    locked = premise("站长", "锁", "门", 1)
    cleaned = premise("清洁工", "擦亮", "站牌", 1 if source == "shared" else 0)
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "ProbeList":
            reply["queries"] = (
                [{"terms": ["站牌"], "question": "查找站台的记录"}] if source == "retrieved" else []
            )
            if selected and "objection" not in payload:
                reply["queries"] = [{"terms": ["锁了门"], "question": "谁锁的门？"}]
        if name == "Draft":
            reply["candidates"][0].update(
                evidence=[denial, door],
                premises=[locked, boarding],
                judgment="站长锁门，旅客没有上车。",
            )
        if name == "Ruling":
            cited = [recording] if valid else [sign]
            if source == "mixed":
                cited = [recording, sign]
            reply.update(basis="new_text", evidence=cited, reason="录像证实旅客已上车。")
            corrected = {**boarding, "positive": True, "source": 1}
            reply["replacement"].update(
                evidence=[sign, recording],
                premises=[corrected, cleaned],
                judgment="录像证实旅客已上车，当晚清洁工擦亮了站牌。",
            )
            if source == "unbound":
                reply["replacement"]["premises"] = [corrected]
            if source == "counter":
                reply["replacement"].update(
                    evidence=[recording], premises=[{**corrected, "source": 0}], counter=[sign]
                )
            if selected:
                # The original selection is required for scope, never a source
                # of the replacement's positive boarding premise.
                reply["replacement"]["evidence"].append(denial)
        if name == "Checks":
            for check, candidate in zip(reply["checks"], payload["candidates"], strict=True):
                check["premises"] = [True] * len(candidate["premises"])
        if name == "Grounding":
            # The semantic verifier confidently attributes every quote to boarding.
            for link in reply["links"]:
                link.update(fact=1, relation="opposes", changes_premise=True)
        return reply

    provider.answer = answer


@pytest.mark.parametrize("source", CASES)
async def test_old_reports_are_not_objective_witnesses(manuscript, provider, source):
    lines = station_lines(source)
    m = await edit(manuscript, *lines)
    station_review(provider, lines, source, selected=False)
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    (check,) = [p for name, p, _ in provider.calls if name == "Checks"]
    assert [s["text"] for s in check["core"]] == lines
    (finding,) = first["findings"]
    assert first["status"] == "partial" and finding["status"] == "pending"
    assert not first["first_screen"] and first["assessments"][0]["score"] is None
    assert [s["quote"] for s in finding["evidence"]] == [lines[0], lines[4]]
    assert "缺少" in finding["reason"]
    assert "checked_support" not in finding
    assert not any(name == "Grading" for name, _, _ in provider.calls)


@pytest.fixture
async def indexed_station(manuscript, book, offline, source):
    # A book-context selection needs complete coverage to exercise a scored
    # appeal. Prepare that coverage independently of the editorial HTTP trace.
    lines = station_lines(source)
    lines[0] = "昨夜旅客没登上列车。"
    lines[1] = "更正：" + lines[1]
    lines[4] = "站长昨夜锁了门。"
    m = await edit(manuscript, *lines)
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    offline.response.update(
        summary="站长锁了门。",
        observations=[
            {
                "kind": "person",
                "name": "站长",
                "state": "appearance",
                "summary": "负责锁门",
                "evidence": [{"ref": "p5", "quote": lines[4]}],
            }
        ],
    )
    await book.work("memory.extract")
    assert (await book.get("/memory"))["progress"]["model_done"] == 1
    return m, lines


@pytest.mark.parametrize("source", CASES)
async def test_only_the_matching_premise_can_supply_a_correction_citation(
    indexed_station, provider, source
):
    m, lines = indexed_station
    valid = source in {"matched", "shared"}
    station_review(provider, lines, source, selected=True)
    client, path, chapter = m
    start = {"paragraph_id": chapter["paragraphs"][0]["id"], "offset": 0}
    submitted = await client.post(
        path + "/reviews",
        json=command(
            scope="selection",
            mode="focused",
            context="book",
            criteria=["叙述距离"],
            chapter_id=chapter["id"],
            version=chapter["version"],
            start=start,
            end={**start, "offset": len(lines[0])},
        ),
    )
    state = submitted.raise_for_status().json()
    assert state["status"] == "queued"
    first = await run_queue(client, path, state)
    assert all("录像拍到" not in str(payload) for _, payload, _ in provider.calls)
    (check,) = [p for name, p, _ in provider.calls if name == "Checks"]
    assert [s["text"] for s in check["core"]] == [lines[0]]
    assert any(s["text"] == lines[4] for s in check["sources"])
    recording = {"ref": "p2", "quote": lines[1]}
    assert first["status"] == "complete" and first["assessments"][0]["score"] == 7
    provider.calls.clear()
    provider.ruling = "modify"
    chapter = m[2]
    index = 2 if valid or source == "author" else 1
    supplied = {
        "chapter_id": chapter["id"],
        "version": chapter["version"],
        "paragraph_id": chapter["paragraphs"][index]["id"],
        "start": 0,
        "end": len(lines[index]),
        "quote": lines[index],
    }
    child = await trigger(
        m,
        first,
        kind="evidence",
        target_id=first["first_screen"][0],
        message="请再核对登车情况。",
        evidence=[] if source == "retrieved" else [supplied],
    )
    parent = (await m[0].get(route_for(m, first))).json()
    assert any(name == "Checks" for name, _, _ in provider.calls), child["error"]
    (correction,) = [p for name, p, _ in provider.calls if name == "Checks"]
    assert lines[1].startswith("更正：录像拍到旅客昨夜登上了列车。")
    assert any(s["ref"] == "p2" and s["text"] == lines[1] for s in correction["sources"])
    if source == "retrieved":
        ruling = next(p for name, p, _ in provider.calls if name == "Ruling")
        assert any(s["ref"] == "p3" for s in ruling["core"] + ruling["sources"])
    if valid:
        assert child["status"] == "complete" and parent["report_revision"] == 2, child["error"]
        grounding = next(p for name, p, _ in provider.calls if name == "Grounding")
        claim = grounding["claims"][first["first_screen"][0]]
        assert [e["quote"] for e in claim["correction"]] == [recording["quote"]]
        assert claim["anchor_facts"][-1] == [1]
        assert parent["assessments"][0]["score"] == 6
        assert parent["verdict"]["evidence"][0]["quote"] == recording["quote"]
    else:
        assert child["status"] == "failed" and "未关联所问命题" in child["error"]
        assert parent["report_revision"] == 1 and parent["findings"] == first["findings"]
        assert parent["assessments"] == first["assessments"]
        assert not any(name == "Regrade" for name, _, _ in provider.calls)


async def test_a_reading_effect_without_factual_premises_can_still_be_revised(manuscript, provider):
    first_line = "远处一声汽笛。"
    last_line = "近处一声叹息。"
    m = await edit(manuscript, first_line, last_line)
    distant = {"ref": "p1", "quote": first_line}
    near = {"ref": "p2", "quote": last_line}
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft":
            reply["candidates"][0].update(
                evidence=[distant], premises=[], judgment="听觉距离显得疏远。"
            )
        if name == "Checks":
            reply["checks"][0]["premises"] = []
        if name == "Ruling":
            reply.update(evidence=[near], basis="new_text", reason="第二声把距离拉近了。")
            reply["replacement"].update(
                evidence=[distant, near], premises=[], judgment="两声对照让距离由远及近。"
            )
        return reply

    provider.answer = answer
    first = await begin(m, mode="focused", criteria=["叙述距离"])
    provider.ruling = "modify"
    child = await trigger(
        m, first, kind="challenge", target_id=first["first_screen"][0], message="再看后一句。"
    )
    parent = (await m[0].get(route_for(m, first))).json()
    assert child["status"] == "complete" and parent["report_revision"] == 2, child["error"]
    assert parent["verdict"]["evidence"][0]["quote"] == last_line
    assert parent["assessments"][0]["score"] == 6
