"""Actual public assemble/draft/independent Check/shortlist across sparse targets."""
from types import SimpleNamespace
from uuid import UUID

import pytest
from conftest import OfflineEditor

from app.editorial.assessment import ReviewLane, judge_batch
from app.editorial.check_identity import source_id
from app.editorial.contracts import ReviewRequest
from app.editorial.policy import digest
from app.editorial.publication import shortlist
from app.editorial.reading import assemble


@pytest.mark.parametrize("kind,context,mode,expected", [
    ("character", "book", "filtered", "pending"),
    ("character", "prefix", "filtered", "pending"),
    ("character", "target", "filtered", "pending"),
    ("storyline", "book", "filtered", "pending"),
    ("storyline", "prefix", "filtered", "pending"),
    ("storyline", "target", "filtered", "pending"),
    ("book", "book", "missing_witness", "pending"),
    ("book", "book", "all_witnessed", "verified"),
    ("book", "book", "empty_chapter", "pending"),
    ("character", "book", "gap_outside_body", "verified"),
    ("character", "target", "gap_outside_body", "verified"),
    ("character", "target", "legacy_filtered", "pending"),
    ("book", "book", "legacy_complete", "verified"),
])
async def test_frozen_text_continuity_not_filtered_projection(kind, context, mode, expected):
    texts = [["倪何记录。封签。甲项有标注。"],
             ["这段撤销了中途双色标注，随后补记。"],
             ["倪何复核。两处之间有记号。", "乙项无标注。封签。",
              "另有与本次事项无关的档案。", "纸本仅供记录。旁注。"]]
    if mode == "empty_chapter":
        texts[1] = []
    if mode == "gap_outside_body":
        texts[0] += texts[2][1:2]
        texts[2] = ["倪何复核。", "纸本仅供记录。旁注。"]
    books = [
        {"id": str(UUID(int=i+1)), "volume_id": None, "title": f"第{i+1}章", "version": 1,
         "paragraphs": [{"id": f"par-{i}-{j}", "text": t} for j, t in enumerate(part)]}
        for i, part in enumerate(texts)
    ]
    catalog = {"chapters": books, "profile": {}, "profile_version": 1}
    req = ReviewRequest(scope=kind, context=context, subject="倪何",
                        operation_id="4d889236-24bc-4ecb-b864-09e9cbadae54")
    scope = assemble(req, catalog, books, {})
    core = scope.target

    def locator(row, phrase=None):
        phrase = phrase or row.text
        return {"ref": row.ref, "start": row.start + row.text.index(phrase), "quote": phrase}

    first = next(r for r in core if "甲项有标注。" in r.text)
    last = next(r for r in core if "乙项无标注。" in r.text)
    external = next(r for r in core if "纸本仅供记录。" in r.text)
    evidence = [locator(first, "甲项有标注。"), locator(last, "乙项无标注。")]
    counter = locator(external, "纸本仅供记录。")
    legacy = mode.startswith("legacy")
    raw = {
        "kind": "keep", "dimension": "标注变化", "perspective": "text", "extent": "local",
        "evidence": evidence, "counter": [counter], "premises": [], "comparison_occurrences": [0, 1],
        "judgment": "两份记录之间连续呈现的标注变化值得保留", "effect": "区别清晰",
        "condition": "只限纸本，不作其他推断", "alternative": "可逐条观察",
        "direction": "保留具体区分", "cost": "合并会失去区分", "impact": "core",
        "priority_reason": "保留具体取舍",
    }
    if not legacy:
        raw["comparison_plan"] = {
            "subject": "两份记录", "change": "标注变化", "start": evidence[0], "end": evidence[1],
            "outside": [{"counter_index": 0, "fact": "纸本仅供记录", "role": "qualifies",
                         "condition": "只限纸本"}],
        }
    records, sent = [], []

    class Offline:
        request = req
        rate = SimpleNamespace(input_limit=160000, output_tokens=16000,
                               alias="synthetic", thinking=False, bytes_per_token=3)

        async def record(self, kind, key, payload):
            records.append((kind, key, payload))

        async def invoke(self, route, stage, part, prompt, payload, schema):
            sent.append((stage, payload))
            if stage == "draft":
                answer = {"candidates": [raw], "gaps": [], "not_proposed": [],
                          "gap_requests": [], "inspections": []}
                return schema.model_validate(answer), {"id": "orig", "answer_hash": digest(answer)}
            assert stage == "check"
            packet = payload["candidates"][0]
            reply = OfflineEditor().answer("Checks", payload, prompt)
            unit = reply["checks"][0]
            unit["premises"] = []
            table = []

            def sub(source):
                for item in table:
                    if {k: v for k, v in item.items() if k != "id"} == source:
                        return item["id"]
                identity = source_id(packet["id"], len(table))
                table.append({"id": identity, **source})
                return identity

            end_index = external.index if legacy else last.index
            witnesses = [evidence[0]]
            for r in core:
                if not first.index < r.index < end_index:
                    continue
                if mode == "missing_witness" and r.chapter_order == 1:
                    continue
                # In a legacy comparison the end of the hull is the counter.
                witnesses.append(locator(r) if legacy or r is not last else evidence[1])
            witnesses.append(counter if legacy else evidence[1])
            unit["semantic"]["local_scope"] = {
                "field": "judgment", "boundary": "两份记录",
                "occurrences": packet["evidence_ids"], "sources": [sub(w) for w in witnesses],
            }
            proof = unit["semantic"]["local_scope"]
            if legacy:
                proof["counterexamples"] = [{"source": sub(counter), "relation": "qualifies"}]
            else:
                proof["plan_audit"] = {
                    "plan_id": packet["comparison_plan_id"], "body_confirmed": True,
                    "outside": [{"counter_index": 0, "source": sub(counter), "context": [sub(locator(external))],
                                 "relation": "qualifies", "dependency": "independent",
                                 "fact_confirmed": True, "condition_confirmed": True,
                                 "checked": ["person", "action", "time", "negation", "reported_speech", "speaker"]}],
                }
            unit["joins"] = []
            unit["source_table"] = table
            return schema.model_validate(reply), {"id": "check", "answer_hash": digest(reply)}

    lane = ReviewLane("commercial", list(scope.gaps), collect_revisions=True)
    session = Offline()
    await judge_batch(session, lane, "part.0", core, [], {},
                      {"standards": [], "inspection_items": [], "scope": req.scope}, list(scope.gaps),
                      full_target=scope.target, comparison_context=scope.context)
    selected = await shortlist(session, lane)
    assert not lane.failures and len(lane.opinions) == 1
    assert lane.opinions[0].finding.status == expected
    assert len(selected) == int(expected == "verified")
    assert [stage for stage, _ in sent] == ["draft", "check"]
    if mode in {"filtered", "legacy_filtered", "gap_outside_body"}:
        assert all("这段撤销" not in row["text"] for _, p in sent for row in p["core"] + p["sources"])
        assert scope.gaps
    if mode == "empty_chapter":
        assert scope.missing_target
