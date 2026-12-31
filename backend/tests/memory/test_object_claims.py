"""Bind state, scope and later correction to the same object occurrence."""

from uuid import uuid4

import pytest

from app.memory.local import local_batch
from app.memory.store import observations, publish, window

from .test_panels import suffix
from .test_r2_panels import panel_states
from .test_r3_world import object_events


@pytest.mark.parametrize(
    ("lost", "found", "expected"),
    [
        ("集市唯一的茶棚里，一面金丝镜", "西街住户的金丝镜", "doubt"),
        ("城内唯一的铺子里的金丝镜", "铺子里的金丝镜", "doubt"),
        ("金丝镜", "金丝镜完好，唯一的小船也", "doubt"),
        ("林家唯一的金丝镜", "周家唯一的金丝镜", "doubt"),
        ("北库唯一的一枚金丝镜", "南库的金丝镜", "doubt"),
        ("林家唯一的金丝镜", "一只金丝镜", "doubt"),
        ("东院里，唯一的金丝镜", "西院里，唯一的金丝镜", "doubt"),
        ("金丝镜", "金丝镜", "doubt"),
        ("林家唯一的金丝镜", "林家唯一的金丝镜", "conflict"),
        ("林家唯一的金丝镜", "林家的金丝镜", "conflict"),
        ("林家唯一的一枚金丝镜", "林家唯一一枚金丝镜", "conflict"),
        ("唯一的金丝镜", "唯一的金丝镜", "conflict"),
        ("金丝镜", "唯一的金丝镜", "conflict"),
    ],
)
async def test_unique_must_describe_the_object_in_a_compatible_scope(book, lost, found, expected):
    first = await book.append("第二天，" + lost + "摔碎了。")
    last = await book.append("第六天，" + found + "完好无损。")
    await book.work()
    for state in await panel_states(book, last):
        [alert] = [a for a in state["alerts"] if "金丝镜" in a["title"]]
        assert alert["kind"] == expected
        assert [e["chapter_id"] for e in alert["evidence"]] == [first["id"], last["id"]]


async def test_interleaved_owners_keep_the_right_witnesses_in_reverse_narration(book):
    present = await book.append("第七天，连家唯一的紫玉佩完整无缺。")
    await book.append("第三天，姚家唯一的紫玉佩砸碎了。")
    past = await book.append("第一天，连家唯一的紫玉佩摔碎了。")
    await book.append("第五天，姚家的紫玉佩已修好。")
    await book.work()
    for state in await panel_states(book, present):
        [alert] = state["alerts"]
        assert alert["kind"] == "conflict"
        assert [e["chapter_id"] for e in alert["evidence"]] == [past["id"], present["id"]]


@pytest.mark.parametrize(
    ("comment", "reversed_claim"),
    [
        ("这话是假的。", True),
        ("那句话并不是真的。", True),
        ("此言不实。", True),
        ("上一句并非真话。", True),
        ("刚才的话完全是虚构的。", True),
        ("这话不是假的。", False),
        ("那句话并非谎言。", False),
        ("这句话并不是假的。", False),
        ("这封信是假的。", False),
        ("这话是真的，少东家的来历才是假的。", False),
        ("门在午后关了。这话是假的。", False),
    ],
)
async def test_anaphoric_reversal_and_denial_of_reversal(book, comment, reversed_claim):
    await book.append("第二天，唯一的琉璃盏被砸碎。")
    claim = "第五天，唯一的琉璃盏完整无缺。"
    last = await book.append(claim, comment)
    await book.work()
    for state in await panel_states(book, last):
        [item] = object_events(state, last["id"])
        assert item["modality"] == ("negated" if reversed_claim else "fact")
        assert [q["quote"] for q in item["counter"]] == ([comment] if reversed_claim else [])
        assert [r["kind"] for r in state["alerts"]] == ([] if reversed_claim else ["conflict"])


@pytest.mark.parametrize(
    "line",
    [
        "唯一的云纹印未摔碎。",
        "唯一的云纹印没摔碎。",
        "据说唯一的云纹印摔碎了。",
        "唯一的云纹印摔碎了？",
        "假如唯一的云纹印摔碎了。",
        "唯一的云纹印摔碎了，这话不是真的。",
    ],
)
async def test_unasserted_destruction_is_not_an_event(book, line):
    first = await book.append("第二天，" + line)
    await book.append("第七天，唯一的云纹印完好无损。")
    await book.work()
    for state in await panel_states(book, first):
        [event] = object_events(state, first["id"])
        assert event["title"] == "云纹印"
        assert event["modality"] != "fact" and not state["alerts"]


@pytest.mark.parametrize(
    "condition", ["月圆时会自动", "日落后就会", "入夜时自行", "会自动", "便会自行"]
)
async def test_recovery_condition_is_not_an_object(book, condition):
    await book.append("第一天，唯一的绛云灯摔碎了。")
    rule = "绛云灯有一条例外，" + condition + "复原。"
    middle = await book.append(rule)
    await book.append("第八天，唯一的绛云灯完好无损。")
    await book.work()
    full, cold, warm = await panel_states(book, middle)
    for state in [full, cold, warm, await book.get(suffix(full, size=8))]:
        [entry] = [r for r in state["world"] if r["chapter_id"] == middle["id"]]
        assert entry["kind"] == "rule" and entry["evidence"][0]["quote"] == rule
        [alert] = state["alerts"]
        assert alert["kind"] == "doubt" and [e["quote"] for e in alert["counter"]] == [rule]


@pytest.mark.parametrize("predicate", ["已复原", "自动复原", "已自行复原"])
async def test_real_recovery_has_an_explicit_subject(book, predicate):
    await book.append("第一天，唯一的绛云灯摔碎了。")
    middle = await book.append("第三天，绛云灯" + predicate + "。")
    await book.append("第八天，唯一的绛云灯完好无损。")
    await book.work()
    for state in await panel_states(book, middle):
        [event] = object_events(state, middle["id"])
        assert (event["title"], event["state"], event["modality"]) == ("绛云灯", "restored", "fact")
        assert not state["alerts"]


async def test_replay_rechecks_even_framed_old_quotes_without_changing_saved_rows(book, offline):
    await book.append("第二天，唯一的花纹盾摔碎了。")
    line = "第七天，唯一的花纹盾完好无损。"
    comment = "这句话不是真的。"
    last = await book.append(line, comment)
    old = local_batch(last, uuid4())
    for row in old.records:
        if row["kind"] == "object":
            original = {
                k: row[k]
                for k in (
                    "kind",
                    "name",
                    "state",
                    "position",
                    "evidence",
                    "story_order",
                    "sentence_prefix",
                    "sentence_suffix",
                )
            }
            row.clear()
            row.update(original, modality="fact")
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    offline.response["observations"] = [
        {
            "kind": "object",
            "name": "花纹盾",
            "state": "intact",
            "summary": "花纹盾完好。",
            "modality": "fact",
            "story_order": 7,
            "evidence": [{"ref": "p1", "quote": "花纹盾完好无损"}],
        }
    ]
    await book.work("memory.extract")
    for state in await panel_states(book, last):
        cards = object_events(state, last["id"])
        assert {card["source"] for card in cards} == {"local", "model"}
        assert all(
            card["modality"] == "negated" and card["counter"][0]["quote"] == comment
            for card in cards
        )
        assert not state["alerts"]
    prefix = await book.get(
        f"/memory?through={last['id']}&paragraph_id={last['paragraphs'][0]['id']}&offset={len(line)}"
    )
    assert prefix["alerts"][0]["kind"] == "conflict" and comment not in str(prefix)
    async with book.context() as ctx:
        rows = [r async for r in observations(ctx, await window(ctx, first=last["id"]))]
    [replayed] = [r for r in rows if r["kind"] == "object" and r["source"] == "local"]
    assert replayed["retracted"] and replayed["counter"][0]["quote"] == comment


async def test_old_adverbial_object_is_not_replayed_as_a_repair(book):
    await book.append("第一天，唯一的珐琅扣摔碎了。")
    middle = await book.append("珐琅扣适用例外，落雪时会自行复原。")
    old = local_batch(middle, uuid4())
    [rule] = [r for r in old.records if r["kind"] == "rule"]
    old.records.append(
        {
            "kind": "object",
            "state": "restored",
            "modality": "fact",
            "name": "落雪时会自行",
            "position": rule["position"],
            "evidence": rule["evidence"],
            "sentence_prefix": "",
            "sentence_suffix": "",
        }
    )
    async with book.context() as ctx:
        await ctx.lock()
        await publish(ctx, [old])
    await book.append("第五天，唯一的珐琅扣完好无损。")
    await book.work()
    for state in await panel_states(book, middle):
        assert not object_events(state, middle["id"])
        [alert] = state["alerts"]
        assert alert["kind"] == "doubt" and alert["counter"] == rule["evidence"]
    async with book.context() as ctx:
        rows = [r async for r in observations(ctx, await window(ctx, through=middle["id"]))]
    assert any(r["kind"] == "object" and r["name"] == "落雪时会自行" for r in rows)


@pytest.mark.parametrize(
    "intervening",
    ["许家的龙纹壁修好了。", "许家的龙纹壁也许修好了。", "第三天，许家的龙纹壁修好了。"],
)
async def test_another_household_cannot_repair_this_object(book, intervening):
    first = await book.append("第一天，张家唯一的龙纹壁砸碎了。")
    await book.append(intervening)
    last = await book.append("第九天，张家唯一的龙纹壁完好无损。")
    await book.work()
    for state in await panel_states(book, last):
        [alert] = state["alerts"]
        assert alert["kind"] == "conflict"
        assert [e["chapter_id"] for e in alert["evidence"]] == [first["id"], last["id"]]


@pytest.mark.parametrize("verb", ["砸碎了", "想要砸碎", "险些砸碎了", "没有砸碎"])
async def test_transitive_predicate_is_bound_to_its_object_and_tense(book, verb):
    first = await book.append("第二天，余清" + verb + "曹家唯一的银锭。")
    await book.append("第五天，曹家唯一的银锭完好无损。")
    await book.work()
    for state in await panel_states(book, first):
        [record] = object_events(state, first["id"])
        assert record["title"] == "银锭"
        if verb == "砸碎了":
            assert record["modality"] == "fact" and state["alerts"][0]["kind"] == "conflict"
        else:
            assert record["modality"] != "fact" and not state["alerts"]


@pytest.mark.parametrize(
    "predicate", ["被砸碎成了两半", "摔碎在石阶上", "被击碎为粉末", "摔碎了两次"]
)
async def test_result_and_location_do_not_displace_the_destroyed_object(book, predicate):
    first = await book.append("第一天，唯一的白玉环" + predicate + "。")
    last = await book.append("第三天，唯一的白玉环完整无缺。")
    await book.work()
    for state in await panel_states(book, first):
        [event] = object_events(state, first["id"])
        assert event["title"] == "白玉环"
        [conflict] = state["alerts"]
        assert conflict["kind"] == "conflict"
        assert [q["chapter_id"] for q in conflict["evidence"]] == [first["id"], last["id"]]


@pytest.mark.parametrize("second_owner", ["周家", "陆家"])
async def test_short_model_claims_cannot_lose_their_owner_on_local_replay(
    book, offline, second_owner
):
    entries = [
        ("陆家", "第二天，唯一的金玉盘摔碎了。", "destroyed", 2),
        (second_owner, "第八天，唯一的金玉盘完好无损。", "intact", 8),
    ]
    for owner, line, _, _ in entries:
        last = await book.append(f"这是{owner}的藏品。", line)
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    for owner, line, state, day in entries:
        offline.response["observations"] = [
            {
                "kind": "object",
                "name": "金玉盘",
                "owner": owner,
                "summary": line,
                "state": state,
                "modality": "fact",
                "story_order": day,
                "evidence": [{"ref": "p2", "quote": line.split("的")[-1].rstrip("。")}],
            }
        ]
        await book.work("memory.extract")
    for state in await panel_states(book, last):
        assert {r["source"] for r in object_events(state, last["id"])} == {"model", "local"}
        [alert] = state["alerts"]
        assert alert["kind"] == ("conflict" if second_owner == "陆家" else "doubt")
        assert len(alert["evidence"]) == 2


async def test_repair_with_ambiguous_owner_is_counterevidence_for_a_dated_pair(book):
    await book.append("第一天，张家唯一的紫绡翠摔碎了。")
    await book.append("第二天，罗家唯一的紫绡翠砸碎了。")
    repair = await book.append("第四天，紫绡翠已修好。")
    last = await book.append("第五天，张家唯一的紫绡翠完整无缺。")
    await book.work()
    for state in await panel_states(book, last):
        [alert] = state["alerts"]
        assert alert["kind"] == "doubt"
        assert [e["chapter_id"] for e in alert["counter"]] == [repair["id"]]
