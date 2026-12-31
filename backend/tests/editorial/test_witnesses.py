"""A checked counterexample may occur far from the original criticism."""

import pytest
from test_adjudication import route_for
from test_revisions import edit, trigger
from test_worker import begin


@pytest.mark.parametrize("scenario", ["discovered", "new_anchor", "recover_grade", "wrong_event"])
async def test_a_distinct_witness_can_correct_a_claim_and_supply_missing_support(
    manuscript, provider, scenario
):
    earlier = "出航前夜，船长交代过为何改走北线。"
    later = "船改走了北线。"
    m = await edit(manuscript, earlier, "盐田边的路灯灭了。", "一只飞鸟掠过。", later)
    base = provider.answer
    premise = {
        "subject": "船长",
        "predicate": "交代",
        "object": "改走北线的理由",
        "time": "出航前夜",
        "channel": "objective",
        "source": 0,
    }
    original = {"ref": "p4", "quote": later}
    witness = {"ref": "p1", "quote": earlier}

    def answer(name, payload, system):
        reply = base(name, payload, system)
        if name == "ProbeList":
            reply["queries"] = [{"terms": ["改走北线"], "question": "此前是否已经交代航线变动？"}]
        if name == "Draft" and reply["candidates"]:
            c = reply["candidates"][0]
            if "商业网文编辑。" in system:
                c.update(
                    evidence=[original],
                    judgment="实际改道后留下了抵达时间的疑问。",
                    premises=[
                        {
                            **premise,
                            "subject": "船",
                            "predicate": "改走",
                            "object": "北线",
                            "time": "此刻",
                            "positive": True,
                        }
                    ],
                )
                return reply
            c.update(
                evidence=[original],
                judgment="突然改道，船长在前夜未说明原因。",
                kind="revisit",
                premises=[{**premise, "positive": False}],
            )
        if name == "Alignment":
            reply.update(supported=False, reason="尚未回查出航前夜的交代")
        if name == "Ruling":
            if payload["objection"]["kind"] == "goal":
                reply.update(evidence=[original])
                return reply
            reply.update(basis="new_text", evidence=[witness], reason="先前已有明确说明")
            if scenario == "discovered":
                reply["decision"] = "withdraw"
            else:
                revised = {**premise, "positive": True}
                if scenario == "wrong_event":
                    revised["time"] = "三年后"
                reply["replacement"].update(
                    judgment="船长在出航前夜已经交代理由。",
                    premises=[revised],
                    evidence=[witness, original] if scenario == "recover_grade" else [witness],
                )
        if name == "Grounding" and payload["basis"] == "new_text":
            for link in reply["links"]:
                link.update(
                    relation="opposes", changes_premise=True, reason="航线选择的理由在前夜已经给出"
                )
        return reply

    provider.answer = answer
    first = await begin(m)
    assert first["status"] == "complete"
    initial_id = first["first_screen"][0]
    root = route_for(m, first)
    if scenario == "recover_grade":
        await trigger(m, first, target_id=initial_id, kind="goal", message="让改道有可查的前因")
    current = (await m[0].get(root)).json()
    if scenario == "recover_grade":
        assert (
            current["assessments"][1]["score"] is None
            and not current["assessments"][1]["finding_ids"]
        )
    provider.calls.clear()
    fields = {"kind": "challenge", "message": "请主动核实此前的解释"}
    if scenario != "discovered":
        provider.ruling = "modify"
        fields.update(
            kind="evidence",
            evidence=[
                {
                    "chapter_id": m[2]["id"],
                    "version": m[2]["version"],
                    "paragraph_id": m[2]["paragraphs"][0]["id"],
                    "start": 0,
                    "end": len(earlier),
                    "quote": earlier,
                }
            ],
        )
    result = await trigger(m, current, target_id=initial_id, **fields)
    after = (await m[0].get(root)).json()
    if scenario == "wrong_event":
        assert after["report_revision"] == 1 and after["findings"] == first["findings"]
        return
    assert after["report_revision"] == current["report_revision"] + 1, result["error"]
    assert any(name == "Grounding" for name, _, _ in provider.calls)
    assert after["assessments"][-1] == first["assessments"][-1]
    if scenario == "discovered":
        assert (
            after["verdict"]["decision"] == "withdraw" and after["assessments"][0]["score"] is None
        )
    else:
        assert after["status"] == "complete", after["gaps"]
        new = next(f for f in after["findings"] if f["route"] == "literary")
        assert new["evidence"][0]["quote"] == earlier
        assert after["assessments"][0]["score"] == 6
        if scenario == "recover_grade":
            assert after["assessments"][1]["score"] == 6
            assert after["assessments"][1]["finding_ids"] == [new["id"]]
            delta = after["verdict"]["score_changes"][1]
            assert delta["previous_score"] is None and delta["new_score"] == 6 and delta["affected"]
