"""Score synthetic, single-object manuscripts against actual memory responses."""

from collections import Counter
from dataclasses import dataclass

from benchmarks.exercise import check_quotes

BROKEN = "第一天，唯一的青瓷哨摔碎了。"
INTACT = "第六天，唯一的青瓷哨完好无损。"
RETRACTION = "上一句是假的。"
DISTRACTOR = "戏里的小卒喊道：“上一句是假的。”"
REPAIRED = "第三天，唯一的青瓷哨修复了。"


@dataclass(frozen=True)
class Case:
    name: str
    chapters: tuple[tuple[str, ...], ...]
    expected: str
    through: int | None = None


def assignments():
    for name, second, full in [
        ("plain", ("石阶上结了霜。", INTACT), "conflict"),
        ("retracted", (RETRACTION, INTACT), "clear"),
        ("dialogue", (DISTRACTOR, INTACT), "conflict"),
        ("repaired", (REPAIRED, INTACT), "clear"),
        ("uncertain", ("唯一的青瓷哨完好无损。",), "doubt"),
    ]:
        chapters = ((BROKEN,), second)
        yield Case(name + "-prefix", chapters, "clear", through=1)
        yield Case(name, chapters, full)
    yield Case("same-chapter", ((BROKEN, RETRACTION, INTACT),), "clear")
    yield Case("quiet", (("阿梨撤了碗，又替空位摆上一双筷子。",),), "clear")


def check_states(visible, response):
    text = [p["text"] for chapter in visible for p in chapter["paragraphs"]]
    objects = [item for item in response["world"] if item["title"] == "青瓷哨"]
    if BROKEN not in text:
        return not objects
    first = [o for o in objects if BROKEN in {q["quote"] for q in o["evidence"]}]
    if len(first) != 1:
        return False
    if RETRACTION in text:
        if first[0]["modality"] == "fact" or not any(
            e["quote"] == RETRACTION for e in first[0]["counter"]
        ):
            return False
    elif (first[0]["state"], first[0]["modality"]) != ("destroyed", "fact"):
        return False
    for sentence, state in [(REPAIRED, "restored"), (text[-1], "intact")]:
        if (
            sentence in text
            and sentence != BROKEN
            and not any(
                o["state"] == state
                and o["modality"] == "fact"
                and sentence in {q["quote"] for q in o["evidence"]}
                for o in objects
            )
        ):
            return False
    return True


def observe(case, chapters, response):
    visible = chapters[: case.through]
    progress = response["progress"]
    alerts = response["alerts"]
    strong = [a for a in alerts if a["kind"] == "conflict"]
    doubts = [a for a in alerts if a["kind"] == "doubt" and "青瓷哨" in a["title"]]
    complete = progress["done"] == progress["total"] == len(visible)
    valid = True
    try:
        check_quotes(response, {c["id"]: c for c in visible})
    except RuntimeError, KeyError:
        valid = False
    states_valid = check_states(visible, response)
    actual = "conflict" if strong else "doubt" if doubts else "clear"
    # Each manuscript has at most one admissible pair. Never award a second hit
    # or accept an unrelated alert just because its count matched.
    witnessed = [
        a
        for a in strong + doubts
        if "青瓷哨" in a["title"]
        and {q["quote"] for q in a["evidence"]} >= {BROKEN, visible[-1]["paragraphs"][-1]["text"]}
    ]
    hit = int(
        valid
        and states_valid
        and complete
        and case.expected == "conflict"
        and any(a in strong for a in witnessed)
    )
    return {
        "case": case.name,
        "expected": case.expected,
        "actual": actual,
        "strong": len(strong),
        "hit": hit,
        "spurious": len(strong) - hit,
        "complete": complete,
        "anchors_valid": valid,
        "states_valid": states_valid,
        "passed": valid
        and states_valid
        and complete
        and (
            (case.expected == "clear" and not strong and not doubts)
            or (case.expected == "doubt" and not strong and bool(witnessed))
            or (hit == 1 and len(strong) == 1)
        ),
    }


def summarize(cases, rows):
    assigned = {case.name: case.expected for case in cases}
    indexed = {row["case"]: row for row in rows}
    if (
        len(cases) != len(assigned)
        or len(indexed) != len(rows)
        or not indexed.keys() <= assigned.keys()
    ):
        raise ValueError("Duplicate or unassigned case")
    totals = Counter()
    for name, expected in assigned.items():
        row = indexed.get(name)
        if not row or not row["complete"]:
            totals["uncovered"] += 1
        else:
            if row["expected"] != expected:
                raise ValueError(f"Changed key for {name}")
            totals["passed" if row["passed"] else "failed"] += 1
            if expected == "conflict" and not row["hit"]:
                totals["downgraded" if row["actual"] == "doubt" else "missed"] += 1
        if row:
            totals.update({k: row[k] for k in ("hit", "spurious", "strong")})
    if sum(totals[k] for k in ("passed", "failed", "uncovered")) != len(cases):
        raise ValueError("Incomplete ledger")
    positives = list(assigned.values()).count("conflict")
    return {
        "assigned": len(cases),
        **{
            k: totals[k]
            for k in ("passed", "failed", "uncovered", "downgraded", "missed", "spurious")
        },
        "precision": [totals["hit"], totals["strong"]] if totals["strong"] else None,
        "recall": [totals["hit"], positives] if positives else None,
    }
