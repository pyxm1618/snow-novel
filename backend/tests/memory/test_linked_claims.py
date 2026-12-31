"""Reconcile a direct correction only with the matching action in the visible edition."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.memory.boundaries import chapter_boundary, direct_denial, reconcile, reference
from app.memory.editorial import sources
from app.memory.local import extract
from app.memory.models import Observation

from .test_cross_chapter import verify
from .test_lookup import search
from .test_panels import suffix
from .test_r2_panels import panel_states


def replay(original, correction, kind="knowledge"):
    def chapter(text):
        return {
            "id": str(uuid4()),
            "version": 1,
            "paragraphs": [{"id": str(uuid4()), "text": p} for p in text.splitlines()],
        }

    first = chapter(original)
    chapter_id = first["id"]
    index = chapter_boundary(chapter(correction))
    rows = [
        dict(row, source="local", chapter_id=chapter_id)
        for row in extract(first)
        if row["kind"] == kind
    ]
    links = [(None, reference(ref["quote"])[1], ref) for ref in index["named"]]
    return reconcile(rows, {chapter_id: links})


@pytest.mark.parametrize(
    "action",
    [
        "收到军令",
        "收到了军令",
        "知道口令",
        "读到家信",
        "听见鼓声",
        "看见白鹭",
        "寄出急信",
        "误以为船到了",
        "相信传单",
        "得知消息",
    ],
)
@pytest.mark.parametrize("prefix", ["", "第五天", "第五天清晨，", "第五天清晨"])
def test_same_direct_reception_across_date_layouts(action, prefix):
    original = f"{prefix}徐岑{action}。"
    denial = f"上一章写的“{original}”是假的。"
    [row] = replay(original, denial)
    assert row["subject"] == "徐岑"
    assert row["state"] == "uncertain" and row["modality"] == "negated"
    assert [e["quote"] for e in row["counter"]] == [denial]


@pytest.mark.parametrize(
    "scope",
    [
        "第五天傍晚徐岑收到军令",
        "第四天徐岑收到军令",
        "孟星收到军令",
        "徐岑收到急信",
        "徐岑寄出军令",
        "徐岑读到军令",
        "徐岑知道军令",
        "徐岑误以为收到军令",
        "徐岑收到军令里的口令",
    ],
)
def test_wrong_date_time_holder_channel_or_object(scope):
    [row] = replay("第五天清晨，徐岑收到军令。", f"上一章写的{scope}是假的。")
    assert row["state"] == "received" and not row.get("counter")


@pytest.mark.parametrize(
    "correction",
    [
        "上一章写的徐岑收到军令并非假话。",
        "上一章写的徐岑收到军令是假的？",
        "据说上一章写的徐岑收到军令是假的。",
        "信上写着：\n上一章写的徐岑收到军令是假的。",
        "上一章写的“徐岑收到军令是假的。”",
        "“上一章写的徐岑收到军令是假的。”",
        "上一章写的徐岑收到军令是假的，才怪。",
        "上一章写的徐岑收到军令也许是假的。",
    ],
)
def test_only_the_narrator_can_retract(correction):
    [row] = replay("徐岑收到军令。", correction)
    assert row["state"] == "received" and not row.get("counter")


@pytest.mark.parametrize(
    "original",
    [
        "徐岑没有收到军令。",
        "据说徐岑收到军令。",
        "徐岑收到军令？",
        "“徐岑收到军令。”",
        "计划如下：\n徐岑收到军令。",
        "徐岑收到军令。上一句是假的。",
        "徐岑收到军令，这句话是谎言。",
    ],
)
def test_nonfactual_receipt_is_not_an_actual_reception(original):
    rows = replay(original, "")
    assert rows and all(r["state"] != "received" for r in rows)


@pytest.mark.parametrize(
    "target,decider,executor",
    [
        ("“第五天清晨徐岑决定撤营，孟星执行。”", "", ""),
        ("徐岑决定撤营", "", "孟星"),
        ("孟星执行", "徐岑", ""),
        ("孟星执行进攻", "徐岑", "孟星"),
        ("孟星决定撤营", "徐岑", "孟星"),
        ("徐岑执行", "徐岑", "孟星"),
    ],
)
def test_one_or_both_choice_roles(target, decider, executor):
    [row] = replay("第五天清晨徐岑决定撤营，孟星执行。", f"上一章写的{target}是假的。", "choice")
    assert (row["decider"], row["executor"]) == (decider, executor)
    assert bool(row.get("counter")) == (not decider or not executor)


@pytest.mark.parametrize(
    "target,states",
    [
        ("徐岑收到军令", ["uncertain", "knows", "received"]),
        ("“徐岑收到军令，孟星知道口令。”", ["uncertain", "uncertain", "received"]),
        ("孟星收到军令", ["received", "knows", "uncertain"]),
    ],
)
def test_composite_reception_scope(target, states):
    rows = replay("徐岑收到军令，孟星知道口令。孟星收到军令。", f"上一章写的{target}是假的。")
    assert [r["state"] for r in rows] == states


@pytest.mark.parametrize("action,state", [("收到军令", "received"), ("知道口令", "knows")])
async def test_current_edition_search_cards_material_and_dated_question(
    book, offline, action, state
):
    original = f"第五天清晨，徐岑{action}。"
    denial = f"上一章写的“{original}”是假的。"
    left = await book.append(original)
    right = await book.append(denial + "下一句留给作者。")
    await book.work()
    previous = await book.get("/memory?through=" + left["id"])
    [item] = previous["knowledge"]
    assert item["state"] == state and not item["counter"] and denial not in str(previous)
    for panel in await panel_states(book, left):
        [row] = [r for r in panel["knowledge"] if r["chapter_id"] == left["id"]]
        verify(row, left, right, denial)
        assert row["state"] == "uncertain"
        assert not any(r["state"] == state for r in panel["knowledge"])
    async with book.context() as ctx:
        items = (await sources(ctx))["items"]
        stored = list(
            await ctx.db.scalars(
                select(Observation.detail).where(
                    Observation.kind == "knowledge", Observation.chapter_id == UUID(left["id"])
                )
            )
        )
    assert len(stored) == 1 and stored[0]["state"] == state and not stored[0].get("counter")
    assert any(
        i["kind"] == "event"
        and [p["chapter_id"] for p in i["paragraphs"]] == [left["id"], right["id"]]
        for i in items
    )
    role = {"person_id": item["person_id"], "story_order": 6}
    early = await search(book, action, through=left["id"], **role)
    assert bool(early["results"]) == (state == "knows")
    assert not (await search(book, action, through=right["id"], **role))["results"]
    blocked = await book.post("ask", question=action, allow_model=True, **role)
    assert blocked.status_code == 404 and not offline.inputs
    for fields in ({}, {"story_order": 6}):
        hits = await search(book, action, **fields)
        [hit] = [r for r in hits["results"] if r["chapter_id"] == left["id"]]
        assert [c["quote"] for c in hit["counter"]] == [denial]
    offline.response = {
        "answer": "仅据原文。",
        "evidence": [{"ref": "p1", "quote": action}],
        "counter": [],
        "gaps": [],
    }
    sent = await book.post("ask", question=action, allow_model=True, story_order=6)
    assert sent.status_code == 202
    await book.work("memory.ask")
    assert [s["text"] for s in offline.inputs[0]["sources"]] == [original, denial]


@pytest.mark.parametrize("reply", ["上一句是假的。", "这句话是谎言。", "\n\n我撤回上一句。"])
async def test_explicit_immediate_reversal_keeps_the_entire_chain(book, reply):
    original = "徐岑决定撤营，孟星执行。"
    denial = f"上一章写的“{original}”是假的。"
    first = await book.append(original)
    last = await book.append(*(denial + reply).splitlines())
    await book.work()
    cut = await book.get(
        f"/memory?through={last['id']}&paragraph_id={last['paragraphs'][0]['id']}&offset={len(denial)}"
    )
    [before] = [r for r in cut["events"] if r["chapter_id"] == first["id"]]
    assert not before["decider"] and not before["executor"]
    panels = await panel_states(book, first)
    for panel in [
        *panels,
        await book.get(suffix(panels[0], page=1)),
        await book.get(suffix(panels[0], page=2)),
    ]:
        [item] = [r for r in panel["events"] if r["chapter_id"] == first["id"]]
        assert (item["decider"], item["executor"]) == ("徐岑", "孟星")
        assert [e["quote"] for e in item["counter"]] == [denial, reply.strip()]
    [hit] = [r for r in (await search(book, "撤营"))["results"] if r["chapter_id"] == first["id"]]
    assert [e["quote"] for e in hit["counter"]] == [denial, reply.strip()]


@pytest.mark.parametrize(
    "reply,expected",
    [
        ("上一章写的徐岑知道口令是假的。", True),
        ("第八章写的“第五天清晨，徐岑知道口令。”并不属实。", True),
        ("上一句是假的。", False),
        ("上一章写的第五天夜里徐岑知道口令是假的。", False),
        ("他声称上一章写的徐岑知道口令是假的。", False),
        ("上一章写的徐岑听见口令是假的。", False),
        ("上一章写的徐岑知道口令不是假的。", False),
        ("上一章写的徐岑知道口令是假的。上一句是假的。", False),
    ],
)
def test_verifier_checks_only_the_two_complete_supplied_sentences(reply, expected):
    assert direct_denial("第五天清晨，徐岑知道口令。", reply) is expected
    assert not direct_denial("据说徐岑知道口令。", reply)
    assert not direct_denial("徐岑知道口令。徐岑又知道手势。", reply)


@pytest.mark.parametrize(
    "subject,expected",
    [
        ("“徐岑决定弃舟，孟星执行。”", False),
        ("孟星执行", True),
        ("徐岑决定弃舟", False),
    ],
)
async def test_cross_volume_comparison_keeps_only_the_supported_decision(book, subject, expected):
    from .test_comparisons import volume

    await book.append("孟星决定点火，徐岑执行。", volume=await volume(book, "落雪"))
    await book.append("孟星决定关城，徐岑出手。", volume=await volume(book, "归舟"))
    decision = "徐岑决定弃舟，孟星执行。"
    left = await book.append(decision, volume=await volume(book, "骤雨"))
    await book.append(f"上一章写的{subject}是假的。", volume=await volume(book, "雪晴"))
    await book.work()
    early = await book.get("/memory?through=" + left["id"])

    def alerts(view):
        return [a for a in view["alerts"] if "徐岑 · 跨卷选择" in a["title"]]

    assert [e["quote"] for e in alerts(early)[0]["counter"]] == [decision]
    full, cold, warm = await panel_states(book, left)
    assert len(alerts(full)) == 1
    for view in [full, cold, warm]:
        assert ("处由徐岑决断" in str(view)) == expected
        assert [e["quote"] for a in alerts(view) for e in a["counter"]] == (
            [decision] if expected else []
        )


@pytest.mark.parametrize(
    "extra",
    [
        "“上一句是假的。”",
        "他说上一句是假的。",
        "上一句并非谎话。",
        "上一句可能是假的。",
        "上一句是假的，才怪。",
        "后来天晴了。上一句是假的。",
        "上一句是假的？",
    ],
)
def test_non_direct_reversal_does_not_override_the_explicit_denial(extra):
    denial = "上一章写的徐岑知道口令是假的。"
    [row] = replay("徐岑知道口令。", denial + extra)
    assert row["state"] == "uncertain" and [e["quote"] for e in row["counter"]] == [denial]


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("action", ["知道口令", "收到军令", "决定渡江", "知道口令，孟星收到军令"])
async def test_date_limit_cannot_make_the_first_of_two_days_unique(book, action, legacy):
    from app.memory.local import local_batch
    from app.memory.store import publish

    left = await book.append(f"第五天清晨，徐岑{action}。", f"第七天晚上，徐岑{action}。")
    right = await book.append(f"上一章写的徐岑{action}是假的。")
    if legacy:
        batch = local_batch(left, uuid4())
        batch.coverage["boundary"].update(quoted_version=1, repeated=[])
        async with book.context() as ctx:
            await ctx.lock()
            await publish(ctx, [batch])
    await book.work()
    full = await book.get("/memory")
    assert not any(
        r.get("counter")
        for r in full["knowledge"] + full["events"]
        if r["chapter_id"] == left["id"]
    )
    first = await search(book, "徐岑", through=left["id"], story_order=6)
    current = await search(book, "徐岑", through=right["id"], story_order=6)
    assert first["results"] and first["results"] == current["results"]
    assert "第七天" not in str(current) and "是假的" not in str(current)


async def test_withdrawing_a_letter_also_disables_its_dependent_role_material(book, offline):
    letter = "第五天，徐岑收到一封假信。信中写道：药材藏在南山。"
    left = await book.append(letter, "他从未怀疑过祖父的字迹。于是赶往南山。")
    await book.append("上一章写的徐岑收到一封假信是假的。")
    await book.work()
    people = (await book.get("/memory/people"))["people"]
    key = next(p["id"] for p in people if p["name"] == "徐岑")
    previous = await search(book, "药材", through=left["id"], person_id=key)
    assert [r["summary"] for r in previous["results"]] == ["药材藏在南山"]
    assert not (await search(book, "药材", person_id=key))["results"]
    assert (
        await book.post("ask", question="药材", allow_model=True, person_id=key)
    ).status_code == 404
    assert not offline.inputs


@pytest.mark.parametrize(
    "line,actual",
    [
        ("徐岑收到军令。", True),
        ("徐岑没有收到军令。", False),
        ("传闻，徐岑收到军令。", False),
        ("计划如下：\n徐岑收到军令。", False),
        ("徐岑计划收到军令。", False),
        ("徐岑准备收到军令。", False),
        ("徐岑猜测孟星收到军令。", False),
        ("徐岑收到军令。上一句是假的。", False),
    ],
)
async def test_receipt_status_never_grants_access_to_the_enclosed_message(book, line, actual):
    await book.append("第一天，徐岑站在门外。")
    claim = await book.append(*line.splitlines())
    await book.work()
    view = await book.get("/memory")
    rows = [r for r in view["knowledge"] if r["chapter_id"] == claim["id"]]
    assert any(r["state"] == "received" for r in rows) == actual
    key = next(p["id"] for p in view["people"] if p["name"] == "徐岑")
    hits = (await search(book, "军令", person_id=key))["results"]
    assert all(r["state"] == "guess" for r in hits)


async def test_versioned_denial_and_restore_replay_person_visibility(book):
    from .conftest import op

    first = await book.append("第七天徐岑知道船票号码。")
    last = await book.append("河口已经结冰。")
    await book.work()
    original = await book.get("/memory")
    key = original["knowledge"][0]["person_id"]

    async def role(through):
        return (await search(book, "船票", person_id=key, story_order=8, through=through["id"]))[
            "results"
        ]

    before = await role(last)
    assert before and before[0]["state"] == "knows"
    changed = await book.save(last, "上一章写的徐岑知道了船票号码是假的。")
    assert (await book.client.get(book.path + suffix(original))).status_code == 409
    for indexed in (False, True):
        if indexed:
            await book.work()
        assert not await role(changed)
        assert await role(first) == before
    current = await book.get("/memory")
    restored = await book.client.post(
        book.path + "/chapters/" + last["id"] + "/restore",
        json=op(base_version=changed["version"], version=last["version"]),
    )
    assert restored.status_code == 200
    await book.work()
    latest = await book.get("/memory")
    assert await role(restored.json()) == before
    assert all(
        current[k] == original[k] + 1 and latest[k] == current[k] + 1
        for k in ("revision", "memory_version")
    )
