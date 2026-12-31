"""Neither side of a directly contradicted event settles an author's question."""

import pytest

from .conftest import op
from .test_lookup import search
from .test_r2_panels import panel_states


@pytest.mark.parametrize(
    "action,object_", [("听见", "风铃"), ("收到", "手令"), ("看见", "火光"), ("读到", "家书")]
)
@pytest.mark.parametrize("reverse", [False, True])
async def test_opposite_accounts_in_visible_editions(book, offline, action, object_, reverse):
    lines = [f"第五天傍晚，方淼已{action}了{object_}。", f"方淼于第５日黄昏没有{action}{object_}。"]
    if reverse:
        lines.reverse()
    first = await book.append(lines[0])
    last = await book.append(lines[1])
    await book.work()
    initial = await book.get("/memory?through=" + first["id"])
    [initial_row] = initial["knowledge"]
    role = {"person_id": initial_row["person_id"]}
    assert not initial_row["counter"]
    before = await search(book, object_, through=first["id"], **role)
    assert before["total"] == int(not reverse and action != "收到")
    for section in await panel_states(book, first):
        rows = section["knowledge"]
        assert len(rows) == 2
        for r in rows:
            assert r["state"] == "uncertain" and "待核" in r["reason"]
            assert {r["evidence"][0]["quote"], r["counter"][0]["quote"]} == set(lines)
    assert not (await search(book, object_, **role))["results"]
    denied = await book.post("ask", question=object_, allow_model=True, **role)
    assert denied.status_code == 404 and not offline.inputs
    assert not (await search(book, object_, story_order=5))["results"]
    for scope in ({}, {"story_order": 6}):
        hits = (await search(book, object_, **scope))["results"]
        assert len(hits) == 2 and all("待核" in h["kind"] and len(h["counter"]) == 1 for h in hits)
        for ref, counter in (("p1", []), ("p2", []), ("p1", [{"ref": "p2", "quote": lines[1]}])):
            offline.response = {
                "answer": f"方淼{action}{object_}。",
                "evidence": [{"ref": ref, "quote": object_}],
                "counter": counter,
                "gaps": [],
            }
            job = await book.post("ask", allow_model=True, question=object_, **scope)
            assert job.status_code == 202
            await book.work("memory.ask")
            response = await book.get("/memory/ask/" + job.json()["job_id"])
            assert [p["text"] for p in offline.inputs[-1]["sources"]] == lines
            assert response["answer"] != offline.response["answer"]
            [reply] = response["results"]
            assert {reply["evidence"][0]["quote"], reply["counter"][0]["quote"]} == set(lines)
    amended = await book.save(
        last, lines[1].replace("第５日", "第六日").replace("第五天", "第六日")
    )
    await book.work()
    assert not any(r["counter"] for r in (await book.get("/memory"))["knowledge"])
    restored = await book.client.post(
        book.path + "/chapters/" + last["id"] + "/restore",
        json=op(base_version=amended["version"], version=last["version"]),
    )
    assert restored.status_code == 200
    await book.work()
    assert all(r["counter"] for r in (await book.get("/memory"))["knowledge"])


@pytest.mark.parametrize(
    "other",
    [
        "方淼第五天没有收到手令。",
        "方淼没有收到手令。",
        "方淼第五天早晨没有收到手令。",
        "方淼第六天傍晚没有收到手令。",
        "方淼第五天傍晚没有收到回信。",
        "齐舟第五天傍晚没有收到手令。",
        "方淼第五天傍晚没有读到手令。",
        "据说，方淼第五天傍晚没有收到手令。",
        "第五天傍晚，假如方淼没有收到手令。",
        "方淼第五天傍晚没有收到手令？",
        "“方淼第五天傍晚没有收到手令。”",
        "方淼第五天傍晚没有收到手令。上一句是假的。",
        "方淼第五天傍晚没有收到手令。方淼第五天傍晚收到了手令。",
        "另一位同名的方淼第五天傍晚没有收到手令。",
    ],
)
async def test_distinct_or_qualified_accounts_do_not_revoke_the_first(book, other):
    first = await book.append("第五天傍晚，方淼收到手令。")
    await book.append(other)
    await book.work()
    [receipt] = [
        r for r in (await book.get("/memory"))["knowledge"] if r["chapter_id"] == first["id"]
    ]
    assert receipt["state"] == "received" and not receipt["counter"]


@pytest.mark.parametrize("actor_date", ["第六日清晨，林鸢", "林鸢第六日清晨"])
async def test_disputed_letter_cannot_pass_its_contents_to_the_role(book, offline, actor_date):
    first = await book.append(
        actor_date + "收到一封假信。信中写道：药材藏在南山。",
        "他从未怀疑过祖父的字迹。于是赶往南山。",
    )
    await book.append("林鸢第6天清晨没有收到一封假信。")
    await book.work()
    actor = next(p["id"] for p in (await book.get("/memory"))["people"] if p["name"] == "林鸢")
    role = {"person_id": actor, "story_order": 7}
    early = await search(book, "药材", through=first["id"], **role)
    assert [r["summary"] for r in early["results"]] == ["药材藏在南山"]
    assert not (await search(book, "药材", **role))["results"]
    assert (await book.post("ask", question="药材", allow_model=True, **role)).status_code == 404
    assert not offline.inputs


async def test_repeating_a_retracted_event_is_not_supported_by_citing_the_correction(book, offline):
    original = "沈迟第五日清晨听见木笛。"
    denial = f"上一章说的“{original}”是假的。"
    await book.append(original)
    await book.append(denial)
    await book.work()
    offline.response = {
        "answer": "沈迟听见木笛。",
        "evidence": [{"ref": "p1", "quote": "木笛"}],
        "counter": [{"ref": "p2", "quote": denial}],
        "gaps": [],
    }
    job = await book.post("ask", allow_model=True, question="木笛")
    assert job.status_code == 202
    await book.work("memory.ask")
    response = await book.get("/memory/ask/" + job.json()["job_id"])
    assert response["answer"] != offline.response["answer"]
    assert response["results"][0]["counter"][0]["quote"] == denial


@pytest.mark.parametrize("reverse", [True, False])
async def test_verbatim_repetitions_share_an_opposite_without_losing_positions(
    book, offline, reverse
):
    yes = "第二天傍晚，叶夏看见流星。"
    no = "叶夏第2日黄昏没有看见流星。"
    lines = [yes, yes, no] if not reverse else [no, yes, yes]
    for line in lines:
        await book.append(line)
    await book.work()
    rows = (await book.get("/memory"))["knowledge"]
    assert len(rows) == 3 and all(r["state"] == "uncertain" and r["counter"] for r in rows)
    offline.response = {
        "answer": "叶夏看见流星。",
        "evidence": [{"ref": f"p{i}", "quote": "流星"} for i in range(1, 4)],
        "counter": [],
        "gaps": [],
    }
    job = await book.post("ask", allow_model=True, question="流星")
    assert job.status_code == 202
    await book.work("memory.ask")
    response = await book.get("/memory/ask/" + job.json()["job_id"])
    assert [s["text"] for s in offline.inputs[0]["sources"]] == lines
    assert response["answer"] != offline.response["answer"]
    [reply] = response["results"]
    assert [e["quote"] for e in reply["evidence"]] == [yes, yes]
    assert [e["quote"] for e in reply["counter"]] == [no]
    assert len({e["chapter_id"] for e in reply["evidence"] + reply["counter"]}) == 3
