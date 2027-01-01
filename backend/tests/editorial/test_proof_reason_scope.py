"""Independent source-aware temporal/universal proof reason control."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_adjudication import route_for
from test_boundaries import add_chapter
from test_proofs import reveal
from test_revisions import edit
from test_worker import begin, command, run_queue

from app.editorial import gateway
from benchmarks.review.m2_evidence import EvidenceAudit

QUOTE = "我认为这处借声音与环境描写：“雨还在下。”；这里没有说明钟声。"
NEW = "建议改写为：“草原上举起一只蓝色纸船。”"


@pytest.mark.parametrize("kind", ["earlier", "opportunity"])
@pytest.mark.parametrize("arm", ["bound", "new_prose", "unbound"])
async def test_source_bound_scope_proof_reason(manuscript, provider, kind, arm, monkeypatch):
    unsafe = arm != "bound"
    wire = []
    original = provider.respond

    async def receive(request):
        response = await original(request)
        wire.append({"request": request.content.decode(), "reply": response.json()})
        return response

    monkeypatch.setattr(gateway, "httpx", SimpleNamespace(
        HTTPError=httpx.HTTPError, Timeout=httpx.Timeout,
        AsyncClient=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(receive), **kw),
    ))
    if kind == "earlier":
        m = await edit(manuscript, "雨还在下。钟楼没有响。钟摆已拆下。")
        reveal(provider, "valid")
        before = provider.answer
        def answer(name,payload,system):
            response=before(name,payload,system)
            if name=="Earlier":
                response["evidence"] = [] if arm == "unbound" else [{"ref":"p1","quote":"雨还在下。","start":0}]
                response["reason"] = QUOTE + (NEW if arm == "new_prose" else "")
            return response
        provider.answer=answer
        result=await begin(m, mode="focused", criteria=["叙述距离"])
    else:
        m=await add_chapter(manuscript,"第二夜。钟楼没有响。")
        m=await add_chapter(m,"第三夜。小城没有钟声。")
        before=provider.answer
        def answer(name,payload,system):
            if name=="ProbeList":
                return {"queries":[]}
            if name=="Opportunity":
                row=payload["core"][0]
                reason="逐段核对本次机会"
                if row["ref"]=="p1":
                    reason = QUOTE + (NEW if arm == "new_prose" else "")
                return {"status":"supports","reason":reason,
                        "evidence":[] if row["ref"] == "p1" and arm == "unbound"
                        else [{"ref":row["ref"],"quote":row["text"]}]}
            result=before(name,payload,system)
            if name=="Read":
                result["scenes"][0]["opportunity"]="unchanged"
            if name=="Draft":
                if "comparison" not in payload["observations"] or len(payload["core"])!=2:
                    result["candidates"]=[]
                else:
                    result["candidates"][0].update(
                        extent="whole",judgment="每个约定的夜晚，钟楼始终沉默。",
                        evidence=[{"ref":ref,"quote":"钟楼没有响。"} for ref in ["p1","p2"]])
            return result
        provider.answer=answer
        client,path,_=m
        q=await client.post(path+"/reviews",json=command(scope="book",context="target",mode="focused",criteria=["叙述距离"]))
        assert q.status_code==200
        result=await run_queue(client,path,q.json())
    trace=(await m[0].get(route_for(m,result)+"/trace")).raise_for_status().json()
    if location := os.environ.get("PROOF_DATA"):
        root = Path(location)
        (root/f"{kind}-{arm}.json").write_text(json.dumps({"report":result,"trace":trace,
            "calls":provider.calls,"wire":wire,"reason":QUOTE,"arm":arm},ensure_ascii=False,indent=2))
    assert NEW not in str(result) and NEW not in str(trace)
    if unsafe:
        assert result["status"]!="complete" and not result["first_screen"]
    else:
        assert result["status"]=="complete" and result["first_screen"], (result["status"],result["error"],result["gaps"])
        from app.editorial.policy import digest
        proof = next(d for d in trace["dependencies"] if d["stage"] == (
            "first_proof" if kind == "earlier" else "whole_proof"))
        assert proof["verified"]
        entries = proof["windows"] if kind == "earlier" else proof["opportunities"]
        assert any(e.get("reason_hash") == digest(QUOTE) and e["evidence"] for e in entries)
        assert QUOTE not in str(trace) and QUOTE not in str(result)
        if kind == "earlier":
            # Exercise the actual candidate source audit's PrefixReplay on
            # the real captured product receipt, not a fabricated expected result.
            audit = EvidenceAudit(m[2], result, trace, wire)
            for finding in result["findings"]:
                audit.verify(finding)
