"""A permissive offline reviewer overlooks dated evidence already sent to Checks."""

import pytest
from test_adjudication import route_for
from test_boundaries import add_chapter
from test_revisions import edit, trigger
from test_worker import begin

from benchmarks.review.trace import check_original

WEATHER = "第五日午夜，城墙上的霜更厚了。"
ACTION = "第五日午夜，林舟封存了铜匣。"
DENIAL = "第五日午夜，林舟没有封存铜匣。"


def install(
    provider,
    anchor,
    *,
    positive=False,
    time="第五日午夜",
    channel="objective",
    perspective="text",
    subject="林舟",
    judgment="重看封存时点与等待的关系。",
    extra=None,
):
    original = provider.answer

    def answer(name, payload, system):
        if name == "ProbeList":
            return {"queries": [{"terms": ["林舟", "封存", "铜匣"], "question": "查封存记录"}]}
        result = original(name, payload, system)
        if name == "Draft" and result["candidates"]:
            candidate = result["candidates"][0]
            candidate.update(premises=[], evidence=[anchor], judgment="霜厚表现出等待之久。")
            if "商业网文编辑。" in system:
                candidate.update(
                    kind="revisit",
                    judgment=judgment,
                    evidence=[anchor, extra] if extra else [anchor],
                    perspective=perspective,
                    premises=[
                        {
                            "subject": subject,
                            "predicate": "封存",
                            "object": "铜匣",
                            "time": time,
                            "channel": channel,
                            "positive": positive,
                            "source": 0,
                        }
                    ],
                )
        if name == "Checks":
            for item, check in zip(payload["candidates"], result["checks"], strict=True):
                check["premises"] = [True] * len(item["premises"])
        return result

    provider.answer = answer


def commercial_check(provider):
    return next(
        payload
        for name, payload, _ in provider.calls
        if name == "Checks" and payload["candidates"][0]["id"].startswith("commercial.")
    )


def assert_held(report, quote):
    literary, held = report["findings"]
    assert report["status"] == "partial" and held["status"] == "pending"
    assert report["first_screen"] == [literary["id"]]
    assert [score["score"] for score in report["assessments"]] == [7, None]
    assert all(held["id"] not in score["finding_ids"] for score in report["assessments"])
    assert [item["quote"] for item in held["evidence"]] == [WEATHER]
    assert [item["quote"] for item in held["counter"]] == [quote]
    return held


@pytest.mark.parametrize(
    "line,opposite,positive",
    [
        (ACTION, ACTION, False),
        (DENIAL, DENIAL, True),
        ("🌙灯灭了。第五日子正，林舟亲手封存了铜匣。", "第五日子正，林舟亲手封存了铜匣。", False),
        ("林舟第五日午夜并未封存铜匣。", "林舟第五日午夜并未封存铜匣。", True),
        ("第四日午夜，林舟封存了铜匣。" + DENIAL, DENIAL, True),
        (DENIAL + "第六日午夜，林舟封存了铜匣。", DENIAL, True),
        (ACTION + "更正：第五日午夜，林舟没有封存铜匣。", "更正：" + DENIAL, True),
    ],
)
async def test_retrieved_dated_act_suspends_only_its_dependent_claim(
    manuscript, provider, line, opposite, positive
):
    old = await edit(manuscript, line)
    await add_chapter(old, "客栈已经打烊。")
    current = await add_chapter(old, WEATHER)
    install(provider, {"ref": "p3", "quote": WEATHER}, positive=positive)
    report = await begin(current)
    assert line in [r["text"] for r in commercial_check(provider)["sources"]]
    held = assert_held(report, opposite)
    counter = held["counter"][0]
    assert counter["chapter_id"] == old[2]["id"] and counter["version"] == old[2]["version"]
    assert counter["paragraph_id"] == old[2]["paragraphs"][0]["id"]
    assert line[counter["start"] : counter["end"]] == opposite
    assert all(
        held["id"] not in str(p) for n, p, _ in provider.calls if n in {"Grading", "Selection"}
    )
    trace = (await current[0].get(route_for(current, report) + "/trace")).raise_for_status().json()
    assert any(d["id"] == held["id"] and d["status"] == "pending" for d in trace["decisions"])
    assert len(trace["calls"]) == len(provider.calls)


@pytest.mark.parametrize(
    "line,changes",
    [
        (DENIAL, {}),
        ("第五日午夜，林舟望着铜匣。", {}),
        ("第五日午夜，林舟封存了铁匣。", {}),
        ("第五日午夜，林舟封存了铜匣钥匙。", {}),
        ("第五日午夜，林舟的徒弟封存了铜匣。", {}),
        ("第五日午夜，陆青封存了铜匣。", {}),
        ("第五日午夜，李天明封存了铜匣。", {"subject": "李天亮"}),
        ("第五日午夜，林舟还没有封存铜匣。稍后才封存。", {"positive": True}),
        ("第五日午夜，林舟曾封存过铜匣。", {}),
        ("第五日午夜，林舟寄出了铜匣。", {}),
        ("第五日清晨，林舟封存了铜匣。", {}),
        ("第六日午夜，林舟封存了铜匣。", {}),
        ("第五日清晨，林舟没有封存铜匣。" + ACTION, {"time": "第五日清晨"}),
        ("第五日清晨，林舟没有封存铜匣。" + ACTION, {"positive": True}),
        ("林舟封存了铜匣。", {}),
        ("午夜，林舟封存了铜匣。", {"time": "午夜"}),
        ("昨日午夜，林舟封存了铜匣。", {"time": "昨天午夜"}),
        ("此刻，林舟封存了铜匣。", {"time": "此刻"}),
        ("未知，林舟封存了铜匣。", {"time": "未知"}),
        ("管家误以为" + ACTION, {}),
        ("倘若第五日午夜，林舟封存了铜匣，事情就好办了。", {}),
        ("第五日午夜，林舟封存了铜匣？", {}),
        ("管家说：“我亲眼所见。" + ACTION + "”", {}),
        ("大纲计划：" + ACTION, {}),
        (ACTION + "更正：" + DENIAL, {}),
        (ACTION + "上一句有误。", {}),
        (ACTION, {"channel": "belief"}),
        (ACTION, {"channel": "statement"}),
        (ACTION, {"channel": "seen"}),
        (ACTION, {"channel": "reader"}),
        (ACTION, {"perspective": "character"}),
        (ACTION, {"perspective": "reader"}),
        (ACTION, {"perspective": "plan"}),
    ],
)
async def test_unrelated_or_qualified_sources_are_not_remote_contradictions(
    manuscript, provider, line, changes
):
    old = await edit(manuscript, line)
    current = await add_chapter(old, WEATHER)
    install(provider, {"ref": "p2", "quote": WEATHER}, **changes)
    report = await begin(current)
    assert line in [r["text"] for r in commercial_check(provider)["sources"]]
    assert report["status"] == "complete" and len(report["first_screen"]) == 2
    assert all(not finding["counter"] for finding in report["findings"])


@pytest.mark.parametrize("first", [True, False])
async def test_same_chapter_nonadjacent_anchor_in_either_order(manuscript, provider, first):
    lines = [WEATHER, "城楼下传来脚步声。", ACTION]
    current = await edit(manuscript, *(lines if first else reversed(lines)))
    install(provider, {"ref": "p1" if first else "p3", "quote": WEATHER})
    report = await begin(current)
    assert ACTION in [r["text"] for r in commercial_check(provider)["core"]]
    assert_held(report, ACTION)


@pytest.mark.parametrize("hidden", ["outside", "end", "partial", "revised"])
async def test_never_use_hidden_or_superseded_material(manuscript, provider, hidden):
    opts = {}
    if hidden in {"outside", "revised"}:
        old = await edit(manuscript, ACTION)
        if hidden == "revised":
            await edit(old, DENIAL)
        else:
            opts["context"] = "target"
        current = await add_chapter(old, WEATHER)
        ref = "p2" if hidden == "revised" else "p1"
    else:
        current = await edit(manuscript, WEATHER, "天快亮了。", ACTION[:-1] + "钥匙。")
        index, offset = (0, len(WEATHER)) if hidden == "end" else (2, len(ACTION) - 1)
        opts["end"] = {"paragraph_id": current[2]["paragraphs"][index]["id"], "offset": offset}
        ref = "p1"
    install(provider, {"ref": ref, "quote": WEATHER})
    report = await begin(current, **opts)
    assert report["status"] == "complete" and len(report["first_screen"]) == 2
    assert ACTION not in str(provider.calls) and "钥匙" not in str(provider.calls)
    assert all(not finding["counter"] for finding in report["findings"])


async def test_history_preserves_dated_counter_and_no_score_after_challenge(manuscript, provider):
    old = await edit(manuscript, ACTION)
    current = await add_chapter(old, WEATHER)
    source = {"ref": "p2", "quote": WEATHER}
    install(provider, source)
    first = await begin(current)
    held = assert_held(first, ACTION)
    original = provider.answer

    def challenge(name, payload, system):
        result = original(name, payload, system)
        if name == "Ruling":
            result.update(evidence=[source], decision="uphold", reason="再次核对等待的时点。")
        return result

    provider.answer = challenge
    child = await trigger(
        current, first, kind="challenge", target_id=held["id"], message="核实一下。"
    )
    assert child["verdict"]["decision"] == "uphold"
    assert_held(child, ACTION)
    history = (
        (await current[0].get(route_for(current, first) + "/history")).raise_for_status().json()
    )
    assert len(history) == 2
    assert history[0]["findings"] == first["findings"]
    assert history[1]["assessments"] == first["assessments"]


@pytest.mark.parametrize(
    "other",
    ["", "管家说：“" + ACTION + "”", "有人以为" + DENIAL, "第四日午夜，林舟没有封存铜匣。"],
)
async def test_unrelated_only_citation_marks_missing_support_not_a_contradiction(
    manuscript, provider, other
):
    current = await edit(manuscript, WEATHER, "这一刻很安静。", other or "城墙上只有雪。")
    install(provider, {"ref": "p1", "quote": WEATHER}, judgment=DENIAL)
    report = await begin(current)
    literary, bad = report["findings"]
    assert report["first_screen"] == [literary["id"]]
    assert bad["status"] == "pending" and "缺少" in bad["reason"] and not bad["counter"]
    assert [score["score"] for score in report["assessments"]] == [7, None]
    assert all(bad["id"] not in score["finding_ids"] for score in report["assessments"])


@pytest.mark.parametrize(
    "quote,other,extra",
    [
        (DENIAL, "", False),
        ("林舟没有把箱子封起来。", "", False),
        ("他没有封存铜匣。", "", False),
        ("阿舟没有封存铜匣。", "", False),
        ("他并没有封好那只匣子。", "", False),
        (WEATHER, DENIAL, True),
        (WEATHER, DENIAL, False),
    ],
)
async def test_keep_related_paraphrase_or_direct_matching_support(
    manuscript, provider, quote, other, extra
):
    current = await edit(manuscript, quote, "城墙上风声正紧。", other or "远处灯熄了。")
    install(
        provider,
        {"ref": "p1", "quote": quote},
        judgment=DENIAL,
        extra={"ref": "p3", "quote": other} if extra else None,
    )
    report = await begin(current)
    assert report["status"] == "complete" and len(report["first_screen"]) == 2
    assert all(not finding["counter"] for finding in report["findings"])
    finding = report["findings"][1]
    submitted = commercial_check(provider)["candidates"][0]
    check_original(finding, submitted)
    assert next(f for f in report["front"] if f["id"] == finding["id"])["quote"] == quote
    trace = (await current[0].get(route_for(current, report) + "/trace")).raise_for_status().json()
    linked = [d for d in trace["dependencies"] if "checked_support" in d]
    if other and not extra:
        (link,) = linked
        assert link["finding_id"] == finding["id"] and link["fact"] == 0
        assert link["checked_support"]["quote"] == DENIAL
        assert link["checked_support"]["paragraph_id"] == current[2]["paragraphs"][2]["id"]
        assert any(c["id"] == link["receipt"] and c["stage"] == "check" for c in trace["calls"])
    else:
        assert not linked


@pytest.mark.parametrize(
    "lines",
    [
        ["管家说：“仔细听。", ACTION, "我没看错。”"],
        [ACTION, "上一条作废。"],
        [ACTION, "更正：" + DENIAL],
    ],
)
async def test_adjacent_direct_action_is_still_checked_in_context(manuscript, provider, lines):
    current = await edit(manuscript, WEATHER, *lines)
    install(provider, {"ref": "p1", "quote": WEATHER})
    report = await begin(current)
    assert report["status"] == "complete" and len(report["first_screen"]) == 2
    assert all(not finding["counter"] for finding in report["findings"])


async def test_later_dated_correction_supersedes_only_its_own_action(manuscript, provider):
    old = await edit(manuscript, ACTION)
    await add_chapter(old, "更正：" + DENIAL)
    current = await add_chapter(old, WEATHER)
    install(provider, {"ref": "p3", "quote": WEATHER}, judgment=DENIAL)
    report = await begin(current)
    assert report["status"] == "complete"
    assert [score["score"] for score in report["assessments"]] == [7, 7]
    trace = (await current[0].get(route_for(current, report) + "/trace")).raise_for_status().json()
    (support,) = [d["checked_support"] for d in trace["dependencies"] if "checked_support" in d]
    assert support["quote"] == "更正：" + DENIAL


async def test_uncited_positive_action_stays_unscored_without_support(manuscript, provider):
    current = await edit(manuscript, WEATHER, "门上还压着雪。")
    install(provider, {"ref": "p1", "quote": WEATHER}, judgment=ACTION, positive=True)
    report = await begin(current)
    literary, unsupported = report["findings"]
    assert report["first_screen"] == [literary["id"]]
    assert unsupported["status"] == "pending" and "缺少" in unsupported["reason"]
    assert not unsupported["counter"]
    assert [score["score"] for score in report["assessments"]] == [7, None]


async def test_author_can_withdraw_pending_claim_without_restoring_its_score(manuscript, provider):
    old = await edit(manuscript, ACTION)
    current = await add_chapter(old, WEATHER)
    install(provider, {"ref": "p2", "quote": WEATHER}, judgment=DENIAL)
    first = await begin(current)
    held = assert_held(first, ACTION)
    original = provider.answer

    def withdraw(name, payload, system):
        result = original(name, payload, system)
        if name == "Ruling":
            result.update(
                decision="withdraw",
                basis="misreading",
                evidence=[{"ref": "p1", "quote": ACTION}],
                reason="前文已写明封存，原判断有误。",
            )
        if name == "Grounding":
            for link in result["links"]:
                link["relation"] = "opposes"
        return result

    provider.answer = withdraw
    child = await trigger(
        current,
        first,
        kind="evidence",
        target_id=held["id"],
        message="请复核前文。",
        evidence=held["counter"],
    )
    assert child["verdict"]["decision"] == "withdraw"
    assert child["first_screen"] == first["first_screen"]
    assert [score["score"] for score in child["assessments"]] == [7, None]
    assert all(item["id"] != held["id"] for item in child["findings"])
    history = (
        (await current[0].get(route_for(current, first) + "/history")).raise_for_status().json()
    )
    assert history[0]["findings"] == first["findings"]
    assert history[1]["findings"] == child["findings"]
