"""Only the author's effective goal may reach any model request."""

import pytest
from test_adjudication import route_for
from test_revisions import trigger
from test_standards import preview, profile
from test_worker import begin


@pytest.mark.parametrize(
    ("choice", "expected", "absent"),
    [
        ({"effect": "转为不安", "check": ""}, "转为不安", ["重在轻快", "检查铃声"]),
        ({"effect": "转为不安"}, "转为不安，检查铃声", ["重在轻快"]),
        ({"check": "核对脚步"}, "重在轻快，核对脚步", ["检查铃声"]),
        ({"effect": ""}, "检查铃声", ["重在轻快"]),
        ({"check": ""}, "重在轻快", ["检查铃声"]),
        ({"effect": "", "check": ""}, "", ["重在轻快", "检查铃声"]),
        ({}, "重在轻快，检查铃声", []),
    ],
)
async def test_author_changes_override_every_review_stage(
    manuscript, provider, choice, expected, absent
):
    original = "重在轻快，检查铃声"
    options = {"profile_version": 0, "intent": choice}
    prepared = (await preview(manuscript, options, goal=original)).json()
    report = await begin(manuscript, goal=original, standard_options=options)
    assert report["status"] == "complete"
    assert report["settings"]["intent"]["original"] == original
    assert report["request"]["goal"] == report["settings"]["goal"] == expected
    assert prepared["standards"] == report["settings"]["standards"]
    assert prepared["intent"] == report["settings"]["intent"]
    assert prepared["intent"]["effective"] == expected
    assert all(word not in str(prepared["suggestions"]) for word in absent)
    checks = [a for a in report["assessments"] if a["dimension"] == "作者意图达成"]
    assert bool(checks) == bool(expected)
    assert [n for n, _, _ in provider.calls[:3]] == ["Read"] * 3
    assert all(
        original not in str(p) and (not expected or expected not in str(p))
        for _, p, _ in provider.calls[:3]
    )
    assert all(word not in str(provider.calls) for word in absent)
    assert [p["task"]["intention"] for n, p, _ in provider.calls if n == "Draft"] == [expected] * 3
    assert all(p["goal"] == expected for n, p, _ in provider.calls if n == "Selection")


async def test_book_goal_revisions_preserve_decisions_only_for_the_same_original(
    manuscript, provider
):
    client, _, _ = manuscript
    goal = "原本舒缓，检查台阶"
    await profile(manuscript, 0, goal=goal)
    options = {"profile_version": 1, "intent": {"effect": "改为急促", "check": ""}}
    first = await begin(manuscript, standard_options=options)
    provider.calls.clear()
    verified = await trigger(manuscript, first, "verify", target_id=first["first_screen"][0])
    assert verified["verification"] == "complete"
    parent = (await client.get(route_for(manuscript, first))).json()
    reread = await trigger(manuscript, parent, "rereview")
    assert all(r["request"]["goal"] == "改为急促" for r in [first, parent, verified, reread])
    assert "原本舒缓" not in str(provider.calls) and "检查台阶" not in str(provider.calls)
    history = (await client.get(route_for(manuscript, first) + "/history")).json()
    assert [r["settings"]["intent"]["original"] for r in history] == [goal, goal]
    assert all(r["settings"]["goal"] == "改为急促" for r in history)
    await profile(manuscript, 1, goal="改写急雨")
    updated = await trigger(manuscript, reread, "rereview")
    assert updated["request"]["goal"] == "改写急雨"
    assert updated["settings"]["intent"]["original"] == "改写急雨"


async def test_unedited_text_unknown_and_inferred_questions_do_not_invent_intent(
    manuscript, provider
):
    goal = "节奏舒缓；也希望让人追更。"
    await profile(manuscript, 0, goal=goal)
    original = await begin(manuscript, criteria=["叙述距离"])
    assert original["request"]["goal"] == goal
    edited = await begin(
        manuscript, standard_options={"profile_version": 1, "intent": {"effect": "文字克制"}}
    )
    assert edited["request"]["goal"] == "文字克制，也希望让人追更"
    restored = await begin(manuscript, standard_options={"profile_version": 1, "intent": {}})
    assert restored["request"]["goal"] == goal
    blank = await begin(manuscript, goal="未知")
    assert blank["request"]["goal"] == "" and not any(
        a["dimension"] == "作者意图达成" for a in blank["assessments"]
    )
    provider.calls.clear()
    reader = await begin(manuscript, mode="reader")
    assert reader["settings"]["intent"] is None
    assert [n for n, _, _ in provider.calls] == ["Impression", "Contrast"]
    assert goal not in str(provider.calls[0]) and provider.calls[1][1]["intention"] == goal


async def test_adopting_a_suggestion_before_correcting_the_original_cannot_restore_it(
    manuscript, provider
):
    original = "保留白昼的欢快，检查潮声"
    prepared = (await preview(manuscript, goal=original)).json()
    (suggestion,) = prepared["suggestions"]
    assert "保留白昼" in suggestion.pop("reason")
    options = {
        "profile_version": 0,
        "intent": {"effect": "夜色压抑", "check": ""},
        "edits": [suggestion],
    }
    provider.supported_criteria.add(suggestion["dimension"])
    current = await begin(manuscript, goal=original, standard_options=options)
    assert current["request"]["goal"] == "夜色压抑"
    assert current["request"]["criteria"] == [suggestion["dimension"]]
    assert all(word not in str(provider.calls) for word in ("保留白昼", "检查潮声"))
