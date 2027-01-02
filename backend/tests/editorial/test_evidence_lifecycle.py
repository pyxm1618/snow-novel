"""Actual scoped PG/HTTP controls for original receipts and evidence projection."""

import base64
import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from first_review_contract import assert_first_report_without_supplement
from test_worker import begin

from app.db import bind_scope, sessions
from app.editorial import gateway
from app.editorial.policy import ModelFailure, digest
from app.editorial.store import latest

UNBOUND = "白铜雕像在子夜被送进了另一座港口。"


@pytest.mark.parametrize(
    "arm", ["raw-original", "mixed-query", "mixed-effect", "mixed-scene", "mixed-turn",
            "cut-unwitnessed", "cut-irrelevant-claim", "cut-mixed-witnesses",
            "cut-invalid-uncertainty", "cut-valid"]
)
async def test_original_and_projection_are_separate(manuscript, provider, monkeypatch, arm):
    original = provider.respond
    recorded = {}
    all_receipts = []

    async def respond(request):
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        payload = json.loads(body["messages"][1]["content"])
        name = json.loads(system.split("\n")[-2])["title"]
        response = await original(request)
        result = response.json()
        message = result["choices"][0]["message"]
        value = json.loads(message["content"])
        if name == "Read" and "开放审读。" in system:
            value["note"] = "  雨声衬出等待。  "
            value.pop("note_sources", None)
            if arm.startswith("mixed-") or arm == "raw-original":
                value["queries"] = [{"question": "钟声是否出现？", "terms": ["钟楼"]}]
            if arm == "mixed-query":
                value["queries"].extend([None, {"terms": [UNBOUND]}])
            elif arm == "mixed-effect":
                value["effects"].extend([None, {"effect": UNBOUND}])
            elif arm == "mixed-scene":
                value["scenes"].append([UNBOUND])
            elif arm == "mixed-turn":
                value["turns"] = [None, {"ref": "p1", "quote": UNBOUND}]
            if arm.startswith("cut-"):
                value["turns"] = [{"ref": "p1", "quote": "钟楼没有响。"}]
            # Keep exact raw original struct and whitespace at the provider boundary.
            message["content"] = json.dumps(value, ensure_ascii=False, indent=3)
            recorded["free.read.0"] = (value, message["content"])
            all_receipts.append((deepcopy(value), message["content"]))
            return httpx.Response(200, json=result)
        if name == "ProbeList" and "read_units" in payload and not payload["task"]["standards"]:
            # An independently mislabeled bad unit must not grant it shape/source identity.
            row = payload["core"][0]
            locator = {"ref": row["ref"], "start": row["start"], "quote": row["text"]}
            checks = []
            for unit in payload["read_units"]:
                content = unit["content"]
                source = (
                    content["source"] if unit["kind"] == "effects" and isinstance(content, dict)
                    and isinstance(content.get("source"), dict) else locator
                )
                checks.append({
                    "id": unit["id"], "content_hash": unit["content_hash"], "coverage": "complete",
                    "role": "question" if unit["kind"] == "queries" else "observation", "evidence": [source],
                })
            value["read_checks"] = checks
            message["content"] = json.dumps(value, ensure_ascii=False, indent=2)
            recorded["free.discover.0"] = (value, message["content"])
        if name == "AtCut":
            rows = payload.get("core") or [payload["added"]]
            row = rows[0]
            locator = {"ref": row["ref"], "start": row["start"], "quote": row["text"]}
            value = {
                "known": row["text"] if arm == "cut-valid" else UNBOUND,
                "uncertain": UNBOUND if arm != "cut-valid" else "谁仍不知情？",
                "uncertainty_kind": "perspective",
                "sources": [] if arm == "cut-unwitnessed" else [locator],
                "uncertainty_sources": [locator],
            }
            if arm == "cut-mixed-witnesses":
                value["sources"].extend([None, {"ref": row["ref"], "quote": UNBOUND}])
            if arm == "cut-invalid-uncertainty":
                value["uncertainty_kind"] = UNBOUND
            message["content"] = json.dumps(value, ensure_ascii=False, indent=1)
            recorded["cut" if "core" in payload else "revealed"] = (value, message["content"])
        all_receipts.append((json.loads(message["content"]), message["content"]))
        return httpx.Response(200, json=result)

    monkeypatch.setattr(
        gateway, "httpx",
        SimpleNamespace(HTTPError=httpx.HTTPError, Timeout=httpx.Timeout,
                        AsyncClient=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(respond), **kw)),
    )
    report = await begin(manuscript)
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    expected_partial = arm.startswith("mixed-") or arm in {
        "cut-unwitnessed", "cut-mixed-witnesses", "cut-invalid-uncertainty",
    }
    assert report["status"] == ("partial" if expected_partial else "complete"), report.get("gaps")
    assert len(report["first_screen"]) == 2 and len(trace["reports"]) == 1
    assert_first_report_without_supplement(trace, provider, cut=arm.startswith("cut-"))
    assert UNBOUND not in json.dumps(trace, ensure_ascii=False)
    assert UNBOUND not in json.dumps(report, ensure_ascii=False)
    assert all(UNBOUND not in str(p) for n, p, _ in provider.calls if n in {"AtCut", "Draft", "Checks", "OmissionProposal", "Grading", "Selection"})
    calls = {c["key"]: c for c in trace["calls"]}
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = UUID(path.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book)
        ctx = SimpleNamespace(db=db, owner_id=owner, book_id=book)
        if arm == "raw-original":
            assert len(all_receipts) == len(trace["calls"])
            for call, (value, content) in zip(trace["calls"], all_receipts, strict=True):
                artifact = await latest(ctx, UUID(report["run_id"]), "answer", call["key"])
                receipt = await latest(ctx, UUID(report["run_id"]), "answer_wire", call["key"])
                assert artifact.payload == value
                assert base64.b64decode(receipt.payload["content_b64"]) == content.encode("utf-8")
                assert call["raw_wire_sha256"] == digest(content.encode())
        for label, (value, content) in recorded.items():
            key = label
            if label == "cut":
                key = next(k for k in calls if k.startswith("free.cut."))
            elif label == "revealed":
                key = next(k for k in calls if k.startswith("free.revealed."))
            raw = await latest(ctx, UUID(report["run_id"]), "answer", key)
            wire = await latest(ctx, UUID(report["run_id"]), "answer_wire", key)
            assert raw.payload == value
            assert base64.b64decode(wire.payload["content_b64"]) == content.encode("utf-8")
            assert wire.payload["wire_sha256"] == calls[key]["raw_wire_sha256"] == digest(content.encode())
            assert gateway.restore_original(wire.payload, calls[key], raw.payload) == value
            invalid = deepcopy(wire.payload)
            invalid["content_b64"] = base64.b64encode(b'{"not":"the actual reply"}').decode()
            with pytest.raises(ModelFailure):
                gateway.restore_original(invalid, calls[key], raw.payload)
    read_seal = next(s for s in trace["seals"] if s["stage"] == "read" and s["route"] == "free")
    assert read_seal["raw_digest"] == calls["free.read.0"]["raw_wire_sha256"]
    if arm.startswith("mixed-"):
        assert read_seal["shape_holds"] or read_seal["source_holds"]
        gate = next(s for s in trace["seals"] if s["stage"] == "read_reviewed" and s["route"] == "free")
        units = {u["id"]: u for u in gate["units"]}
        assert units["note"]["disposition"] == units["effects.0"]["disposition"] == "admitted"
        if arm == "mixed-query":
            assert units["queries.0"]["disposition"] == "lookup_only"
            assert all(units[f"queries.{i}"]["reason"] == "original_unit_invalid" for i in (1, 2))
    if arm.startswith("cut-"):
        seal = next(s for s in trace["seals"] if s["stage"] == "cut_reread")
        assert seal["note"]["known"]["kind"] == "literal_source_only"
        assert seal["note"]["uncertain"]["status"] == "unresolved"
        if arm == "cut-unwitnessed":
            assert seal["note"]["known"]["sources"] == []
        else:
            assert seal["note"]["known"]["sources"][0]["quote"] == "雨还在下。"
        if arm == "cut-invalid-uncertainty":
            assert seal["note"]["uncertain"]["kind"] == "source_check"
        assert all(
            UNBOUND not in str(p) for n, p, _ in provider.calls
            if n == "ProbeList"
        )


async def test_private_check_audit_and_subsequent_proof_do_not_publish_raw_assertions(
    manuscript, provider
):
    base = provider.answer

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Checks":
            for item, check in zip(payload["candidates"], reply["checks"], strict=True):
                if item["id"].startswith("commercial."):
                    check["semantic"]["fields"][0]["claims"] = [{
                        "assertion": UNBOUND,
                        "fact": {"subject": "白铜雕像", "predicate": "送入", "object": "港口",
                                 "time": "子夜", "channel": "objective", "positive": True},
                        "relation": "supported",
                        "sources": [{"ref": "p1", "quote": UNBOUND}],
                    }]
        return reply

    provider.answer = answer
    report = await begin(manuscript)
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    assert report["status"] == "partial" and len(report["first_screen"]) == 1
    assert UNBOUND not in json.dumps(trace, ensure_ascii=False)
    assert UNBOUND not in json.dumps(report, ensure_ascii=False)
    seal = next(s for s in trace["seals"] if s["stage"] == "checked" and s["route"] == "commercial")
    claim = seal["checks"][0]["semantic"]["fields"][0]["claims"][0]
    assert claim["assertion_hash"] == digest(UNBOUND) and claim["witnesses"] == [] and claim["invalid"] == 1
    call = next(c for c in trace["calls"] if c["id"] == seal["receipt"])
    assert seal["raw_answer_hash"] == call["answer_hash"]
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = UUID(path.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book)
        original = await latest(
            SimpleNamespace(db=db, owner_id=owner, book_id=book),
            UUID(report["run_id"]), "answer", call["key"],
        )
        assert original.payload["checks"][0]["semantic"]["fields"][0]["claims"][0]["assertion"] == UNBOUND


async def test_prefix_proof_records_actual_coverage_without_raw_model_reason(manuscript, provider):
    from test_proofs import reveal
    from test_revisions import edit

    m = await edit(manuscript, "雨还在下。钟楼没有响。钟摆已拆下。")
    reveal(provider, "valid")
    base = provider.answer

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Earlier":
            reply["reason"] = UNBOUND
        return reply

    provider.answer = answer
    report = await begin(m, mode="focused", criteria=["叙述距离"])
    client, path, _ = m
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    assert report["status"] == "complete" and report["first_screen"]
    proof = next(d for d in trace["dependencies"] if d["stage"] == "first_proof")
    assert proof["verified"] and proof["windows"][0]["reason_hash"] == digest(UNBOUND)
    assert UNBOUND not in json.dumps(trace, ensure_ascii=False)
    assert UNBOUND not in json.dumps(report, ensure_ascii=False)


async def test_reader_impression_is_subjective_not_a_verified_fact_receipt(manuscript, provider):
    base = provider.answer
    subjective = "我作为模拟读者感到焦虑，不确定下一句。"

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "Impression":
            reply["note"] = subjective
        return reply

    provider.answer = answer
    report = await begin(manuscript, mode="reader", goal="营造等待感")
    assert report["status"] == "complete" and report["simulation"]["impression"] == subjective
    client, path, _ = manuscript
    trace = (await client.get(path + "/reviews/" + report["run_id"] + "/trace")).json()
    seal = next(s for s in trace["seals"] if s["stage"] == "read")
    assert seal["status"] == "simulated_impression" and seal["subjective_only"] and seal["evidence"]
    assert subjective not in str(seal)
    comparison = next(p for n, p, _ in provider.calls if n == "Contrast")
    assert comparison["sealed_role"] == "simulated_subjective_impression_not_verified_facts"
    assert comparison["sealed"]["impression"] == subjective and comparison["sources"]
