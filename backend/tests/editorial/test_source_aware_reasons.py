"""Same source-aware admission on actual product and original HTTP receipts."""
import base64
import json
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from test_adjudication import route_for
from test_revisions import trigger
from test_worker import begin

from app.db import bind_scope, sessions
from app.editorial import gateway
from app.editorial.policy import digest
from app.editorial.store import latest

QUOTE = "我认为这笔借环境写：“雨还在下。”；雨声衔接钟楼沉默的节奏。"
NEW_PROSE = "可以改为：“玻璃窗在凌晨化成飞鸟。”"


@pytest.mark.parametrize(
    "arm", ["check-echo", "check-other-source", "check-mixed-new",
            "grade-quote", "grade-quote-as-event", "grade-other-source", "grade-mixed-new", "grade-no-independent",
            "placement-quote", "ruling-quote", "old-grade-quote", "regrade-quote"],
)
async def test_exact_source_aware_editorial_reason(manuscript, provider, monkeypatch, arm):
    original = provider.answer
    wires = {}
    narrow = arm in {"check-other-source", "grade-other-source"}

    def answer(name, payload, system):
        result = original(name, payload, system)
        commercial = name == "Draft" and "商业网文编辑。" in system
        if commercial and narrow:
            result["candidates"][0]["evidence"] = [{"ref": "p1", "quote": "钟楼没有响。"}]
        if (commercial and arm in {"check-echo", "placement-quote"}) or (
            name == "Draft" and arm == "ruling-quote" and result["candidates"]
        ):
            result["candidates"][0]["effect"] = QUOTE
        if name == "Checks" and payload["candidates"][0]["id"].startswith("commercial."):
            if arm == "check-echo":
                assert payload["candidates"][0]["effect"] == QUOTE
                result["checks"][0]["reason"] = QUOTE
            elif arm == "check-other-source":
                result["checks"][0]["reason"] = QUOTE
            elif arm == "check-mixed-new":
                result["checks"][0]["reason"] = QUOTE + NEW_PROSE
        if name == "Grading":
            for grade in result["assessments"]:
                if payload["verified"][0]["id"].startswith("commercial.") and arm.startswith("grade-"):
                    grade["reason"] = QUOTE + NEW_PROSE if arm == "grade-mixed-new" else QUOTE
                elif arm == "old-grade-quote":
                    grade["reason"] = QUOTE
        if name == "Selection":
            for place in result["placements"]:
                if arm == "placement-quote" and place["id"].startswith("commercial."):
                    place["reason"] = QUOTE
            for review in result["score_reviews"]:
                if arm in {"grade-quote", "old-grade-quote", "regrade-quote"} and (
                    review["opinion_id"].startswith("commercial.") or arm != "grade-quote"
                ) and review.get("audit", {}).get("text") == QUOTE:
                    review["audit"]["quotations"] = [{
                        "text": "雨还在下。",
                        "sources": [{"source_id": "source.0", "start": 0, "quote": "雨还在下。"}],
                    }]
                if arm == "grade-quote-as-event" and review["opinion_id"].startswith("commercial."):
                    # Preserve the former exact provider response as a strict
                    # negative: citing prose does not by itself prove this
                    # newly claimed event. The legal quotation path above
                    # retains exactly the same editorial reason.
                    review["audit"]["claims"] = [{
                        "assertion": "雨还在下。",
                        "fact": {"subject": "雨", "predicate": "下", "object": "雨",
                                 "time": "当前", "channel": "objective", "positive": True},
                        "relation": "supported",
                        "sources": [{"source_id": "source.0", "start": 0, "quote": "雨还在下。"}],
                    }]
                if arm == "grade-no-independent" and review["opinion_id"].startswith("commercial."):
                    review["audit"]["claims"] = [{
                        "assertion": "雨还在下。",
                        "fact": {"subject": "雨", "predicate": "下", "object": "雨",
                                 "time": "当前", "channel": "objective", "positive": True},
                        "relation": "supported", "sources": [],
                    }]
        if name == "Ruling" and arm == "ruling-quote":
            result.update(reason=QUOTE, common=QUOTE,
                          evidence=[{"ref": "p1", "quote": "雨还在下。钟楼没有响。", "start": 0}])
        if name == "Ruling" and arm == "regrade-quote":
            result.update(evidence=[{"ref": "p1", "quote": "雨还在下。钟楼没有响。", "start": 0}])
            if result["replacement"]:
                result["replacement"]["evidence"] = result["evidence"]
        if name == "Grounding" and arm == "ruling-quote":
            for link in result["links"]:
                link["reason"] = QUOTE
        if name == "Regrade" and arm == "regrade-quote":
            result["reason"] = QUOTE
        return result

    provider.answer = answer
    real = provider.respond

    async def receive(request):
        response = await real(request)
        j = response.json()
        content = j["choices"][0]["message"]["content"]
        wires[j["id"]] = content
        return response

    monkeypatch.setattr(gateway, "httpx", SimpleNamespace(
        HTTPError=httpx.HTTPError, Timeout=httpx.Timeout,
        AsyncClient=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(receive), **kw)
    ))
    first = await begin(manuscript)
    client, path, _ = manuscript
    r = first
    if arm in {"ruling-quote", "old-grade-quote", "regrade-quote"}:
        assert first["status"] == "complete", first["error"]
        provider.ruling = "modify" if arm == "regrade-quote" else "uphold"
        r = await trigger(manuscript, first, target_id=first["first_screen"][0],
                          kind="evidence" if arm == "regrade-quote" else "challenge",
                          message="请核对已写原文。")
        assert r["status"] == "complete", (r["error"], r["gaps"], r["assessments"], r["verdict"])
        assert r["verdict"] and r["verdict"]["evidence"]
    trace = (await client.get(route_for(manuscript, r) + "/trace")).json()
    assert NEW_PROSE not in str(r) and NEW_PROSE not in str(trace)
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = UUID(path.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book)
        ctx = SimpleNamespace(db=db, owner_id=owner, book_id=book)
        for call in trace["calls"]:
            if call["status"] == "received":
                original_answer = await latest(ctx, UUID(r["run_id"]), "answer", call["key"])
                original_wire = await latest(ctx, UUID(r["run_id"]), "answer_wire", call["key"])
                raw = base64.b64decode(original_wire.payload["content_b64"])
                assert json.loads(raw) == original_answer.payload
                assert raw.decode() == wires[call["provider_id"]]
                assert call["raw_wire_sha256"] == digest(raw)
    if arm in {"check-echo", "grade-quote", "placement-quote", "old-grade-quote", "ruling-quote",
               "regrade-quote"}:
        assert len(r["first_screen"]) == 2 and all(g["score"] is not None for g in r["assessments"])
        assert r["status"] == "complete"
        if arm == "check-echo":
            assert any(f["reason"] == QUOTE and f["status"] == "verified" for f in r["findings"])
        elif arm == "placement-quote":
            assert any(d["reason"] == QUOTE for d in trace["decisions"])
        elif arm == "ruling-quote":
            assert r["verdict"]["reason"] == QUOTE and r["verdict"]["common"] == QUOTE
        else:
            assert any(g["reason"] == QUOTE and g["score"] is not None for g in r["assessments"])
    else:
        assert r["status"] == "partial" and len(trace["reports"]) == 1
        assert any(f["route"] == "literary" and f["status"] == "verified" for f in r["findings"])
        commercial = next(g for g in r["assessments"] if g["route"] == "commercial")
        assert commercial["score"] is None and QUOTE not in str(r)
        if arm.startswith("grade-"):
            assert len(r["first_screen"]) == 2
        else:
            assert len(r["first_screen"]) == 1
