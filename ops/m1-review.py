#!/usr/bin/env python3
"""Reproduce the M1 offline single-build measurement. No API keys or live submissions.

Run with the locked backend Python 3.14 environment. Use a fresh private output
outside every checkout. The private audit ZIP is an input, never a repository asset.
Module observations and the evaluator's completion are separate in ledger.json.
"""

import argparse
import collections
import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

BASE = "8558f2d8fbfc86645347ac5fdf7de61ef97c32f0"
ROOT = Path(__file__).resolve().parents[1]
STATES = ("complete", "partial", "failed", "blocked", "not_tested", "not_applicable")
CASES = {
    *(
        f"{k}{n}"
        for k, size in (("R", 8), ("E", 6), ("D", 4), ("S", 4), ("K", 10))
        for n in range(1, size + 1)
    ),
    *(f"F{n}-{arm}" for n in range(1, 5) for arm in ("true", "wrong", "absent")),
    "W1",
    "W2",
    "W3",
    "N1",
    "N4",
    "N12",
}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def now():
    return datetime.now(UTC).isoformat()


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def new_output(path):
    path = Path(path).expanduser()
    check(not os.path.lexists(path), "output must not already exist, even as a link")
    p = path.parent.resolve(strict=True) / path.name
    check(
        not any((part / ".git").exists() for part in (p, *p.parents)),
        "private evidence must be outside all Git checkouts",
    )
    p.mkdir(mode=0o700)
    return p


def save(path, value):
    tmp = path.with_name("." + path.name + ".next")
    tmp.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)


def artifact(root, rel):
    rel = Path(rel)
    check(not rel.is_absolute() and ".." not in rel.parts, "unsafe artifact path")
    p = root / rel
    check(
        p.resolve() == root.resolve() / rel and not root.is_symlink(),
        "artifact is a link",
    )
    s = p.stat()
    check(
        stat.S_ISREG(s.st_mode) and s.st_size > 0,
        "expected non-empty regular artifact: " + str(rel),
    )
    return p


def read(root, rel):
    return json.loads(artifact(root, rel).read_bytes())


def git(root, *args):
    return subprocess.check_output(
        ["git", "-C", str(root), *args], stderr=subprocess.DEVNULL
    )


def allowed_addition(name):
    return name in {
        "ops/m1-review.py",
        "backend/benchmarks/review/README.md",
        "backend/benchmarks/review/M1.md",
    } or name.startswith(
        (
            "backend/benchmarks/review/m1_",
            "backend/tests/test_m1_",
            "web/tests/m1_",
            "web/tests/m1-",
        )
    )


def snapshot(root, base=BASE):
    # Compare the entire baseline (not only app/), including the original CI, public
    # fixtures and web build. Ignore unrelated tools only if explicitly M1 additions.
    check(
        git(root, "rev-parse", "--show-toplevel").decode().strip()
        == str(root.resolve()),
        "this script must be in the root of its checkout",
    )
    head = git(root, "rev-parse", "HEAD").decode().strip()
    git(root, "merge-base", "--is-ancestor", base, head)
    names = lambda *args: [os.fsdecode(x) for x in git(root, *args).split(b"\0") if x]
    original = set(names("ls-tree", "-r", "--name-only", "-z", base))
    delta = set(names("diff", "--name-only", "--no-renames", "-z", base, "--"))
    delta.update(names("ls-files", "--others", "--exclude-standard", "-z"))
    manifest = {}
    for name in sorted(delta):
        # Documentation does not enter the product. Record its hash if it changes.
        check(
            allowed_addition(name)
            and (name not in original or name.lower().endswith(".md")),
            "product or supporting fixture differs from fixed base: " + name,
        )
        p = artifact(root, name)
        manifest[name] = {"sha256": sha(p), "executable": os.access(p, os.X_OK)}
    return {
        "tested_base": base,
        "tested_tree": git(root, "rev-parse", base + "^{tree}").decode().strip(),
        "tool_head": head,
        "tool_tree": git(root, "rev-parse", "HEAD^{tree}").decode().strip(),
        "tool_worktree_clean": not bool(git(root, "status", "--porcelain", "-uall")),
        "m1_delta": manifest,
    }


def child_env(pg):
    # Deliberately exclude ambient DB URLs, proxy/provider config, pytest flags,
    # Python startup hooks and model credentials. PG clusters are created by children.
    permitted = (
        "HOME",
        "PATH",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "PW_CHANNEL",
        "PLAYWRIGHT_BROWSERS_PATH",
        "SNOW_M1_WEB_MODULES",
    )
    env = {k: os.environ[k] for k in permitted if k in os.environ}
    env["PATH"] = os.pathsep.join(
        (str(Path(sys.executable).parent), str(pg), env.get("PATH", os.defpath))
    )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def history_data(out):
    rows, s = read(out, "rows.json"), read(out, "summary.json")
    check(
        isinstance(rows, list)
        and len(rows) == 50
        and {r["case"] for r in rows} == CASES,
        "incomplete or duplicate historical case IDs",
    )
    check(
        s["baseline"] == BASE and s["db_stopped"] is True,
        "historical base/shutdown missing",
    )
    cases = []
    statuses, observations, expectations = [], [], []
    for r in rows:
        code = r["case"]
        for folder, key in (("historical", "sha256"), ("fresh", "fresh_sha256")):
            p = artifact(out, f"{folder}/{code}.json")
            check(
                sha(p) == r[key] and json.loads(p.read_bytes())["code"] == code,
                "case receipt digest/identity mismatch: " + code,
            )
        report = r["fresh"]["report_status"]
        status = r["measurement"]
        local = r["fresh_expected"]
        check(
            report in ("complete", "partial", "failed")
            and status in ("reproduced", "changed")
            and isinstance(local, bool),
            "unmeasured or invalid case: " + code,
        )
        cases.append(
            {
                "case": code,
                "measurement": status,
                "product_report_status": report,
                "local_expectation_met": local,
            }
        )
        statuses.append(report)
        observations.append(status)
        expectations.append("met" if local else "not_met")
    check(
        s["report_statuses"] == dict(collections.Counter(statuses))
        and s["observations"] == dict(collections.Counter(observations)),
        "historical count mismatch",
    )
    check(
        s["result"] == "reproduced" and observations.count("reproduced") == 50,
        "changed or incomplete fixed-baseline observations; consult history/rows.json",
    )
    return {
        "cases": cases,
        "observations": s["observations"],
        "product_reports": s["report_statuses"],
        "local_product_expectations": dict(collections.Counter(expectations)),
    }


ROUTE_ARMS = (
    ("route", "trace", "complete", None),
    ("route-partial", "trace-partial", "partial", None),
    ("route-kind", "trace-kind", "complete", "reverse-kind"),
    ("route-judgment", "trace-judgment", "complete", "reverse-judgment"),
    ("route-check-pending", "trace-check-pending", "partial", "pending-verdict"),
    ("route-check-support", "trace-check-support", "partial", "support-only"),
    ("route-version", "trace-version", "complete", "reverse-version"),
    ("route-chapter", "trace-chapter", "complete", "reverse-chapter"),
)
CHECK_ARMS = {"pending-verdict", "support-only"}
SEMANTIC_FIELDS = {
    "quote_chapter",
    "quote_version",
    "kind",
    "judgment",
    "quote",
    "effect",
    "condition",
    "priority_reason",
    "cost",
}
COPY_CONTROLS = {
    "replace_visible_quote",
    "extra_dom_card",
    "missing_dom_card",
    "reordered_dom",
    "reverse_visible_kind",
    "reverse_visible_judgment",
    "unknown_visible_kind",
    "missing_raw_judgment",
}
GAP_CONTROLS = {"unknown_visible_kind", "missing_raw_judgment"}
INTERACTION_STAGES = {
    "source_control",
    "source_jump",
    "source_read",
    "return_to_report",
    "challenge_form",
    "challenge_submit",
    "challenge_readback",
    "history_readback",
    "jobs_readback",
    "completed",
    "after_first_seal",
}


FIRST_ARTIFACTS = {
    "capture.json",
    "api-first.json",
    "viewport.json",
    "first-screen.png",
    "first-binding.json",
    "first-summary.json",
}


def checked_first_seal(out, interaction_control=None):
    binding = read(out, "first-binding.json")
    seal = read(out, "first-seal.json")
    check(
        set(seal) == {*binding, "artifacts"}
        and all(seal[key] == value for key, value in binding.items())
        and binding["interaction_control"] == interaction_control
        and set(seal["artifacts"]) == FIRST_ARTIFACTS,
        "first seal identity or sealed artifacts are incomplete",
    )
    check(
        all(
            sha(artifact(out, name)) == digest
            for name, digest in seal["artifacts"].items()
        ),
        "first seal artifact changed",
    )
    return binding


def route_data(out, expected_status="complete", fault=None, interaction_control=None):
    check_arm = fault if fault in CHECK_ARMS else None
    browser_fault = None if check_arm else fault
    cap, screen, s = (
        read(out, n) for n in ("capture.json", "viewport.json", "route-summary.json")
    )
    source, case, direct = (
        read(out, n) for n in ("api-first.json", "interaction.json", "direct.json")
    )
    first_binding = checked_first_seal(out, interaction_control)
    first_summary = read(out, "first-summary.json")
    raw = read(out, "wire.json")
    p = artifact(out, "first-screen.png")
    with p.open("rb") as f:
        check(
            f.read(8) == b"\x89PNG\r\n\x1a\n" and p.stat().st_size > 64,
            "missing actual PNG viewport",
        )
    # The original six sealed artifacts remain mandatory. The viewport itself
    # binds every additional optical PNG by identity and SHA-256.
    if str(ROOT / "backend") not in sys.path:
        sys.path.insert(0, str(ROOT / "backend"))
    from benchmarks.review.m1_ab import catalog_binding
    from benchmarks.review.m1_route_paint import verify_paint_artifacts

    catalog_binding(cap["chapter"], cap["catalog"])
    optical = verify_paint_artifacts(out, screen)
    check(
        s["D"]["optical"] == first_summary["D"]["optical"] == optical,
        "missing or changed text-mask optical witness",
    )
    run = cap["report"]["run_id"]
    check(
        run
        and s["B"]["report_id"] == run == screen["run_id"]
        and cap["report"]["report_revision"] == screen["report_revision"] == 1
        and screen["ui_received_same_first_report"] is True,
        "author report/viewport run or first revision mismatch",
    )
    check(
        source["report"] == cap["report"]
        and source["chapter"] == cap["chapter"]
        and source.get("catalog") == cap.get("catalog")
        and source["trace"] == cap["trace"]
        and bool(cap["wire"])
        and raw
        and direct
        and cap["chapter"]["paragraphs"]
        and direct["edition_sha256"] == s["chapter_hash"],
        "missing original artifacts for direct/product/first report",
    )
    check(
        screen["mode"] == "browser"
        and screen["width"] > 0
        and screen["height"] > 0
        and screen["scroll_y"] == screen["panel_scroll"] == 0
        and isinstance(screen["cards"], list),
        "not an observed default viewport",
    )
    ids = [c["id"] for c in screen["cards"]]
    check(
        all(isinstance(i, str) and i for i in ids) and len(set(ids)) == len(ids),
        "ambiguous viewport card identities",
    )
    check(
        screen["browser_fault"] == s["D"]["browser_fault"] == browser_fault,
        "browser arm identity mismatch",
    )
    if browser_fault is not None:
        control = read(out, "browser-control.json")
        check(
            control["fault"] == browser_fault
            and control["scope"] == "temporary frontend copy only"
            and control["original_report_tsx_sha256"]
            == sha(artifact(ROOT, "web/src/Report.tsx"))
            and control["temporary_report_tsx_sha256"]
            != control["original_report_tsx_sha256"]
            and len(control["temporary_report_tsx_sha256"]) == 64,
            "missing separate browser-only fault provenance",
        )
    else:
        check(
            not os.path.lexists(out / "browser-control.json"),
            "a fault copy cannot be admitted as a normal sample",
        )
    observed_check = cap.get("check_control")
    check(
        (observed_check and observed_check["arm"]) == check_arm,
        "offline check arm identity mismatch",
    )
    if check_arm:
        check(
            read(out, "check-control.json") == observed_check,
            "offline check evidence differs from sealed capture",
        )
    else:
        check(
            not os.path.lexists(out / "check-control.json"), "unexpected check control"
        )
    # The independently validated first report must be sealed before Node
    # attempts the later interaction. A final failure marker cannot substitute
    # for this binding or manufacture a first report after a failed workflow.
    check(
        first_binding["run_id"] == run
        and first_binding["report_revision"] == 1
        and first_binding["chapter_id"] == cap["chapter"]["id"]
        and first_binding["chapter_version"] == cap["chapter"]["version"]
        and first_binding["save_http"] == 200
        and first_binding["original_reads_equal"] is True
        and first_summary["B"] == s["B"]
        and first_summary["C"] == s["C"]
        and first_summary["chapter_hash"] == s["chapter_hash"]
        and first_summary["paid_model_calls"] == s["paid_model_calls"] == 0
        and first_summary["D"]["browser_fault"]
        == s["D"]["browser_fault"]
        == browser_fault
        and first_summary["D"]["new_model_calls"] == s["D"]["new_model_calls"] == 0
        and first_summary["D"]["interaction_status"] == "pending"
        and first_summary["D"]["interaction_control"]
        == s["D"]["interaction_control"]
        == interaction_control
        and all(
            row in s["D"]["observations"] for row in first_summary["D"]["observations"]
        ),
        "first capture was not independently bound before the author interaction",
    )
    check(
        case["first_run"] == run
        and case["source_run_revision"] == 1
        and case["save_http"] == 200
        and case["original_reads_equal"] is True
        and case["saved_version"] == cap["chapter"]["version"],
        "original editor/save identity not bound to interaction",
    )
    interaction_status = case["status"]
    check(
        s["D"]["interaction_status"] == interaction_status,
        "interaction status divergence",
    )
    stage = case["stage"]
    check(
        stage in INTERACTION_STAGES and s["D"]["interaction_stage"] == stage,
        "unknown or divergent interaction stage",
    )
    if interaction_status == "complete":
        check(
            stage == "completed"
            and case["feedback_http"] == 200
            and isinstance(case["source"]["marked"], str)
            and isinstance(case["marked_matches_quote"], bool)
            and case["original_front_and_scores_intact"] is True
            and case["history_count"] == 2
            and case["challenge_run"] != run
            and case["challenge_final_status"] in ("complete", "partial")
            and case["clicked_id"]
            and case["verdict"]["target_id"] == case["clicked_id"],
            "missing linked interaction",
        )
        interaction = {
            "status": "complete",
            "stage": stage,
            "challenge_status": case["challenge_final_status"],
            "marked_matches_quote": case["marked_matches_quote"],
        }
    else:
        check(
            interaction_status in ("unavailable", "failed")
            and stage != "completed"
            and isinstance(case["reason"], str)
            and bool(case["reason"].strip()),
            "unknown interaction result",
        )
        # The child has the full safe per-step observation. Report only typed
        # markers and its private evidence location for an incomplete action.
        interaction = {
            "status": interaction_status,
            "stage": stage,
            "reason": case["reason"],
            "evidence": "interaction.json",
            **{
                key: case[key]
                for key in ("feedback_http", "challenge_run", "challenge_final_status")
                if key in case
            },
        }
    check(
        s["B"]["receipt_count"] > 0
        and s["B"]["status"] == cap["report"]["status"] in ("complete", "partial")
        and s["C"]["status"] == "not_applicable"
        and s["C"]["reason"]
        and s["D"]["new_model_calls"] == 0
        and s["paid_model_calls"] == 0,
        "same-draft or single-answer replay contract incomplete",
    )
    gaps = cap["report"]["gaps"]
    expected_gaps = 4 if check_arm else 7 if expected_status == "partial" else 0
    check(
        isinstance(gaps, list)
        and s["B"]["expected_status"] == expected_status
        and s["B"]["expected_gaps"] == expected_gaps,
        "missing product expectation contract",
    )
    product = s["B"]["product_observation"]
    check(
        product["arm"] == check_arm
        and product["experiment"] in ("met", "not_met", "unknown"),
        "unclassified product observation",
    )
    proof = product.get("proof") or {}
    if proof.get("source") == "unannounced_fixture_deviation":
        check(
            check_arm is None
            and product["arm"] is None
            and product["experiment"] == "not_met"
            and product["first_observed_difference"] == "check"
            and proof["bound_outcome_established"] is True,
            "undeclared response deviation cannot be admitted as normal or as a named control",
        )
    admitted = os.path.lexists(out / "anonymous-single.json")
    if admitted:
        sample = read(out, "anonymous-single.json")
        check(
            cap["report"]["status"] == "complete"
            and sample["status"] == "offline_single_report_no_panel"
            and sample["text"]
            and sample["human_reviews"] == 0,
            "invalid complete anonymous sample",
        )
    expectation = (
        product["experiment"] == "met"
        and cap["report"]["status"] == expected_status
        and len(gaps) == expected_gaps
        and (expected_status != "complete" or admitted)
    )
    check(
        s["B"]["expectation_met"] is expectation,
        "product expectation disposition mismatch",
    )
    observations = s["D"]["observations"]
    check(
        isinstance(observations, list)
        and all(
            row["status"] in ("mismatch", "not_visible", "unavailable")
            and isinstance(row["field"], str)
            and {"id", "field", "expected", "observed", "status"} <= row.keys()
            for row in observations
        ),
        "unclassified route observation",
    )
    # A product mismatch is not a sampler failure; pass already-bound captures on
    # unchanged for trace. Even an unavailable later author action must not discard
    # the original report and first viewport.
    return {
        "run_id": run,
        "product_status": cap["report"]["status"],
        "product_observation": product,
        "product_expectation_met": expectation,
        "receipt_count": s["B"]["receipt_count"],
        "gap_count": len(gaps),
        "challenge_status": interaction.get("challenge_status"),
        "interaction": interaction,
        "chapter_hash": s["chapter_hash"],
        "first_revision": 1,
        "first_viewport": "browser",
        "first_sealed": True,
        "browser_fault": fault,
        "interaction_control": interaction_control,
        "viewport_anomalies": observations,
        "A": "offline_direct_fixture",
        "B": "offline_product_protocol",
        "C": {"status": "not_applicable", "reason": s["C"]["reason"]},
        "D": "same_product_answer_no_new_request",
        "paid_calls": 0,
        "new_candidate_comparison": "not_applicable: one build",
    }


def trace_data(out, route, fault=None, interaction_control=None):
    check_arm = fault if fault in CHECK_ARMS else None
    browser_fault = None if check_arm else fault
    s, ledger, controls = (
        read(out, n) for n in ("summary.json", "ledger.json", "controls.json")
    )
    checked_first_seal(route, interaction_control)
    report = read(route, "capture.json")["report"]
    screen = read(route, "viewport.json")
    route_summary = read(route, "route-summary.json")
    check(
        s["run_id"] == ledger["run_id"] == report["run_id"] == screen["run_id"]
        and ledger["report_revision"] == report["report_revision"] == 1
        and ledger["source"] == "offline_product_and_browser_observations"
        and screen["ui_received_same_first_report"] is True
        and screen["browser_fault"]
        == route_summary["D"]["browser_fault"]
        == browser_fault
        and route_summary["D"]["interaction_control"] == interaction_control,
        "trace did not bind the route's original report / controlled arm",
    )
    inputs = ledger["input_sha256"]
    for n in ("capture", "viewport"):
        check(
            inputs[n] == sha(artifact(route, n + ".json")), "trace input changed: " + n
        )
    check(
        set(ledger["routes"]) == {"literary", "commercial", "free"}
        and ledger["candidates"]
        and isinstance(ledger["read_effect_links"], list),
        "missing route observations",
    )
    cs = controls["cases"]
    check(
        len(cs) == 7
        and s["controls"] == {"total": 7, "passed": 7, "failed": 0}
        and all(c["instrument_pass"] is True for c in cs),
        "missing or invalid instrument controls",
    )
    counts = dict(collections.Counter(c["observed"]["status"] for c in cs))
    check(
        counts == {"preserved": 2, "diverged": 4, "partial": 1},
        "missing normal, diverged, or unknown controls",
    )
    copies = read(out, "viewport-copy-controls.json")
    rows = copies["controls"]
    unobserved = copies["not_applicable_missing_visible_or_ordered_control"]
    names = [row["control"] for row in rows] + list(unobserved)
    check(
        copies["run_id"] == report["run_id"]
        and copies["input_sha256"] == inputs
        and len(names) == len(COPY_CONTROLS)
        and set(names) == COPY_CONTROLS,
        "viewport-copy controls not accounted for",
    )
    check(
        all(
            row["instrument_pass"] is True
            and row["upstream_identical"] is True
            and (
                row["first_difference"] is None
                and row["observed_new_measurement_gaps"]
                and not any(row["observed_new_differences"].values())
                if row["control"] in GAP_CONTROLS
                else row["first_difference"] == "viewport"
                and any(row["observed_new_differences"].values())
            )
            for row in rows
        )
        and s["viewport_copy_controls"]
        == {"total": len(rows), "passed": len(rows), "not_observable": len(unobserved)},
        "captured viewport controls did not reproduce, or totals conflict",
    )
    # Verify the trace's summaries against its per-field and layout observations.
    # CSS is diagnostic only. A missing raw field has no measured mismatch.
    cards = {c["id"]: c for c in screen["cards"]}
    findings = {f["id"]: f for f in report["findings"]}
    front = {f["id"]: f for f in report["front"]}
    field_diffs, gaps = [], []
    for row in ledger["candidates"]:
        cmp = row["api_vs_visible"]
        item = row["published_finding"]
        ident = item and item["id"]
        check(
            cmp["first_boundary_difference"]
            == ("viewport" if cmp["differences"] else None),
            "trace called a gap a difference or lost a measured difference",
        )
        for d in cmp["differences"]:
            check(
                ident in cards
                and ident in front
                and d["field"] in SEMANTIC_FIELDS
                and d["api"] != d["browser"],
                "unbound viewport field difference",
            )
            field_diffs.append(
                {
                    "id": ident,
                    "field": d["field"],
                    "expected": d["api"],
                    "observed": d["browser"],
                }
            )
        gaps.extend(cmp["measurement_gaps"])
    layout = ledger["browser"]["layout_differences"]
    dom_ids = [c["id"] for c in screen["cards"]]
    api_ids = report["first_screen"]
    check(
        ledger["browser"]["sampled_dom_ids"] == dom_ids
        and ledger["browser"]["api_first_ids"] == api_ids,
        "trace layout is not bound to the raw sample",
    )
    expected_layout_count = len(set(dom_ids) - set(api_ids)) + len(
        set(api_ids) - set(dom_ids)
    )
    expected_layout_count += int(
        [i for i in dom_ids if i in api_ids] != [i for i in api_ids if i in dom_ids]
    )
    check(
        len(layout) == expected_layout_count,
        "trace layout difference count is incorrect",
    )
    diff_count = len(field_diffs) + len(layout)
    expected_status = (
        "mismatch_with_gaps"
        if diff_count and gaps
        else "mismatch"
        if diff_count
        else "partial"
        if gaps
        else "matched"
    )
    check(
        s["observed_api_dom_differences"]
        == (diff_count if diff_count or not gaps else None)
        and s["measurement_gap_count"] == len(gaps)
        and s["viewport_status"] == expected_status
        and s["first_boundary_difference"] == ("viewport" if diff_count else None),
        "trace viewport summary does not match observed differences / gaps",
    )
    route_diffs = [
        {k: d[k] for k in ("id", "field", "expected", "observed")}
        for d in route_summary["D"]["observations"]
        if d["status"] == "mismatch" and d["field"] in SEMANTIC_FIELDS
    ]
    check(
        sorted(route_diffs, key=lambda r: (r["id"], r["field"]))
        == sorted(field_diffs, key=lambda r: (r["id"], r["field"])),
        "route and trace disagree on visible semantic fields",
    )
    product = ledger["product_observation"]
    check(
        product
        == route_summary["B"]["product_observation"]
        == s["product_observation"],
        "route and trace disagree on product observation",
    )
    fault_proof = None
    if check_arm:
        if product["experiment"] == "met":
            check(
                product["first_observed_difference"] == "check"
                and product["proof"]
                and not field_diffs
                and not layout,
                "bounded check control not localized to actual verification",
            )
            fault_proof = {
                "first_difference": "check",
                "actual": product["actual"],
                "proof": product["proof"],
            }
    elif (
        fault is None
        and (product.get("proof") or {}).get("source")
        == "unannounced_fixture_deviation"
    ):
        proof = product["proof"]
        check(
            product["arm"] is None
            and product["experiment"] == "not_met"
            and product["first_observed_difference"] == "check"
            and proof["bound_outcome_established"] is True,
            "undeclared response deviation cannot be a named control pass",
        )
        fault_proof = {
            "first_difference": "check",
            "observation_only": True,
            "actual": product["actual"],
            "proof": proof,
        }
    elif fault in ("reverse-version", "reverse-chapter"):
        expected = "quote_version" if fault == "reverse-version" else "quote_chapter"
        matches = [
            r
            for r in field_diffs
            if r["field"] == expected and findings[r["id"]]["route"] == "literary"
        ]
        check(
            len(matches) == 1 and len(field_diffs) == 1 and not layout,
            "wrong citation label not isolated to visible source field",
        )
        proof = matches[0]
        check(
            proof["observed"] == proof["expected"] + 1
            and "quote" in cards[proof["id"]]["visible_fields"],
            "actual citation label is not an observed one-unit reversal",
        )
        from benchmarks.review.m1_ab import citation_parts, source_fields

        capture = read(route, "capture.json")
        actual_citation = source_fields(
            capture["chapter"],
            capture["catalog"],
            findings[proof["id"]],
            front[proof["id"]],
        )
        raw_citation = cards[proof["id"]]["fields"]["quote"]["text"]
        check(
            citation_parts(raw_citation)[expected] == proof["observed"]
            and actual_citation[expected] == proof["expected"],
            "citation difference not bound to the actual catalog/evidence and raw optical text",
        )
        fault_proof = {
            **proof,
            "first_difference": "viewport",
            "raw_heading": cards[proof["id"]]["fields"]["quote"]["text"],
        }
    elif fault == "transparent-judgment":
        literary = [
            row
            for row in ledger["candidates"]
            if row.get("published_finding")
            and row["published_finding"]["route"] == "literary"
        ]
        check(
            len(literary) == 1
            and not field_diffs
            and not layout
            and s["viewport_status"] == "partial"
            and gaps,
            "transparent judgment was treated as an observed mismatch or complete",
        )
        row = literary[0]
        ident = row["published_finding"]["id"]
        raw = cards[ident]["fields"]["judgment"]
        check(
            "judgment" not in cards[ident]["visible_fields"]
            and raw["fully_visible"] is False
            and raw["paint"]["status"] == "not_visible"
            and raw["paint"]["reason"] == "computed_hidden_or_zero_effective_opacity"
            and raw["text"] == front[ident]["judgment"]
            and "judgment" not in row["api_vs_visible"]["matched_fields"]
            and any(
                g["field"] == "judgment"
                for g in row["api_vs_visible"]["measurement_gaps"]
            ),
            "transparent text was incorrectly credited as read",
        )
        fault_proof = {
            "id": ident,
            "field": "judgment",
            "raw_heading": raw["text"],
            "measurement": "unobserved",
            "reason": raw["paint"]["reason"],
        }
    elif fault is not None:
        expected = "kind" if fault == "reverse-kind" else "judgment"
        # Require the *actual* rendered heading, API identity and trace to bind to
        # the literary keep card. A synthetic copy-control pass is not sufficient.
        matches = [
            r
            for r in field_diffs
            if r["field"] == expected and findings[r["id"]]["route"] == "literary"
        ]
        check(
            len(matches) == 1, f"real {fault} arm not localized to viewport/{expected}"
        )
        proof = matches[0]
        card = cards[proof["id"]]
        raw = card["fields"][expected]
        check(
            raw["fully_visible"] is True and expected in card["visible_fields"],
            "fault heading was not fully observed",
        )
        if expected == "kind":
            label, sep, _ = raw["text"].partition("·")
            check(
                sep
                and label.strip() in ("建议重看", "再看看")
                and proof["expected"] == findings[proof["id"]]["kind"] == "keep"
                and proof["observed"] == "revisit",
                "real h3 reversal not established by raw visible heading",
            )
        else:
            check(
                raw["text"] == proof["observed"] == "删除抽回半寸的动作"
                and proof["expected"] == front[proof["id"]]["judgment"],
                "real h4 reversal not established by raw visible heading",
            )
        fault_proof = {
            **proof,
            "first_difference": "viewport",
            "raw_heading": raw["text"],
        }
    obs = s["observation_status"]
    check(obs in ("complete", "partial"), "unclassified observation coverage")
    return {
        "run_id": report["run_id"],
        "observation_status": obs,
        "instrument_controls": s["controls"],
        "captured_viewport_controls": s["viewport_copy_controls"],
        "control_observations": counts,
        "viewport_status": s["viewport_status"],
        "first_boundary_difference": s["first_boundary_difference"],
        "observed_api_dom_differences": s["observed_api_dom_differences"],
        "measurement_gap_count": s["measurement_gap_count"],
        "fault_proof": fault_proof,
        "product_observation": product,
        "field_differences": field_diffs,
        "layout_differences": layout,
        "unobserved_copy_controls": unobserved,
        "mapping_limits": "See trace/ledger.json; textual anchors alone do not prove intent.",
    }


def new_ledger():
    return {
        "schema": "snow-m1-offline-v2",
        "admission": "not_ready",
        "execution": {
            s: {"status": "not_tested"}
            for s in (
                "preflight",
                "history",
                *(name for arm in ROUTE_ARMS for name in arm[:2]),
            )
        },
        "observations": {},
        "formal_quality": {
            "status": "blocked",
            "not_an_offline_pass": True,
            "conditions": [
                "Authorized manuscript, scope, provider processing and data terms",
                "Approved endpoint, verifiable model revision, sampling and receipts",
                "New limit for spending, tokens, retries and elapsed time; no old budget",
                "Independent genre editor with sealed rubric, anonymous human author",
                "Independent unseen cases and frozen protocol before live execution",
            ],
        },
        "independent_review": {"status": "not_tested", "decision": None},
        "scope": "Single R16 product build; offline fixture and seen controls only; stop at M1.",
    }


def finish(ledger):
    counts = collections.Counter(x["status"] for x in ledger["execution"].values())
    ledger["execution_counts"] = {s: counts[s] for s in STATES}
    if counts["complete"] == len(ledger["execution"]):
        ledger["admission"] = "submit_offline_measurement_only"
    else:
        ledger["admission"] = "not_ready"


DIAGNOSTIC_CATEGORIES = (
    ("assertion", rb"\bAssertionError\b"),
    ("timeout", rb"\bTimeoutError\b|timed out|timeout exceeded"),
    ("missing_file", rb"\bFileNotFoundError\b|no such file or directory"),
    ("missing_module", rb"\bModuleNotFoundError\b|cannot find module"),
    ("permission_denied", rb"permission denied|operation not permitted"),
    ("disk_full", rb"no space left on device|disk full"),
    ("postgres", rb"pg_ctl:|initdb:|postgresql.*fatal"),
    ("browser", rb"playwright|locator\.|browser\."),
    ("connection", rb"\bConnectionError\b|connection refused|connection reset"),
    ("runtime", rb"\bRuntimeError\b|\bTypeError\b|\bValueError\b|\bKeyError\b"),
)
DIAGNOSTIC_LOCATIONS = (
    "m1_route_browser.cjs",
    "m1_route_test.py",
    "m1_route.sh",
    "m1_trace.py",
    "m1_trace_controls.py",
    "m1_history.py",
    "ci.sh",
)


def child_diagnostics(stdout, stderr):
    # Allow-list *only* stable exception categories and our own code locations.
    # Raw subprocess output can include request context, endpoints and env
    # values (even though the harness is offline); never copy it to disk/console.
    combined = (stdout or b"") + b"\n" + (stderr or b"")
    categories = [
        name
        for name, pattern in DIAGNOSTIC_CATEGORIES
        if re.search(pattern, combined, flags=re.IGNORECASE)
    ]
    locations = []
    for filename in DIAGNOSTIC_LOCATIONS:
        pattern = re.escape(filename.encode()) + rb'(?::(\d{1,6})|", line (\d{1,6}))'
        for match in re.finditer(pattern, combined):
            entry = {"file": filename, "line": int(match.group(1) or match.group(2))}
            if entry not in locations:
                locations.append(entry)
    return {
        "stdout_bytes": len(stdout or b""),
        "stderr_bytes": len(stderr or b""),
        "categories": categories,
        "code_locations": locations,
        "raw_output_saved": False,
    }


def execute(name, command, cwd, env, validate, path, ledger, *args):
    entry = {"status": "failed", "started_utc": now(), "exit_code": None}
    ledger["execution"][name] = entry
    route_step = name in {arm[0] for arm in ROUTE_ARMS}
    try:
        proc = subprocess.run(
            command,
            check=False,
            cwd=cwd,
            env=env,
            capture_output=True,
        )
        entry["exit_code"] = proc.returncode
        entry["diagnostics"] = child_diagnostics(proc.stdout, proc.stderr)
        # Except for a route which has independently sealed the first report
        # before a later interaction failed, a nonzero exit is not admissible.
        if not route_step:
            check(
                proc.returncode == 0,
                f"{name} exit {proc.returncode}; inspect private diagnostics",
            )
        observation = validate(path, *args)
        if route_step:
            interaction_status = observation["interaction"]["status"]
            check(observation["first_sealed"] is True, "first capture was not sealed")
            if proc.returncode != 0:
                check(
                    interaction_status == "failed",
                    f"{name} exit {proc.returncode} without a structured later-action failure",
                )
            ledger["observations"][name] = observation
            entry["traceable_first_capture"] = True
            if interaction_status == "failed":
                entry.update(
                    status="failed",
                    reason="later author action failed; sealed first capture retained",
                )
            elif not observation.get("product_expectation_met", True):
                entry.update(
                    status="partial",
                    reason="bound product observation differs from expected control; retained for trace",
                )
            elif interaction_status == "unavailable":
                entry.update(
                    status="partial",
                    reason="later author action unavailable; sealed first capture retained",
                )
            else:
                entry["status"] = "complete"
        else:
            ledger["observations"][name] = observation
            entry["status"] = "complete"
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        entry["reason"] = str(exc)
    entry["finished_utc"] = now()
    return entry


def run_author_arms(out, bench, env, ledger):
    # Serial PG arms. Every successfully bound capture is traced, independent
    # of whether it contains a product defect or a later unavailable interaction.
    seen_runs, edition = set(), None
    for route, trace, status, fault in ROUTE_ARMS:
        extra = (
            ["--check-control", fault]
            if fault in CHECK_ARMS
            else ["--browser-fault", fault]
            if fault is not None
            else ["--omit-inspections"]
            if status == "partial"
            else []
        )
        execute(
            route,
            ["bash", str(bench / "m1_route.sh"), str(out / route), *extra],
            ROOT,
            env,
            route_data,
            out / route,
            ledger,
            status,
            fault,
        )
        observation = ledger["observations"].get(route)
        if observation is not None:
            run_id, digest = observation["run_id"], observation["chapter_hash"]
            # Don't let an old capture masquerade as another independent arm.
            if run_id in seen_runs or edition and edition != digest:
                ledger["execution"][route].update(
                    status="failed",
                    reason="test arms require same edition and distinct first run",
                    traceable_first_capture=False,
                )
            seen_runs.add(run_id)
            edition = edition or digest
        finish(ledger)
        save(out / "ledger.json", ledger)
        if (
            ledger["execution"][route]["status"] in ("complete", "partial")
            or ledger["execution"][route].get("traceable_first_capture") is True
        ):
            execute(
                trace,
                [
                    sys.executable,
                    "-m",
                    "benchmarks.review.m1_trace",
                    "--capture",
                    str(out / route / "capture.json"),
                    "--viewport",
                    str(out / route / "viewport.json"),
                    "--out",
                    str(out / trace),
                ],
                ROOT / "backend",
                env,
                trace_data,
                out / trace,
                ledger,
                out / route,
                fault,
            )
        else:
            ledger["execution"][trace] = {
                "status": "blocked",
                "reason": "no identity-bound author capture admitted",
            }
        finish(ledger)
        save(out / "ledger.json", ledger)


def run(archive, out_arg, pg_bin):
    os.umask(0o077)
    out = new_output(out_arg)
    ledger = new_ledger()
    manifest = {
        "schema": ledger["schema"],
        "started_utc": now(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "paid_model_evaluation": False,
    }
    finish(ledger)
    save(out / "ledger.json", ledger)
    save(out / "manifest.json", manifest)
    try:
        pre = ledger["execution"]["preflight"]
        pre["status"] = "failed"
        check(
            sys.version_info[:2] == (3, 14),
            "use the locked Python 3.14 backend environment",
        )
        archive = archive.expanduser().resolve(strict=True)
        pg = pg_bin.expanduser().resolve(strict=True)
        check(
            archive.is_file() and archive.stat().st_size > 0,
            "need the private audit ZIP",
        )
        env = child_env(pg)
        version = subprocess.check_output(
            [pg / "postgres", "--version"], env=env, text=True
        ).strip()
        check(" 16." in version, "a PostgreSQL 16 bin directory is required")
        for component in ("m1_history.py", "m1_route.sh", "m1_trace.py"):
            artifact(ROOT, "backend/benchmarks/review/" + component)
        manifest.update(snapshot(ROOT))
        manifest.update(postgres=version, input_archive_sha256=sha(archive))
        save(out / "manifest.json", manifest)
        pre["status"] = "complete"
        save(out / "ledger.json", ledger)
        bench = ROOT / "backend/benchmarks/review"
        execute(
            "history",
            [
                sys.executable,
                str(bench / "m1_history.py"),
                "--archive",
                str(archive),
                "--out",
                str(out / "history"),
                "--pg-bin",
                str(pg),
            ],
            ROOT,
            env,
            history_data,
            out / "history",
            ledger,
        )
        finish(ledger)
        save(out / "ledger.json", ledger)
        run_author_arms(out, bench, env, ledger)
        final_snapshot = snapshot(ROOT)
        check(
            all(manifest.get(k) == v for k, v in final_snapshot.items()),
            "working build or tool inputs changed during the run; results cannot be sealed",
        )
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        ledger["execution"]["preflight"] = {"status": "failed", "reason": str(exc)}
    finally:
        finish(ledger)
        manifest["finished_utc"] = now()
        # Private file index only. Do not copy child output or raw wire content to the console.
        manifest["artifacts"] = {
            p.relative_to(out).as_posix(): sha(p)
            for d in ("history", *(name for arm in ROUTE_ARMS for name in arm[:2]))
            if (out / d).is_dir()
            for p in sorted((out / d).rglob("*"))
            if p.is_file() and p.resolve() == p and not p.is_symlink()
        }
        save(out / "ledger.json", ledger)
        manifest["ledger_sha256"] = sha(out / "ledger.json")
        save(out / "manifest.json", manifest)
    print(ledger["admission"] + ": " + str(out / "ledger.json"), flush=True)
    for name, entry in ledger["execution"].items():
        if "reason" in entry:
            print(f"{name}: {entry['reason']}", file=sys.stderr)
    return int(ledger["admission"] != "submit_offline_measurement_only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("--archive", "--out", "--pg-bin"):
        parser.add_argument(opt, type=Path, required=True)
    a = parser.parse_args()
    try:
        sys.exit(run(a.archive, a.out, a.pg_bin))
    except (ValueError, OSError) as e:
        parser.exit(2, str(e) + "\n")
