"""S3: independent structured score disposition, not a vocabulary detector."""

import pytest
from test_worker import begin


@pytest.mark.parametrize("result", ["compatible", "contradicted", "insufficient", "missing"])
async def test_publication_independently_checks_score_without_removing_sound_opinion(
    manuscript, provider, result
):
    original = provider.answer

    def answer(name, payload, system):
        response = original(name, payload, system)
        if name == "Grading" and payload["dimensions"] == ["连载吸引力"]:
            response["assessments"][0]["reason"] = {
                "compatible": "上一稿不能超过四分，这次解释为七分。",
                "contradicted": "本项的分数不应超过四分。",
                "insufficient": "这个等级尚不适合当前连载效果的解释。",
                "missing": "能听见雨声却听不见钟声。",
            }[result]
        if name == "Selection":
            for check in list(response["score_reviews"]):
                if check["grade_id"].startswith("commercial."):
                    if result == "missing":
                        response["score_reviews"].remove(check)
                    else:
                        check["verdict"] = result
                        check["reason"] = "合成对照，独立核验结果按本臂指定"
        return response

    provider.answer = answer
    report = await begin(manuscript)
    literary, commercial = report["assessments"]
    assert literary["score"] == 7
    assert commercial["score"] == (7 if result == "compatible" else None)
    assert len(report["first_screen"]) == 2
    assert all(f["status"] == "verified" for f in report["findings"])
    if result != "compatible":
        assert "暂停评分" in commercial["reason"]


@pytest.mark.parametrize("change", ["duplicate", "wrong_grade", "wrong_opinion"])
async def test_score_review_cannot_attach_to_unsubmitted_ids(manuscript, provider, change):
    original = provider.answer

    def answer(name, payload, system):
        response = original(name, payload, system)
        if name == "Selection" and response["score_reviews"]:
            entry = response["score_reviews"][0]
            if change == "duplicate":
                response["score_reviews"].append(dict(entry))
            elif change == "wrong_grade":
                entry["grade_id"] = "another.score"
            else:
                entry["opinion_id"] = "another.opinion"
        return response

    provider.answer = answer
    report = await begin(manuscript)
    assert not report["first_screen"]
    assert report["status"] != "complete"
