"""Freeze the effective task independently of mutable book defaults and report revisions."""

from fastapi import HTTPException
from pydantic import ValidationError

from .contracts import EffectiveSettings, IntentChoice, ReviewRequest
from .policy import ModelFailure
from .standards import goal_parts, resolve_standards

FRONT_LIMITS = {"judgment": 32, "effect": 42, "condition": 42, "priority_reason": 42, "cost": 42}


def effective_task(req, catalog, base=None, action=None):
    # Preserve the submitted command for idempotent replay after normalization.
    req = req.model_copy(deep=True)
    previous = (base or {}).get("settings")
    profile = catalog["profile"]

    goal = profile.get("goal", "")
    goal_source = "book"
    selection = req.criteria if "criteria" in req.model_fields_set else None
    prior = previous.get("intent") if previous else None
    if previous:
        goal_source = prior["source"] if prior else previous["goal_source"]
        if goal_source != "book":
            goal = prior["original"] if prior else previous["goal"]
        selection = previous.get(
            "criteria_selection",
            None if previous["criteria_source"] == "book" else previous["criteria"],
        )
    elif "goal" in req.model_fields_set:
        goal = req.goal
        goal_source = "override" if goal else "cleared"
    changed_goal = getattr(action, "kind", None) == "goal"
    if changed_goal:
        goal, goal_source = action.message, "feedback"
    if req.standard_options and previous:
        # A feedback change can supersede the parent's original request.
        choices = {}
        if prior and not changed_goal and prior["original"] == goal:
            choices = {
                key: prior[key]["text"]
                for key in ("effect", "check")
                if prior[key]["source"] in {"author", "removed"}
            }
        req.standard_options.intent = IntentChoice(**choices) if choices else None
    intent = (
        goal_parts(
            goal,
            catalog["profile_version"],
            req.standard_options.intent if req.standard_options else None,
            goal_source,
        )
        if req.mode != "reader"
        else None
    )
    if intent and goal != intent["effective"]:
        goal = intent["effective"]
        goal_source = "override" if goal else "cleared"
    rules = resolve_standards(req, catalog, goal, selection)
    criteria = rules["criteria"]
    if req.mode == "focused" and not criteria:
        raise HTTPException(422, "专项审稿须指定标准，当前书级标准为空")
    changed = previous and (
        previous["goal"] != goal
        or previous["criteria"] != criteria
        or previous["goal_source"] != goal_source
        or previous["criteria_source"] != rules["criteria_source"]
        or previous.get("standards") != rules["standards"]
    )
    settings = EffectiveSettings(
        version=previous["version"] + int(bool(changed)) if previous else 1,
        profile_version=catalog["profile_version"],
        goal=goal,
        goal_source=goal_source,
        criteria=criteria,
        criteria_source=rules["criteria_source"],
        criteria_selection=selection,
        standards=rules["standards"],
        changes=rules["changes"],
        intent=intent,
    )
    # Sending the preview's version fence alone must not split stability history.
    options = req.standard_options
    if options and not (options.person or options.edits or options.removals or options.intent):
        req.standard_options = None
    try:
        request = ReviewRequest.model_validate(
            {**req.model_dump(), "goal": goal, "criteria": criteria}
        )
    except ValidationError:
        raise HTTPException(
            422, "有效目标或评价标准超出本次可用范围，请缩短或仅覆盖本次设置"
        ) from None
    return request, settings.model_dump(mode="json")


def public_front(report):
    """Render only verbatim checked fields. A long item remains linked in full."""
    entries = []
    findings = {f["id"]: f for f in report["findings"]}
    for identity in report["first_screen"]:
        finding = findings.get(identity)
        if not finding or finding["status"] != "verified" or not finding["evidence"]:
            raise ModelFailure("首屏引用的意见没有有效依据")
        fields = {k: finding[k] for k in FRONT_LIMITS}
        quote = finding["evidence"][0]["quote"]
        if (
            len(quote) > 42
            or sum(len(v) for v in fields.values()) > 165
            or any(len(v) > FRONT_LIMITS[k] for k, v in fields.items())
        ):
            report["gaps"].append("首屏主意见过长，保留完整原文与取舍，请查看该意见的全文")
            continue
        entries.append({"id": identity, "quote": quote, **fields})
    report["front"] = entries
    report["gaps"] = list(dict.fromkeys(report["gaps"]))


def differences(before, after, affected):
    previous = {a["id"]: a for a in before}
    changes = []
    for new in after:
        old = previous.pop(new["id"], None)
        if old and (old["route"], old["dimension"]) != (new["route"], new["dimension"]):
            raise ModelFailure("改判改变了评分对象，已阻止发布")
        changes.append(
            {
                "id": new["id"],
                "route": new["route"],
                "dimension": new["dimension"],
                "previous_score": old["score"] if old else None,
                "new_score": new["score"],
                "previous_reason": old["reason"] if old else "本版新增此标准，原版未设置",
                "new_reason": new["reason"],
                "affected": new["id"] in affected or old != new,
            }
        )
    if previous or len({a["id"] for a in after}) != len(after):
        raise ModelFailure("改判缺少原评分维度或编号重复，无法核对历史")
    return changes
