"""Measure known materials with the same serialization and token reserves used for sending."""

from decimal import Decimal

from .anchors import adjoining_text
from .assessment import QUERY, SCORE, Draft, Grading, check_contract, draft_instruction
from .discovery import form_checks, local_checks, needs_forms, standards
from .first_read import Contrast, Impression, ReadIntake, read_instruction
from .gateway import serialize
from .policy import ModelBlocked, authorize, settings_ref
from .read_guard import READ_AUDIT, ReadDiscovery
from .reading import tail, windows
from .rubric import dimensions
from .runs import purpose_for
from .session import instruction
from .store import latest
from .verification import neutral_questions


def fixed_requests(session, scope, batches, routes):
    """All deterministic inputs, including long punctuation/name lists, by actual window."""
    prefix = windows(scope.lead, session.window)
    checks = form_checks(scope) if any(needs_forms(session, r) for r in routes) else {}
    for route in routes:
        previous = []
        system = instruction(
            read_instruction(session, route), Impression if route == "reader" else ReadIntake
        )
        for part in [*prefix, *batches]:
            yield (
                "顺读",
                system,
                {
                    "core": [r.visible() for r in part],
                    "carry": [r.visible() for r in tail(previous)],
                    "notes": [],
                },
            )
            previous = part
        if route == "reader":
            if session.request.goal:
                yield (
                    "目标对照",
                    instruction(
                        "对照已封存的模拟感受与创作意图，简述一致或落差。不得倒改首次感受或预测真实行为。",
                        Contrast,
                    ),
                    {"intention": session.request.goal},
                )
            continue
        task = standards(session, route)
        if route == "independent":
            task["neutral_review"] = neutral_questions(
                session.state["focus"], scope, session.request
            )
        discovery = instruction(READ_AUDIT + "\n" + QUERY, ReadDiscovery)
        draft = instruction(draft_instruction(session, route), Draft)
        verify = instruction(*check_contract(session))
        previous = prefix[-1] if prefix else []
        for part in batches:
            observations = {"reread_turns": []}
            if needs_forms(session, route):
                observations["form_checks"] = local_checks(checks, part)
            known = {"task": task, "observations": observations}
            yield "校对与扩展查证", discovery, {
                **known,
                "core": [r.visible() for r in part],
                "carry": [r.visible() for r in tail(previous)],
                "read_receipt": "00000000-0000-0000-0000-000000000000",
                "read_units": [],
            }
            previous = part
            edges, boundaries = adjoining_text(scope, part)
            review = {
                **known,
                "observations": {
                    **observations, "boundaries": boundaries, "requested": [],
                    "first_read_role": "source_bound_hypotheses_not_verified_findings",
                },
                "core": [r.visible() for r in part],
                "sources": [r.visible() for r in edges],
                "gaps": scope.gaps,
            }
            yield "起草与校对", draft, review
            yield "语义核验", verify, {**review, "candidates": []}
        if route != "free":
            yield (
                "定分",
                instruction(SCORE, Grading),
                {"task": task, "dimensions": dimensions(session, route), "verified": []},
            )


def fixed_budget_report(session, scope, batches, routes):
    """Known fixed templates, not a prediction of dynamic remaining spend."""
    maxima = {}
    totals = {}
    rate = session.rate
    for stage, system, payload in fixed_requests(session, scope, batches, routes):
        try:
            raw = serialize(rate, system, payload)
        except ModelBlocked:
            raise ModelBlocked(
                f"{stage}的固定原文、校对清单或资料超出模型输入窗口（上限 {rate.input_limit}）。"
                "请缩小审阅范围或缩短大纲、人物资料及本次标准，另建审阅。尚未发起模型调用"
            ) from None
        upper = len(raw) + 1024
        maxima[stage] = max(maxima.get(stage, 0), upper)
        row = totals.setdefault(stage, {"fixed_template_count": 0, "fixed_input_upper_sum": 0,
                                       "same_cap_reservation_sum": 0})
        row["fixed_template_count"] += 1
        row["fixed_input_upper_sum"] += upper
        row["same_cap_reservation_sum"] += upper + rate.output_tokens
    return {
        "fixed_input_upper": maxima,
        "output_reserve": rate.output_tokens,
        "input_limit": rate.input_limit,
        "resource_forecast": {
            "by_fixed_stage": totals,
            "includes_conditional_checks_and_scores": True,
            "unknown_dynamic_observations_candidate_claims_priorities_and_placements": True,
            "scope": "fixed_template_estimates_not_actual_or_cumulative_reservation",
        },
    }


async def preflight(session, scope, batches, routes):
    permit, rate = authorize(
        session.job.owner_id,
        session.job.book_id,
        purpose_for(session.state["kind"]),
        session.request.allow_model,
        session.request.allow_pro,
    )
    if settings_ref(permit, rate) != session.state["policy_ref"]:
        raise ModelBlocked("授权或模型配置已改变，请重新授权")
    # Unknown observations are measured again at send time. A larger cumulative
    # grant can resume progress, but it cannot enlarge a model's context window.
    budget = fixed_budget_report(session, scope, batches, routes)
    await session.record("budget", "main", budget)
    async with session.job.context() as ctx:
        prior = await latest(ctx, session.run_id, "spend", "run")
        spent = await latest(ctx, permit.authorization_id, "spend", "permit")
    if prior:
        return
    used = spent.payload if spent else {"tokens": 0, "cny": "0"}
    necessary = max(budget["fixed_input_upper"].values())
    if (
        used["tokens"] + necessary + rate.output_tokens > permit.max_tokens
        or Decimal(used["cny"]) + rate.price(necessary, rate.output_tokens) > permit.max_cny
    ):
        raise ModelBlocked("服务端剩余额度不足以覆盖本轮必需资料和输出预留，尚未发起模型调用")
