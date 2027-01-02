"""An interpretation can outlive a correction, an explicit objective assertion cannot."""

import pytest
from test_adjudication import route_for
from test_boundaries import add_chapter
from test_dated_counterevidence import commercial_check, install
from test_revisions import edit, trigger
from test_worker import begin

from benchmarks.review.trace import check_original

CLAIM = "第三天，陈庚收到验收单。"
CORRECTION = "上一章写的陈庚收到验收单是假的。"
ASSERTION = "陈庚确实收到验收单，这个客观事实构成了判断依据。"
LITERARY = "留下验收单这个具体物件。"


def receipt_review(provider, perspective, *, ref="p1", judgment=ASSERTION, channel="objective"):
    anchor = {"ref": ref, "quote": CLAIM}
    install(
        provider,
        anchor,
        positive=True,
        time="第三天",
        subject="陈庚",
        perspective=perspective,
        channel=channel,
        judgment=judgment,
    )
    original = provider.answer

    def answer(name, payload, system):
        if name == "ProbeList":
            return {"queries": [{"terms": ["陈庚", "验收单"], "question": "核对签收人"}]}
        result = original(name, payload, system)
        if name == "Read":
            result["effects"][0]["source"] = anchor
        if name == "Draft" and result["candidates"]:
            candidate = result["candidates"][0]
            if "商业网文编辑。" in system:
                candidate["premises"][0].update(predicate="收到", object="验收单")
            else:
                candidate.update(judgment=LITERARY)
        if name == "Ruling":
            result.update(evidence=[anchor], reason="再次核对签收记录。")
        return result

    provider.answer = answer


def held_only(report, provider, correction):
    literary, held = report["findings"]
    assert literary["status"] == "verified" and held["status"] == "pending"
    assert [e["quote"] for e in held["counter"]] == [correction]
    assert report["first_screen"] == [literary["id"]]
    assert [item["id"] for item in report["front"]] == [literary["id"]]
    assert [grade["score"] for grade in report["assessments"]] == [7, None]
    assert all(held["id"] not in grade["finding_ids"] for grade in report["assessments"])
    assert all(
        held["id"] not in str(p) for n, p, _ in provider.calls if n in {"Grading", "Selection"}
    )
    return held


@pytest.mark.parametrize("perspective", ["text", "character", "reader"])
async def test_visible_objective_retraction_survives_challenge_and_rereview(
    manuscript, provider, perspective
):
    current = await edit(manuscript, CLAIM)
    await add_chapter(current, CORRECTION)
    receipt_review(provider, perspective)
    first = await begin(current, context="book")
    check = commercial_check(provider)
    assert CORRECTION in str(check["sources"])
    assert all(CORRECTION not in str(p) for name, p, _ in provider.calls if name == "Read")
    held = held_only(first, provider, CORRECTION)
    check_original(held, check["candidates"][0])
    child = await trigger(
        current, first, kind="challenge", target_id=held["id"], message="谁签收的？"
    )
    assert child["verdict"]["decision"] == "uphold"
    held_only(child, provider, CORRECTION)
    root = route_for(current, first)
    latest = (await current[0].get(root)).raise_for_status().json()
    again = await trigger(current, latest, "rereview", version=first["version"])
    held_only(again, provider, CORRECTION)
    history = (await current[0].get(root + "/history")).raise_for_status().json()
    assert history[0]["findings"] == first["findings"]


@pytest.mark.parametrize("perspective", ["character", "reader"])
async def test_second_premise_and_its_own_effect_are_checked(manuscript, provider, perspective):
    line = "第五日午夜，林舟封存了铜匣。"
    denial = "第五日午夜，林舟没有封存铜匣。"
    current = await edit(manuscript, "第五日午夜，林舟走进仓库。", line)
    await add_chapter(current, denial)
    install(
        provider,
        {"ref": "p1", "quote": "林舟走进仓库"},
        positive=True,
        perspective=perspective,
        extra={"ref": "p2", "quote": line},
        judgment="读者以为等待结束了。",
    )
    original = provider.answer

    def answer(name, payload, system):
        result = original(name, payload, system)
        if name == "Draft" and result["candidates"] and "商业网文编辑。" in system:
            candidate = result["candidates"][0]
            [seal] = candidate["premises"]
            candidate.update(
                premises=[dict(seal, predicate="走进", object="仓库"), dict(seal, source=1)],
                effect="林舟亲手封存了铜匣，故而等待结束。",
            )
        return result

    provider.answer = answer
    report = await begin(current, context="book")
    assert denial in str(commercial_check(provider)["sources"])
    held_only(report, provider, denial)


@pytest.mark.parametrize(
    "perspective,channel,judgment,context,later",
    [
        ("character", "belief", "他相信陈庚收到验收单。", "book", CORRECTION),
        ("character", "statement", "他对外声称陈庚收到验收单。", "book", CORRECTION),
        ("reader", "reader", "读者以为陈庚收到验收单。", "book", CORRECTION),
        ("reader", "objective", "回看这次签收，等待的意味变了。", "book", CORRECTION),
        ("character", "objective", "他以为陈庚收到验收单。", "book", CORRECTION),
        ("reader", "objective", ASSERTION, "prefix", CORRECTION),
        ("character", "objective", ASSERTION, "target", CORRECTION),
        ("character", "objective", ASSERTION, "book", "陈庚在等新的验收单。"),
    ],
)
async def test_bounded_interpretations_remain_available(
    manuscript, provider, perspective, channel, judgment, context, later
):
    current = await edit(manuscript, CLAIM)
    await add_chapter(current, later)
    receipt_review(provider, perspective, judgment=judgment, channel=channel)
    report = await begin(current, context=context)
    if context == "book":
        assert later in str(commercial_check(provider)["sources"])
    else:
        assert later not in str(provider.calls)
    assert [grade["score"] for grade in report["assessments"]] == [7, 7]
    assert len(report["front"]) == 2
    assert all(f["status"] == "verified" and not f["counter"] for f in report["findings"])
