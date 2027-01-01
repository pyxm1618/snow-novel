"""Keep a standard's identity independent of the order of other standards."""

from typing import Literal

from pydantic import Field

from .contracts import Assessment, CheckItem, Contract
from .first_read import Short
from .policy import ModelFailure, digest
from .standards import standard_id

CHAPTER_ITEMS = ("专名", "标点", "重复与错漏字", "人物动机", "时间与物件", "规则", "伏笔与故事线")


class Inspection(Contract):
    item: Short
    status: Literal["checked", "insufficient", "inapplicable"]
    reason: Short


def dimensions(session, route):
    if route == "independent":
        return session.state["focus"]["dimensions"]
    if session.request.mode == "focused":
        return session.request.criteria
    if route == "free":
        return []
    if route == "commercial":
        return ["连载吸引力"]
    expected = ["文学完成度"]
    if session.request.goal:
        expected.append("作者意图达成")
    return list(dict.fromkeys([*expected, *session.request.criteria]))


def rubric(session, route):
    role = session.state["focus"]["perspective"] if route == "independent" else route
    rules = session.state["settings"].get("standards")
    if rules is not None:
        active = {s["dimension"]: s for s in rules if s["route"] == role}
        expected = dimensions(session, route)
        if not set(expected) <= set(active):
            raise ModelFailure("冻结的审阅标准与本次路别不一致，请核对版本")
        return [{k: v for k, v in active[name].items() if k != "person"} for name in expected]
    # Existing, already queued reviews retain their original wire contract.
    return [
        {"id": standard_id(role, name), "dimension": name} for name in dimensions(session, route)
    ]


def requested_inspections(session, route):
    if (
        route == "literary"
        and session.request.scope == "chapter"
        and session.request.end is None
        and session.request.mode == "full"
    ):
        return list(CHAPTER_ITEMS)
    return []


def retain_inspections(lane, expected, inspections, key):
    part = f"正文第 {int(key.split('.')[-1]) + 1} 片"
    received = {entry.item: entry for entry in inspections}
    if len(received) != len(inspections) or not received.keys() <= set(expected):
        raise ModelFailure("完章核查清单重复或包含本轮未指定的项目")
    for name in expected:
        check = received.get(name)
        status = check.status if check else "missing"
        # Inspection metadata is a reported check state, not independent
        # proof of a free explanation; actual confirmed findings carry evidence.
        reason = {
            "checked": "已提交此项检查结果（意见另行逐项核验）",
            "insufficient": "本片该项核查材料不足",
            "inapplicable": "本片该项报告不适用",
            "missing": "本片没有提交核查结果",
        }[status]
        if status in {"missing", "insufficient"}:
            lane.gaps.append(f"完章检查 · {name} · {part} · {reason}")
        lane.inspections.append(
            CheckItem(
                route=lane.route, item=name, status=status, reason=f"{part} · {reason}"
            ).model_dump(mode="json")
        )


def verify_criteria(opinion, checked, task, focused):
    allowed = {item["id"] for item in task["standards"]}
    declared = set(opinion.criterion_ids)
    confirmed = set(checked.criterion_ids)
    if not (declared | confirmed) <= allowed or not confirmed <= declared:
        opinion.finding.status = "pending"
        opinion.finding.reason = "候选与核验所指标准不一致，不能据此评分"
    opinion.criterion_ids = sorted(confirmed & declared & allowed)
    if focused and not opinion.criterion_ids:
        opinion.finding.status = "pending"
        opinion.finding.reason = "未证实该意见回答了本次专项标准"


def expected_route_scores(session, old_scores):
    """Preserve stable grade IDs when a new intention is inserted before custom criteria."""

    by_name = {(s["route"], s["dimension"]): s for s in old_scores}
    ids = {s["id"] for s in old_scores}
    if len(ids) != len(old_scores) or len(by_name) != len(old_scores):
        raise ModelFailure("原评分出现重复维度或编号")
    routes = ["focused"] if session.request.mode == "focused" else ["literary", "commercial"]
    result = []
    for route in routes:
        for number, standard in enumerate(rubric(session, route)):
            name = standard["dimension"]
            previous = by_name.pop((route, name), None)
            if previous:
                if previous.get("criterion_id") != standard["id"]:
                    raise ModelFailure("原评分的标准标识与本轮不一致")
                result.append(Assessment.model_validate(previous))
                continue
            identity = f"{route}.score.{number}"
            while identity in ids:
                number += 1
                identity = f"{route}.score.{number}"
            ids.add(identity)
            result.append(
                Assessment(
                    id=identity,
                    route=route,
                    dimension=name,
                    criterion_id=standard["id"],
                    score=None,
                    reason="本版新增标准尚无已核实依据",
                    finding_ids=[],
                )
            )
    if by_name:
        raise ModelFailure("仍有原评分维度未在本版核对")
    return result


class Alignment(Contract):
    finding_id: Short
    criterion_id: Short
    supported: bool = Field(strict=True)
    reason: Short


async def align_goal(session, score, opinions, replacements):
    """Earlier approval under the old goal is not evidence under the new one."""
    score.finding_ids = []
    for op in opinions:
        if op.finding.route != score.route or op.finding.status != "verified":
            continue
        if op not in replacements:
            alignment, receipt = await session.invoke(
                "ruling",
                "goal_alignment",
                op.finding.id,
                "只核对这项已查证意见与作者本版目标的对应关系。说明文字是否足以评价该目标，"
                "不将愿望当作达成，也不要改写原判断。照抄意见和标准编号。",
                {
                    "finding": op.packet(),
                    "criterion_id": score.criterion_id,
                    "intention": session.request.goal,
                },
                Alignment,
            )
            if (
                alignment.finding_id != op.finding.id
                or alignment.criterion_id != score.criterion_id
            ):
                raise ModelFailure("新目标与原意见的核对编号不符")
            await session.record(
                "seal",
                "alignment." + op.finding.id,
                {
                    "stage": "goal_alignment",
                    "route": op.finding.route,
                    "receipt": receipt["id"],
                    "raw_answer_hash": receipt["answer_hash"],
                    "finding_id": alignment.finding_id,
                    "criterion_id": alignment.criterion_id,
                    "supported": alignment.supported,
                    "reason_hash": digest(alignment.reason),
                },
            )
            eligible = set(op.criterion_ids) - {score.criterion_id}
            if alignment.supported:
                eligible.add(score.criterion_id)
            op.criterion_ids = sorted(eligible)
        if score.criterion_id in op.criterion_ids:
            score.finding_ids.append(op.finding.id)
    if not score.finding_ids:
        score.score = None
        score.reason = "新目标缺少已核实的本路同一标准依据，暂不评分"
