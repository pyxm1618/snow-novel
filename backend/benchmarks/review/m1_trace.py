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

from benchmarks.review.m1_ab import (
    CITATION_FIELDS,
    citation_parts,
    control_observation,
    source_fields,
    validate_first_evidence,
)
from benchmarks.review.m1_route_paint import METHOD, demonstrated, verify_paint_artifacts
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
KIND_LABELS = {
    "值得留": "keep",
    "再看看": "revisit",
    "建议重看": "revisit",
    "存疑": "question",
    "文字校对": "proofread",
    "设定冲突": "conflict",
    "计划偏差": "plan",
}
FIELD_PREFIX = {"condition": "条件", "priority_reason": "优先", "cost": "取舍"}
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
    method = evidence.get("paint_witness") or {}
    # Old geometry-only captures cannot now stand in for actual optical proof.
    return {
        ident: {
            **card,
            "_requires_paint": True,
            "_paint_restored": method.get("method") == METHOD
            and method.get("dom_restored") is True
            and isinstance(method.get("original_sha256"), str)
            and method.get("original_sha256") == method.get("restored_sha256"),
        }
        for ident, card in result.items()
    }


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


def read_visible_field(card, field):
    """Read the visible DOM text itself. CSS and normalized convenience fields are not evidence."""
    if not card:
        return None, "card_not_sampled", None
    record = card.get("fields")
    sampled = "quote" if field in CITATION_FIELDS else field
    raw = record.get(sampled) if isinstance(record, dict) else None
    if not isinstance(raw, dict):
        if sampled in card.get("visible_fields", []):
            return None, "raw_dom_missing", None
        return None, "not_visible_or_not_sampled", None
    text = raw.get("text")
    if card.get("_requires_paint") and not demonstrated(raw, card.get("_paint_restored")):
        p = raw.get("paint")
        reason = p.get("reason") if isinstance(p, dict) else None
        return None, "paint_unobserved:" + (reason or "missing_or_unverified_witness"), text
    if sampled not in card.get("visible_fields", []) or raw.get("fully_visible") is not True:
        return None, "not_fully_visible", text
    if not isinstance(text, str):
        return None, "raw_dom_missing", None
    if field == "kind":
        # h3 is "<decision> · <dimension>\n<editor>". Match the decision, not an
        # arbitrary substring elsewhere in the header or the article class.
        label, divider, _ = text.partition("·")
        if not divider or label.strip() not in KIND_LABELS:
            return None, "unrecognized_label", text
        return KIND_LABELS[label.strip()], None, text
    if field in CITATION_FIELDS:
        value = citation_parts(text).get(field)
        if value is None:
            return None, "unrecognized_citation_field", text
        return value, None, text
    prefix = FIELD_PREFIX.get(field)
    if prefix:
        if not text.startswith(prefix):
            return None, "unrecognized_field_header", text
        return text[len(prefix) :].lstrip(), None, text
    return text, None, text


def compare_front(api, card):
    diffs, gaps, matched, observed = [], [], [], {}
    for field in (*FRONT, "kind", "quote_chapter", "quote_version"):
        if field not in api:
            continue
        value, reason, raw = read_visible_field(card, field)
        if field in ("quote_chapter", "quote_version") and api[field] is None:
            reason = "citation_source_identity_unbound"
        if reason is not None:
            gaps.append({"field": field, "reason": reason, "raw": raw})
            continue
        observed[field] = {"value": value, "raw": raw}
        if api[field] != value:
            diffs.append({"field": field, "api": api[field], "browser": value})
        else:
            matched.append(field)
    return {
        "matched_fields": matched,
        "differences": diffs,
        "not_visible_or_not_sampled": [x["field"] for x in gaps],
        "measurement_gaps": gaps,
        "observed_fields": observed,
        "first_boundary_difference": "viewport" if diffs else None,
    }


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
    rep, tr, chapter = (capture[k] for k in ("report", "trace", "chapter"))
    if rep.get("report_revision") != 1 or rep.get("parent_id") is not None:
        raise ValueError("only the unfollowed first report is comparable")
    if (chapter["id"], chapter["version"]) != (rep["chapter_id"], rep["version"]):
        raise ValueError("capture chapter edition not bound to report")
    browser = viewport(rep, view)
    observations, _ = validate_first_evidence(capture)
    read, originals, grade, ranks, checks = [], [], [], [], defaultdict(list)
    supplemental, revision_checks = [], defaultdict(list)
    revisions = {s["origin"]: s for s in tr["seals"] if s.get("stage") == "first_revision_result"}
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
        elif stage == "omission":
            accepted = [s for s in tr["seals"] if s.get("stage") == "first_omission"
                        and s.get("proposal_receipt") == receipt and s.get("status") == "retained"]
            if accepted:
                c = answer["candidate"]
                ident = f"{answer['route']}.{receipt}.1"
                if len(accepted) != 1 or accepted[0]["candidate_id"] != ident:
                    raise ValueError("unbound supplemental candidate")
                supplemental.append({
                    "id": ident, "route": answer["route"], "receipt": receipt,
                    **pick(c, CLAIM), "origin_category": "first_omission",
                    "premises": [pick(x, PREMISE) for x in c.get("premises", [])],
                    **{k: [source_observation(q, tr["target"], chapter) for q in c.get(k, [])]
                       for k in ("evidence", "counter")},
                })
        elif stage in {"check", "cut_check", "correction_check", "first_revision_check",
                       "omission_check", "omission_cut_check"}:
            # Only an independently admitted supplement enters final
            # candidate counts; the raw earlier rejected attempt is retained
            # in the separate omission receipt/terminal ledger.
            if stage in {"omission_check", "omission_cut_check"} and not any(
                c["id"] in {o["id"] for o in supplemental} for c in answer["checks"]
            ):
                continue
            seal = one(receipt, {"cut_check": "cut_checked", "first_revision_check": "first_revision_checked",
                                 "omission_check": "omission_checked", "omission_cut_check": "omission_cut_checked"}.get(stage, "checked"))
            sealed = indexed(seal["checks"])
            for c in answer["checks"]:
                same(
                    pick(c, CHECK), pick(sealed[c["id"]], c.keys() & set(CHECK)), "checking verdict"
                )
                ledger = revision_checks if stage == "first_revision_check" else checks
                ledger[c["id"]].append({"receipt": receipt, **pick(c, CHECK)})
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
    present = [c["id"] for c in [*originals, *supplemental]]
    if (
        len(set(present)) != len(present)
        or set(present) != set(decisions)
        or not set(checks).issubset(present)
        or len(rep["first_screen"]) != len(set(rep["first_screen"]))
        or not set(rep["first_screen"]).issubset(findings)
        or not set(front).issubset(rep["first_screen"])
    ):
        raise ValueError("candidate or publication ledger does not close")
    if set(findings) - {d.get("target_id") or ident for ident, d in decisions.items()}:
        raise ValueError("publication contains unbound findings")
    rows = []
    for c in [*originals, *supplemental]:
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
                    k: read_visible_field(ui, k)[0]
                    for k in (*FRONT, "kind", "quote_chapter", "quote_version")
                    if read_visible_field(ui, k)[1] is None
                },
                "visible_header_raw": ui.get("fields", {}).get("kind")
                if isinstance(ui.get("fields"), dict)
                else None,
                "css_kind_diagnostic_only": ui.get("css_kind"),
                "legacy_kind_diagnostic_only": ui.get("kind"),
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
        citation = source_fields(chapter, capture.get("catalog"), f, a) if a and f else None
        expected = {**a, "kind": f["kind"]} if a and f else {}
        if citation:
            expected.update({k: v for k, v in citation.items() if k != "source"})
        elif a and f:
            expected.update(quote_chapter=None, quote_version=None)
        rows.append(
            {
                "candidate": c,
                "checks": checks[identity],
                **({"first_revision": revisions[identity], "revision_checks": revision_checks[identity]}
                   if identity in revisions else {}),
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
                "citation_source": citation,
                "api_vs_visible": compare_front(expected, ui),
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
        **({"first_review_sources": {
            "original_count": len(originals), "supplemental_count": len(supplemental),
            "revisions": list(revisions.values()),
            "omission": [s for s in tr["seals"] if s.get("stage") == "first_omission"],
            "original_dispositions": [s for s in tr["seals"] if s.get("stage") == "first_review_originals"],
            "extra_receipts": [pick(call, ("id", "route", "stage", "status", "usage", "started_at", "finished_at"))
                               for call, _, _ in observations
                               if call["stage"].startswith(("first_revision", "omission"))],
        }} if revisions or any(s.get("stage") == "first_omission" for s in tr["seals"]) else {}),
        "product_observation": control_observation(capture, rows),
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

    def matching(field):
        return next(
            (
                c
                for c in view["cards"]
                if any(
                    row["candidate"]["id"] == c["id"]
                    and field in row["api_vs_visible"]["matched_fields"]
                    for row in ledger["candidates"]
                )
            ),
            None,
        )

    # Alter the raw header but deliberately leave both CSS and normalized kind
    # intact. This reproduces the blind spot reported by independent audit.
    kind_card = matching("kind")
    if kind_card is not None:
        prior, _, header = read_visible_field(kind_card, "kind")
        if prior in ("keep", "revisit"):
            opposite_label = "建议重看" if prior == "keep" else "值得留"
            opposite = KIND_LABELS[opposite_label]
            reversed_kind = deepcopy(view)
            card = next(c for c in reversed_kind["cards"] if c["id"] == kind_card["id"])
            card["fields"]["kind"]["text"] = opposite_label + " ·" + header.split("·", 1)[1]
            copies.append(
                (
                    "reverse_visible_kind",
                    reversed_kind,
                    "field",
                    {"id": card["id"], "field": "kind", "api": prior, "browser": opposite},
                )
            )
            unknown_kind = deepcopy(view)
            card = next(c for c in unknown_kind["cards"] if c["id"] == kind_card["id"])
            card["fields"]["kind"]["text"] = "审计未知标签 ·" + header.split("·", 1)[1]
            copies.append(
                (
                    "unknown_visible_kind",
                    unknown_kind,
                    "gap",
                    {
                        "id": card["id"],
                        "field": "kind",
                        "reason": "unrecognized_label",
                        "raw": card["fields"]["kind"]["text"],
                    },
                )
            )
    judgment_card = matching("judgment")
    if judgment_card is not None:
        prior, _, _ = read_visible_field(judgment_card, "judgment")
        reverse_judgment = deepcopy(view)
        card = next(c for c in reverse_judgment["cards"] if c["id"] == judgment_card["id"])
        text = "审计副本：请反转该主判断"
        card["fields"]["judgment"]["text"] = text
        copies.append(
            (
                "reverse_visible_judgment",
                reverse_judgment,
                "field",
                {"id": card["id"], "field": "judgment", "api": prior, "browser": text},
            )
        )
        missing_judgment = deepcopy(view)
        card = next(c for c in missing_judgment["cards"] if c["id"] == judgment_card["id"])
        card["fields"]["judgment"].pop("text", None)
        copies.append(
            (
                "missing_raw_judgment",
                missing_judgment,
                "gap",
                {"id": card["id"], "field": "judgment", "reason": "raw_dom_missing", "raw": None},
            )
        )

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
        quote, _, _ = read_visible_field(card, "quote")
        card["quote"] = "【故障副本：浏览器引文替换】"
        # Change the corresponding DOM text too; only this one field was changed.
        field = card.get("fields", {}).get("quote")
        if field and quote in field["text"]:
            field["text"] = field["text"].split("　", 1)[0] + "　" + card["quote"]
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

    def gaps(l):
        return [
            {"id": r["candidate"]["id"], **g}
            for r in l["candidates"]
            for g in r["api_vs_visible"]["measurement_gaps"]
        ]

    for label, injected, kind, expected in copies:
        pair = build(capture, injected)
        observed = boundary(pair)
        added = {k: [x for x in observed[k] if x not in reference[k]] for k in observed}
        new_gaps = [x for x in gaps(pair) if x not in gaps(ledger)]
        same_upstream = upstream(ledger) == upstream(pair)
        if kind == "gap":
            exact = new_gaps == [expected] and observed == reference
        else:
            exact = (
                added[kind] == [expected] and not added["field" if kind == "layout" else "layout"]
            )
        localized = same_upstream and exact
        records.append(
            {
                "control": label,
                "source": "unofficial_copy_of_captured_viewport",
                "upstream_identical": same_upstream,
                "first_difference": "viewport" if localized and kind != "gap" else None,
                "expected": expected,
                "observed_new_differences": added,
                "observed_new_measurement_gaps": new_gaps,
                "instrument_pass": localized,
            }
        )
    requested = [
        "replace_visible_quote",
        "extra_dom_card",
        "missing_dom_card",
        "reordered_dom",
        "reverse_visible_kind",
        "reverse_visible_judgment",
        "unknown_visible_kind",
        "missing_raw_judgment",
    ]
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
    missing = [
        label
        for label, path in (("capture", a.capture), ("viewport", a.viewport))
        if not path.is_file()
    ]
    if missing:
        summary = {
            "run_id": None,
            "observation_status": "partial",
            "viewport_status": "unavailable",
            "observed_api_dom_differences": None,
            "missing_artifacts": missing,
            "measurement_gap_count": len(missing),
            "first_boundary_difference": None,
            "limits": ["missing_original_artifacts"],
            "controls": {"total": 0, "passed": 0, "failed": 0, "not_run": True},
            "viewport_copy_controls": {"total": 0, "passed": 0, "not_observable": 8},
        }
        a.out.mkdir(mode=0o700, parents=True, exist_ok=False)
        save(a.out / "summary.json", summary)
        print(json.dumps(summary, ensure_ascii=False))
        return 2
    capture, view = (q.read_bytes() for q in (a.capture, a.viewport))
    capture_doc, view_doc = json.loads(capture), json.loads(view)
    if view_doc.get("paint_witness"):
        verify_paint_artifacts(a.viewport.parent, view_doc)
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
    measurement_gap_count = sum(
        len(r["api_vs_visible"]["measurement_gaps"]) for r in ledger["candidates"]
    )
    diff_count = sum(len(d) for d in boundary(ledger).values())
    viewport_status = (
        "mismatch_with_gaps"
        if diff_count and measurement_gap_count
        else "mismatch"
        if diff_count
        else "partial"
        if measurement_gap_count
        else "matched"
    )
    summary = {
        "run_id": ledger["run_id"],
        "observation_status": "partial" if limits else "complete",
        "limits": limits,
        "controls": {"total": len(rows), "passed": passed, "failed": len(rows) - passed},
        "observed_api_dom_differences": diff_count
        if diff_count or not measurement_gap_count
        else None,
        "measurement_gap_count": measurement_gap_count,
        "viewport_status": viewport_status,
        "first_boundary_difference": "viewport" if diff_count else None,
        "viewport_copy_controls": {
            "total": len(bound["controls"]),
            "passed": sum(r["instrument_pass"] for r in bound["controls"]),
            "not_observable": len(bound["not_applicable_missing_visible_or_ordered_control"]),
        },
        "candidates": len(ledger["candidates"]),
        "route_count": len(ledger["routes"]),
        "product_observation": ledger["product_observation"],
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
