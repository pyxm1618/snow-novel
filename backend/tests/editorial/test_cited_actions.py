"""Opposing claims with a permissive offline semantic checker."""

import pytest
from test_adjudication import route_for
from test_revisions import edit, trigger
from test_worker import begin

ACTION = "子正，守夜人亲手点燃了灯笼。"
DENIAL = "午夜，守夜人并没有点燃灯笼。"


def claim(time="午夜", positive=False, channel="objective"):
    return {
        "subject": "守夜人",
        "predicate": "点燃",
        "object": "灯笼",
        "source": 0,
        "positive": positive,
        "time": time,
        "channel": channel,
    }


def install(provider, quote, literary, commercial, alternate=None):
    initial = provider.answer

    def respond(name, payload, system):
        result = initial(name, payload, system)
        if name == "Draft" and result["candidates"]:
            candidate = result["candidates"][0]
            second = "商业网文编辑。" in system
            candidate.update(
                premises=[commercial if second else literary],
                evidence=[{"ref": "p1", "quote": quote}],
                judgment=(alternate or "光线变化让等候更紧张。")
                if second
                else "夜色的描写值得保留。",
            )
        return result

    provider.answer = respond


@pytest.mark.parametrize(
    "line,quote,good,bad,judgment",
    [
        (ACTION, ACTION, claim("子正", True), claim(), None),
        (DENIAL, "点燃灯笼", claim(), claim("子正", True), None),
        ("守夜人凌晨零点并未点燃灯笼。", "未点燃灯笼", claim(), claim("零点", True), None),
        (ACTION, ACTION, claim("子正", True), claim("前一日午夜"), None),
        (ACTION, ACTION, claim("子正", True), claim("前一日午夜", True), None),
        (ACTION, ACTION, claim("子正", True), claim("未知"), None),
        (ACTION, ACTION, claim("子正", True), claim("午夜", True), "守夜人没点燃灯笼，期待落空。"),
        (ACTION, ACTION, claim("子正"), claim("午夜", True), None),
    ],
)
async def test_only_disproved_action_loses_its_score(
    manuscript, provider, line, quote, good, bad, judgment
):
    m = await edit(manuscript, line)
    install(provider, quote, good, bad, judgment)
    report = await begin(m)
    assert report["status"] == "partial"
    route = "commercial" if line == ACTION and not good["positive"] else "literary"
    routes = {f["id"]: f["route"] for f in report["findings"]}
    assert [routes[f["id"]] for f in report["front"]] == [route]
    assert {a["route"]: a["score"] for a in report["assessments"]} == {
        "literary": 7 if route == "literary" else None,
        "commercial": 7 if route == "commercial" else None,
    }
    (held,) = [f for f in report["findings"] if f["status"] == "pending"]
    assert "引文" in held["reason"] and held["id"] not in report["first_screen"]


@pytest.mark.parametrize(
    "line,quote,left,right",
    [
        (
            "昨日午夜，守夜人没有点燃灯笼。今日午夜，守夜人点燃了灯笼。",
            None,
            claim("昨日午夜"),
            claim("今日子正", True),
        ),
        (
            "他误以为守夜人点燃了灯笼。",
            "守夜人点燃了灯笼。",
            claim(),
            claim(channel="belief", positive=True),
        ),
        (
            "他叫道：“快走！守夜人点燃了灯笼。”",
            "守夜人点燃了灯笼。",
            claim(),
            claim(channel="statement", positive=True),
        ),
        (
            "今日午夜，守夜人点燃了灯笼。昨日午夜，守夜人没有点燃灯笼。",
            None,
            claim("前一日午夜"),
            claim("今日子正", True),
        ),
        (
            "昨日午夜，守夜人点燃了灯笼，今日午夜，守夜人没有点燃灯笼。",
            None,
            claim("前一日午夜", True),
            claim("今日子正"),
        ),
        ("如果守夜人点燃了灯笼，就可以登船。", "守夜人点燃了灯笼", claim(), claim()),
        ("守夜人点燃了灯笼架。", None, claim(), claim()),
        ("学徒点燃了灯笼。", None, claim(), claim()),
        (ACTION, None, claim("子正", True), claim("午夜", True)),
    ],
)
async def test_protect_distinct_dates_speakers_and_interpretations(
    manuscript, provider, line, quote, left, right
):
    m = await edit(manuscript, line)
    install(provider, quote or line, left, right)
    report = await begin(m)
    assert report["status"] == "complete" and len(report["front"]) == 2, report
    assert [a["score"] for a in report["assessments"]] == [7, 7]


async def test_unresolved_opposing_aliases_need_adjudication(manuscript, provider):
    line = "拂晓，守夜人手中的灯笼忽明忽暗。"
    install(provider, line, claim("黎明"), claim("拂晓", True))
    report = await begin(await edit(manuscript, line))
    assert report["status"] == "partial" and not report["first_screen"]
    assert all(f["status"] == "pending" for f in report["findings"])
    assert all(a["score"] is None for a in report["assessments"])


async def test_contradicted_revision_cannot_replace_the_prior_report(manuscript, provider):
    m = await edit(manuscript, ACTION)
    install(provider, ACTION, claim("子正", True), claim("午夜", True))
    original = await begin(m)
    base = provider.answer
    provider.ruling = "modify"

    def vary(name, payload, system):
        response = base(name, payload, system)
        if name == "Ruling":
            evidence = [{"ref": "p1", "quote": ACTION}]
            response["evidence"] = evidence
            response["replacement"].update(
                premises=[claim("子正")], evidence=evidence, judgment="守夜人未点燃灯笼。"
            )
        return response

    provider.answer = vary
    revision = await trigger(
        m,
        original,
        kind="evidence",
        message="请重读点灯动作。",
        target_id=original["first_screen"][0],
    )
    assert revision["status"] == "failed" and not revision["verdict"]
    assert "证据和含义" in revision["error"]
    history = (await m[0].get(route_for(m, original) + "/history")).json()
    assert len(history) == 1 and history[0]["findings"] == original["findings"]
