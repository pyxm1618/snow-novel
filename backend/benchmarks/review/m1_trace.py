"""M1 single-build observation ledger. No model, DB, browser action or external IO.

Only post-process the isolated public synthetic chapter collected by m1_route.
Author-facing output and structured audit answers only, never hidden reasoning.
"""

import argparse
import hashlib
import json
from collections import defaultdict
from copy import deepcopy
from pathlib import Path

from benchmarks.review import trace
from benchmarks.review.m1_trace_controls import run_controls
from benchmarks.review.replay import same

LANES = ("literary", "commercial", "free")
CLAIM = (
    "kind",
    "judgment",
    "dimension",
    "effect",
    "condition",
    "alternative",
    "direction",
    "cost",
    "priority_reason",
    "criterion_ids",
    "perspective",
    "extent",
    "impact",
)
GRADES = ("id", "route", "criterion_id", "dimension", "score", "reason", "finding_ids")
FRONT = ("judgment", "quote", "effect", "condition", "priority_reason", "cost")
CHECK = (
    "id",
    "checked_extent",
    "criterion_ids",
    "premises",
    "evidence_relevant",
    "counter_relevant",
    "right_perspective",
    "goal_matched",
    "support",
    "safe",
    "reason",
    "verdict",
)
BIND = ("chapter_id", "version", "paragraph_id", "ref", "start", "end", "quote")
PREMISE = ("subject", "predicate", "object", "time", "channel", "positive", "source")


def pick(item, fields):
    return {key: item[key] for key in fields if key in item}


def indexed(rows, field="id"):
    result = {row[field]: row for row in rows}
    if len(rows) != len(result):
        raise ValueError(f"ambiguous duplicate {field}")
    return result


def anchor(record):
    parts = tuple(record.get(key) for key in ("ref", "start", "quote"))
    return parts if isinstance(parts[0], str) and type(parts[1]) is int and parts[2] else None


def bound_anchor(record):
    coords, where = anchor(record), record.get("verified_chapter_location")
    if not coords or not where:
        return None
    return (*coords, where["chapter_id"], where["version"], where["paragraph_id"])


def link_effects(effects, candidates):
    """No semantic joins. Exact location merely shows that the two stages cited the same words."""
    by_source = defaultdict(list)
    for candidate in candidates:
        for key in {bound_anchor(loc) for loc in candidate["evidence"]} - {None}:
            by_source[candidate["route"], key].append(candidate["id"])
    result = []
    for effect in effects:
        ids = by_source[effect["route"], bound_anchor(effect["source"])]
        result.append(
            {
                **effect,
                "candidate_ids": ids,
                "link": "same_source_only"
                if len(ids) == 1
                else "multiple_candidates_same_source"
                if ids
                else "no_explicit_source_link",
                "semantic_carryover": "not_established",
            }
        )
    return result


def viewport(report, evidence):
    if (
        evidence.get("mode") != "browser"
        or evidence.get("run_id") != report["run_id"]
        or type(evidence.get("report_revision")) is not int
        or evidence["report_revision"] != report["report_revision"]
        or any(
            type(evidence.get(x)) not in (int, float) or evidence[x] <= 0
            for x in ("width", "height")
        )
        or evidence.get("scroll_y") != 0
        or evidence.get("panel_scroll") != 0
        or not isinstance(evidence.get("cards"), list)
    ):
        raise ValueError("not the same first unscrolled report/viewport")
    result = indexed(evidence["cards"])
    for card in result.values():
        visible = card.get("visible_fields")
        if not isinstance(visible, list) or len(set(visible)) != len(visible):
            raise ValueError("invalid DOM visibility record")
    return result


def layout_differences(api_ids, dom_ids):
    """DOM enumeration includes all primary rendered cards (not just visible ones)."""
    events = []
    for ident in dom_ids:
        if ident not in api_ids:
            events.append({"issue": "extra_dom_id", "id": ident})
    for ident in api_ids:
        if ident not in dom_ids:
            events.append({"issue": "api_id_not_in_sample", "id": ident})
    a = [ident for ident in api_ids if ident in dom_ids]
    b = [ident for ident in dom_ids if ident in api_ids]
    if a != b:
        events.append({"issue": "relative_order_differs", "api": a, "dom": b})
    return events


def compare_front(api, card):
    visible = set(card["visible_fields"]) if card else set()
    diffs, unknown, matched = [], [], []
    for field in (*FRONT, "kind"):
        if field not in api:
            continue
        if field not in visible:
            unknown.append(field)
        elif not isinstance(card.get(field), str):
            raise ValueError("visible field has no DOM text")
        elif api[field] != card[field]:
            diffs.append({"field": field, "api": api[field], "browser": card[field]})
        else:
            matched.append(field)
    return {"matched_fields": matched, "differences": diffs, "not_visible_or_not_sampled": unknown}


def source_observation(loc, target, chapter):
    loc = pick(loc, BIND)
    position = anchor(loc)
    proof = None
    if position:
        ref, start, quote = position
        rows = [
            a
            for a in target
            if a["ref"] == ref
            and a["start"] <= start
            and start + len(quote) <= a["end"]
            and a["chapter_id"] == chapter["id"]
            and a["version"] == chapter["version"]
        ]
        if len(rows) == 1:
            para = next(
                (p for p in chapter["paragraphs"] if p["id"] == rows[0]["paragraph_id"]), None
            )
            if para and para["text"][start : start + len(quote)] == quote:
                proof = pick(rows[0], ("chapter_id", "version", "paragraph_id"))
    return {**loc, "verified_chapter_location": proof}


def build(capture, view):
    rep, tr, wire, chapter = (capture[k] for k in ("report", "trace", "wire", "chapter"))
    if rep.get("report_revision") != 1 or rep.get("parent_id") is not None:
        raise ValueError("only the unfollowed first report is comparable")
    if (chapter["id"], chapter["version"]) != (rep["chapter_id"], rep["version"]):
        raise ValueError("capture chapter edition not bound to report")
    browser = viewport(rep, view)
    observations = trace.exchanges(rep, tr, wire)
    read, originals, grade, ranks, checks = [], [], [], [], defaultdict(list)
    routes = {r: {"read": [], "draft": [], "submitted": [], "proposed_grades": []} for r in LANES}
    seals = defaultdict(list)
    for seal in tr["seals"]:
        seals[seal.get("receipt"), seal["stage"]].append(seal)

    def one(receipt, stage):
        entries = seals[receipt, stage]
        if len(entries) != 1:
            raise ValueError(f"missing or ambiguous {stage} seal")
        return entries[0]

    for call, inputs, answer in observations:
        route, stage, receipt = (call[k] for k in ("route", "stage", "id"))
        if stage == "read":
            seal = one(receipt, "read")
            same(seal["note"].get("effects"), answer["effects"], "read effects")
            same(seal["note"]["note"], answer["note"], "read note")
            same(seal["input_ref"], call["input_hash"], "read source receipt")
            effects = []
            for i, item in enumerate(answer["effects"], 1):
                effect = {
                    "route": route,
                    "id": f"{receipt}:{i}",
                    "receipt": receipt,
                    "source": source_observation(item["source"], tr["target"], chapter),
                    "effect": item["effect"],
                }
                effects.append(effect["id"])
                read.append(effect)
            routes[route]["read"].append(
                {
                    "receipt": receipt,
                    "input_hash": call["input_hash"],
                    "answer_hash": call["answer_hash"],
                    "note": answer["note"],
                    "effect_ids": effects,
                }
            )
        elif stage in {"draft", "cross_draft"}:
            seal = one(receipt, "numbered")
            ids = [f"{route}.{receipt}.{i}" for i in range(1, len(answer["candidates"]) + 1)]
            same(
                [ids, len(ids), route],
                [seal["ordinals"], seal["count"], seal["route"]],
                "candidate numbers",
            )
            routes[route]["draft"].append(
                {
                    "receipt": receipt,
                    "stage": stage,
                    "candidate_ids": ids,
                    "gaps": answer.get("gaps", []),
                }
            )
            for ident, c in zip(ids, answer["candidates"], strict=True):
                c = c if isinstance(c, dict) else {}
                originals.append(
                    {
                        "id": ident,
                        "route": route,
                        "receipt": receipt,
                        **pick(c, CLAIM),
                        "premises": [pick(x, PREMISE) for x in c.get("premises", [])],
                        **{
                            k: [source_observation(q, tr["target"], chapter) for q in c.get(k, [])]
                            for k in ("evidence", "counter")
                        },
                    }
                )
        elif stage in {"check", "cut_check", "correction_check"}:
            seal = one(receipt, "cut_checked" if stage == "cut_check" else "checked")
            sealed = indexed(seal["checks"])
            for c in answer["checks"]:
                same(
                    pick(c, CHECK), pick(sealed[c["id"]], c.keys() & set(CHECK)), "checking verdict"
                )
                checks[c["id"]].append({"receipt": receipt, **pick(c, CHECK)})
        elif stage == "score":
            rows = [pick(a, GRADES) for a in answer["assessments"]]
            grade.extend({"receipt": receipt, "route": route, **g} for g in rows)
            routes[route]["proposed_grades"].append(
                {
                    "receipt": receipt,
                    "eligible_ids": [x["id"] for x in inputs["verified"]],
                    "grades": rows,
                    "nominations": answer["nominations"],
                }
            )
        elif stage == "priority":
            seal = one(receipt, "priority")
            same(answer, seal["placement"], "ranking selection")
            ranks.append(
                {
                    "receipt": receipt,
                    "route": route,
                    "entry_order": [item["id"] for item in inputs["entries"]],
                    "selected": answer["first"],
                    "placements": [pick(p, ("id", "reason")) for p in answer["placements"]],
                    "disputes": [pick(p, ("ids", "reason")) for p in answer["disputes"]],
                }
            )
    for item in tr["seals"]:
        if item["stage"] == "submitted":
            routes[item["route"]]["submitted"].append(
                {
                    "receipt": item.get("receipt"),
                    "candidate_count": item["count"],
                    "nominations": item["nominations"],
                    "grades": [pick(a, GRADES) for a in item["assessments"]],
                }
            )
    findings, front = indexed(rep["findings"]), indexed(rep["front"])
    decisions = indexed(tr["decisions"])
    present = [c["id"] for c in originals]
    if (
        len(set(present)) != len(present)
        or set(present) != set(decisions)
        or not set(checks).issubset(present)
        or len(rep["first_screen"]) != len(set(rep["first_screen"]))
        or not set(rep["first_screen"]).issubset(findings)
        or not set(front).issubset(rep["first_screen"])
    ):
        raise ValueError("candidate or publication ledger does not close")
    rows = []
    for c in originals:
        identity = c["id"]
        d = decisions[identity]
        if d["original_receipt"] != c["receipt"]:
            raise ValueError("unbound candidate disposition")
        target = d.get("target_id") or identity
        f, a, ui = findings.get(target), front.get(target), browser.get(target)
        public = (
            None
            if f is None
            else {
                **pick(f, ("id", "route", *CLAIM, "status", "reason")),
                **{k: [pick(q, BIND) for q in f.get(k, [])] for k in ("evidence", "counter")},
            }
        )
        card = (
            None
            if ui is None
            else {
                "id": ui["id"],
                "visible_fields": ui["visible_fields"],
                "fully_visible_text": {
                    k: ui[k] for k in (*FRONT, "kind") if k in ui["visible_fields"] and k in ui
                },
                "dom_position": list(browser).index(target) + 1,
            }
        )
        ranked = [
            {
                "receipt": r["receipt"],
                "route": r["route"],
                "input_position": r["entry_order"].index(target) + 1,
                "selected_position": r["selected"].index(target) + 1
                if target in r["selected"]
                else None,
                "reason": next((p["reason"] for p in r["placements"] if p["id"] == target), None),
            }
            for r in ranks
            if target in r["entry_order"]
        ]
        rows.append(
            {
                "candidate": c,
                "checks": checks[identity],
                "raw_grades_linked": [g for g in grade if identity in g["finding_ids"]],
                "published_grades_linked": [
                    pick(g, GRADES) for g in rep["assessments"] if target in g["finding_ids"]
                ],
                "rank": ranked,
                "disposition": pick(
                    d, ("status", "where", "target_id", "reason", "original_receipt")
                ),
                "published_finding": public,
                "api_summary": a and pick(a, ("id", *FRONT)),
                "api_first_position": rep["first_screen"].index(target) + 1
                if target in rep["first_screen"]
                else None,
                "viewport": card,
                "api_vs_visible": compare_front(({**a, "kind": f["kind"]} if a and f else {}), ui),
            }
        )
    compact_visibility = {
        k: v
        for k, v in view.items()
        if k in ("run_id", "report_revision", "mode", "width", "height", "scroll_y", "panel_scroll")
    }
    return {
        "source": "offline_product_and_browser_observations",
        "run_id": rep["run_id"],
        "report_revision": rep["report_revision"],
        "edition": pick(rep, ("chapter_id", "version", "revision", "memory_version")),
        "product_status": rep["status"],
        "product_gaps": rep["gaps"],
        "coverage": rep["coverage"],
        "routes": routes,
        "read_effect_links": link_effects(read, originals),
        "candidates": rows,
        "rank_receipts": ranks,
        "report_assessments": [pick(a, GRADES) for a in rep["assessments"]],
        "browser": {
            **compact_visibility,
            "sampled_dom_ids": list(browser),
            "layout_differences": layout_differences(rep["first_screen"], list(browser)),
            "api_first_ids": rep["first_screen"],
            "unmatched_dom_ids": [x for x in browser if x not in rep["first_screen"]],
            "api_ids_not_in_sample": [x for x in rep["first_screen"] if x not in browser],
        },
        "limits": [
            "Source overlap does not establish semantic identity or literary merit.",
            "Empty linked grades need not mean refusal: consult the full per-lane grade ledger.",
            "DOM order and complete field visibility are separate from API selection.",
            "A capture gap is not a missed diagnosis or a false positive.",
        ],
    }


def boundary(ledger):
    return {
        "field": [
            {"id": row["candidate"]["id"], **delta}
            for row in ledger["candidates"]
            for delta in row["api_vs_visible"]["differences"]
        ],
        "layout": ledger["browser"]["layout_differences"],
    }


def captured_copies(capture, view, ledger):
    """Mutate copies of the collected viewport; re-run the actual wire/API/DOM join.

    Keep the authentic capture byte-for-byte. Controls are labeled separately
    and remain artificial, even though their unchanged side really was collected.
    """
    reference = boundary(ledger)
    copies = []
    first = next(
        (
            c
            for c in view["cards"]
            if "quote" in c["visible_fields"]
            and any(
                row["candidate"]["id"] == c["id"]
                and "quote" in row["api_vs_visible"]["matched_fields"]
                for row in ledger["candidates"]
            )
        ),
        None,
    )
    if first is not None:
        quote_view = deepcopy(view)
        card = next(c for c in quote_view["cards"] if c["id"] == first["id"])
        quote = card["quote"]
        card["quote"] = "【故障副本：浏览器引文替换】"
        # Change the corresponding DOM text too; only this one field was changed.
        field = card.get("fields", {}).get("quote")
        if field and quote in field["text"]:
            field["text"] = field["text"].replace(quote, card["quote"])
        copies.append(
            (
                "replace_visible_quote",
                quote_view,
                "field",
                {"id": card["id"], "field": "quote", "api": quote, "browser": card["quote"]},
            )
        )
    if view["cards"]:
        extra = deepcopy(view)
        sample = deepcopy(view["cards"][0])
        sample["id"] = "not-in-first-report-synthetic-id"
        extra["cards"].append(sample)
        copies.append(
            ("extra_dom_card", extra, "layout", {"issue": "extra_dom_id", "id": sample["id"]})
        )
        missing = deepcopy(view)
        removed = missing["cards"].pop(0)
        copies.append(
            (
                "missing_dom_card",
                missing,
                "layout",
                {"issue": "api_id_not_in_sample", "id": removed["id"]},
            )
        )
    if len(view["cards"]) > 1:
        reverse = deepcopy(view)
        reverse["cards"].reverse()
        ordered = ledger["browser"]["api_first_ids"]
        common = [x for x in ordered if x in ledger["browser"]["sampled_dom_ids"]]
        rev = [c["id"] for c in reverse["cards"] if c["id"] in ordered]
        copies.append(
            (
                "reordered_dom",
                reverse,
                "layout",
                {"issue": "relative_order_differs", "api": common, "dom": rev},
            )
        )
    records = []

    # Pre-viewport sections must all stay unchanged, including the API fields of every item.
    def upstream(l):
        return {
            k: v for k, v in l.items() if k not in ("input_sha256", "browser", "candidates")
        } | {
            "candidates": [
                {k: v for k, v in r.items() if k not in ("viewport", "api_vs_visible")}
                for r in l["candidates"]
            ]
        }

    for label, injected, kind, expected in copies:
        pair = build(capture, injected)
        observed = boundary(pair)
        added = {k: [x for x in observed[k] if x not in reference[k]] for k in observed}
        same_upstream = upstream(ledger) == upstream(pair)
        exact = added[kind] == [expected] and not added["field" if kind == "layout" else "layout"]
        localized = same_upstream and exact
        records.append(
            {
                "control": label,
                "source": "unofficial_copy_of_captured_viewport",
                "upstream_identical": same_upstream,
                "first_difference": "viewport" if localized else None,
                "expected": expected,
                "observed_new_differences": added,
                "instrument_pass": localized,
            }
        )
    requested = ["replace_visible_quote", "extra_dom_card", "missing_dom_card", "reordered_dom"]
    return {
        "source": "unofficial_copies_not_product_observations",
        "run_id": ledger["run_id"],
        "input_sha256": ledger["input_sha256"],
        "controls": records,
        "not_applicable_missing_visible_or_ordered_control": [
            n for n in requested if n not in {r["control"] for r in records}
        ],
    }


def save(path, value):
    with path.open("x", encoding="utf-8") as fp:
        json.dump(value, fp, ensure_ascii=False, indent=2, allow_nan=False)
        fp.write("\n")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", type=Path, required=True)
    p.add_argument("--viewport", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    checkout = Path(__file__).resolve().parents[3]
    if a.out.resolve().is_relative_to(checkout):
        p.error("private evidence directory must be outside the checkout")
    capture, view = (q.read_bytes() for q in (a.capture, a.viewport))
    capture_doc, view_doc = json.loads(capture), json.loads(view)
    ledger = build(capture_doc, view_doc)
    ledger["input_sha256"] = {
        "capture": hashlib.sha256(capture).hexdigest(),
        "viewport": hashlib.sha256(view).hexdigest(),
    }
    bound = captured_copies(capture_doc, view_doc, ledger)
    controls = run_controls()
    rows = controls["cases"]
    passed = sum(r["instrument_pass"] for r in rows)
    limits = []
    if any(
        not r["read"] or not r["draft"] or not r["submitted"] for r in ledger["routes"].values()
    ):
        limits.append("missing_route_stage")
    if any(r["link"] != "same_source_only" for r in ledger["read_effect_links"]):
        limits.append("unmapped_or_ambiguous_read_to_draft")
    if ledger["product_status"] != "complete":
        limits.append("product_status:" + ledger["product_status"])
    if any(r["api_vs_visible"]["not_visible_or_not_sampled"] for r in ledger["candidates"]):
        limits.append("api_fields_not_fully_on_screen")
    summary = {
        "run_id": ledger["run_id"],
        "observation_status": "partial" if limits else "complete",
        "limits": limits,
        "controls": {"total": len(rows), "passed": passed, "failed": len(rows) - passed},
        "observed_api_dom_differences": sum(len(d) for d in boundary(ledger).values()),
        "viewport_copy_controls": {
            "total": len(bound["controls"]),
            "passed": sum(r["instrument_pass"] for r in bound["controls"]),
            "not_observable": len(bound["not_applicable_missing_visible_or_ordered_control"]),
        },
        "candidates": len(ledger["candidates"]),
        "route_count": len(ledger["routes"]),
    }
    a.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    save(a.out / "ledger.json", ledger)
    save(a.out / "controls.json", controls)
    save(a.out / "viewport-copy-controls.json", bound)
    save(a.out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    return int(passed != len(rows) or any(not r["instrument_pass"] for r in bound["controls"]))


if __name__ == "__main__":
    raise SystemExit(main())
