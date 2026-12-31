"""Author-visible outcomes when both model stages endorse a misplaced quotation."""

from copy import deepcopy

import pytest
from test_adjudication import route_for
from test_revisions import edit, trigger
from test_worker import begin

SETTING = "午后，旧站台的雪融了。"
ACTION = "值班员递交了车票。"
DENIAL = "值班员没有递交车票。"


def install_claim(provider, claim, source, stage="initial"):
    answer = provider.answer

    def inject(name, payload, system):
        reply = answer(name, payload, system)
        if name == "Draft" and reply["candidates"]:
            candidate = reply["candidates"][0]
            if stage != "initial" or "商业网文编辑。" not in system:
                candidate.update(premises=[], judgment="雪融暗示时节变化。", evidence=[source])
            else:
                candidate.update(claim, evidence=[source])
                sibling = deepcopy(candidate)
                sibling.update(kind="keep", premises=[], judgment="融雪暗示时间推进。")
                reply["candidates"].append(sibling)
        if name == "Ruling" and stage == "revision":
            reply["evidence"] = [source]
            reply["replacement"].update(claim, evidence=[source])
        if name == "Checks":
            for candidate, check in zip(payload["candidates"], reply["checks"], strict=True):
                check["premises"] = [True] * len(candidate["premises"])
        return reply

    provider.answer = inject


def assertion(**changes):
    fact = {
        "subject": "值班员",
        "predicate": "递交",
        "object": "车票",
        "time": "午后",
        "positive": False,
        "channel": "objective",
        "source": 0,
    }
    fact.update(changes)
    return {"kind": "revisit", "judgment": "重看这一动作的交代。", "premises": [fact]}


@pytest.mark.parametrize(
    "line,claim",
    [
        (ACTION, assertion()),
        ("值班员当场递交了车票。", assertion()),
        (DENIAL, assertion(positive=True)),
        ("桥边有人重重叹了一口气。", assertion(subject="桥边人", predicate="发出", object="叹气")),
    ],
)
async def test_unrelated_anchor_and_local_opposite_hold_only_that_finding(
    manuscript, provider, line, claim
):
    manuscript = await edit(manuscript, SETTING, line)
    install_claim(provider, claim, {"ref": "p1", "quote": SETTING})
    first = await begin(manuscript)
    (bad,) = [f for f in first["findings"] if f["judgment"] == claim["judgment"]]
    assert bad["status"] == "pending" and bad["reason"] != "已检查语境"
    assert first["status"] == "partial" and bad["id"] not in first["first_screen"]
    assert all(bad["id"] not in a["finding_ids"] for a in first["assessments"])
    assert [a["score"] for a in first["assessments"]] == [7, 7]
    assert {f["judgment"] for f in first["front"]} == {"雪融暗示时节变化。", "融雪暗示时间推进。"}
    trace = (await manuscript[0].get(route_for(manuscript, first) + "/trace")).json()
    assert len(trace["calls"]) == len(provider.calls)
    assert any(d["id"] == bad["id"] and d["status"] == "pending" for d in trace["decisions"])


@pytest.mark.parametrize(
    "anchor,line,changes",
    [
        (SETTING, "雪又下起来了。", {}),
        (SETTING, "值班员递交了收据。", {}),
        (SETTING, "值班员递交了车票复印件。", {}),
        (SETTING, "列车长递交了车票。", {}),
        (SETTING, "值班员说列车长递交了车票。", {}),
        (SETTING, "值班员如果递交了车票，就可以离开。", {}),
        (SETTING, "“值班员递交了车票。”", {}),
        (SETTING, "“你记错了。值班员递交了车票。”", {}),
        (SETTING, "有人猜测值班员递交了车票。", {}),
        (SETTING, "次日，值班员递交了车票。", {}),
        (SETTING, "次日。值班员递交了车票。", {}),
        (SETTING, "稍后值班员才递交了车票。", {}),
        (SETTING, ACTION, {"time": "昨夜"}),
        (SETTING, ACTION, {"channel": "belief"}),
        (SETTING, DENIAL, {}),
        ("午后，值班员没有递交车票。", "随后值班员递交了车票。", {}),
        ("午后，值班员没有递交车票。", ACTION, {}),
        ("午后，他一直把票留在自己手中。", "稍后值班员才递交了车票。", {}),
        (
            "午后，门外此前没有声响。",
            "稍后门外才传来脚步声。",
            {"subject": "门外人", "predicate": "发出", "object": "脚步声"},
        ),
    ],
)
async def test_context_and_distinct_events_do_not_overrule_the_reviewer(
    manuscript, provider, anchor, line, changes
):
    manuscript = await edit(manuscript, anchor, line)
    claim = assertion(**changes)
    install_claim(provider, claim, {"ref": "p1", "quote": anchor})
    first = await begin(manuscript)
    (item,) = [f for f in first["findings"] if f["judgment"] == claim["judgment"]]
    assert item["status"] == "verified" and first["status"] == "complete"


async def test_hidden_suffix_cannot_become_a_counterexample(manuscript, provider):
    start = "旧站空了。"
    manuscript = await edit(manuscript, SETTING, start + ACTION)
    claim = assertion()
    install_claim(provider, claim, {"ref": "p1", "quote": SETTING})
    first = await begin(
        manuscript, end={"paragraph_id": manuscript[2]["paragraphs"][1]["id"], "offset": len(start)}
    )
    assert first["status"] == "complete"
    assert ACTION not in str(provider.calls)
    assert all(f["status"] == "verified" for f in first["findings"])


async def test_pending_finding_is_still_open_to_author_evidence(manuscript, provider):
    manuscript = await edit(manuscript, SETTING, ACTION)
    install_claim(provider, assertion(), {"ref": "p1", "quote": SETTING})
    initial = await begin(manuscript)
    (pending,) = [item for item in initial["findings"] if item["status"] == "pending"]
    original = provider.answer

    def withdraw(name, payload, system):
        answer = original(name, payload, system)
        if name == "Ruling":
            answer.update(
                decision="withdraw",
                basis="misreading",
                evidence=[{"ref": "p2", "quote": ACTION}],
                reason="补核可见原文，交票已明确写出。",
            )
        return answer

    provider.answer = withdraw
    chapter = manuscript[2]
    evidence = {
        "chapter_id": chapter["id"],
        "version": chapter["version"],
        "paragraph_id": chapter["paragraphs"][1]["id"],
        "start": 0,
        "end": len(ACTION),
        "quote": ACTION,
    }
    child = await trigger(
        manuscript,
        initial,
        target_id=pending["id"],
        kind="evidence",
        message="请核实是否交了票。",
        evidence=[evidence],
    )
    assert child["verdict"]["decision"] == "withdraw"
    assert all(item["id"] != pending["id"] for item in child["findings"])
    assert child["front"] == initial["front"]


async def test_invalid_correction_leaves_original_history_intact(manuscript, provider):
    manuscript = await edit(manuscript, SETTING, ACTION)
    source = {"ref": "p1", "quote": SETTING}
    install_claim(provider, assertion(), source, stage="revision")
    first = await begin(manuscript, mode="focused", criteria=["叙述距离"])
    assert first["status"] == "complete"
    provider.ruling = "modify"
    child = await trigger(
        manuscript,
        first,
        target_id=first["first_screen"][0],
        kind="evidence",
        message="请再核实交票的事。",
    )
    assert child["status"] == "failed" and not child["verdict"]
    assert any(
        name == "Checks" and any(c["id"].startswith("correction.") for c in payload["candidates"])
        for name, payload, _ in provider.calls
    )
    history = (await manuscript[0].get(route_for(manuscript, first) + "/history")).json()
    assert len(history) == 1 and history[0]["assessments"] == first["assessments"]
