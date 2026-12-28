"""Author-edited reading standards, scoped by profile, identity and individual review."""

from uuid import uuid4

from test_adjudication import route_for
from test_revisions import edit as edit_chapter
from test_revisions import trigger
from test_worker import begin, command, run_queue


def rule(name, question):
    return {
        "dimension": name,
        "question": question,
        "positive_signs": "行动有前因",
        "negative_signs": "行动只有事后解释",
        "anchors": {"6": "行动有依据", "8": "人物取舍可辨", "10": "选择不可替代"},
    }


def person(label):
    return {"kind": "author", "id": str(uuid4()), "name": "江舟", "label": label}


async def profile(m, version, **fields):
    client, path, _ = m
    r = await client.put(
        path + "/profile",
        json={"operation_id": str(uuid4()), "base_version": version, "profile": fields},
    )
    assert r.status_code == 200, r.text
    return (await client.get(path)).json()


async def preview(m, options=None, **fields):
    client, path, _ = m
    current = (await client.get(path)).json()
    return await client.post(
        path + "/reviews/standards-preview",
        json={
            "revision": current["revision"],
            "memory_version": current["memory_version"],
            "scope": "chapter",
            "mode": "full",
            "standard_options": {"profile_version": current["profile_version"], **(options or {})},
            **fields,
        },
    )


async def test_preview_is_optional_local_and_tracks_authored_intent(manuscript, provider):
    empty = (await preview(manuscript)).json()
    assert empty["suggestions"] == [] and empty["intent"]["effect"]["source"] == "unknown"
    goal = "慢热，重点表现等候，但也希望读者追更"
    await profile(manuscript, 0, genre="悬疑", audience="推理读者", platform="试读站", goal=goal)
    early = (await preview(manuscript, chapter_type="铺垫")).json()
    late = (await preview(manuscript, chapter_type="卷末揭晓")).json()
    assert early["standards"][0]["anchors"] != late["standards"][0]["anchors"]
    assert early["intent"]["original"] == goal and early["intent"]["profile_version"] == 1
    assert early["intent"]["effect"] == {"text": "慢热，重点表现等候", "source": "suggested"}
    assert "继续读" in early["intent"]["check"]["text"]
    assert len(early["suggestions"]) == 5 and not early["criteria"]
    assert not provider.calls
    options = {"profile_version": 1, "intent": {"effect": "读出等待带来的焦灼", "check": ""}}
    adjusted = (await preview(manuscript, options)).json()
    assert adjusted["intent"]["check"] == {"text": "", "source": "removed"}
    report = await begin(manuscript, standard_options=options)
    assert report["settings"]["intent"] == adjusted["intent"]
    assert report["settings"]["standards"] == adjusted["standards"]
    for name, payload, _ in provider.calls:
        if name == "Read":
            assert goal not in str(payload)
        if name == "Draft" and payload["task"]["standards"]:
            assert payload["task"]["author_requests_to_verify"] == {"effect": "读出等待带来的焦灼"}
        if name == "Draft" and not payload["task"]["standards"]:
            assert (
                "author_requests_to_verify" not in payload["task"]
                and not payload["task"]["criteria"]
            )
    provider.calls.clear()
    reader = await begin(manuscript, mode="reader")
    assert not reader["settings"]["standards"] and not reader["settings"]["intent"]
    assert all("行动有前因" not in str(p) and "焦灼" not in str(p) for _, p, _ in provider.calls)


async def test_standard_overlay_reaches_draft_grading_history_and_independent_review(
    manuscript, provider
):
    base = rule("叙述距离", "谁知道钟楼没有响？")
    other = rule("人物选择", "为什么仍在等？")
    edit = rule("叙述距离", "只看听觉距离是否变化？")
    provider.supported_criteria.add("人物选择")
    await profile(manuscript, 0, standards=[base, other])
    options = {"profile_version": 1, "edits": [edit]}
    prepared = (await preview(manuscript, options)).json()
    assert prepared["criteria"] == ["叙述距离", "人物选择"]
    (change,) = prepared["changes"]
    assert (
        change["before"]["question"] == base["question"]
        and change["after"]["question"] == edit["question"]
    )
    report = await begin(manuscript, standard_options=options)
    assert report["status"] == "complete", report
    frozen = report["settings"]["standards"]
    assert frozen == prepared["standards"]
    selected = next(s for s in frozen if s["dimension"] == "叙述距离")
    assert selected["source"] == "run" and selected["version"] == 2
    grade = next(x for x in report["assessments"] if x["dimension"] == "叙述距离")
    assert grade["criterion_id"] == selected["id"]
    for stage in ["Draft", "Grading", "Checks"]:
        assert any(
            selected in p.get("task", {}).get("standards", [])
            for n, p, _ in provider.calls
            if n == stage
        )
    assert all(edit["question"] not in str(p) for n, p, _ in provider.calls if n == "Read")
    provider.calls.clear()
    verified = await trigger(manuscript, report, "verify", target_id=grade["id"])
    assert verified["verification"] == "complete", verified
    assert any(selected in p["task"]["standards"] for n, p, _ in provider.calls if n == "Draft")
    history = (await manuscript[0].get(route_for(manuscript, report) + "/history")).json()
    assert [row["settings"]["standards"] for row in history] == [frozen, frozen]
    removed = await begin(
        manuscript, standard_options={"profile_version": 1, "removals": ["人物选择"]}
    )
    assert removed["settings"]["criteria"] == ["叙述距离"]
    assert (await begin(manuscript, criteria=[]))["settings"]["criteria"] == []
    assert (await begin(manuscript))["settings"]["criteria"] == ["叙述距离", "人物选择"]


async def test_character_rules_require_a_selected_identity_and_do_not_cross_names(
    manuscript, provider
):
    manuscript = await edit_chapter(manuscript, "雨还在下。钟楼没有响。江舟等着回信。")
    client, path, _ = manuscript
    provider.supported_criteria.add("时间")
    first, second = person("掌柜"), person("船主")
    a, b = [dict(rule("叙述距离", p["label"] + "听见了什么？"), person=p) for p in (first, second)]
    await profile(manuscript, 0, criteria="时间", standards=[a, b])

    def character(who):
        return {
            "scope": "character",
            "subject": "江舟",
            "standard_options": {"profile_version": 1, "person": who},
        }

    for who, other in [(first, second), (second, first)]:
        provider.calls.clear()
        opts = character(who)
        start = await client.post(path + "/reviews", json=command(**opts, context="target"))
        assert start.status_code == 200, start.text
        result = await run_queue(client, path, start.json())
        assert result["settings"]["criteria"] == ["时间", "叙述距离"]
        draft = next(p for n, p, _ in provider.calls if n == "Draft")
        assert who["label"] in str(draft) and other["label"] not in str(draft)
        assert all(who["label"] not in str(p) for n, p, _ in provider.calls if n == "Read")
    bare = (await preview(manuscript, scope="character", subject="江舟")).json()
    assert bare["criteria"] == ["时间"] and len(bare["people"]) == 2
    assert (
        await preview(manuscript, {"person": first}, scope="character", subject="陈山")
    ).status_code == 422
    assert (
        await preview(
            manuscript, {"person": {**first, "kind": "memory"}}, scope="character", subject="江舟"
        )
    ).status_code == 409


async def test_saved_rules_survive_old_client_and_changes_are_versioned(manuscript, provider):
    client, path, ch = manuscript
    old = rule("叙述距离", "叙述是否贴近在场者？")
    stored = await profile(manuscript, 0, standards=[{**old, "version": 200}])
    assert stored["profile"]["standards"][0]["version"] == 1
    request = command(
        scope="chapter",
        chapter_id=ch["id"],
        version=ch["version"],
        allow_model=False,
        standard_options={"profile_version": 1},
    )
    blocked = await client.post(path + "/reviews", json=request)
    assert (
        blocked.status_code == 200 and blocked.json()["status"] == "blocked" and not provider.calls
    )
    assert (await client.post(path + "/reviews", json=request)).json() == blocked.json()
    first = await begin(manuscript)
    updated = await profile(manuscript, 1, outline="写在旧客户端的大纲")
    assert updated["profile"]["standards"] == stored["profile"]["standards"]
    stale = await client.post(path + "/reviews", json={**request, "operation_id": str(uuid4())})
    assert stale.status_code == 409
    assert (await preview(manuscript, {"profile_version": 1})).status_code == 409
    assert (await client.get(route_for(manuscript, first))).json()["status"] == "stale"
    new = rule("叙述距离", "读者和当事人分别知道什么？")
    updated = await profile(manuscript, 2, standards=[new])
    version = updated["profile"]["standards"][0]["version"]
    assert version == 3
    reread = await trigger(manuscript, first, "rereview")
    assert reread["settings"]["version"] == 2
    assert (
        next(s for s in reread["settings"]["standards"] if s["dimension"] == "叙述距离")["question"]
        == new["question"]
    )
    history = (await client.get(route_for(manuscript, first) + "/history")).json()
    assert history[0]["settings"] == first["settings"]
    assert (await profile(manuscript, 3, standards=[]))["profile"]["standards"] == []


async def test_profile_defaults_and_one_time_selection_can_be_removed_independently(
    manuscript, provider
):
    respondent = person("东厢")
    people_rule = {**rule("叙述距离", "此人听到了几声钟响？"), "person": respondent}
    await profile(manuscript, 0, criteria="叙述距离\n听觉线索", standards=[people_rule])
    options = {"profile_version": 1, "person": respondent}
    choice = {"scope": "character", "subject": "江舟"}
    result = (await preview(manuscript, options, **choice)).json()
    (change,) = result["changes"]
    assert change["before"]["source"] == "book" and change["after"]["source"] == "character"
    modified = (
        await preview(
            manuscript, {**options, "edits": [rule("叙述距离", "只看第二次钟响")]}, **choice
        )
    ).json()
    assert modified["criteria"] == ["叙述距离", "听觉线索"]
    assert modified["changes"][-1]["before"]["source"] == "character"
    assert modified["changes"][-1]["after"]["source"] == "run"
    empty = (await preview(manuscript, options, criteria=[], **choice)).json()
    assert empty["criteria"] == [] and empty["criteria_source"] == "cleared"
    default = (await preview(manuscript, options, **choice)).json()
    assert default == result and not provider.calls


async def test_explicit_goal_correction_retires_old_inferences_on_followups(manuscript, provider):
    options = {"profile_version": 0, "intent": {"check": "屋外的雨何时停？", "effect": ""}}
    first = await begin(manuscript, goal="听见下雨", standard_options=options)
    target = first["first_screen"][0]
    changed = await trigger(
        manuscript, first, target_id=target, kind="goal", message="看钟声的反差"
    )
    assert changed["settings"]["intent"]["source"] == "feedback"
    assert changed["settings"]["intent"]["check"]["source"] == "unknown"
    provider.calls.clear()
    parent = (await manuscript[0].get(route_for(manuscript, first))).json()
    current = await trigger(manuscript, parent, "verify", target_id=target)
    assert current["verification"] == "complete"
    assert current["settings"]["intent"] == changed["settings"]["intent"]
    assert "屋外的雨何时停" not in str(provider.calls)


async def test_saved_memory_identity_is_scoped_to_the_current_book(author):
    from uuid import UUID

    from tests.memory.conftest import Book

    client, path, _ = author
    book = Book(
        client, path, UUID((await client.get("auth/me")).json()["id"]), UUID(path.split("/")[-1])
    )
    await book.append("江舟又名南客。", "江舟听见潮声。")
    await book.work()
    lookup = {"scope": "character", "subject": "江舟"}
    candidate = (await preview(author, **lookup)).json()["people"][0]
    assert candidate["kind"] == "memory"
    await profile(
        author, 0, standards=[{**rule("人物选择", "所见会改变选择吗？"), "person": candidate}]
    )
    selected = (await preview(author, {"person": candidate}, **lookup)).json()
    assert selected["criteria"] == ["人物选择"]
    other = (await client.post("books", json={"title": "同名"})).json()["id"]
    different = (client, "books/" + other, None)
    assert (await preview(different, {"person": candidate}, **lookup)).status_code == 409


async def test_rule_budget_is_checked_before_dispatch_and_invalid_anchors_fail(
    manuscript, provider
):
    client, path, ch = manuscript
    invalid = rule("叙述距离", "视角归谁？")
    invalid["anchors"].pop("8")
    bad = await client.post(
        path + "/reviews",
        json=command(
            scope="chapter",
            chapter_id=ch["id"],
            version=ch["version"],
            standard_options={"profile_version": 0, "edits": [invalid]},
        ),
    )
    assert bad.status_code == 422
    large = [rule(f"标准{number}", "查" * 2000) for number in range(20)]
    blocked = await begin(manuscript, standard_options={"profile_version": 0, "edits": large})
    assert blocked["status"] == "blocked" and "输入窗口" in blocked["error"]
    assert not provider.calls and blocked["usage"]["calls"] == 0


async def test_profile_conflict_preserves_unrelated_and_same_named_rules(manuscript):
    client, path, _ = manuscript
    a = rule("人物选择", "选择的代价是什么？")
    b = rule("叙述距离", "能看到什么？")
    scoped = {**a, "person": person("城西掌柜")}
    initial = await profile(manuscript, 0, criteria="人物选择\n叙述距离", standards=[a, b, scoped])
    saved = initial["profile"]["standards"]
    outline = await profile(manuscript, 1, outline="只改大纲", criteria="人物选择\n叙述距离")
    assert outline["profile"]["standards"] == saved
    final = await profile(
        manuscript, 2, outline="只改大纲", criteria="叙述距离", standards=saved[1:]
    )
    conflict = await client.put(
        path + "/profile",
        json={"operation_id": str(uuid4()), "base_version": 1, "profile": initial["profile"]},
    )
    assert conflict.status_code == 409 and conflict.json()["profile_version"] == 3
    assert conflict.json()["profile"]["standards"] == saved[1:] == final["profile"]["standards"]
    assert [r["profile"]["standards"] for r in (await client.get(path + "/profiles")).json()] == [
        saved[1:],
        saved,
        saved,
    ]


async def test_preview_version_check_and_no_preferences_do_not_reset_stability(
    manuscript, provider
):
    client, path, _ = manuscript
    first = await begin(manuscript)
    provider.reverse = True
    repeated = await begin(manuscript, standard_options={"profile_version": 0})
    assert repeated["status"] == "partial" and not repeated["first_screen"]
    report = await client.post(
        path + "/reviews/standards-preview",
        json={
            "revision": first["revision"],
            "memory_version": first["memory_version"] + 1,
            "scope": "chapter",
            "mode": "full",
            "standard_options": {"profile_version": 0},
        },
    )
    assert report.status_code == 409
    again = await begin(manuscript)
    assert not again["first_screen"] and all(
        "不稳定" in item["reason"] for item in again["findings"]
    )
