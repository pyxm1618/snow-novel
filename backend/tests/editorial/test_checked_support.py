"""A system-confirmed passage remains distinct from the original model citation."""

import pytest
from test_adjudication import route_for
from test_boundaries import add_chapter
from test_dated_counterevidence import DENIAL, WEATHER, commercial_check, install
from test_revisions import edit, trigger
from test_worker import begin

from app.editorial.contracts import Finding
from app.editorial.verification import blind_focus, verify_submission
from benchmarks.review.trace import check_original


async def corroborated(manuscript, provider):
    old = await edit(manuscript, "🌙门已上锁。" + DENIAL)
    current = await add_chapter(old, WEATHER)
    install(provider, {"ref": "p2", "quote": WEATHER}, judgment=DENIAL)
    first = await begin(current)
    assert first["status"] == "complete"
    literary, item = first["findings"]
    assert "checked_support" not in literary
    assert "checked_support" not in Finding.model_validate(literary).model_dump(mode="json")
    support = item["checked_support"]
    assert support["chapter_id"] == old[2]["id"] and support["version"] == old[2]["version"]
    paragraph = old[2]["paragraphs"][0]
    assert support["paragraph_id"] == paragraph["id"]
    assert paragraph["text"][support["start"] : support["end"]] == support["quote"] == DENIAL
    raw = commercial_check(provider)["candidates"][0]
    check_original(item, raw)
    assert item["evidence"][0]["quote"] == WEATHER and len(item["evidence"]) == 1
    assert next(f for f in first["front"] if f["id"] == item["id"])["quote"] == WEATHER
    trace = (await current[0].get(route_for(current, first) + "/trace")).raise_for_status().json()
    (link,) = [row for row in trace["dependencies"] if "checked_support" in row]
    assert link["checked_support"] == support and link["finding_id"] == item["id"]
    report = trace["reports"][0]
    assert report["basis"][item["id"]]["facts"][0]["source"] == 0
    focus = blind_focus(report, item)
    matches = verify_submission(focus, report)
    assert [m["evidence"] for m in matches[item["id"]]] == [support]
    return current, first, item


@pytest.mark.parametrize("case", ["uphold", "used", "wrong"])
async def test_challenge_uses_checked_support_without_counting_it_as_new(
    manuscript, provider, case
):
    current, first, item = await corroborated(manuscript, provider)
    original = provider.answer

    def rule(name, payload, system):
        result = original(name, payload, system)
        if name == "Ruling":
            assert payload["original"][0]["checked_support"] == item["checked_support"]
            assert DENIAL in str(payload["sources"])
            proof = {"ref": "p1", "quote": DENIAL}
            if case == "wrong":
                proof = {"ref": "p2", "quote": WEATHER}
            result.update(
                decision="withdraw" if case == "used" else "uphold",
                basis="new_text" if case == "used" else "none",
                evidence=[proof],
                reason="已核对前章记载。",
            )
        if name == "Grounding":
            assert payload["claims"][item["id"]]["anchors"] == [item["checked_support"]]
        return result

    provider.answer = rule
    submitted = []
    if case == "used":
        submitted = [item["checked_support"]]
    child = await trigger(
        current,
        first,
        target_id=item["id"],
        kind="evidence" if submitted else "challenge",
        message="请回查前文。",
        evidence=submitted,
    )
    history = (
        (await current[0].get(route_for(current, first) + "/history")).raise_for_status().json()
    )
    assert history[0]["findings"] == first["findings"]
    if case == "wrong":
        assert child["status"] == "failed" and not child["verdict"]
        assert len(history) == 1
    else:
        assert child["verdict"]["decision"] == ("unknown" if submitted else "uphold")
        assert child["findings"] == first["findings"]
        assert len(history) == 2 and history[1]["findings"] == first["findings"]
        assert history[1]["assessments"] == first["assessments"]


async def test_invisible_positive_cannot_supply_author_support(manuscript, provider):
    old = await edit(manuscript, DENIAL)
    current = await add_chapter(old, WEATHER)
    install(provider, {"ref": "p1", "quote": WEATHER}, judgment=DENIAL)
    report = await begin(current, context="target")
    assert report["status"] == "partial"
    assert not commercial_check(provider)["sources"]
    assert "checked_support" not in str(report)
    assert report["findings"][1]["status"] == "pending"
