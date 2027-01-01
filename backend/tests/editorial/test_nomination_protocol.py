"""The scoring shortlist is an exact ID reference, never free-form nomination prose."""

import json

import pytest
from test_blind_inputs import capture_requests
from test_worker import begin

from app.editorial.policy import REVIEW_TEMPLATE, digest


@pytest.mark.parametrize("case", ["valid", "empty", "prose", "foreign", "whitespace", "over_limit"])
async def test_nomination_protocol(manuscript, provider, monkeypatch, case):
    calls = capture_requests(monkeypatch, provider)
    original = provider.answer
    known = {}

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Grading":
            ids = [item["id"] for item in payload["verified"]]
            if payload["dimensions"] != ["连载吸引力"]:
                known["literary"] = ids[0]
            else:
                known["commercial"] = ids[0]
                reply["nominations"] = {
                    "valid": [ids[0]],
                    "empty": [],
                    "prose": ["保留这一处已有原文支持的取舍。"],
                    "foreign": [known["literary"]],
                    "whitespace": [" " + ids[0] + " "],
                    "over_limit": [ids[0]] * 4,
                }[case]
        return reply

    provider.answer = answer
    report = await begin(manuscript)
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    assert [digest(raw) for raw in calls] == [item["input_hash"] for item in trace["calls"]]
    assert REVIEW_TEMPLATE == "editorial-20"
    assert {item["template"] for item in trace["calls"]} == {"editorial-20"}
    raw_score = next(
        json.loads(raw)
        for raw, item in zip(calls, trace["calls"], strict=True)
        if item["stage"] == "score" and item["route"] == "commercial"
    )
    system = raw_score["messages"][0]["content"]
    prompt, schema_text = system.rsplit("\n{", 1)
    schema = json.loads("{" + schema_text.removesuffix("\n只返回一个 JSON 对象。"))
    payload = json.loads(raw_score["messages"][1]["content"])
    field = schema["properties"]["nominations"]
    assert field["maxItems"] == 3
    assert field["items"]["type"] == "string"
    assert "verified[].id" in field["description"] and "可为空数组" in field["description"]
    assert "逐字复制" in prompt and "返回 []" in prompt
    assert [item["id"] for item in payload["verified"]] == [known["commercial"]]
    submitted = [
        s for s in trace["seals"] if s["stage"] == "submitted" and s["route"] == "commercial"
    ]
    if case in {"valid", "empty"}:
        assert report["status"] == "complete"
        assert all(f["status"] == "verified" for f in report["findings"])
        assert all(a["score"] == 7 for a in report["assessments"])
        assert len(report["first_screen"]) == 2
        assert submitted[0]["nominations"] == ([known["commercial"]] if case == "valid" else [])
        seal = next(s for s in trace["seals"] if s["stage"] == "reconciled")
        assert (known["commercial"] in seal["nominations"]) == (case == "valid")
    else:
        assert report["status"] == "failed"
        assert not report["first_screen"] and not submitted
        assert "commercial.score.0" in report["error"]
        receipt = next(
            item
            for item in trace["calls"]
            if item["stage"] == "score" and item["route"] == "commercial"
        )
        if case == "over_limit":
            assert receipt["status"] == "invalid"
            assert "JSON 结构无效" in report["error"]
        else:
            assert receipt["status"] == "received"
            assert "本路提名未通过证据核验" in report["error"]
