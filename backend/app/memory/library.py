"""Current book or prefix, with candid local and licensed coverage ledgers."""

from sqlalchemy import select

from app.platform import Job

from .boundaries import visible_pairs
from .models import Entry
from .projection import projection
from .store import consent, corrections, coverage, entry, observations, scoped, versions


async def load(ctx, view, *, before_day=None):
    changes = [] if view.restricted else await corrections(ctx, view)
    rows = [r async for r in observations(ctx, view, include_scenes=False, before_day=before_day)]
    if view.restricted and any(r["kind"] == "goal" for r in rows):
        # A prefix cannot import private author edits. Only suppress the exact
        # edition-specific observation IDs, without replaying any later text.
        dismissed = set(
            await ctx.db.scalars(
                select(Entry.payload["id"].as_string()).where(
                    scoped(ctx, Entry),
                    Entry.kind == "correct",
                    Entry.payload["kind"].as_string() == "goals",
                    Entry.payload["action"].as_string() == "dismiss",
                )
            )
        )
        rows = [r for r in rows if r["kind"] != "goal" or r["id"] not in dismissed]
    return projection(
        view, rows, changes, pairs=await visible_pairs(ctx, view, before_day=before_day)
    )


async def progress(ctx, lib):
    view = lib.view
    grant = None if view.restricted else await consent(ctx)
    batches = await coverage(ctx, view=view)
    done = failed = pending = semantic = scenes = 0
    gaps = lib.gaps.copy()
    outlines = []
    status = await ctx.db.scalar(
        select(Job.status)
        .where(scoped(ctx, Job), Job.kind == "memory.refresh", Job.revision == ctx.book.revision)
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    for item in view.chapters:
        cid = item["id"]
        local = batches.get((cid, "local"))
        model = batches.get((cid, "model"))
        if view.cut and view.cut["id"] == cid:
            done += 1
            scenes += sum(bool(p["text"].strip()) for p in view.cut["paragraphs"])
            gaps.append("末章按可见码点现场检索，未使用该章整章分析。")
        elif not local:
            if status in {"failed", "cancelled", "uncertain"}:
                failed += 1
            else:
                pending += 1
        else:
            done += 1
            scenes += local["scenes"]
        if model:
            semantic += 1
            for part in model["windows"]:
                gaps.extend(part.get("gaps", []))
                lib.questions.extend(part.get("questions", []))
                if part.get("summary"):
                    outlines.append(
                        {
                            "chapter_id": cid,
                            "volume_id": item["volume_id"],
                            "first": part["first"],
                            "last": part["last"],
                            "summary": part["summary"],
                        }
                    )
    if pending:
        gaps.append(f"待整理 {pending} 章，现稿原句仍可查。")
    if failed:
        gaps.append(f"{failed} 章本地整理未成功，请核对任务记录。")
    if (
        grant
        and (failure := await entry(ctx, "extract_error"))
        and failure.payload["approval"] == str(grant.scope_id)
        and semantic < done
    ):
        gaps.append(failure.payload["reason"])
    if semantic < done:
        gaps.append(
            f"本地索引覆盖 {done} 章，模型已整理 {semantic} 章。未深读范围仅提供线索，不据此断言缺失。"
        )
    total = len(view.chapters)
    if total != done + pending + failed:
        raise ValueError("整理清单缺项或重计")
    return {
        "total": total,
        "done": done,
        "pending": pending,
        "failed": failed,
        "model_done": semantic,
        "outlines": outlines,
        "scenes": scenes,
        "gaps": list(dict.fromkeys(gaps)),
    }


async def overview(ctx, lib, *, incomplete=False):
    counts = await progress(ctx, lib)
    if incomplete or counts["pending"] or counts["failed"]:
        for alert in lib.bucket("alerts").values():
            if alert["kind"] == "conflict" and alert.get("source") == "comparison":
                alert["kind"] = "doubt"
                alert["reason"] = "部分章节尚未完成整理，仍须核对例外与先后。"
    people = lib.bucket("person")
    threads = lib.bucket("thread")
    open_hooks = sum(h["state"] != "paid" for h in lib.bucket("hook").values())
    summary = (
        f"已索引 {counts['done']}/{counts['total']} 章，定位 {len(people)} 位人物候选、"
        f"{len(threads)} 条故事线，{open_hooks} 项期待尚未标记全部兑现。"
    )
    outlines = counts.pop("outlines")
    if outlines:
        start = outlines[0]["summary"][:180]
        end = outlines[-1]["summary"][:180]
        summary += " 已整理范围开头写到" + start
        if len(outlines) > 1:
            summary += " 最近进展为" + end
    return {
        **versions(ctx),
        "outlines": outlines,
        **lib.describe(),
        "summary": summary,
        "progress": counts,
        "questions": list(dict.fromkeys(lib.questions)),
        "model_enabled": bool(await consent(ctx)) if not lib.view.restricted else False,
    }
