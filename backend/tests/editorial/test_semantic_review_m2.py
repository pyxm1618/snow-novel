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
    assert (check["semantic"] is None) == (arm == "missing")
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
