"""A mistaken model label cannot turn a global claim into a local one."""

from copy import deepcopy

import pytest
from test_boundaries import add_chapter
from test_proofs import reveal, trace
from test_quality import statement
from test_revisions import edit, trigger
from test_worker import begin, command, run_queue

from app.editorial.claim_scope import obligations


@pytest.mark.parametrize(
    "text,required",
    [
        ("每回夜巡都是守夜人点灯。", "whole"),
        ("所有的夜巡均由守夜人掌灯。", "whole"),
        ("守夜人从来没有错过点灯。", "whole"),
        ("灯火自始至终没有熄灭。", "whole"),
        ("全书只有这一处提到钟楼。", "whole"),
        ("这次是他唯一一次点灯。", "whole"),
        ("第六章里的每一次点灯都发生在夜晚。", None),
        ("此前读者不可能知道点灯人的名字。", "first"),
        ("全书多次写到钟声。", "book_trend"),
        ("读者到这里才知道来信者。", "first"),
        ("初读时谁也看不懂这封信。", "first"),
        ("灯笼在这里第一次出现。", "first"),
        ("昨夜是否是首次点灯，仍要查证。", None),
        ("就算点灯反复出现，气氛仍然克制。", None),
        ("如果全书每回都这样，读者会疲倦。", None),
        ("这两次守夜人始终没有出声。", None),
        ("并非每一次夜巡都有灯火。", None),
        ("本章里每次点灯都伴随一声叹气。", None),
        ("这段里脚步声反复出现。", None),
        ("读者此刻会担心他。", None),
        ("全书每次点灯都不是学徒动手。", "whole"),
        ("从未点过灯，建议核对灯油的来源。", "whole"),
        ("“守夜人从不迟到”是角色自己的说辞。", None),
        ("每次点灯都有人在场吗？", None),
        ("全书第一次出现灯笼。", "first"),
    ],
)
def test_minimum_proof_for_asserted_judgments(text, required):
    expected = {"local", required} if required else {"local"}
    assert obligations(statement(judgment=text)) == expected


@pytest.mark.parametrize(
    "extent,field,words,third,expect",
    [
        ("local", "judgment", "每次夜巡都是守夜人点灯。", "counter", "pending"),
        ("recurring", "effect", "守夜人从不让别人点灯。", "counter", "pending"),
        ("local", "priority_reason", "全书点灯人始终没变。", "unknown", "pending"),
        ("local", "judgment", "每回都是守夜人点灯。", "supports", "verified"),
        ("recurring", "judgment", "全书反复写守夜人点灯。", "counter", "trend"),
    ],
)
async def test_scope_correction_preserves_a_verified_sibling(
    manuscript, provider, extent, field, words, third, expect
):
    m = await edit(manuscript, "守夜人点灯，夜巡开始。")
    m = await add_chapter(m, "次夜还是守夜人点灯。")
    m = await add_chapter(m, "守夜人又点灯了。" if third == "supports" else "这夜改由学徒点灯。")
    base = provider.answer
    sibling = "两次点灯都写在动作开头。"

    def respond(name, payload, system):
        if name == "ProbeList":
            return {"queries": []}
        if name == "Opportunity":
            row = payload["core"][0]
            return {
                "status": third if row["ref"] == "p3" else "supports",
                "evidence": [{"ref": row["ref"], "quote": row["text"]}],
                "reason": "查验点灯人。",
            }
        reply = base(name, payload, system)
        if name == "Read":
            reply["scenes"][0].update(opportunity="unchanged", topic="夜巡", involved=["守夜人"])
        if name == "Draft":
            if "comparison" not in payload["observations"] or [
                s["ref"] for s in payload["core"]
            ] != ["p1", "p2"]:
                reply["candidates"] = []
            else:
                item = reply["candidates"][0]
                item.update(
                    extent="recurring",
                    premises=[],
                    judgment=sibling,
                    evidence=[{"ref": r["ref"], "quote": r["text"]} for r in payload["core"]],
                )
                main = deepcopy(item)
                main.update(extent=extent, judgment="点灯人固定。")
                main[field] = words
                reply["candidates"].insert(0, main)
        if name == "Checks":
            for check in reply["checks"]:
                check["premises"] = []
        return reply

    provider.answer = respond
    client, path, _ = m
    queued = await client.post(
        path + "/reviews",
        json=command(scope="book", context="target", mode="focused", criteria=["叙述距离"]),
    )
    assert queued.status_code == 200
    report = await run_queue(client, path, queued.json())
    main, retained = report["findings"]
    assert retained["judgment"] == sibling and retained["status"] == "verified"
    assert report["assessments"][0]["score"] == 7
    proofs = [d for d in (await trace(m, report))["dependencies"] if d["stage"] == "whole_proof"]
    if expect == "trend":
        assert not proofs and main["status"] == "verified"
        assert report["status"] == "complete"
        return
    assert len(proofs) == 1 and len(proofs[0]["opportunities"]) == 3
    assert main["status"] == expect
    if expect == "pending":
        assert report["first_screen"] == [retained["id"]]
        assert report["assessments"][0]["finding_ids"] == [retained["id"]]
        assert report["status"] == "partial" and proofs[0]["counts"][third] == 1
        if third == "counter":
            assert [c["quote"] for c in main["counter"]] == ["这夜改由学徒点灯。"]
    else:
        assert report["status"] == "complete" and proofs[0]["verified"]


@pytest.mark.parametrize("extent", ["local", "recurring"])
@pytest.mark.parametrize("case", ["valid", "earlier", "missing"])
async def test_undeclared_first_requires_a_sealed_prefix(manuscript, provider, extent, case):
    future = "终于有人报出来者姓名。"
    m = await edit(manuscript, "雨还在下。钟楼没有响。" + future)
    reveal(provider, case)
    base = provider.answer

    def vary(name, payload, system):
        reply = base(name, payload, system)
        if name == "Draft" and reply["candidates"]:
            reply["candidates"][0].update(extent=extent, judgment="读者首次得知钟楼无声。")
        return reply

    provider.answer = vary
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    checks = [p for n, p, _ in provider.calls if n in {"Checks", "Earlier"}]
    assert all(future not in str(p) for p in checks)
    if case == "valid":
        assert report["status"] == "complete" and report["first_screen"]
        assert any(
            d["stage"] == "first_proof" and d["verified"]
            for d in (await trace(m, report))["dependencies"]
        )
    else:
        assert report["status"] == "partial" and not report["first_screen"]
        assert report["assessments"][0]["score"] is None
        if case == "missing":
            assert not checks
        else:
            assert report["findings"][0]["counter"]


async def test_unlicensed_book_claim_in_correction_preserves_original(manuscript, provider):
    initial = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    provider.ruling = "modify"
    base = provider.answer

    def vary(name, payload, system):
        reply = base(name, payload, system)
        if name == "Ruling":
            reply["replacement"].update(extent="local", judgment="全书始终没有钟声。")
        return reply

    provider.answer = vary
    revised = await trigger(
        manuscript,
        initial,
        kind="evidence",
        message="再查钟楼。",
        target_id=initial["first_screen"][0],
    )
    assert revised["status"] == "failed" and not revised["verdict"]
    assert not any(n == "Opportunity" for n, _, _ in provider.calls)
    saved = (await manuscript[0].get(manuscript[1] + "/reviews/" + initial["run_id"])).json()
    assert saved["report_revision"] == 1 and saved["assessments"] == initial["assessments"]


@pytest.mark.parametrize(
    "words",
    [
        "本段里每次写雨声都紧接一处停顿。",
        "这两处反复出现听觉描写。",
        "如果每次落雨都这样写，反差就会削弱。",
        "“从未响过”是人物的猜想。",
        "读者首次听到雨声了吗？",
    ],
)
async def test_bounded_or_nonassertive_description_stays_local(manuscript, provider, words):
    base = provider.answer

    def vary(name, payload, system):
        reply = base(name, payload, system)
        if name == "Draft" and reply["candidates"]:
            reply["candidates"][0].update(judgment=words)
        return reply

    provider.answer = vary
    report = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    assert report["status"] == "complete"
    assert report["front"][0]["judgment"] == words
    assert report["assessments"][0]["score"] == 7
    assert not any(n in {"Opportunity", "Earlier"} for n, _, _ in provider.calls)
