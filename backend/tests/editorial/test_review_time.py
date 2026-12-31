"""Review-time checks on the actual source and independently submitted rationale."""

import pytest
from test_adjudication import route_for
from test_dated_counterevidence import install
from test_revisions import edit, trigger
from test_worker import begin

MORNING = "第七日清晨，林舟封存了铜匣。"


def rationale(provider, reason):
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Checks":
            for check in reply["checks"]:
                if check["id"].startswith("commercial."):
                    check["reason"] = reason
        return reply

    provider.answer = answer


def assert_pending(report, reason):
    literary, held = report["findings"]
    assert held["status"] == "pending" and reason in held["reason"]
    assert not held["counter"]
    assert report["first_screen"] == [literary["id"]]
    assert [entry["id"] for entry in report["front"]] == [literary["id"]]
    assert [grade["score"] for grade in report["assessments"]] == [7, None]
    assert all(held["id"] not in grade["finding_ids"] for grade in report["assessments"])
    return held


@pytest.mark.parametrize(
    "line,time,judgment",
    [
        (MORNING, "第七日黄昏", "第七日傍晚，林舟封存了铜匣。"),
        (MORNING, "第七日", "第七日傍晚，林舟封存了铜匣。"),
        (MORNING, "傍晚", "林舟傍晚封存了铜匣。"),
        ("林舟第七日早晨封存了铜匣。", "第七日深夜", "交代了封存时间。"),
        ("林舟封存了铜匣。", "第七日早晨", MORNING),
        ("第七日早晨八点，林舟封存了铜匣。", "第七日早晨九点", "交代了封存时间。"),
        ("林舟第七日晚上封存了铜匣。", "第七日早晨", MORNING),
        ("第七日，林舟封存了铜匣。", "第七日早晨", MORNING),
        ("早晨，林舟封存了铜匣。", "第七日早晨", MORNING),
        ("昨天上午，林舟封存了铜匣。", "昨日午后", "交代了封存时间。"),
        (
            "第七日清晨，林舟封存了铜匣。第七日傍晚，陆青封存了铜匣。",
            "第七日傍晚",
            "交代了封存时间。",
        ),
    ],
)
async def test_unsupported_time_is_a_gap_not_counterevidence(
    manuscript, provider, line, time, judgment
):
    anchor = {"ref": "p1", "quote": "封存了铜匣", "start": line.index("封存")}
    install(provider, anchor, positive=True, time=time, judgment=judgment)
    report = await begin(await edit(manuscript, line))
    held = assert_pending(report, "引文")
    assert held["evidence"][0]["quote"] == anchor["quote"]
    assert all(
        held["id"] not in str(p) for n, p, _ in provider.calls if n in {"Grading", "Selection"}
    )


@pytest.mark.parametrize(
    "line,time",
    [
        (MORNING, "第七日早晨"),
        (MORNING, "第7天上午"),
        ("第七日早晨八点，林舟封存了铜匣。", "第七日上午"),
        ("林舟封存了铜匣。", "此刻"),
        (MORNING, "第七日"),
        (MORNING, "早晨"),
        ("翌日午后，林舟封存了铜匣。", "次日下午"),
        ("今日午正，林舟封存了铜匣。", "今天中午"),
        ("第七天早晨，林舟没有封存铜匣。第七天黄昏，林舟封存了铜匣。", "第七天傍晚"),
    ],
)
async def test_more_precise_or_equivalent_times_are_preserved(manuscript, provider, line, time):
    install(provider, {"ref": "p1", "quote": line}, positive=True, time=time)
    report = await begin(await edit(manuscript, line))
    assert report["status"] == "complete"
    assert [grade["score"] for grade in report["assessments"]] == [7, 7]


@pytest.mark.parametrize(
    "line,positive,reason",
    [
        (MORNING, True, "第七日早晨，林舟没有封存铜匣。"),
        (MORNING, True, "核验结果：林舟第七日清晨并未封存铜匣。"),
        (MORNING, True, "林舟没封存铜匣。"),
        (MORNING, True, "原文明确显示林舟没有封存铜匣。"),
        ("第七日早晨，林舟没有封存铜匣。", False, MORNING),
    ],
)
async def test_reason_cannot_contradict_approved_premise(
    manuscript, provider, line, positive, reason
):
    m = await edit(manuscript, line)
    install(provider, {"ref": "p1", "quote": line}, positive=positive, time="第七日早晨")
    rationale(provider, reason)
    report = await begin(m)
    held = assert_pending(report, "核验理由")
    assert held["evidence"][0]["quote"] == line
    assert held["reason"] != reason


@pytest.mark.parametrize(
    "reason",
    [
        "第七日早晨，陆青没有封存铜匣。",
        "第七日早晨，林舟没有打开铜匣。",
        "第七日早晨，林舟没有封存铁匣。",
        "第七日傍晚，林舟没有封存铜匣。",
        "若林舟没有封存铜匣，等待会失去意义。",
        "他声称：“林舟没封存铜匣。”",
        "林舟没有封存铜匣吗？",
        "林舟并非没有封存铜匣。",
        "没有冲突。林舟封存了铜匣。",
    ],
)
async def test_other_assertions_are_not_vetoes(manuscript, provider, reason):
    install(provider, {"ref": "p1", "quote": MORNING}, positive=True, time="第七日清晨")
    rationale(provider, reason)
    report = await begin(await edit(manuscript, MORNING))
    assert report["status"] == "complete"
    assert [grade["score"] for grade in report["assessments"]] == [7, 7]


async def test_disputed_check_keeps_evidence_and_no_score_on_uphold(manuscript, provider):
    m = await edit(manuscript, MORNING)
    anchor = {"ref": "p1", "quote": MORNING}
    install(provider, anchor, positive=True, time="第七日清晨")
    rationale(provider, "林舟没有封存铜匣。")
    first = await begin(m)
    held = assert_pending(first, "核验理由")
    original = provider.answer

    def uphold(name, payload, system):
        result = original(name, payload, system)
        if name == "Ruling":
            result.update(evidence=[anchor], decision="uphold", reason="再次核对封存记录。")
        return result

    provider.answer = uphold
    child = await trigger(m, first, kind="challenge", target_id=held["id"], message="请复核。")
    assert child["verdict"]["decision"] == "uphold"
    assert_pending(child, "核验理由")
    history = (await m[0].get(route_for(m, first) + "/history")).raise_for_status().json()
    assert len(history) == 2 and history[0]["findings"] == first["findings"]
    assert history[1]["assessments"] == first["assessments"]


@pytest.mark.parametrize("misbound", [True, False])
async def test_two_dated_occurrences_have_their_own_citations(manuscript, provider, misbound):
    evening = "第七日傍晚，林舟又封存了铜匣。"
    m = await edit(manuscript, MORNING, evening)
    install(
        provider,
        {"ref": "p1", "quote": MORNING},
        positive=True,
        time="第七日早晨",
        extra={"ref": "p2", "quote": evening},
    )
    original = provider.answer

    def answer(name, payload, system):
        reply = original(name, payload, system)
        if name == "Draft" and reply["candidates"] and "商业网文编辑。" in system:
            facts = reply["candidates"][0]["premises"]
            facts.append({**facts[0], "source": 0 if misbound else 1, "time": "第七日傍晚"})
        return reply

    provider.answer = answer
    rationale(provider, MORNING + evening)
    report = await begin(m)
    if misbound:
        assert_pending(report, "引文")
    else:
        assert report["status"] == "complete"
        assert [grade["score"] for grade in report["assessments"]] == [7, 7]


@pytest.mark.parametrize("time", ["此时", "当下"])
async def test_relative_present_still_checks_nearby_action(manuscript, provider, time):
    from test_local_counterevidence import ACTION, assertion, install_claim

    # No distinct story time in the cited passage, only the action in its immediate context.
    setting = "旧站台的雪融了。"
    claim = assertion(time=time)
    install_claim(provider, claim, {"ref": "p1", "quote": setting})
    report = await begin(await edit(manuscript, setting, ACTION))
    (item,) = [f for f in report["findings"] if f["judgment"] == claim["judgment"]]
    assert item["status"] == "pending" and item["id"] not in report["first_screen"]


@pytest.mark.parametrize("time", ["此时", "当下"])
async def test_a_separate_afternoon_setting_does_not_identify_the_present(
    manuscript, provider, time
):
    from test_local_counterevidence import ACTION, SETTING, assertion, install_claim

    claim = assertion(time=time)
    install_claim(provider, claim, {"ref": "p1", "quote": SETTING})
    report = await begin(await edit(manuscript, SETTING, ACTION))
    (item,) = [f for f in report["findings"] if f["judgment"] == claim["judgment"]]
    assert item["status"] == "verified" and not item["counter"]
    assert report["status"] == "complete"
