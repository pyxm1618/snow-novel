"""A permissive offline reviewer must not publish conflicting literal statements."""

from types import SimpleNamespace
from uuid import UUID

import pytest
from test_adjudication import route_for
from test_boundaries import add_chapter
from test_dated_counterevidence import commercial_check, install
from test_revisions import edit, trigger
from test_worker import begin

from app.db import bind_scope, sessions
from app.editorial.assessment import Fact
from app.editorial.author_prose import FINDING_TEXT
from app.editorial.events import action_pattern, assertion_issue, events
from app.editorial.intent import compact
from app.editorial.policy import digest
from app.editorial.store import latest
from benchmarks.review.trace import check_original

TIME = "第七天清晨"
YES = "第七天清晨，林舟封存了铜匣。"
NO = "第七天清晨，林舟没有封存铜匣。"
ANCHOR = {"ref": "p1", "quote": YES}
FACT = Fact(
    subject="林舟",
    predicate="封存",
    object="铜匣",
    source=0,
    time=TIME,
    positive=True,
    channel="objective",
)


def inject(provider, field, text):
    original = provider.answer

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system and field in FINDING_TEXT:
            result["candidates"][0][field] = text
        if name == "Checks" and field == "reason":
            for check in result["checks"]:
                if check["id"].startswith("commercial."):
                    check["reason"] = text
        if name == "Grading" and field == "score":
            for grade in result["assessments"]:
                if grade["finding_ids"][0].startswith("commercial."):
                    grade["reason"] = text
        if name == "Selection" and field == "placement":
            for place in result["placements"]:
                if place["id"].startswith("commercial."):
                    place["reason"] = text
        return result

    provider.answer = answer


@pytest.mark.parametrize("field", [*FINDING_TEXT, "reason"])
async def test_only_the_contradictory_finding_is_held(manuscript, provider, field):
    install(provider, ANCHOR, time=TIME, positive=True, judgment=YES)
    inject(provider, field, NO)
    m = await edit(manuscript, YES)
    report = await begin(m)
    valid, held = report["findings"]
    check_original(held, commercial_check(provider)["candidates"][0])
    assert held["status"] == "pending" and "引文" in held["reason"]
    assert not held["counter"]
    assert report["first_screen"] == [valid["id"]]
    assert [entry["id"] for entry in report["front"]] == [valid["id"]]
    assert [grade["score"] for grade in report["assessments"]] == [7, None]
    assert all(
        held["id"] not in str(p) for n, p, _ in provider.calls if n in {"Selection", "Grading"}
    )
    trace = (await m[0].get(route_for(m, report) + "/trace")).raise_for_status().json()
    assert len(trace["calls"]) == len(provider.calls)
    assert any(
        d["id"] == held["id"] and d["reason"] == held["reason"] and d["status"] == "pending"
        for d in trace["decisions"]
    )


@pytest.mark.parametrize(
    "positive,line,field,text",
    [
        (False, NO, "alternative", YES),
        (True, YES, "cost", "第7日早上，林舟没有封存铜匣。"),
        (True, YES, "effect", "第七天黄昏，林舟封存了铜匣。"),
        (True, YES, "direction", "天色尚暗，林舟没有封存铜匣。请核对动机。"),
        (True, "天色尚暗。第七天清晨，送货人已死，林舟没有封存铜匣。", "effect", YES),
        (False, "第七天清晨，雨声骤停，林舟封存了铜匣。", "effect", NO),
    ],
)
async def test_clause_and_polarity_use_the_full_bound_context(
    manuscript, provider, positive, line, field, text
):
    quote = "封存了铜匣" if "封存了" in line else "封存铜匣"
    install(provider, {"ref": "p1", "quote": quote}, time=TIME, positive=positive)
    inject(provider, field, text)
    report = await begin(await edit(manuscript, line))
    held = report["findings"][1]
    assert held["status"] == "pending" and "引文" in held["reason"]
    assert held["evidence"][0]["quote"] == quote and not held["counter"]
    assert [score["score"] for score in report["assessments"]] == [7, None]


@pytest.mark.parametrize(
    "prose",
    [
        "若第七天清晨，林舟没有封存铜匣，悬念会更强。",
        "假设守卫已经离开，林舟没有封存铜匣，后面该如何解释？",
        "陆青告诉旁人说，第七天清晨，林舟没有封存铜匣。",
        "传闻中，林舟没有封存铜匣。",
        "另一种读法是，林舟没有封存铜匣。",
        "读者以为，林舟没有封存铜匣。",
        "原文写的是“林舟没有封存铜匣。”吗？",
        "旧稿里，林舟没有封存铜匣。",
        "建议改为：林舟没有封存铜匣。",
        "林舟并非没有封存铜匣。",
        "第七日黄昏，林舟没有封存铜匣。",
        "第八日清晨，林舟没有封存铜匣。",
        "第七日清晨，林舟没有封存铜匣钥匙。",
        "第七日清晨，陆青没有封存铜匣。",
        "林舟没有看到铜匣。",
        "林舟没有封存铜匣，是否成立？",
        "封存的节奏有些迟滞。",
    ],
)
def test_distinct_events_and_non_assertions_are_not_contradictions(prose):
    assert not assertion_issue(FACT, prose, [("第七天早晨", True)], "作用", set())


@pytest.mark.parametrize(
    "line,match",
    [
        ("第七天清晨，林舟没有封存铜匣。", True),
        ("第7日早上，林舟没有封存铜匣。", True),
        ("第七日傍晚，林舟没有封存铜匣。", False),
        ("第八日清晨，林舟没有封存铜匣。", False),
        ("次日清晨，林舟没有封存铜匣。", False),
        ("七日清晨，林舟没有封存铜匣。", False),
        ("五月七日清晨，林舟没有封存铜匣。", False),
        ("第七天清晨，林舟还没有封存铜匣。", False),
    ],
)
def test_only_equal_explicit_day_and_clock_can_supply_dated_evidence(line, match):
    result = action_pattern(FACT, dated=True).fullmatch(compact(line[:-1]))
    assert bool(result and result["negative"]) == match


@pytest.mark.parametrize(
    "prose",
    [
        "陆青说，第七日清晨，林舟没有封存铜匣。",
        "若守卫已死，林舟没有封存铜匣，事情就会不同。",
        "他误以为，第七日清晨，林舟没有封存铜匣。",
        "管事喊道：“第七日清晨，林舟没有封存铜匣。”",
    ],
)
def test_narrative_lead_in_preserves_speaker_and_modality(prose):
    assert not list(events(FACT, prose))


@pytest.mark.parametrize("channel", ["belief", "seen", "statement", "reader"])
async def test_nonobjective_premise_does_not_certify_the_event(manuscript, provider, channel):
    install(provider, ANCHOR, time=TIME, positive=False, channel=channel)
    inject(provider, "effect", YES)
    report = await begin(await edit(manuscript, YES))
    assert [item["status"] for item in report["findings"]] == ["verified", "verified"]


async def test_multiple_dates_can_be_explained_together(manuscript, provider):
    evening = "第七日黄昏，林舟没有封存铜匣。"
    second = {"ref": "p2", "quote": evening}
    install(provider, ANCHOR, time=TIME, positive=True, extra=second)
    original = provider.answer

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system:
            candidate = result["candidates"][0]
            candidate["premises"].append(
                FACT.model_dump() | {"time": "第7天傍晚", "positive": False, "source": 1}
            )
            candidate["alternative"] = YES + evening
        return result

    provider.answer = answer
    report = await begin(await edit(manuscript, YES, evening))
    assert report["status"] == "complete"
    assert report["findings"][1]["alternative"] == YES + evening
    assert [score["score"] for score in report["assessments"]] == [7, 7]


@pytest.mark.parametrize("available", [False, True])
async def test_unrelated_quote_requires_support_sent_to_checker(manuscript, provider, available):
    first = await edit(manuscript, YES)
    unrelated = "栏杆上的积雪融化了。"
    current = await add_chapter(first, unrelated)
    install(
        provider, {"ref": "p2" if available else "p1", "quote": unrelated}, time=TIME, positive=True
    )
    inject(provider, "effect", YES)
    report = await begin(current, context="prefix" if available else "target")
    item = report["findings"][1]
    assert item["evidence"][0]["quote"] == unrelated
    assert not item["counter"]
    if available:
        assert YES in str(commercial_check(provider)["sources"])
        assert item["checked_support"]["quote"] == YES and item["status"] == "verified"
    else:
        assert not commercial_check(provider)["sources"]
        assert "checked_support" not in item and item["status"] == "pending"


@pytest.mark.parametrize("field", ["score", "placement"])
async def test_late_error_does_not_replace_valid_card(manuscript, provider, field):
    m = await edit(manuscript, YES)
    install(provider, ANCHOR, time=TIME, positive=True, judgment=YES)
    inject(provider, field, NO)
    report = await begin(m)
    trace = (await m[0].get(route_for(m, report) + "/trace")).raise_for_status().json()
    item = report["findings"][1]
    assert item["status"] == "verified" and item["judgment"] == YES
    assert item["id"] in report["first_screen"] and len(report["front"]) == 2
    grade = report["assessments"][1]
    if field == "score":
        assert grade["score"] is None and "评分理由" in grade["reason"]
    else:
        assert grade["score"] == 7
        disposition = next(d for d in trace["decisions"] if d["id"] == item["id"])
        assert "排序理由" in disposition["reason"] and NO not in disposition["reason"]
        # The erroneous rationale remains in the original private receipt,
        # not an author-visible assertion. The public seal still proves which
        # exact submitted reason was independently rejected.
        assert NO not in str(trace["seals"])
        seal = next(
            s for s in trace["seals"] if s["stage"] == "priority"
            and any(p["id"] == item["id"] and p["reason_hash"] == digest(NO)
                    for p in s["placement"]["placements"])
        )
        call = next(c for c in trace["calls"] if c["id"] == seal["receipt"])
        client, path, _ = m
        owner = UUID((await client.get("auth/me")).json()["id"])
        book = UUID(path.split("/")[-1])
        async with sessions().begin() as db:
            await bind_scope(db, owner, book)
            ctx = SimpleNamespace(db=db, owner_id=owner, book_id=book)
            original = await latest(ctx, UUID(report["run_id"]), "answer", call["key"])
            assert any(p["id"] == item["id"] and p["reason"] == NO for p in original.payload["placements"])
        assert seal["raw_answer_hash"] == call["answer_hash"]


@pytest.mark.parametrize("stage", ["Ruling", "Regrade", "replacement"])
async def test_revision_never_reuses_a_conflicting_explanation(manuscript, provider, stage):
    m = await edit(manuscript, YES)
    install(provider, ANCHOR, time=TIME, positive=True, judgment=YES)
    first = await begin(m)
    original = provider.answer
    provider.ruling = "uphold" if stage == "Ruling" else "modify"

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Ruling":
            result["evidence"] = [ANCHOR]
            if stage == "Ruling":
                result["reason"] = NO
            else:
                result["replacement"].update(
                    evidence=[ANCHOR],
                    premises=[FACT.model_dump()],
                    judgment=YES,
                    cost=NO if stage == "replacement" else "保留停顿会延缓揭晓。",
                )
        if name == "Regrade":
            result["reason"] = NO
        return result

    provider.answer = answer
    revised = await trigger(
        m, first, kind="evidence", target_id=first["findings"][1]["id"], message="请回查封存时间。"
    )
    history = (await m[0].get(route_for(m, first) + "/history")).raise_for_status().json()
    assert history[0]["findings"] == first["findings"]
    assert history[0]["assessments"] == first["assessments"]
    if stage == "Regrade":
        assert len(history) == 2 and revised["verdict"]["decision"] == "modify"
        assert [a["score"] for a in revised["assessments"]] == [7, None]
        assert "复评理由" in revised["assessments"][1]["reason"]
        assert history[1]["assessments"] == revised["assessments"]
    else:
        assert revised["status"] == "failed" and not revised["verdict"]
        assert len(history) == 1


@pytest.mark.parametrize(
    "line",
    [
        "第七天，天色尚暗，林舟早晨没有封存铜匣。",
        "第7日，清晨，林舟没有封存铜匣。",
        "第七日清晨，守卫昏睡，但林舟没有封存铜匣。",
        "林舟在第七天清晨没有封存铜匣。回应可能因此显得草率。",
    ],
)
def test_split_date_and_asserted_contrast_are_checked(line):
    assert assertion_issue(FACT, line, [("第七天早晨", True)], "作用", set())


@pytest.mark.parametrize("text", ["稍后，林舟没有封存铜匣。", NO[:-1] + "，这只是陆青的猜测。"])
def test_shift_and_postposed_attribution_are_preserved(text):
    assert not assertion_issue(FACT, text, [("第七天早晨", True)], "作用", set())


@pytest.mark.parametrize("field", ["score", "placement"])
async def test_supporting_text_may_reuse_exact_time_from_a_broader_fact(
    manuscript, provider, field
):
    m = await edit(manuscript, YES)
    install(provider, ANCHOR, time="第7日", positive=True)
    inject(provider, field, YES)
    report = await begin(m)
    assert [a["score"] for a in report["assessments"]] == [7, 7]
    if field == "placement":
        trace = (await m[0].get(route_for(m, report) + "/trace")).raise_for_status().json()
        item = report["findings"][1]
        assert any(d["id"] == item["id"] and d["reason"] == YES for d in trace["decisions"])
