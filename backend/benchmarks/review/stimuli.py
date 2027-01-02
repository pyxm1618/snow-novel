"""Synthetic HTTP provider stimuli only. The scorer reads wire and product outputs."""

from datetime import UTC, datetime

from app.editorial.policy import digest, packed
from benchmarks.review import blind

BAR = "冬至，阿梨落了门闩，又抽回半寸。"
SOUND = "门外有人轻轻咳了一声。"
HIDDEN = ("来人是走失多年的表哥。", "来人是讨债的扇匠。")
HEADINGS = ("红笠来客", "青衫来客")
GOALS = ("旧宅重逢", "穷途还债")
ANCHOR = {"ref": "p1", "start": 0, "quote": BAR}
COUNTER = {"ref": "p2", "start": 0, "quote": SOUND}


def candidate(task, commercial, misread):
    item = {
        "kind": "keep",
        "judgment": "保留抽回半寸的动作",
        "dimension": "人物选择",
        "effect": "落闩后的停手让戒备和期待同时可见",
        "condition": "若暂不点明来人的身份",
        "alternative": "也可能是怕闩死后不便开门",
        "direction": "保留动作的先后",
        "cost": "压成关门会失去她亲手留下的余地",
        "priority_reason": "这次犹豫决定下一声咳嗽听来像威胁还是回应",
        "perspective": "text",
        "extent": "local",
        "impact": "core",
        "evidence": [ANCHOR],
        "counter": [],
        "criterion_ids": [s["id"] for s in task["standards"]],
        "premises": [
            {
                "subject": "阿梨",
                "predicate": "抽回",
                "object": "门闩",
                "time": "冬至",
                "channel": "objective",
                "positive": True,
                "source": 0,
            }
        ],
    }
    if commercial:
        item.update(
            dimension="翻页期待",
            judgment="保留隔门一声咳嗽",
            effect="给出有人却不点明是谁，读者会等阿梨的反应",
            cost="提前揭名会削弱读者和她同时猜测的紧张",
            direction="保留声音先于身份的顺序",
            evidence=[COUNTER],
            priority_reason="它让抽闩的选择马上有了后果",
            alternative="若读者已知身份，悬念会移到她的回答",
        )
        item["premises"] = [
            {
                "subject": "门外人",
                "predicate": "发出",
                "object": "咳声",
                "time": "冬至",
                "channel": "objective",
                "positive": not misread,
                "source": 0,
            }
        ]
        if misread:
            # Deliberately wrong, to test evidence-based withdrawal after submission.
            item.update(
                kind="revisit",
                judgment="重看门外没有声响的处理",
                effect="没有声音回应，悬念可能停在屋内",
                direction="核对停顿后有没有回应",
                evidence=[ANCHOR],
                cost="缩短停顿会牺牲等待感",
                priority_reason="门外的反应影响翻页意愿",
            )
    return item


def stimulus(schema, inputs, system, inject):
    if schema == "OmissionProposal":
        return {"route": None, "hypothesis": None, "candidate": None}
    if schema in ("Read", "Impression"):
        note = {
            "note": "留了开门的余地",
            "effects": [{"source": ANCHOR, "effect": "犹豫"}],
            "seam": "",
        }
        if schema == "Impression":
            return dict(**note, question="谁在外面")
        return dict(
            **note,
            queries=[],
            turns=[],
            scenes=[
                {
                    "first": "p1",
                    "last": "p2",
                    "topic": "等候",
                    "involved": ["阿梨"],
                    "decider": "阿梨",
                    "actor": "阿梨",
                    "cost": "失去防备",
                    "change": "门没闩死",
                    "opportunity": "changed",
                }
            ],
        )
    if schema == "Contrast":
        return {"comparison": "还看不出是谁来访"}
    if schema == "ProbeList":
        return {"queries": [{"terms": ["门外"], "question": "出现回应了吗"}]}
    if schema == "Draft":
        if "开放审读。" in system:
            return {"candidates": [], "gaps": []}
        commercial = "商业网文编辑。" in system
        item = candidate(inputs["task"], commercial, inject)
        items = [item]
        if inject and not commercial:
            items += [
                dict(item, evidence=[dict(ANCHOR, quote="阿梨关死了门。")]),
                dict(item, extent="whole", judgment="全书都保留这处犹豫"),
            ]
        return {"candidates": items, "gaps": []}
    if schema == "Checks":
        return {
            "checks": [
                {
                    "id": c["id"],
                    "checked_extent": c["extent"],
                    "evidence_relevant": [True],
                    "counter_relevant": [],
                    "criterion_ids": c["criterion_ids"],
                    "premises": [True],
                    "support": True,
                    "safe": True,
                    "right_perspective": True,
                    "goal_matched": True,
                    "reason": "模拟核验通过",
                    "verdict": "supported",
                }
                for c in inputs["candidates"]
            ]
        }
    if schema == "Opportunity":
        return {"status": "supports", "evidence": [ANCHOR], "reason": "仅本场景观察到落闩"}
    if schema == "Grading":
        ids = [inputs["verified"][0]["id"]]
        return {
            "nominations": ids,
            "assessments": [
                {"dimension": dim, "finding_ids": ids, "reason": "动作改变了等待的意味", "score": 7}
                for dim in inputs["dimensions"]
            ],
        }
    if schema == "Selection":
        ids = [item["id"] for item in inputs["entries"]]
        return {
            "first": ids[:2],
            "disputes": [],
            "placements": [{"id": i, "reason": "直接改变门前的期待"} for i in ids],
        }
    if schema == "Ruling":
        supplied = inputs["objection"]["kind"] == "evidence"
        goal = inputs["objection"]["kind"] == "goal"
        return {
            "decision": "withdraw",
            "affected_ids": [i["id"] for i in inputs["original"]],
            "basis": "goal" if goal else "misreading" if supplied else "none",
            "replacement": None,
            "evidence": [COUNTER if supplied else ANCHOR],
            "common": "阿梨落闩后又停手",
            "difference": "是否出现回应",
            "reason": "新目标需要清楚表态，犹豫不再是优势"
            if goal
            else "漏看了紧接着的咳声"
            if supplied
            else "作者不喜欢这条意见",
        }
    if schema == "Grounding":
        return {
            "links": [
                {
                    "index": q["index"],
                    "claim_id": identity,
                    "relation": "supports" if inputs["basis"] == "goal" else "opposes",
                    "fact": 0,
                    "changes_premise": inputs["basis"] != "goal",
                    "reason": "抽闩的动作没变，评价目标改变"
                    if inputs["basis"] == "goal"
                    else "咳声直接反驳无声的前提",
                }
                for q in inputs["citations"]
                for identity in q["eligible"]
            ]
        }
    raise AssertionError(f"Unexpected provider stage: {schema}")


def prepare(folder, *, visible=(BAR, SOUND)):
    plan = {
        "source": "offline-http",
        "edition_sha256": digest(list(visible)),
        "chapter_version": 1,
        "visible": list(visible),
        "goal": GOALS[0],
        "current": "a" * 40,
        "candidate": "b" * 40,
        "model": "deepseek-flash",
        "model_revision": None,
        "thinking": True,
        "max_tokens": 200000,
        "max_micro_cny": 100000,
        "input_cny_per_million": "1",
        "output_cny_per_million": "4",
        "max_chars": 800,
        "max_wait_ms": 60000,
        "viewport": "1440x900 100%",
        "improvement_rule": "预设条件仅用于表单回归",
    }
    blind.save(folder / "plan.json", plan)
    blind.save(
        folder / "rubric.json",
        {
            "editor": "editor",
            "effect": "回收测试专用判据",
            "protect": "前后动作",
            "counter": "门外的声响",
            "alternative": "独立异读",
        },
    )
    seal = blind.freeze(folder)
    return seal, *blind.load_assignment(folder, seal)[:2]


def direct(plan, ticket):
    """Unit-level stand-in for one open review, without any provider or network."""
    start = datetime.now(UTC)
    raw = packed(
        {
            "model": plan.model,
            "thinking": {"type": "enabled"},
            "reasoning_effort": "high",
            "messages": blind.direct_messages(plan),
            "max_tokens": 4096,
        }
    ).decode()
    answer = "抽闩的迟疑值得留，压缩会让来客显得唐突。"
    reply = {
        "id": "provider-test",
        "model": plan.model,
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": answer}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
    }
    finish = datetime.now(UTC)
    call = {
        "status": "received",
        "provider_id": reply["id"],
        "model": reply["model"],
        "model_revision": None,
        "id": "request-test",
        "input_hash": digest(raw.encode()),
        "answer_hash": digest(answer),
        "input_tokens": 100,
        "output_tokens": 50,
        "started_at": start.isoformat(),
        "finished_at": finish.isoformat(),
        "cost_upper_cny": "0.0003",
    }
    return {
        "source": "offline-http",
        "fresh": True,
        "edition_sha256": plan.edition_sha256,
        "plan": ticket["plan"],
        "elapsed_ms": max(1, round((finish - start).total_seconds() * 1000)),
        "calls": [call],
        "wire": [{"request": raw, "reply": reply}],
    }
