"""Receipt and independently accepted reason boundaries, real PG/service/HTTP."""
import base64
import json
from copy import deepcopy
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

EXTRA = "桥北旧仓在黎明前交出三箱白瓷。"
GRADE = "雨声有实在的时间感，钟声缺席带来等待。"


@pytest.mark.parametrize(
    "arm",
    ["supported", "pending", "withdrawn", "approved-echo",
     "mixed-malformed", "mixed-null", "mixed-duplicate", "mixed-unknown",
     "mixed-missing", "mixed-whitespace-id", "outer-missing", "outer-wrong",
     "grade-veto", "grade-no-audit", "grade-malformed-audit", "grade-unsafe-audit",
     "grade-wrong-text", "grade-wrong-score",
     "grade-unbound-claim", "grade-wrong-source", "grade-valid-claim", "grade-unestablished-claim",
     "placement", "dispute", "draft-gap", "inspection"],
)
async def test_approval_is_not_a_raw_receipt(manuscript, provider, monkeypatch, arm):
    original = provider.answer
    captured = {}
    ids = {}
    wires = []

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system:
            if arm.startswith("mixed-"):
                alt = deepcopy(reply["candidates"][0])
                alt["judgment"] = "两种声音的反差给等候留下层次。"
                reply["candidates"].append(alt)
            elif arm == "draft-gap":
                reply["gaps"] = [EXTRA]
                reply["gap_requests"] = [
                    {"purpose": "context", "criterion_ids": [payload["task"]["standards"][0]["id"]],
                     "sources": [{"ref": "p1", "quote": "雨还在下。", "start": 0}]},
                    {"purpose": EXTRA}, None,
                ]
        if name == "Draft" and arm == "inspection" and reply.get("inspections"):
            reply["inspections"][0].update(status="insufficient", reason=EXTRA)
        if name == "Checks" and payload["candidates"][0]["id"].startswith("commercial."):
            ids["commercial"] = [c["id"] for c in payload["candidates"]]
            if arm in {"supported", "pending", "withdrawn"}:
                reply["checks"][0]["reason"] = EXTRA
                if arm != "supported":
                    reply["checks"][0].update(support=False, verdict=arm)
            if arm == "approved-echo":
                reply["checks"][0]["reason"] = payload["candidates"][0]["effect"]
            if arm == "mixed-malformed":
                reply["checks"][1]["support"] = "false"
            if arm == "mixed-null":
                reply["checks"][1] = None
            if arm == "mixed-duplicate":
                reply["checks"].append(deepcopy(reply["checks"][1]))
            if arm == "mixed-unknown":
                reply["checks"][1]["id"] = EXTRA
            if arm == "mixed-missing":
                reply["checks"].pop()
            if arm == "mixed-whitespace-id":
                reply["checks"][1]["id"] += " "
            if arm == "outer-missing":
                reply.pop("checks")
            if arm == "outer-wrong":
                reply["checks"] = {}
        if (name == "Grading" and payload["verified"][0]["id"].startswith("commercial.")
                and arm.startswith("grade-")):
            reply["assessments"][0]["reason"] = GRADE if arm in {"grade-valid-claim", "grade-unestablished-claim"} else EXTRA
        if name == "Selection":
            for row in reply["score_reviews"]:
                if row["opinion_id"].startswith("commercial."):
                    if arm == "grade-veto":
                        row.update(verdict="contradicted", reason=EXTRA)
                    elif arm == "grade-no-audit":
                        row.pop("audit")
                    elif arm == "grade-malformed-audit":
                        row["audit"] = {"score": "7"}
                    elif arm == "grade-unsafe-audit":
                        row["reason"] = "可改写为：「屋檐下的青瓷忽然裂开。」"
                    elif arm == "grade-wrong-text":
                        row["audit"]["text"] = "另一条理由"
                    elif arm == "grade-wrong-score":
                        row["audit"]["score"] = 6
                    elif arm in {"grade-unbound-claim", "grade-wrong-source", "grade-valid-claim",
                                 "grade-unestablished-claim"}:
                        if arm == "grade-valid-claim":
                            # The exact same lawful editorial reason, now with
                            # the actually admitted clock premise and full
                            # source. Do not invent a further objective event
                            # merely from the noun '雨声' in the aesthetic reason.
                            packet = next(p for p in payload["entries"] if p["id"] == row["opinion_id"])
                            premise = packet["facts"][0]
                            source = packet["reason_sources"][premise["source"]]
                            row["audit"]["claims"] = [{
                                "assertion": "钟声缺席",
                                "fact": {k: v for k, v in premise.items() if k != "source"},
                                "relation": "supported",
                                "sources": [{"source_id": source["source_id"], "start": 0, "quote": source["quote"]}],
                            }]
                        else:
                            # The former fixture's exact self-reported new
                            # fact and real source are retained as a rejection
                            # control: a located phrase is not proof of a new
                            # structured factual assertion.
                            located = arm == "grade-unestablished-claim"
                            row["audit"]["claims"] = [{
                                "assertion": "雨声" if located else EXTRA,
                                "fact": {"subject": "雨" if located else "旧仓", "predicate": "下" if located else "交出",
                                         "object": "雨" if located else "白瓷", "time": "当前", "channel": "objective",
                                         "positive": True},
                                "relation": "supported",
                                "sources": [] if arm == "grade-unbound-claim" else [{
                                    "source_id": "source.0" if located else "source.999",
                                    "start": 0, "quote": "雨还在下。" if located else EXTRA,
                                }],
                            }]
            if arm == "placement":
                reply["placements"][0]["reason"] = EXTRA
            if arm == "dispute":
                reply["disputes"] = [{"ids": [payload["entries"][0]["id"]], "reason": EXTRA}]
        return reply

    provider.answer = answer
    real = provider.respond

    async def receive(request):
        r = await real(request)
        j = r.json()
        value = json.loads(j["choices"][0]["message"]["content"])
        # Both actual private parsed value and original UTF8 must survive.
        content = json.dumps(value, ensure_ascii=False, indent=2)
        j["choices"][0]["message"]["content"] = content
        wires.append((value, content))
        return httpx.Response(200, json=j)

    monkeypatch.setattr(gateway, "httpx", SimpleNamespace(
        HTTPError=httpx.HTTPError, Timeout=httpx.Timeout,
        AsyncClient=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(receive), **kw),
    ))
    report = await begin(manuscript)
    client, path, _ = manuscript
    trace = (await client.get(route_for(manuscript, report) + "/trace")).json()
    assert EXTRA not in str(report) and EXTRA not in str(trace)
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = UUID(path.split("/")[-1])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book)
        ctx = SimpleNamespace(db=db, owner_id=owner, book_id=book)
        for call, (value, content) in zip(trace["calls"], wires, strict=True):
            if call["status"] == "received":
                saved = await latest(ctx, UUID(report["run_id"]), "answer", call["key"])
                wire = await latest(ctx, UUID(report["run_id"]), "answer_wire", call["key"])
                assert saved.payload == value
                assert base64.b64decode(wire.payload["content_b64"]) == content.encode()
                assert call["raw_wire_sha256"] == digest(content.encode())
                captured[call["key"]] = saved.payload
    if arm.startswith("outer-"):
        assert report["status"] == "failed" and not trace["reports"] and not report["first_screen"]
        assert trace["calls"][-1]["status"] == "invalid"
        return
    assert len(trace["reports"]) == 1, (report["status"], report["error"], [(c["key"], c["status"]) for c in trace["calls"]])
    assert any(f["route"] == "literary" and f["status"] == "verified" for f in report["findings"]) or arm == "dispute"
    if arm in {"supported", "approved-echo", "grade-valid-claim"}:
        assert report["status"] == "complete" and len(report["first_screen"]) == 2
    if arm == "placement":
        assert report["status"] == "partial" and len(report["first_screen"]) == 2
        assert all(grade["score"] == 7 for grade in report["assessments"])
        assert any("排序理由" in gap for gap in report["gaps"])
    if arm == "approved-echo":
        commercial = next(f for f in report["findings"] if f["route"] == "commercial")
        assert commercial["reason"] == commercial["effect"]
    if arm == "supported":
        commercial = next(f for f in report["findings"] if f["route"] == "commercial")
        assert commercial["priority_reason"] in commercial["reason"]
        assert any(EXTRA in str(v) for v in captured.values())
    if arm.startswith("mixed-"):
        assert report["status"] == "partial"
        commercial = {f["id"]: f for f in report["findings"] if f["route"] == "commercial"}
        good, bad = ids["commercial"]
        assert commercial[good]["status"] == "verified" and commercial[bad]["status"] == "pending"
        assert good in report["first_screen"] and bad not in report["first_screen"]
        assert all(bad not in grade["finding_ids"] for grade in report["assessments"])
        proof = next(s for s in trace["seals"] if s["stage"] == "checked" and s["route"] == "commercial")
        assert any(c["id"] == good and c["disposition"] == "received" for c in proof["checks"])
        assert any(c["disposition"] == "held" for c in proof["checks"])
    if arm.startswith("grade-"):
        grade = next(g for g in report["assessments"] if g["route"] == "commercial")
        proof = next(s for s in trace["seals"] if s["stage"] == "submitted" and s["route"] == "commercial")
        assert all("score" not in g and "reason" not in g for g in proof["assessments"])
        if arm == "grade-valid-claim":
            assert grade["score"] == 7 and grade["reason"] == GRADE
        else:
            assert grade["score"] is None and len(report["first_screen"]) == 2
            assert "暂停评分" in grade["reason"]
            if arm == "grade-unestablished-claim":
                assert GRADE not in str(report) and GRADE not in str(trace)
                assert any(GRADE in str(v) for v in captured.values())
            else:
                assert any(EXTRA in str(v) for v in captured.values())
    if arm == "draft-gap":
        assert report["status"] == "partial"
        assert any("待补上下文" in g and "已定位原文 1 处" in g for g in report["gaps"])
        proof = next(s["reported_gaps"] for s in trace["seals"] if s["stage"] == "numbered"
                     and s["route"] == "commercial")
        assert proof["requests"][0]["sources"][0]["quote"] == "雨还在下。"
        assert proof["requests"][0]["status"] == "reported_unresolved"
        assert all(row["status"] == "held" for row in proof["requests"][1:])
    if arm == "inspection":
        assert report["status"] == "partial"
        assert any("核查材料不足" in g for g in report["gaps"])


@pytest.mark.parametrize("field", ["reason", "common", "difference"])
async def test_ruling_explanation_is_projected_after_real_grounding(manuscript, provider, field):
    first = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Ruling":
            reply[field] = EXTRA
        return reply

    provider.answer = answer
    result = await trigger(manuscript, first, target_id=first["first_screen"][0],
                           kind="challenge", message="请核对本处原文。")
    assert result["status"] == "complete"
    assert result["verdict"]["decision"] == "uphold"
    trace = (await manuscript[0].get(route_for(manuscript, result) + "/trace")).json()
    assert EXTRA not in str(trace) and EXTRA not in str(result)
    assert result["verdict"]["evidence"]
    assert first["findings"][0]["priority_reason"] in result["verdict"]["reason"]
