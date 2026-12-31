"""Only actual manuscript observations may supply or contradict a premise."""

import subprocess
import sys

import pytest
from test_boundaries import add_chapter
from test_dated_counterevidence import install
from test_published_premises import ANCHOR, NO, TIME, YES, inject
from test_revisions import edit
from test_worker import begin


@pytest.mark.parametrize(
    "lead,tail",
    [
        ("管事说：“你记错了。", "请记住。”"),
        ("他的计划如下：", "后面的细节再议。"),
    ],
)
async def test_different_paragraphs_keep_the_embedded_speaker(manuscript, provider, lead, tail):
    m = await edit(manuscript, lead, NO, tail)
    # The cross-paragraph qualifier and its end are both visible in the check.
    install(provider, {"ref": "p2", "quote": NO}, time=TIME, positive=True)
    report = await begin(m)
    assert [a["score"] for a in report["assessments"]] == [7, 7]
    assert all(not f["counter"] for f in report["findings"])


@pytest.mark.parametrize(
    "line",
    [
        "第七天清晨，陆青封存了铜匣。",
        "第7日早晨，林舟打开了铜匣。",
        "林舟第7日早晨封存了账本。",
        "第七日清晨，陆青没有封存铜匣。",
    ],
)
async def test_wrong_slot_is_a_missing_source_not_a_counterexample(manuscript, provider, line):
    positive = "没有" not in line
    install(provider, {"ref": "p1", "quote": line}, time=TIME, positive=positive)
    inject(provider, "alternative", YES if positive else NO)
    report = await begin(await edit(manuscript, line))
    valid, held = report["findings"]
    assert held["status"] == "pending" and "缺少" in held["reason"]
    assert held["evidence"][0]["quote"] == line and not held["counter"]
    assert report["first_screen"] == [valid["id"]]
    assert [item["score"] for item in report["assessments"]] == [7, None]


@pytest.mark.parametrize(
    "line",
    [
        "第七天清晨，他封存了铜匣。",
        "第七天清晨，阿舟封存了铜匣。",
        "第七天清晨，林舟封好了铜匣。",
        "第七天清晨，林舟封存了那只匣子。",
        "第七天清晨，林舟封存了铜匣。陆青打开了铜匣。",
    ],
)
async def test_alias_pronoun_and_paraphrase_remain_for_the_semantic_check(
    manuscript, provider, line
):
    install(provider, {"ref": "p1", "quote": line}, time=TIME, positive=True, judgment=YES)
    report = await begin(await edit(manuscript, line))
    assert [a["score"] for a in report["assessments"]] == [7, 7]
    assert all(not f["counter"] for f in report["findings"])


@pytest.mark.parametrize("lead", ["原计划如下：", "管事说：", "信上写着：", "旧稿如下："])
async def test_intro_cannot_hide_later_independent_observation(manuscript, provider, lead):
    m = await edit(manuscript, YES, lead, NO, NO)
    install(provider, ANCHOR, time=TIME, positive=True)
    report = await begin(m)
    held = report["findings"][1]
    assert held["status"] == "pending"
    (evidence,) = held["counter"]
    assert evidence["quote"] == NO and evidence["paragraph_id"] == m[2]["paragraphs"][3]["id"]


async def test_different_direct_action_can_be_supported_elsewhere_in_the_check(
    manuscript, provider
):
    other = "第七日早晨，陆青封存了铜匣。"
    install(provider, {"ref": "p1", "quote": other}, time=TIME, positive=True, judgment=YES)
    m = await edit(manuscript, other, YES)
    report = await begin(m)
    item = report["findings"][1]
    assert item["status"] == "verified" and not item["counter"]
    assert item["evidence"][0]["quote"] == other
    assert item["checked_support"]["quote"] == YES
    assert item["checked_support"]["paragraph_id"] == m[2]["paragraphs"][1]["id"]


@pytest.mark.parametrize(
    "action,expected",
    [
        ("收到", "verified"),
        ("接到", "verified"),
        ("接过", "verified"),
        ("寄出", "pending"),
        ("读到", "pending"),
        ("听到", "pending"),
        ("看到", "pending"),
    ],
)
async def test_reception_is_not_dispatch_or_knowledge(manuscript, provider, action, expected):
    line = f"第七日清晨，魏冰{action}密信。"
    install(provider, {"ref": "p1", "quote": line}, time=TIME, positive=True, subject="魏冰")
    base = provider.answer

    def answer(name, payload, system):
        result = base(name, payload, system)
        if name == "Draft" and "商业网文编辑。" in system:
            candidate = result["candidates"][0]
            candidate["premises"][0].update(predicate="收到", object="密信")
            candidate["judgment"] = "第七天清晨，魏冰收到密信。"
        return result

    provider.answer = answer
    report = await begin(await edit(manuscript, line))
    valid, item = report["findings"]
    assert item["status"] == expected and not item["counter"]
    assert valid["id"] in report["first_screen"]
    assert (item["id"] in report["first_screen"]) == (expected == "verified")
    assert [a["score"] for a in report["assessments"]] == [7, 7 if expected == "verified" else None]


@pytest.mark.parametrize("time,expected", [("清晨", "pending"), ("黄昏", "verified")])
async def test_broad_fact_uses_the_actual_clock_in_its_quote(manuscript, provider, time, expected):
    install(provider, ANCHOR, time="第七日", positive=True)
    inject(provider, "condition", f"第7天{time}，林舟没有封存铜匣。")
    report = await begin(await edit(manuscript, YES))
    assert report["findings"][1]["status"] == expected


async def test_no_grade_explains_held_fact_separately_from_coverage(manuscript, provider):
    m = await edit(manuscript, YES)
    await add_chapter(m, "巷口静了。")
    install(provider, ANCHOR, time=TIME, positive=True)
    inject(provider, "effect", NO)
    report = await begin(m, context="book")
    valid, held = report["findings"]
    assert report["first_screen"] == [valid["id"]]
    assert [item["score"] for item in report["assessments"]] == [7, None]
    assert held["status"] == "pending" and "作用" in held["reason"]
    assert report["assessments"][1]["reason"] == held["reason"]
    assert sum("待整理" in g for g in report["gaps"]) == 1
    assert sum(held["reason"] in g for g in report["gaps"]) == 1


@pytest.mark.parametrize(
    "word,expected",
    [
        ("没能", "pending"),
        ("未能", "pending"),
        ("并未能", "pending"),
        ("并非没能", "verified"),
        ("可能没能", "verified"),
        ("不一定能", "verified"),
    ],
)
async def test_negation_of_a_completed_action_is_distinct_from_inference(
    manuscript, provider, word, expected
):
    line = f"第七天清晨，林舟{word}封存铜匣。"
    install(provider, {"ref": "p1", "quote": line}, time=TIME, positive=True, judgment=YES)
    report = await begin(await edit(manuscript, line))
    assert report["findings"][1]["status"] == expected
    assert [a["score"] for a in report["assessments"]] == [7, 7 if expected == "verified" else None]


@pytest.mark.parametrize(
    "imports",
    [
        "import app.editorial.events; import app.memory.local",
        "import app.memory.local; import app.editorial.events",
    ],
)
def test_story_time_and_message_channels_import_in_either_order(imports):
    # A process with warmed import caches cannot detect an initialization cycle.
    subprocess.run([sys.executable, "-c", imports], check=True)
