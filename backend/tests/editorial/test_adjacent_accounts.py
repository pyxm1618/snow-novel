"""Two uncensored local accounts may disagree. A recording gets no special priority."""

import pytest
from test_boundaries import add_chapter
from test_correction_sources import premise
from test_revisions import edit
from test_worker import begin

FIRST = "昨夜，守卫没开启闸门。"
SECOND = "监控拍到守卫昨夜开启了闸门。"


def assess(provider, first, second, *, split, lanes):
    original = provider.answer

    def answer(name, payload, system):
        response = original(name, payload, system)
        if name == "ProbeList":
            return {"queries": [{"terms": ["闸门"], "question": "谁打开了闸门？"}]}
        if name == "Draft" and response["candidates"]:
            positive = lanes == "second" or (lanes == "both" and "商业网文编辑。" in system)
            ref = "p2" if positive and split else "p1"
            response["candidates"][0].update(
                premises=[premise("守卫", "开启", "闸门", 0, positive)],
                evidence=[{"ref": ref, "quote": second if positive else first}],
                judgment="守卫昨夜开启了闸门。" if positive else FIRST,
            )
        return response

    provider.answer = answer


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("lanes", ["first", "second", "both"])
@pytest.mark.parametrize("correction", [False, True])
async def test_only_an_explicit_local_correction_can_settle_the_dispute(
    manuscript, provider, split, lanes, correction
):
    second = "更正：" + SECOND if correction else SECOND
    lines = [FIRST, second] if split else [FIRST + second]
    current = await edit(manuscript, *lines)
    assess(provider, FIRST, second, split=split, lanes=lanes)
    options = {} if lanes == "both" else {"mode": "focused", "criteria": ["叙述距离"]}
    report = await begin(current, **options)
    assert len(report["findings"]) == len(report["assessments"]) == (2 if lanes == "both" else 1)
    for item, grade in zip(report["findings"], report["assessments"], strict=True):
        source = item["evidence"][0]
        is_first = source["quote"] == FIRST
        verified = correction and not is_first
        assert (item["id"] in report["first_screen"]) == verified
        assert grade["score"] == (7 if verified else None)
        if verified:
            assert not item["counter"]
        else:
            assert item["status"] == "pending" and "是否" in item["reason"]
            (counter,) = item["counter"]
            para = current[2]["paragraphs"][int(split and is_first)]
            assert counter["paragraph_id"] == para["id"]
            assert para["text"][counter["start"] : counter["end"]] == counter["quote"]
            assert counter["quote"] == (second if is_first else FIRST)


@pytest.mark.parametrize(
    "other",
    [
        SECOND.replace("昨夜", "今夜"),
        SECOND.replace("守卫", "守卫的学徒"),
        SECOND.replace("闸门", "闸门旁的窗户"),
        "他回忆，" + SECOND,
        "守卫说，" + SECOND,
        "次日。" + SECOND,
        "假如" + SECOND,
        SECOND + "上一句有误。",
    ],
)
async def test_shift_or_different_action_does_not_identify_an_occurrence(
    manuscript, provider, other
):
    current = await edit(manuscript, FIRST, other)
    assess(provider, FIRST, other, split=True, lanes="first")
    report = await begin(current, mode="focused", criteria=["叙述距离"])
    assert report["assessments"][0]["score"] == 7
    assert not report["findings"][0]["counter"]


async def test_even_retrieved_relative_accounts_cannot_be_joined_across_chapters(
    manuscript, provider
):
    current = await edit(manuscript, FIRST)
    await add_chapter(current, SECOND)
    assess(provider, FIRST, SECOND, split=True, lanes="first")
    report = await begin(current, mode="focused", context="book", criteria=["叙述距离"])
    check = next(p for name, p, _ in provider.calls if name == "Checks")
    assert any(r["text"] == SECOND for r in check["sources"])
    assert report["assessments"][0]["score"] == 7
    assert not report["findings"][0]["counter"]
