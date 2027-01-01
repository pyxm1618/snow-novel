"""Contract-level control: actual HTTP checks, not a simulated literary quality pass."""

import pytest
from test_adjudication import route_for
from test_revisions import edit
from test_worker import begin


@pytest.mark.parametrize(
    "arm",
    [
        "contradiction",
        "unresolved",
        "wrong_anchor",
        "invalid_anchor_format",
        "incomplete",
        "wrong_field",
        "advice",
        "missing",
        "supported",
        "aesthetic",
    ],
)
async def test_independent_semantic_check_covers_omitted_premises(manuscript, provider, arm):
    first = "窗外的铃声已经停了。"
    second = "她把半张船票压在碗底。"
    current = await edit(manuscript, first + second)
    original = provider.answer

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Draft":
            for item in result["candidates"]:
                item.update(
                    premises=[],
                    evidence=[{"ref": "p1", "quote": second}],
                    judgment="半张船票使离别有了实物依托",
                    effect="铃声停止后留下等待",
                    direction="核对动作和停顿",
                    perspective="reader",
                )
                if "商业网文编辑。" in system and arm != "aesthetic":
                    item["effect"] = "铃声仍在响，使等待有了催促"
            return result
        if name != "Checks":
            return result
        for item, check in zip(payload["candidates"], result["checks"], strict=True):
            check["premises"] = []
            if not item["id"].startswith("commercial."):
                continue
            audit = check["semantic"]
            if arm == "missing":
                del check["semantic"]
                continue
            if arm == "incomplete":
                audit["fields"].pop()
                continue
            if arm == "wrong_field":
                audit["fields"][0]["text"] = "另一条意见"
                continue
            if arm == "advice":
                audit["advice_consistent"] = False
                continue
            if arm == "aesthetic":
                continue
            field = next(x for x in audit["fields"] if x["field"] == "effect")
            relation = {
                "contradiction": "contradicted",
                "unresolved": "unresolved",
                "wrong_anchor": "supported",
                "invalid_anchor_format": "supported",
                "supported": "supported",
            }[arm]
            field["claims"] = [
                {
                    "assertion": "铃声仍在响",
                    "fact": {
                        "subject": "铃声",
                        "predicate": "响",
                        "object": "声音",
                        "time": "此刻",
                        "channel": "objective",
                        "positive": True,
                    },
                    "relation": relation,
                    "sources": (
                        []
                        if arm == "unresolved"
                        else [{"ref": "p999", "quote": first}]
                        if arm == "wrong_anchor"
                        else [{"ref": "outside", "quote": first}]
                        if arm == "invalid_anchor_format"
                        else [{"ref": "p1", "quote": first}]
                    ),
                }
            ]
        return result

    # The positive case must itself have a corresponding supporting manuscript.
    if arm == "supported":
        first = "窗外的铃声仍在响。"
        current = await edit(current, first + second)

    provider.answer = answer
    report = await begin(current)
    literary = next(f for f in report["findings"] if f["route"] == "literary")
    commercial = next(f for f in report["findings"] if f["route"] == "commercial")
    trace = (await current[0].get(route_for(current, report) + "/trace")).raise_for_status().json()
    check = next(
        check
        for seal in trace["seals"]
        if seal["stage"] == "checked"
        for check in seal["checks"]
        if check["id"] == commercial["id"]
    )
    assert check["premises"] == []
    assert (check["semantic"] is None) == (arm in {"missing", "invalid_anchor_format"})
    assert literary["status"] == "verified"
    if arm in {"supported", "aesthetic"}:
        assert commercial["status"] == "verified"
        if arm == "supported":
            assert first in [e["quote"] for e in commercial["evidence"]]
            basis = trace["reports"][0]["basis"][commercial["id"]]
            assert len(basis["facts"]) == 1
            assert commercial["evidence"][basis["facts"][0]["source"]]["quote"] == first
    else:
        assert commercial["status"] == "pending"
        assert commercial["id"] not in report["first_screen"]
        assert all(a["score"] is None for a in report["assessments"] if a["route"] == "commercial")
        if arm == "contradiction":
            assert first in [e["quote"] for e in commercial["counter"]]
    assert any(c["route"] == "literary" and c["score"] is not None for c in report["assessments"])


@pytest.mark.parametrize(
    "arm", ["local", "whole", "no_proof", "wrong_boundary", "partial", "contradicted"]
)
async def test_independent_scope_proof_releases_only_bounded_hold(manuscript, provider, arm):
    line = "车厢里灯光昏黄。她把笔尖压在票背，直到列车停稳才松手。"
    current = await edit(manuscript, line)
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft":
            for candidate in reply["candidates"]:
                candidate.update(evidence=[{"ref": "p1", "quote": line}], premises=[])
                if "商业网文编辑。" in system:
                    candidate.update(
                        judgment="全书从未松手"
                        if arm == "whole"
                        else "这次车厢描写始终留着笔尖的压力",
                        effect="压力成为等候的动作线索",
                        condition="就这次车厢描写而言",
                        direction="保留笔尖的压力",
                        extent="whole",
                    )
        if name == "Checks":
            for item, check in zip(payload["candidates"], reply["checks"], strict=True):
                check["premises"] = []
                if not item["id"].startswith("commercial."):
                    continue
                # Independently supplied local scope verdict, NOT old inferred extent.
                check["checked_extent"] = "local"
                if arm != "no_proof":
                    check["semantic"]["local_scope"] = {
                        "field": "condition",
                        "boundary": "不存在的范围" if arm == "wrong_boundary" else "这次车厢描写",
                        "sources": [
                            {"ref": "p1", "quote": "她把笔尖压在票背" if arm == "partial" else line}
                        ],
                    }
                if arm == "contradicted":
                    check["support"] = False
        return reply

    provider.answer = answer
    report = await begin(current)
    literary = next(f for f in report["findings"] if f["route"] == "literary")
    commercial = next(f for f in report["findings"] if f["route"] == "commercial")
    assert literary["status"] == "verified"
    if arm == "local":
        assert commercial["status"] == "verified"
        assert any(a["score"] for a in report["assessments"] if a["route"] == "commercial")
    else:
        assert commercial["status"] == "pending"
        assert all(a["score"] is None for a in report["assessments"] if a["route"] == "commercial")
