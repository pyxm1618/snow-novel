"""Direct actual Session admission: a returned malformed answer is not a global error."""
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.editorial import gateway
from app.editorial.first_revision import RepairDifference
from app.editorial.policy import ModelFailure, Rate, ReturnedAnswerRejected, digest
from app.editorial.session import Session, instruction


@pytest.mark.parametrize("arm", ["revision_check", "revision_diff", "omission", "identity", "unreturned", "ordinary"])
async def test_only_identified_received_optional_admission_is_local(monkeypatch, arm):
    stage = {"revision_check": "first_revision_check", "revision_diff": "first_revision_diff",
             "omission": "omission", "ordinary": "check"}.get(arm, "first_revision_check")
    route = "commercial"
    key = f"{route}.{stage}.fixture"
    payload = {"fixture": "public"}
    rate = Rate(alias="deepseek-flash", thinking=True, output_tokens=4096, context_tokens=65536,
                input_cny_per_million="1", output_cny_per_million="4", tokenizer_bound_checked=False)
    wire = gateway.serialize(rate, instruction("fixture", RepairDifference), payload)
    receipt = {"id": "public-receipt", "key": key, "status": "received", "input_hash": digest(wire),
               "answer_hash": digest("{}"), "raw_wire_sha256": digest(b"{}")}
    if arm == "identity":
        receipt["input_hash"] = "0" * 64
    if arm == "unreturned":
        receipt["status"] = "reserved"

    @asynccontextmanager
    async def context(**kwargs):
        yield None

    session = SimpleNamespace(
        state={"kind": "review", "policy_ref": "fixture"},
        request=SimpleNamespace(max_tokens=200000, allow_model=True, allow_pro=False),
        job=SimpleNamespace(context=context), rate=rate, run_id="public-run",
        active=AsyncMock(return_value=SimpleNamespace(payload={"stage": f"{route}.{stage}"})),
        record=AsyncMock(),
    )
    monkeypatch.setattr(gateway, "ask", AsyncMock(return_value={}))
    monkeypatch.setattr("app.editorial.session.latest", AsyncMock(return_value=SimpleNamespace(payload=receipt)))
    with pytest.raises(ModelFailure) as captured:
        await Session.invoke(session, route, stage, "fixture", "fixture", payload, RepairDifference)
    if arm in {"revision_check", "revision_diff", "omission"}:
        assert isinstance(captured.value, ReturnedAnswerRejected)
        assert captured.value.proof == {"receipt": receipt["id"], "key": key, "kind": "admission_rejected",
                                        "answer_hash": receipt["answer_hash"], "raw_wire_sha256": receipt["raw_wire_sha256"]}
        session.record.assert_not_awaited()  # one terminal optional candidate seal carries the proof, not a new original
    else:
        assert not isinstance(captured.value, ReturnedAnswerRejected)
        if arm == "ordinary":
            session.record.assert_awaited_once()
        else:
            session.record.assert_not_awaited()
