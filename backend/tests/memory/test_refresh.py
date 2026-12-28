import pytest
from sqlalchemy import func, select

from app.memory.local import cues
from app.memory.models import Batch
from app.memory.store import coverage, observations, window
from app.memory.worker import run
from app.platform import Job, Stale


async def test_coalescing_and_late_worker_do_not_restore_old_evidence(book):
    first = await book.append("程宁决定进山，罗山执行。")
    old = await book.start()
    await book.append("第二天，石锁碎成两片。")
    with pytest.raises(Stale):
        await book.perform(old)
    job = await book.work()
    async with book.context() as ctx:
        assert len(await coverage(ctx)) == 2
        assert ctx.book.memory_version == 1
        assert not await ctx.db.scalar(select(Job.id).where(Job.kind == "memory.extract"))
        rows = [r async for r in observations(ctx, await window(ctx))]
        choice = next(r for r in rows if r["kind"] == "choice")
        assert (choice["decider"], choice["executor"]) == ("程宁", "罗山")
    await book.save(first, "程宁谎称进山。")
    async with book.context() as ctx:
        assert len(await coverage(ctx)) == 1
        assert not any(
            r["kind"] == "choice" for r in [r async for r in observations(ctx, await window(ctx))]
        )
    with pytest.raises(Stale):
        await run(job)
    await book.work()
    async with book.context() as ctx:
        assert await ctx.db.scalar(select(func.count()).select_from(Batch)) == 3
        assert len(await coverage(ctx)) == 2
        assert ctx.book.memory_version == 2
    assert (await book.post("consent", enabled=True)).status_code == 503


def test_candidates_keep_speaker_distinct_from_recipient_and_goal_from_name():
    assert not any(x["kind"] == "person" for x in cues("又提起夺回水源。"))
    assert (
        next(x for x in cues("宁海没听清撤离命令。") if x["kind"] == "knowledge")["state"]
        == "missed"
    )


async def test_authorization_and_bounded_continuation(book, offline):
    await book.append("余程决定南下。")
    await book.append("南岸有灯。")
    await book.work()
    assert not offline.inputs
    assert (await book.post("consent", enabled=True)).status_code == 200
    job = await book.work("memory.extract")
    assert (job.available_at - job.created_at).total_seconds() >= 60
    assert len(offline.inputs) == 1
    await book.work("memory.extract")
    async with book.context() as ctx:
        assert len(await coverage(ctx)) == 4
        assert not await ctx.db.scalar(select(Job.id).where(Job.status == "pending"))
    assert len(offline.inputs) == 2


async def test_revoke_while_first_window_is_away(book, offline):
    await book.append("陆鸣决定回家。" * 1150)
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200

    async def revoke():
        assert (await book.post("consent", enabled=False)).status_code == 200

    offline.after = revoke
    with pytest.raises(Stale):
        await book.work("memory.extract")
    assert len(offline.inputs) == 1
    async with book.context() as ctx:
        assert len(await coverage(ctx)) == 1


@pytest.mark.parametrize("unknown", [False, True])
async def test_wrong_quote_and_unaccounted_calls_are_not_automatic_retries(book, offline, unknown):
    from app.editorial.policy import ModelFailure
    from app.platform import ExternalUncertain

    await book.append("陆鸣决定回家。")
    await book.work()
    if unknown:
        offline.response = None
    else:
        offline.response["observations"] = [
            {
                "kind": "person",
                "name": "刘英",
                "summary": "开门",
                "evidence": [{"ref": "p1", "quote": "刘英开门。"}],
            }
        ]
    for _ in range(2):
        assert (await book.post("consent", enabled=True)).status_code == 200
        with pytest.raises(ExternalUncertain if unknown else ModelFailure):
            await book.work("memory.extract")
    assert len(offline.inputs) == 1
    async with book.context() as ctx:
        assert len(await coverage(ctx)) == 1


async def test_authorized_model_projects_only_witnessed_fields(book, offline):
    first = await book.append("季照藏起一张旧票。", "无人看见。")
    await book.work()
    offline.response = {
        "summary": "旧票的持有人仍未公开。",
        "observations": [
            {
                "kind": "person",
                "name": "季照",
                "state": "appearance",
                "summary": "藏票人",
                "evidence": [{"ref": "p1", "quote": "季照藏起一张旧票。"}],
            },
            {
                "kind": "thread",
                "name": "隐瞒去向",
                "category": "暗线",
                "people": ["季照"],
                "state": "action",
                "summary": "藏匿物证改变他人的选项。",
                "before": "尚可查票",
                "after": "票已被藏",
                "evidence": [{"ref": "p1", "quote": "藏起一张旧票。"}],
            },
            {
                "kind": "hook",
                "name": "藏票原因",
                "state": "partial",
                "summary": "藏票已证，动机仍未披露。",
                "evidence": [{"ref": "p1", "quote": "旧票"}],
            },
            {
                "kind": "alert",
                "name": "可能的目击者",
                "category": "conflict",
                "summary": "需要核查谁看到",
                "evidence": [{"ref": "p2", "quote": "无人看见。"}],
            },
            {
                "kind": "alias",
                "name": "名字未出现",
                "target": "季照",
                "modality": "fact",
                "summary": "身份假设",
                "evidence": [{"ref": "p1", "quote": "季照"}],
            },
        ],
        "questions": ["旧票所属是否影响判断？"],
        "gaps": [],
    }
    assert (await book.post("consent", enabled=True)).status_code == 200
    await book.work("memory.extract")
    result = await book.get("/memory")
    assert result["threads"][0]["events"][0]["after"] == "票已被藏"
    assert result["threads"][0]["events"][0]["evidence"][0]["chapter_id"] == first["id"]
    assert result["progress"]["model_done"] == 1
    assert result["alerts"][0]["kind"] == "doubt"
    assert result["hooks"][0]["state"] == "partial"
    assert next(p for p in result["people"] if p["name"] == "季照")["aliases"] == []
    assert result["questions"] == offline.response["questions"]


async def test_content_change_does_not_restart_unreconciled_paid_work(book, offline):
    await book.append("肖青起身。")
    await book.work()
    assert (await book.post("consent", enabled=True)).status_code == 200
    offline.response = None
    from app.platform import ExternalUncertain

    with pytest.raises(ExternalUncertain):
        await book.work("memory.extract")
    await book.append("另一天。")
    await book.work()
    async with book.context() as ctx:
        assert not await ctx.db.scalar(
            select(Job.id).where(Job.kind == "memory.extract", Job.status == "pending")
        )
    assert len(offline.inputs) == 1
    assert any("费用待核" in gap for gap in (await book.get("/memory"))["progress"]["gaps"])
