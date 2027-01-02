"""Real queue/PG/HTTP controls for raw, identity-bound unit collection."""

import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import pytest
from first_review_contract import assert_first_report_without_supplement
from pydantic import ValidationError
from test_worker import begin

from app.db import bind_scope, sessions
from app.editorial.policy import digest
from app.editorial.read_guard import ReadDiscovery
from app.editorial.store import latest

NOTE = "持续雨声与钟楼静默构成等待感。"
RAW_MARK = "未经独立核对的原始字符串，不应出现在作者报告"
BAD = [
    None,
    False,
    17,
    -0.25,
    RAW_MARK,
    [],
    [RAW_MARK],
    {"reason": RAW_MARK},
    {"id": ["note"], "role": "observation"},
    {"id": 7, "role": "observation"},
]


def supplied(payload):
    """Manual controls from the fixture's visible original, not model merit."""
    row = payload["core"][0]
    witness = {"ref": row["ref"], "start": row["start"], "quote": row["text"]}
    assert row["text"] == "雨还在下。钟楼没有响。"
    checks = []
    for unit in payload["read_units"]:
        proof = [unit["content"]["source"]] if unit["kind"] == "effects" else [witness]
        checks.append(
            {
                "id": unit["id"], "content_hash": unit["content_hash"],
                "coverage": "complete",
                "role": "question" if unit["kind"] == "queries" else "observation",
                "evidence": proof,
            }
        )
    return checks


def raw_choice(base, kind):
    if kind == "nested-identity":
        return [[deepcopy(base[0]), {"id": "effects.0", "content_hash": "0" * 64}]]
    if kind == "duplicate-malformed":
        return [{"id": "note", "coverage": "complete"}]
    if kind == "all":
        return deepcopy(BAD) + [[deepcopy(base[0])]]
    return [deepcopy(BAD[kind])]


@pytest.mark.parametrize("placement", ["extra", "replace"])
@pytest.mark.parametrize("kind", [*range(len(BAD)), "nested-identity", "duplicate-malformed", "all"])
async def test_raw_json_children_preserve_valid_siblings(
    manuscript, provider, placement, kind
):
    base = provider.answer
    captured = []

    def answer(name, payload, system):
        response = base(name, payload, system)
        if name == "Read" and "开放审读。" in system:
            response["note"] = NOTE
            response["note_sources"] = [
                {"ref": payload["core"][0]["ref"], "start": 0, "quote": payload["core"][0]["text"]}
            ]
        if name == "ProbeList" and "read_units" in payload:
            if payload["read_units"][0]["content"]["text"] != NOTE:
                return response
            original = supplied(payload)
            assert original[0]["id"] == "note" and original[1]["id"] == "effects.0"
            malformed = raw_choice(original, kind)
            good = original if placement == "extra" else original[1:]
            response["read_checks"] = [*malformed, *good]
            # Some valid units intentionally omit the defaulted restatement;
            # raw storage must not reconstruct or fill their original fields.
            captured.append(deepcopy(response))
        return response

    provider.answer = answer
    report = await begin(manuscript, goal="营造等待感")
    assert report["status"] == "partial" and len(report["first_screen"]) == 2
    assert len(report["assessments"]) == 3 and len(captured) == 1
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    assert_first_report_without_supplement(trace, provider)
    assert [n for n, _, _ in provider.calls[:3]] == ["Read"] * 3
    assert all("营造等待感" not in str(p) for _, p, _ in provider.calls[:3])
    gate = next(s for s in trace["seals"] if s["stage"] == "read_reviewed" and s["route"] == "free")
    unit = {u["id"]: u for u in gate["units"]}
    expected_note = "admitted" if placement == "extra" and kind != "duplicate-malformed" else "held"
    assert unit["note"]["disposition"] == expected_note
    assert unit["effects.0"]["disposition"] == "admitted"
    assert all(u["disposition"] == "admitted" for k, u in unit.items() if k != "note")
    if kind == "duplicate-malformed":
        assert any("初读观察 note" in gap for gap in gate["gaps"])
    else:
        assert any("未绑定观察" in gap for gap in gate["gaps"])
    call = next(c for c in trace["calls"] if c["key"] == "free.discover.0")
    assert gate["review_answer_hash"] == call["answer_hash"] == digest(
        json.dumps(captured[0], ensure_ascii=False)
    )
    assert gate["review_check_count"] == len(captured[0]["read_checks"])
    # Query the actual scoped private reply, not a fake normalized copy. JSONB
    # key order differs, but JSON values and array order must be identical.
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = UUID(path.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book)
        ctx = SimpleNamespace(db=db, owner_id=owner, book_id=book)
        stored = await latest(ctx, UUID(report["run_id"]), "answer", "free.discover.0")
        assert stored.payload["read_checks"] == captured[0]["read_checks"]
        assert all(
            "restatement" not in item for item in stored.payload["read_checks"]
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"] in unit
        )
    assert RAW_MARK not in json.dumps(trace, ensure_ascii=False)
    assert RAW_MARK not in json.dumps(report, ensure_ascii=False)
    assert all(
        RAW_MARK not in str(p) for n, p, _ in provider.calls
        if n in {"Draft", "Checks", "OmissionProposal", "Grading", "Selection"}
    )


@pytest.mark.parametrize("bad", [None, {}, "not a list", 1, [None] * 133])
async def test_malformed_outer_container_is_still_a_global_failure(manuscript, provider, bad):
    base = provider.answer

    def answer(name, payload, system):
        response = base(name, payload, system)
        if name == "ProbeList" and "read_units" in payload and not payload["task"]["standards"]:
            response["read_checks"] = bad
        return response

    provider.answer = answer
    report = await begin(manuscript)
    assert report["status"] == "failed"
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    assert trace["reports"] == []
    call = next(c for c in trace["calls"] if c["key"] == "free.discover.0")
    assert call["status"] == "invalid" and call["answer_hash"]
    assert not any(s["stage"] == "read_reviewed" and s["route"] == "free" for s in trace["seals"])


def test_protocol_advertises_strict_units_and_preserves_only_raw_json():
    wire = ReadDiscovery.model_json_schema()
    assert {"read_checks", "queries"} <= set(wire["required"])
    schema = wire["properties"]["read_checks"]
    assert schema["maxItems"] == 132
    assert schema["items"]["additionalProperties"] is False
    assert set(schema["items"]["required"]) == {"id", "content_hash", "coverage", "role", "evidence"}
    raw = {"queries": [None, {"question": "invalid"}, []], "read_checks": BAD}
    assert ReadDiscovery.model_validate(raw).model_dump(mode="json") == raw
    for invalid in (object(), float("nan"), float("inf"), {"nested": [float("-inf")]}):
        with pytest.raises(ValidationError):
            ReadDiscovery.model_validate({"queries": [], "read_checks": [invalid]})
    with pytest.raises(ValidationError):
        ReadDiscovery.model_validate({"queries": []})
    with pytest.raises(ValidationError):
        ReadDiscovery.model_validate({"queries": {}, "read_checks": []})
    with pytest.raises(ValidationError):
        ReadDiscovery.model_validate({"queries": [], "read_checks": [], "unexpected": True})
