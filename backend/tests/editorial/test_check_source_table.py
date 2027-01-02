"""Exact source-table sharing and mixed-source semantics through ordinary PG."""

from copy import deepcopy
from uuid import uuid4

import pytest
from test_bounded_protocol import captured
from test_revisions import edit

from app.editorial.assessment import CHECK, Candidate, Check, Checks, admit_checks
from app.editorial.check_identity import source_id
from app.editorial.check_sources import expand_check
from app.editorial.policy import Rate, digest, packed
from app.editorial.reading import Span
from app.editorial.resource_planning import check_batches, known_sequence_need
from app.editorial.session import instruction

P1 = "她把半张船票压在碗底。"
P2 = "窗外的铃声仍在响。"
P3 = "窗外的铃声仍在响。她听见了。"
P4 = "窗外的铃声已经停了。"
FIELD = "铃声仍在响，使等待有了催促"
FACT = {
    "subject": "铃声",
    "predicate": "响",
    "object": "声音",
    "time": "此刻",
    "channel": "objective",
    "positive": True,
}


def compactify(raw, payload=None):
    """Synthetic test adapter only; no production normalization of raw responses."""
    value = deepcopy(raw)
    table = []

    def ref(locator):
        loc = deepcopy(locator)
        if loc.get("start") is None:
            rows = [r for r in (payload["core"] + payload["sources"]) if r["ref"] == loc["ref"]]
            matches = [
                r["start"] + r["text"].index(loc["quote"])
                for r in rows
                if loc["quote"] in r["text"]
            ]
            assert len(set(matches)) == 1
            loc["start"] = matches[0]
        if loc not in table:
            table.append(loc)
        return source_id(value["id"], table.index(loc))

    value["joins"] = [ref(loc) for loc in value.get("joins", [])]
    if audit := value.get("semantic"):
        for field in audit["fields"]:
            for claim in field["claims"]:
                claim["sources"] = [ref(loc) for loc in claim["sources"]]
        if local := audit.get("local_scope"):
            local["sources"] = [ref(loc) for loc in local["sources"]]
            for counter in local.get("counterexamples", []):
                counter["source"] = ref(counter["source"])
    value["source_table"] = [{"id": source_id(value["id"], i), **loc} for i, loc in enumerate(table)]
    return value


def sample():
    chapter = str(uuid4())
    rows = [
        Span(f"p{i}", chapter, 3, str(uuid4()), None, i, 0, text)
        for i, text in enumerate((P1, P2, P3), 1)
    ]
    first = {"ref": "p2", "start": 0, "quote": P2}
    same_text = {"ref": "p3", "start": 0, "quote": P2}
    raw = {
        "id": "candidate.1",
        "evidence_relevant": [True],
        "counter_relevant": [],
        "checked_extent": "local",
        "joins": [first],
        "criterion_ids": [],
        "premises": [],
        "right_perspective": True,
        "goal_matched": True,
        "support": True,
        "safe": True,
        "reason": "核对原文",
        "verdict": "supported",
        "semantic": {
            "fields": [
                {
                    "field": field,
                    "text": FIELD,
                    "coverage": "complete",
                    "claims": [
                        {
                            "assertion": "铃声仍在响",
                            "fact": FACT,
                            "relation": "supported",
                            "sources": [first, same_text],
                        }
                    ],
                }
                for field in (
                    "judgment",
                    "effect",
                    "condition",
                    "alternative",
                    "direction",
                    "cost",
                    "priority_reason",
                )
            ],
            "advice_consistent": True,
            "local_scope": {
                "field": "effect",
                "boundary": "等待",
                "sources": [first, same_text],
                "counterexamples": [{"source": first, "relation": "qualifies"}],
            },
        },
    }
    return rows, raw


def test_exact_roundtrip_all_fields_and_distinct_locations():
    rows, raw = sample()
    compact = compactify(raw)
    assert len(compact["source_table"]) == 2
    restored, ledger = expand_check(compact, rows)
    assert restored.model_dump() == Check.model_validate(raw).model_dump()
    assert len(packed(compact)) < len(packed(raw))
    assert [e["status"] for e in ledger] == ["bound", "bound"]
    assert ledger[0]["quote_hash"] == ledger[1]["quote_hash"] == digest(P2)
    assert ledger[0]["paragraph_id"] != ledger[1]["paragraph_id"]
    assert ledger[0]["source_hash"] != ledger[1]["source_hash"]
    assert all(e["version"] == 3 and e["chapter_id"] == rows[0].chapter_id for e in ledger)
    changed = [
        rows[0],
        Span(rows[1].ref, rows[1].chapter_id, 4, rows[1].paragraph_id, None, 2, 0, rows[1].text),
        rows[2],
    ]
    _, new_ledger = expand_check(compact, changed)
    assert (
        new_ledger[0]["version"] == 4 and new_ledger[0]["source_hash"] != ledger[0]["source_hash"]
    )


@pytest.mark.parametrize(
    "arm",
    ["wrong-index", "boolean", "missing", "duplicate", "unused", "mixed-locator", "missing-start"],
)
def test_invalid_reference_shape_cannot_cross_candidate(arm):
    rows, raw = sample()
    bad = compactify(raw)
    if arm == "wrong-index":
        bad["semantic"]["fields"][0]["claims"][0]["sources"] = [8]
    elif arm == "boolean":
        bad["joins"] = [True]
    elif arm == "missing":
        del bad["source_table"]
    elif arm == "duplicate":
        bad["source_table"].append(deepcopy(bad["source_table"][0]))
    elif arm == "unused":
        bad["source_table"].append({"id": source_id(raw["id"], 2), "ref": "p1", "start": 0, "quote": P1})
    elif arm == "mixed-locator":
        bad["joins"] = [deepcopy(bad["source_table"][0])]
    elif arm == "missing-start":
        del bad["source_table"][0]["start"]
    sibling = {**raw, "id": "candidate.2"}
    packets = [
        {
            **{field["field"]: field["text"] for field in row["semantic"]["fields"]},
            "id": row["id"],
            "evidence": [{"ref": "p1", "start": 0, "quote": P1}],
            "counter": [],
        }
        for row in (raw, sibling)
    ]
    accepted, ledger = admit_checks(
        Checks.model_validate({"checks": [bad, compactify(sibling)]}), packets, rows
    )
    assert set(accepted) == {"candidate.2"}
    assert ledger[0]["disposition"] == "held" and ledger[1]["disposition"] == "received"


@pytest.mark.parametrize(
    "arm",
    [
        "supported",
        "wrong-offset",
        "missing-source",
        "counter-then-invalid",
        "invalid-then-counter",
        "wrong-index",
    ],
)
async def test_source_table_true_pg_publication(manuscript, provider, monkeypatch, tmp_path, arm):
    current = await edit(manuscript, P1, P2, P3, P4)
    base = provider.answer
    chosen = {}
    valid = arm == "supported"

    def source(idx, quote):
        return {"ref": f"p{idx}", "start": 0, "quote": quote}

    def claim(assertion, fact, relation, sources):
        return {"assertion": assertion, "fact": fact, "relation": relation, "sources": sources}

    def answer(name, payload, system):
        response = base(name, payload, system)
        if name == "Draft":
            for item in response["candidates"]:
                item.update(
                    premises=[],
                    evidence=[source(1, P1)],
                    judgment="半张船票使离别有了实物依托",
                    effect=FIELD if "商业网文编辑。" in system else "实物依托让等待具体",
                    direction="核对动作和停顿",
                    perspective="reader",
                    priority_reason="选择与等待相关",
                )
                if "商业网文编辑。" in system and arm in {
                    "counter-then-invalid",
                    "invalid-then-counter",
                }:
                    item["effect"] = "铃声仍在响，等候有了催促；她的等待仍可理解。"
        if name == "Checks":
            result = []
            for item, check in zip(payload["candidates"], response["checks"], strict=True):
                check["premises"] = []
                if item["id"].startswith("commercial."):
                    chosen["id"] = item["id"]
                    field = next(f for f in check["semantic"]["fields"] if f["field"] == "effect")
                    good = [source(2, P2), source(3, P2)]
                    bad = {"ref": "p2", "start": 1, "quote": P2}
                    counter = claim("铃声仍在响", FACT, "contradicted", [source(4, P4)])
                    invalid = claim(
                        "她的等待",
                        {**FACT, "subject": "她", "predicate": "等候"},
                        "supported",
                        [bad],
                    )
                    field["claims"] = (
                        [claim("铃声仍在响", FACT, "supported", good)]
                        if valid
                        else (
                            [counter, invalid]
                            if arm == "counter-then-invalid"
                            else [invalid, counter]
                            if arm == "invalid-then-counter"
                            else [
                                claim(
                                    "铃声仍在响",
                                    FACT,
                                    "unresolved" if arm == "missing-source" else "supported",
                                    [] if arm == "missing-source" else [bad],
                                )
                            ]
                        )
                    )
                    packed_unit = compactify(check, payload)
                    if arm == "wrong-index":
                        next(
                            f for f in packed_unit["semantic"]["fields"] if f["field"] == "effect"
                        )["claims"][0]["sources"] = [999]
                else:
                    packed_unit = compactify(check, payload)
                result.append(packed_unit)
            response["checks"] = result
        return response

    provider.answer = answer
    report, trace = await captured(
        current, provider, monkeypatch, tmp_path, "compact-source-" + arm, verify_measurement=True
    )
    com = next(f for f in report["findings"] if f["id"] == chosen["id"])
    lit = next(f for f in report["findings"] if f["route"] == "literary")
    assert lit["status"] == "verified" and lit["id"] in report["first_screen"]
    assert com["status"] == ("verified" if valid else "pending")
    assert (com["id"] in report["first_screen"]) == valid
    assert all(
        g["score"] == (7 if valid else None)
        for g in report["assessments"]
        if g["route"] == "commercial"
    )
    seal = next(
        c
        for s in trace["seals"]
        if s["stage"] == "checked"
        for c in s["checks"]
        if c["id"] == com["id"]
    )
    if valid:
        assert [e["quote"] for e in com["evidence"]] == [P1, P2, P2]
        assert com["evidence"][1]["paragraph_id"] != com["evidence"][2]["paragraph_id"]
        assert len(seal["source_table"]) == 2 and all(
            x["status"] == "bound" for x in seal["source_table"]
        )
    elif arm == "wrong-index":
        assert seal["disposition"] == "held"
    elif arm in {"counter-then-invalid", "invalid-then-counter"}:
        assert [e["quote"] for e in com["counter"]] == (
            [P4] if arm == "counter-then-invalid" else []
        )
        assert any(x["status"] == "unbound" for x in seal["source_table"])
    elif arm == "wrong-offset":
        assert seal["source_table"][0]["status"] == "unbound"


def test_known_resource_bounds_do_not_count_all_reserves_as_spent():
    rate = Rate(
        alias="deepseek-flash",
        input_cny_per_million="1",
        output_cny_per_million="4",
        context_tokens=98304,
        output_tokens=16384,
        tokenizer_bound_checked=True,
    )
    steps = [
        {
            "input_lower": 20,
            "input_upper": 100,
            "output_reserve": 16384,
            "reservation_units": 16484,
            "key": "a",
        },
        {
            "input_lower": 30,
            "input_upper": 200,
            "output_reserve": 16384,
            "reservation_units": 16584,
            "key": "b",
        },
    ]
    need, _, limiting = known_sequence_need(rate, steps)
    assert need == 16605 and limiting == "b" and need < sum(s["reservation_units"] for s in steps)


def test_stable_check_output_sizing_splits_without_cutting_packets():
    rate = Rate(
        alias="deepseek-flash",
        input_cny_per_million="1",
        output_cny_per_million="4",
        context_tokens=65536,
        output_tokens=4096,
        tokenizer_bound_checked=True,
    )
    from conftest import test_candidate

    p = Candidate.model_validate(test_candidate()).model_dump(mode="json")
    packets = [{"id": str(i), **p} for i in range(20)]
    inputs = {"core": [], "sources": []}
    groups = list(check_batches(rate, instruction(CHECK, Checks), inputs, [packets]))
    assert len(groups) > 1
    assert [v for g in groups for v in g] == packets



def test_only_nonconstraint_nested_schema_titles_are_removed():
    from app.editorial.session import check_wire_schema

    original = Checks.model_json_schema()
    short = check_wire_schema(original)

    def restore(old, new, root=False):
        if isinstance(old, list):
            assert isinstance(new, list) and len(old) == len(new)
            for a, b in zip(old, new, strict=True):
                restore(a, b)
        elif isinstance(old, dict):
            keys = set(old) - ({"title"} if not root else set())
            assert set(new) == keys
            for key in keys:
                if key in {"properties", "$defs", "patternProperties"}:
                    assert new[key].keys() == old[key].keys()
                    for name in old[key]:
                        restore(old[key][name], new[key][name])
                elif key in {"default", "const", "enum", "examples"}:
                    assert old[key] == new[key]
                else:
                    restore(old[key], new[key])
        else:
            assert old == new

    restore(original, short, root=True)
    assert short["title"] == "Checks"
    assert len(packed(short)) < len(packed(original))
    assert short["properties"]["checks"]["items"]["properties"]["source_table"]["maxItems"] == 532
