"""Book-scoped run state. Manuscript editions and every report revision are immutable."""

from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.models import Staged, Upload
from app.platform import Job, chapter, enqueue, manifest

from .contracts import Feedback, Followup, Grant, ReviewRequest
from .editions import effective_task
from .policy import (
    REVIEW_TEMPLATE,
    ModelBlocked,
    authorize,
    check_sources,
    digest,
    once_step,
    settings_ref,
)
from .reading import ScopeError, select_chapters, selection_bounds
from .store import append, latest, now, records
from .verification import blind_focus

IN_PROGRESS = {"queued", "running"}
ADJUDICATION_KINDS = {"challenge", "verify"}
PROTOCOL_RESELECT = "旧版报告仍可查看，请先按当前审阅协议重新审读，再发起质疑或复核"


def adjudication_protocol_matches(parent, kind):
    return kind not in ADJUDICATION_KINDS or parent.get("template") == REVIEW_TEMPLATE
EMPTY_REPORT = {
    "first_screen": [],
    "findings": [],
    "assessments": [],
    "changes": [],
    "gaps": [],
    "simulation": None,
    "verdict": None,
}


async def change(ctx, scope, old, /, **changes):
    return await append(ctx, scope, "state", {**old.payload, **changes}, rev=old.rev + 1)


def stale(ctx, state):
    return (
        state["revision"] != ctx.book.revision or state["memory_version"] != ctx.book.memory_version
    )


async def status(ctx, row):
    state = row.payload
    if stale(ctx, state):
        return {
            **state,
            "status": "stale",
            "error": "正文、目录、作者资料或记忆已变更，仅供历史查阅",
        }
    if state["status"] in IN_PROGRESS and state["job_id"]:
        job = await ctx.db.get(Job, UUID(state["job_id"]))
        if not job or job.book_id != ctx.book_id or job.owner_id != ctx.owner_id:
            raise HTTPException(409, "无法核对审阅任务，请勿重复发起")
        if job.status in {"failed", "stale", "uncertain", "cancelled"}:
            return {
                **state,
                "status": job.status,
                "error": job.error or "任务未完成，请核查运行记录",
            }
    return state


async def lookup(ctx, run_id):
    row = await latest(ctx, run_id, "state")
    if not row:
        raise HTTPException(404, "未找到审阅记录")
    return row


async def require_current(ctx, run_id, revision, *, historical=False):
    row = await lookup(ctx, run_id)
    if (not historical and stale(ctx, row.payload)) or row.payload["report_revision"] != revision:
        raise HTTPException(
            409,
            "稿件或裁定版次已变化，请刷新对照",
            headers={
                "X-Report-Revision": str(row.payload["report_revision"]),
                "X-Review-Reselect": "required",
            },
        )
    return row


async def current_report(ctx, run_id):
    record = await latest(ctx, run_id, "report")
    return record.payload if record else EMPTY_REPORT


def target_of(report, target_id):
    for obj in report["findings"] + report["assessments"]:
        if obj["id"] == target_id:
            return obj
    raise HTTPException(422, "意见或评分不属于这一版报告")


async def receipts(ctx, run_id):
    events = await records(ctx, run_id, "call")
    return list({call["id"]: call for call in events}.values())


async def comparison_queues(ctx, run_id):
    queues = []
    for plan in await records(ctx, run_id, "comparisons"):
        if not plan["items"]:
            continue
        cursor = await latest(ctx, run_id, "progress", "compare." + plan["route"])
        completed = cursor.rev if cursor else 0
        if not 0 <= completed <= len(plan["items"]):
            raise HTTPException(409, "场景比较回执超过冻结清单")
        queues.append(
            {
                **plan,
                "completed": completed,
                "remaining": [item["id"] for item in plan["items"][completed:]],
            }
        )
    return queues


async def detail(ctx, run_id):
    state = await status(ctx, await lookup(ctx, run_id))
    plan = await latest(ctx, run_id, "plan")
    report = await current_report(ctx, run_id)
    calls = await receipts(ctx, run_id)
    usage = {"calls": len(calls), "unknown": sum(c["input_tokens"] is None for c in calls)}
    for field in ["input_tokens", "output_tokens"]:
        usage[field] = sum(c[field] for c in calls if c[field] is not None)
    spend = await latest(ctx, run_id, "spend", "run")
    if spend:
        usage["remaining_tokens"] = max(0, state["request"]["max_tokens"] - spend.payload["tokens"])
        usage["reserved_or_spent_cny"] = spend.payload["cny"]
    feedback = await records(ctx, run_id, "feedback")
    coverage = []
    if plan:
        work = [(route, plan.payload["labels"]) for route in plan.payload["routes"]]
        if prefix := plan.payload.get("prefix_labels"):
            work.extend((route + ".prefix", prefix) for route in plan.payload["routes"])
        for route, labels in work:
            progress = await latest(ctx, run_id, "progress", route)
            completed = progress.payload["completed"] if progress else 0
            coverage.append(
                {
                    "route": route,
                    "total": len(labels),
                    "completed": completed,
                    "missing": labels[completed:],
                }
            )
    labels = {
        "literary": "文学",
        "commercial": "商业",
        "focused": "专项",
        "free": "开放",
        "independent": "复核",
    }
    for queue in await comparison_queues(ctx, run_id):
        completed = queue["completed"]
        pending = queue["items"][completed:]
        coverage.append(
            {
                "route": labels[queue["route"]] + "场景比较",
                "total": len(queue["items"]),
                "completed": completed,
                "missing": [
                    f"{item['intervals'][0][0]} 至 {item['intervals'][-1][0]} · {'、'.join(item['subjects'])}"
                    for item in pending
                ],
            }
        )
    preview = await latest(ctx, run_id, "preview") if not state["report_revision"] else None
    if preview:
        report = preview.payload
    # Read once more after multi-row materialization. A concurrent adjudication
    # cannot mix a superseded report and the latest version number.
    await ctx.lock()
    fresh = await lookup(ctx, run_id)
    state = (
        await status(ctx, fresh)
        if fresh.payload["report_revision"] == state["report_revision"]
        else state
    )
    if fresh.payload["report_revision"] != state["report_revision"]:
        raise HTTPException(409, "报告刚刚更新，请刷新后再查看")
    if state["status"] == "stale":
        report = {
            **report,
            "first_screen": [],
            "front": [],
            "gaps": [state["error"], *report["gaps"]],
        }
    verification = "none"
    if state["kind"] == "verify":
        verification = "pending" if state["status"] in IN_PROGRESS else "incomplete"
        if report.get("verification") == "complete" and state["status"] in {"complete", "partial"}:
            verification = "complete"
    return {
        **state,
        **report,
        "verification": verification,
        "request": state["request"],
        "coverage": coverage,
        "usage": usage,
        "feedback": feedback,
    }


def operation_key(path, command):
    explicit = sorted(command.model_fields_set & {"goal", "criteria"})
    # A grant without the new optional fields must retain its previous replay key.
    body = command.model_dump(mode="json")
    if body.get("memory_version") is None:
        body.pop("memory_version", None)
    if isinstance(command, Followup) and command.revision is None:
        body.pop("revision", None)
    fields = [path, body]
    return digest([*fields, explicit] if explicit else fields)


async def replay(ctx, path, command):
    await ctx.lock()
    record = await latest(ctx, command.operation_id, "operation")
    if not record:
        if isinstance(command, (Followup, ReviewRequest)):
            require_consented_snapshot(command, ctx.book.revision, ctx.book.memory_version)
        return None
    if record.payload["hash"] != operation_key(path, command):
        raise HTTPException(409, "操作号已用于另一项请求")
    return UUID(record.payload["run_id"])


async def remember(ctx, path, command, run_id):
    await append(
        ctx,
        command.operation_id,
        "operation",
        {"hash": operation_key(path, command), "run_id": str(run_id)},
    )
    return await detail(ctx, run_id)


def purpose_for(kind):
    return {"verify": "verify", "reader": "reader"}.get(kind, "review")


async def schedule(ctx, run_id, state, grant: Grant):
    purpose = purpose_for(state["kind"])
    request = state["request"]
    if grant.allow_pro and purpose != "verify":
        raise HTTPException(422, "只有独立复核可明确指定 Pro")
    request = {
        **request,
        "allow_model": grant.allow_model,
        "allow_pro": grant.allow_pro,
        "max_tokens": grant.max_tokens,
    }
    updated = {**state, "request": request, "job_id": None, "stage": "authorization", "error": None}
    try:
        permit, rate = authorize(
            ctx.owner_id, ctx.book_id, purpose, grant.allow_model, grant.allow_pro
        )
        check_sources(ctx.owner_id, ctx.book_id, state.get("source_permissions", []))
    except ModelBlocked as exc:
        return {**updated, "status": "blocked", "error": str(exc)}
    ref = settings_ref(permit, rate)
    if state.get("policy_ref") and state["policy_ref"] != ref:
        raise HTTPException(409, "推理许可或模型配置已变化，请另建运行")
    if state.get("template") and state["template"] != REVIEW_TEMPLATE:
        raise HTTPException(409, "审阅协议已更新，请另建运行，旧版仍可查看")
    if state.get("failed_step"):
        retries = dict(state.get("retries", {}))
        step = state["failed_step"]
        if once_step(step):
            raise HTTPException(409, "首评附加核查已经停止，不允许重抽")
        if retries.get(step, 0) >= 2:
            raise HTTPException(409, "该步骤已两次重新核查，须另建运行")
        retries[step] = retries.get(step, 0) + 1
        updated.update(retries=retries, failed_step=None)
    batch = request["scope"] in {"volume", "range", "book", "storyline", "character"}
    job = await enqueue(
        ctx,
        kind="editorial.review",
        payload={"run_id": str(run_id)},
        key=f"{run_id}:{grant.operation_id}",
        queue="batch" if batch else "interactive",
    )
    return {
        **updated,
        "model": rate.alias,
        "policy_ref": ref,
        "job_id": str(job.id),
        "status": "queued",
        "stage": "queued",
        "template": REVIEW_TEMPLATE,
    }


async def check_evidence(ctx, req, catalog, feedback):
    target_ids, allowed = select_chapters(req, catalog)
    versions = {c["id"]: c["version"] for c in catalog["chapters"]}
    for ev in feedback.evidence:
        if ev.chapter_id is None:
            text = catalog["profile"].get("outline", "")
            if (
                req.scope != "outline"
                or ev.version != catalog["profile_version"]
                or ev.paragraph_id != "outline"
                or text[ev.start : ev.end] != ev.quote
            ):
                raise ScopeError("大纲反证不在当前计划版本中")
            continue
        cid = str(ev.chapter_id)
        if cid not in allowed or versions[cid] != ev.version:
            raise ScopeError("反证超出原范围或版本过期，请先核对查证范围")
        edition = await chapter(ctx, ev.chapter_id, ev.version)
        paras = edition["paragraphs"]
        position = next((i for i, p in enumerate(paras) if p["id"] == ev.paragraph_id), None)
        if position is None or paras[position]["text"][ev.start : ev.end] != ev.quote:
            raise ScopeError("所给反证与该版原文不符")
        if cid in target_ids and req.end and req.context != "book":
            begin, end = selection_bounds(req, paras)
            if (position, ev.end) > end or (
                req.context == "target" and (position, ev.start) < begin
            ):
                raise ScopeError("反证越过已授权选区或截止点")


def require_consented_snapshot(grant, revision, memory_version):
    if (grant.revision is not None and grant.revision != revision) or (
        grant.memory_version is not None and grant.memory_version != memory_version
    ):
        raise HTTPException(
            409,
            "作品目录、正文、目标或记忆已变化，请刷新并重新选择审阅范围",
            headers={"X-Review-Reselect": "required"},
        )


async def freeze(ctx, req: ReviewRequest, feedback: Feedback | None = None):
    catalog = await manifest(ctx)
    require_consented_snapshot(req, catalog["revision"], catalog["memory_version"])
    if req.scope == "book" or (req.scope != "outline" and req.context == "book"):
        warnings = await ctx.db.scalars(
            select(Upload.warnings).where(
                Upload.owner_id == ctx.owner_id,
                Upload.book_id == ctx.book_id,
                Upload.status == "ready",
            )
        )
        catalog["import_gaps"] = [
            f"导入时记录，需复核。{issue}" for batch in warnings for issue in batch
        ]
    try:
        target, allowed = select_chapters(req, catalog)
        if req.scope in {"chapter", "selection"}:
            edition = await chapter(ctx, req.chapter_id, req.version)
            selection_bounds(req, edition["paragraphs"])
        if feedback:
            await check_evidence(ctx, req, catalog, feedback)
    except ScopeError as exc:
        raise HTTPException(409 if "版本已更新" in str(exc) else 422, str(exc)) from None
    if req.scope != "outline" and "import_gaps" not in catalog and not req.end:
        # Never pass later chapter numbers, text or byte positions into a narrower reading.
        issues = await ctx.db.scalars(
            select(Staged.chapter_id)
            .join(Upload, Upload.id == Staged.upload_id)
            .where(
                Staged.owner_id == ctx.owner_id,
                Staged.book_id == ctx.book_id,
                Upload.status == "ready",
                Staged.parts["boundary_issue"].as_boolean().is_(True),
            )
        )
        visible = set(allowed)
        if any(str(chapter_id) in visible for chapter_id in issues):
            catalog["import_gaps"] = ["当前范围的分章或编号仍有疑点，请核对导入记录"]
            if req.scope == "chapter" and (req.mode == "reader" or req.context == "prefix"):
                # Only the endpoint can extend this read into unintended text.
                # Numbering gaps and older uploads have no uncertain line anchors.
                anchors = await ctx.db.scalar(
                    select(Staged.parts["uncertain_headings"]).where(
                        Staged.owner_id == ctx.owner_id,
                        Staged.book_id == ctx.book_id,
                        Staged.chapter_id == req.chapter_id,
                    )
                )
                if anchors and any(
                    p["id"] in anchors and digest(p["text"].encode()) == anchors[p["id"]]
                    for p in edition["paragraphs"]
                ):
                    raise HTTPException(
                        422,
                        "本章可能包含下一章。请选中要读到的文字，点“审选段”，"
                        "改选“本章”，勾选“只读到当前选段末尾”。",
                    )
    return {"catalog": catalog, "target": target, "context": allowed}


async def create(ctx, req, *, kind, parent_id=None, base=None, action=None):
    if parent_id and base and not adjudication_protocol_matches(base, kind):
        # Historical reports remain immutable and readable. A fresh full
        # rereview is permitted, but cannot promote legacy unreviewed prose
        # into a current-protocol adjudicated revision.
        raise HTTPException(409, PROTOCOL_RESELECT, headers={"X-Review-Reselect": "required"})
    run_id = uuid4()
    feedback = action if isinstance(action, Feedback) else None
    snapshot = await freeze(ctx, req, feedback)
    if parent_id and kind in {"verify", "challenge"} and stale(ctx, base):
        raise HTTPException(409, "原审阅的资料已变更，请另行重审")
    req, settings = effective_task(req, snapshot["catalog"], base, action)
    state = {
        "settings": settings,
        "run_id": str(run_id),
        "kind": kind,
        "scope": req.scope,
        "mode": req.mode,
        "chapter_id": str(req.chapter_id) if req.chapter_id else None,
        "version": req.version,
        "revision": ctx.book.revision,
        "memory_version": ctx.book.memory_version,
        "report_revision": 0,
        "parent_id": str(parent_id) if parent_id else None,
        "parent_revision": base["report_revision"] if base else None,
        "created_at": now(),
        "request": {
            **req.model_dump(mode="json"),
            "revision": ctx.book.revision,
            "memory_version": ctx.book.memory_version,
        },
        "model": None,
        "action": action.model_dump(mode="json") if action else None,
    }
    if kind == "verify":
        old = await current_report(ctx, parent_id)
        focus = target_of(old, action.target_id)
        state["focus"] = blind_focus(old, focus)
    if parent_id and base["report_revision"]:
        old = await current_report(ctx, parent_id)
        permissions = list(old.get("source_permissions", []))
        if not permissions:
            if not base.get("policy_ref") or not base["request"].get("allow_model"):
                raise HTTPException(409, "未找到原材料授权，须重新审阅")
            permissions = [
                {
                    "policy_ref": base["policy_ref"],
                    "purpose": purpose_for(base["kind"]),
                    "allow_pro": base["request"].get("allow_pro", False),
                }
            ]
        state["source_permissions"] = permissions
    if kind == "challenge":
        state["widened"] = base["request"]["context"] != req.context
    await append(ctx, run_id, "snapshot", snapshot)
    state = await schedule(ctx, run_id, state, req)
    await append(ctx, run_id, "state", state)
    return run_id
