"""Current/legacy report provenance at real ordinary-role API and queue boundaries."""
from types import SimpleNamespace
from uuid import UUID

import pytest
from test_worker import begin, command, run_queue

from app.db import bind_scope, sessions
from app.editorial.store import append, latest


async def mark_legacy(manuscript, report, template="editorial-21"):
    """Controlled test transition: an older persisted immutable state, not actual old user data."""
    client, path, _ = manuscript
    owner = UUID((await client.get("auth/me")).json()["id"])
    book = UUID(path.split("/")[-1])
    identity = UUID(report["run_id"])
    async with sessions().begin() as db:
        await bind_scope(db, owner, book)
        ctx = SimpleNamespace(db=db, owner_id=owner, book_id=book)
        prior = await latest(ctx, identity, "state")
        assert prior.payload["template"] == "editorial-32"
        await append(ctx, identity, "state", {**prior.payload, "template": template}, rev=prior.rev+1)


@pytest.mark.parametrize("legacy_template", ["editorial-21", "editorial-24", "editorial-25", "editorial-26", "editorial-27", "editorial-28", "editorial-29", "editorial-30", "editorial-31"])
async def test_legacy_report_is_readable_but_current_adjudication_requires_fresh_review(manuscript, provider, legacy_template):
    client, path, _ = manuscript
    report = await begin(manuscript)
    await mark_legacy(manuscript, report, legacy_template)
    url = path + "/reviews/" + report["run_id"]
    original = (await client.get(url)).raise_for_status().json()
    assert original["findings"] == report["findings"] and original["report_revision"] == 1
    target = report["first_screen"][0]
    calls = len(provider.calls)
    for action, fields in (
        ("feedback", {"kind": "challenge", "message": "核对原文字。"}),
        ("verify", {}),
    ):
        result = await client.post(url + "/" + action, json=command(
            report_revision=1, target_id=target, **fields
        ))
        assert result.status_code == 409 and result.headers["X-Review-Reselect"] == "required"
        assert len(provider.calls) == calls
    note = await client.post(url+"/feedback",json=command(report_revision=1,target_id=target,kind="keep"))
    assert note.status_code==200 and note.json()["report_revision"]==1
    new = await client.post(url+"/rereview",json=command(report_revision=1))
    assert new.status_code==200
    fresh = await run_queue(client,path,new.json())
    assert fresh["status"]=="complete" and fresh["run_id"]!=report["run_id"]
    historical = (await client.get(url+"/history")).raise_for_status().json()
    assert len(historical)==1 and historical[0]["findings"]==report["findings"]
    latest = await client.post(path+"/reviews/"+fresh["run_id"]+"/feedback",json=command(
        report_revision=1,target_id=fresh["first_screen"][0],kind="challenge",message="核对当前原文。"
    ))
    assert latest.status_code==200
    child = await run_queue(client,path,latest.json())
    assert child["status"]=="complete"


@pytest.mark.parametrize("action", ["feedback", "verify"])
async def test_dispatch_rechecks_parent_protocol_before_any_model_call(manuscript, provider, action):
    client,path,_=manuscript
    report=await begin(manuscript)
    url=path+"/reviews/"+report["run_id"]
    args={"kind":"challenge","message":"核对原文。"} if action=="feedback" else {}
    response=await client.post(url+"/"+action,json=command(
        report_revision=1,target_id=report["first_screen"][0],**args
    ))
    assert response.status_code==200 and response.json()["status"]=="queued"
    await mark_legacy(manuscript,report)
    count=len(provider.calls)
    child=await run_queue(client,path,response.json())
    assert child["status"]=="blocked" and child["report_revision"]==0 and len(provider.calls)==count
    history=(await client.get(url+"/history")).raise_for_status().json()
    assert len(history)==1 and history[0]["findings"]==report["findings"]
