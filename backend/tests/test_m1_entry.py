"""Offline gate tests: a successful exit is not proof of the claimed observations."""

import importlib.util
import subprocess
from pathlib import Path

import pytest


def module():
    path = Path(__file__).resolve().parents[2] / "ops/m1-review.py"
    spec = importlib.util.spec_from_file_location("gate", path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def test_new_private_output_never_reuses_files_or_writes_in_git(tmp_path):
    gate = module()
    p = gate.new_output(tmp_path / "fresh")
    assert p.is_dir() and (p.stat().st_mode & 0o077) == 0
    (p / "receipt").write_text("original")
    with pytest.raises(ValueError):
        gate.new_output(p)
    assert (p / "receipt").read_text() == "original"
    (tmp_path / "alias").symlink_to(p)
    with pytest.raises(ValueError):
        gate.new_output(tmp_path / "alias")
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError):
        gate.new_output(tmp_path / "never")


def test_empty_or_wrong_run_trace_fails_even_on_zero_exit(tmp_path):
    gate = module()
    with pytest.raises((ValueError, FileNotFoundError)):
        gate.trace_data(tmp_path, tmp_path / "route")
    (tmp_path / "summary.json").write_text("{}")
    with pytest.raises((ValueError, KeyError, FileNotFoundError)):
        gate.trace_data(tmp_path, tmp_path / "route")


def test_unmeasured_and_blocked_are_not_tool_passes():
    gate = module()
    ledger = gate.new_ledger()
    gate.finish(ledger)
    assert ledger["admission"] == "not_ready"
    assert ledger["execution_counts"]["not_tested"] == 18
    assert ledger["formal_quality"]["status"] == "blocked"
    assert ledger["independent_review"]["status"] == "not_tested"
    assert sum(ledger["execution_counts"].values()) == len(ledger["execution"])


def test_private_files_do_not_follow_links_or_accept_empty(tmp_path):
    gate = module()
    outside = tmp_path / "outside"
    outside.write_text("private")
    stage = tmp_path / "run"
    stage.mkdir()
    (stage / "bad").symlink_to(outside)
    (stage / "empty").touch()
    for name in ("bad", "empty", "../outside"):
        with pytest.raises(ValueError):
            gate.artifact(stage, name)


def test_zero_exit_missing_products_is_failed(tmp_path):
    gate = module()
    ledger = gate.new_ledger()
    cmd = ["sh", "-c", "exit 0"]
    step = gate.execute("route", cmd, tmp_path, {}, gate.route_data, tmp_path, ledger)
    assert step["status"] == "failed"
    assert step["exit_code"] == 0
    assert ledger["execution"]["trace"]["status"] == "not_tested"


def test_snapshot_rejects_changed_baseline_or_untracked_product(tmp_path):
    gate = module()

    def git(*args):
        return subprocess.check_output(["git", "-C", tmp_path, *args], text=True).strip()

    git("init", "-q")
    (tmp_path / "app.py").write_text("original\n")
    git("add", "app.py")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    base = git("rev-parse", "HEAD")
    first = gate.snapshot(tmp_path, base)
    assert first["tested_base"] == base
    (tmp_path / "extra.py").write_text("wrong")
    with pytest.raises(ValueError, match="base"):
        gate.snapshot(tmp_path, base)
    (tmp_path / "extra.py").unlink()
    (tmp_path / "app.py").write_text("edited\n")
    with pytest.raises(ValueError, match="base"):
        gate.snapshot(tmp_path, base)


def test_environment_does_not_forward_database_or_model_secrets(tmp_path, monkeypatch):
    gate = module()
    monkeypatch.setenv("DATABASE_URL", "not-a-real-connection")
    monkeypatch.setenv("SNOW_MODEL_KEY_FILE", "/not/read")
    monkeypatch.setenv("PGSERVICE", "do-not-use")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k bypass")
    env = gate.child_env(tmp_path)
    assert not set(env).intersection(
        {"DATABASE_URL", "SNOW_MODEL_KEY_FILE", "PGSERVICE", "PYTEST_ADDOPTS"}
    )
    assert env["PATH"]


def test_measured_partial_reports_do_not_equal_product_success(tmp_path):
    gate = module()
    gate.save(
        tmp_path / "summary.json",
        {
            "baseline": gate.BASE,
            "result": "reproduced",
            "db_stopped": True,
            "observations": {"reproduced": 50},
            "report_statuses": {"partial": 50},
        },
    )
    rows = []
    for kind in ("historical", "fresh"):
        (tmp_path / kind).mkdir()
    for name in sorted(gate.CASES):
        row = {
            "case": name,
            "fresh": {"report_status": "partial"},
            "measurement": "reproduced",
            "fresh_expected": False,
        }
        for kind, key in (("historical", "sha256"), ("fresh", "fresh_sha256")):
            file = tmp_path / kind / (name + ".json")
            gate.save(file, {"code": name, "test_only": kind})
            row[key] = gate.sha(file)
        rows.append(row)
    gate.save(tmp_path / "rows.json", rows)
    result = gate.history_data(tmp_path)
    assert result["product_reports"] == {"partial": 50}
    assert result["local_product_expectations"] == {"not_met": 50}
    rows[0]["fresh_sha256"] = "not-the-file"
    gate.save(tmp_path / "rows.json", rows)
    with pytest.raises(ValueError, match="digest"):
        gate.history_data(tmp_path)
    gate.save(tmp_path / "rows.json", rows[1:])
    with pytest.raises(ValueError, match="incomplete"):
        gate.history_data(tmp_path)


def test_tool_completion_is_not_independent_or_formal_admission():
    gate = module()
    ledger = gate.new_ledger()
    for rec in ledger["execution"].values():
        rec["status"] = "complete"
    gate.finish(ledger)
    assert ledger["admission"] == "submit_offline_measurement_only"
    assert ledger["independent_review"]["decision"] is None
    assert ledger["formal_quality"]["status"] == "blocked"
    ledger["execution"]["trace"]["status"] = "partial"
    gate.finish(ledger)
    assert ledger["admission"] == "not_ready"


def test_all_four_arms_trace_even_when_later_interaction_unavailable(tmp_path, monkeypatch):
    gate = module()
    ledger = gate.new_ledger()
    calls = []

    def fake_execute(name, command, cwd, env, validate, path, journal, *args):
        calls.append((name, command, args))
        journal["execution"][name]["status"] = "complete"
        if name.startswith("route"):
            journal["observations"][name] = {
                "run_id": name,
                "chapter_hash": "same-edition",
                "interaction": {"status": "unavailable" if name == "route" else "complete"},
            }
            if name == "route":
                journal["execution"][name]["status"] = "partial"

    monkeypatch.setitem(gate.run_author_arms.__globals__, "execute", fake_execute)
    gate.run_author_arms(tmp_path, tmp_path, {}, ledger)
    assert [x[0] for x in calls] == [n for arm in gate.ROUTE_ARMS for n in arm[:2]]
    assert calls[2][1][-1] == "--omit-inspections"
    assert calls[4][1][-2:] == ["--browser-fault", "reverse-kind"]
    assert calls[6][1][-2:] == ["--browser-fault", "reverse-judgment"]
    assert calls[1][2] == (tmp_path / "route", None)
    assert calls[5][2] == (tmp_path / "route-kind", "reverse-kind")
    assert calls[7][2] == (tmp_path / "route-judgment", "reverse-judgment")


def test_reused_first_run_or_unbound_capture_cannot_enter_trace(tmp_path, monkeypatch):
    gate = module()
    ledger = gate.new_ledger()
    called = []

    def fake_execute(name, command, cwd, env, validate, path, journal, *args):
        called.append(name)
        if name == "route-judgment":
            journal["execution"][name]["status"] = "failed"
            return
        journal["execution"][name]["status"] = "complete"
        if name.startswith("route"):
            journal["observations"][name] = {
                "run_id": "same" if name in ("route", "route-kind") else "different",
                "chapter_hash": "same-edition",
            }

    monkeypatch.setitem(gate.run_author_arms.__globals__, "execute", fake_execute)
    gate.run_author_arms(tmp_path, tmp_path, {}, ledger)
    assert "trace" in called and "trace-partial" in called
    assert "trace-kind" not in called and "trace-judgment" not in called
    assert ledger["execution"]["trace-kind"]["status"] == "blocked"
    assert ledger["execution"]["trace-judgment"]["status"] == "blocked"


def make_route_fixture(gate, out, fault=None):
    """Minimal unit data, never proof of an actual product/browser observation."""
    out.mkdir()
    ident = "literary-example"
    report = {
        "run_id": "run",
        "report_revision": 1,
        "status": "complete",
        "first_screen": [ident],
        "findings": [{"id": ident, "kind": "keep", "route": "literary"}],
        "front": [{"id": ident, "judgment": "保留抽回半寸的动作"}],
        "gaps": [],
    }
    source = {
        "report": report,
        "trace": {"test": True},
        "chapter": {"id": "chapter", "version": 2, "paragraphs": [{"text": "门"}]},
        "catalog": {"chapters": [{"id": "chapter", "version": 2}]},
    }
    cap = {**source, "wire": [{"test": True}]}
    heading = ("建议重看" if fault == "reverse-kind" else "值得留") + " · 题材"
    judgment = (
        "删除抽回半寸的动作" if fault == "reverse-judgment" else report["front"][0]["judgment"]
    )
    # Explicit unit-only optical metadata, not a browser claim.
    from benchmarks.review.m1_route_paint import METHOD, verify_paint_artifacts

    fields = {
        k: {
            "text": v,
            "fully_visible": True,
            "geometry_visible": True,
            "paint": {
                "status": "observed",
                "reason": "unit_projection",
                "styles": [
                    {
                        "display": "block",
                        "visibility": "visible",
                        "ancestor_display_hidden": False,
                        "ancestor_visibility_visible": True,
                        "effective_opacity": 1,
                        "text_fill_alpha": 1,
                    }
                ],
                "texts": [{"geometry_visible": True, "boxes": [[0, 0, 1, 1]], "style": 0}],
                "witness": {
                    "path": f"paint-witness/0-{k}.png",
                    "changed_pixels_by_grapheme": [1],
                    "restored_pixel_changes_by_grapheme": [0],
                },
            },
        }
        for k, v in (("kind", heading), ("judgment", judgment))
    }
    (out / "paint-witness").mkdir()
    # Unit fixture tests binding/consumption only; it never supplies the real route.
    for name in (
        "first-screen.png",
        "paint-witness/restored.png",
        "paint-witness/0-kind.png",
        "paint-witness/0-judgment.png",
    ):
        (out / name).write_bytes(b"\x89PNG\r\n\x1a\n" + b"test" * 20)
    for f in fields.values():
        w = f["paint"]["witness"]
        w["sha256"] = gate.sha(out / w["path"])
    screen = {
        "run_id": "run",
        "report_revision": 1,
        "ui_received_same_first_report": True,
        "mode": "browser",
        "width": 1440,
        "height": 900,
        "dpr": 1,
        "paint_witness": {
            "method": METHOD,
            "dom_restored": True,
            "original_path": "first-screen.png",
            "original_sha256": gate.sha(out / "first-screen.png"),
            "restored_path": "paint-witness/restored.png",
            "restored_sha256": gate.sha(out / "paint-witness/restored.png"),
        },
        "scroll_y": 0,
        "panel_scroll": 0,
        "browser_fault": fault,
        "cards": [
            {"id": ident, "fields": fields, "visible_fields": list(fields), "css_kind": "keep"}
        ],
    }
    diffs = []
    if fault:
        key = fault.removeprefix("reverse-")
        diffs.append(
            {
                "id": ident,
                "field": key,
                "status": "mismatch",
                "expected": "keep" if key == "kind" else report["front"][0]["judgment"],
                "observed": "revisit" if key == "kind" else judgment,
            }
        )
        orig = gate.sha(gate.ROOT / "web/src/Report.tsx")
        gate.save(
            out / "browser-control.json",
            {
                "fault": fault,
                "scope": "temporary frontend copy only",
                "original_report_tsx_sha256": orig,
                "temporary_report_tsx_sha256": "1" * 64,
            },
        )
    summary = {
        "B": {
            "report_id": "run",
            "status": "complete",
            "receipt_count": 1,
            "expected_status": "complete",
            "expected_gaps": 0,
            "expectation_met": True,
            "product_observation": {"arm": None, "experiment": "met"},
        },
        "C": {"status": "not_applicable", "reason": "single chapter"},
        "D": {
            "browser_fault": fault,
            "new_model_calls": 0,
            "observations": diffs,
            "optical": verify_paint_artifacts(out, screen),
            "interaction_status": "unavailable",
            "interaction_stage": "source_control",
            "interaction_control": None,
        },
        "paid_model_calls": 0,
        "chapter_hash": "same",
    }
    for name, content in (
        ("capture", cap),
        ("api-first", source),
        ("viewport", screen),
        ("route-summary", summary),
        ("wire", cap["wire"]),
        ("direct", {"edition_sha256": "same", "test": True}),
        (
            "anonymous-single",
            {"status": "offline_single_report_no_panel", "text": "sample", "human_reviews": 0},
        ),
        (
            "interaction",
            {
                "status": "unavailable",
                "stage": "source_control",
                "first_run": "run",
                "source_run_revision": 1,
                "save_http": 200,
                "saved_version": 2,
                "original_reads_equal": True,
                "reason": "no correlated source button",
            },
        ),
    ):
        gate.save(out / (name + ".json"), content)
    gate.save(
        out / "first-binding.json",
        {
            "run_id": "run",
            "report_revision": 1,
            "chapter_id": "chapter",
            "chapter_version": 2,
            "save_http": 200,
            "original_reads_equal": True,
            "interaction_control": None,
        },
    )
    first = {**summary, "D": {**summary["D"], "interaction_status": "pending"}}
    gate.save(out / "first-summary.json", first)
    # Header is sufficient for the gate's lightweight artifact existence check.
    (out / "first-screen.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"test" * 20)
    seal_fixture(gate, out)
    return cap, screen, summary


def seal_fixture(gate, out):
    gate.save(
        out / "first-seal.json",
        {
            **gate.read(out, "first-binding.json"),
            "artifacts": {n: gate.sha(out / n) for n in gate.FIRST_ARTIFACTS},
        },
    )


def test_observed_ui_difference_and_unavailable_action_do_not_discard_capture(tmp_path):
    gate = module()
    out = tmp_path / "route"
    _, screen, _ = make_route_fixture(gate, out, "reverse-judgment")
    result = gate.route_data(out, "complete", "reverse-judgment")
    assert result["viewport_anomalies"][0]["field"] == "judgment"
    assert result["interaction"]["status"] == "unavailable"
    with pytest.raises(ValueError, match="arm identity"):
        gate.route_data(out, "complete", "reverse-kind")
    screen["report_revision"] = 2
    gate.save(out / "viewport.json", screen)
    with pytest.raises(ValueError, match="seal artifact changed"):
        gate.route_data(out, "complete", "reverse-judgment")
    seal_fixture(gate, out)
    with pytest.raises(ValueError, match="revision"):
        gate.route_data(out, "complete", "reverse-judgment")


def make_trace_fixture(gate, route, trace, cap, screen, summary):
    trace.mkdir()
    inputs = {n: gate.sha(route / (n + ".json")) for n in ("capture", "viewport")}
    diffs = [
        {"field": d["field"], "api": d["expected"], "browser": d["observed"]}
        for d in summary["D"]["observations"]
    ]
    n = len(diffs)
    boundary = "viewport" if n else None
    ledger = {
        "run_id": "run",
        "report_revision": 1,
        "source": "offline_product_and_browser_observations",
        "product_observation": summary["B"]["product_observation"],
        "input_sha256": inputs,
        "routes": {k: {} for k in ("literary", "commercial", "free")},
        "read_effect_links": [],
        "candidates": [
            {
                "published_finding": cap["report"]["findings"][0],
                "api_vs_visible": {
                    "differences": diffs,
                    "first_boundary_difference": boundary,
                    "measurement_gaps": [],
                },
            }
        ],
        "browser": {
            "sampled_dom_ids": cap["report"]["first_screen"],
            "api_first_ids": cap["report"]["first_screen"],
            "layout_differences": [],
        },
    }
    copied = []
    for name in gate.COPY_CONTROLS:
        gap = name in gate.GAP_CONTROLS
        copied.append(
            {
                "control": name,
                "instrument_pass": True,
                "upstream_identical": True,
                "first_difference": None if gap else "viewport",
                "observed_new_differences": {} if gap else {"field": ["test"]},
                "observed_new_measurement_gaps": ["test"] if gap else [],
            }
        )
    summary_out = {
        "run_id": "run",
        "controls": {"total": 7, "passed": 7, "failed": 0},
        "product_observation": summary["B"]["product_observation"],
        "viewport_copy_controls": {"total": 8, "passed": 8, "not_observable": 0},
        "observed_api_dom_differences": n,
        "viewport_status": "mismatch" if n else "matched",
        "measurement_gap_count": 0,
        "first_boundary_difference": boundary,
        "observation_status": "partial",
    }
    gate.save(trace / "ledger.json", ledger)
    gate.save(trace / "summary.json", summary_out)
    gate.save(
        trace / "controls.json",
        {
            "cases": [
                {"instrument_pass": True, "observed": {"status": status}}
                for status in ["preserved"] * 2 + ["diverged"] * 4 + ["partial"]
            ]
        },
    )
    gate.save(
        trace / "viewport-copy-controls.json",
        {
            "run_id": "run",
            "input_sha256": inputs,
            "controls": copied,
            "not_applicable_missing_visible_or_ordered_control": [],
        },
    )
    return ledger


@pytest.mark.parametrize(
    ("fault", "field"), [("reverse-kind", "kind"), ("reverse-judgment", "judgment")]
)
def test_fault_gate_requires_bound_actual_visible_heading_not_flags(tmp_path, fault, field):
    gate = module()
    route, trace = tmp_path / "route", tmp_path / "trace"
    cap, screen, summary = make_route_fixture(gate, route, fault)
    ledger = make_trace_fixture(gate, route, trace, cap, screen, summary)
    result = gate.trace_data(trace, route, fault)
    assert result["fault_proof"]["field"] == field
    assert result["fault_proof"]["first_difference"] == "viewport"
    # Preserve claimed mismatch, control optimism and identity, but remove the
    # real heading's evidence. Its measured source is mandatory.
    screen["cards"][0]["fields"][field]["fully_visible"] = False
    gate.save(route / "viewport.json", screen)
    seal_fixture(gate, route)
    ledger["input_sha256"]["viewport"] = gate.sha(route / "viewport.json")
    gate.save(trace / "ledger.json", ledger)
    copies = gate.read(trace, "viewport-copy-controls.json")
    copies["input_sha256"] = ledger["input_sha256"]
    gate.save(trace / "viewport-copy-controls.json", copies)
    with pytest.raises(ValueError, match="not fully observed"):
        gate.trace_data(trace, route, fault)


def test_child_diagnostic_saves_only_fixed_categories_and_code_locations(tmp_path):
    gate = module()
    ledger = gate.new_ledger()
    cmd = [
        "sh",
        "-c",
        (
            "printf 'DATABASE_URL=private-value-should-not-be-kept\n' ; "
            "printf 'Traceback: m1_route_browser.cjs:139:21 TimeoutError: private-secret\n' >&2; "
            "exit 3"
        ),
    ]
    result = gate.execute("trace", cmd, tmp_path, {}, lambda _: {}, tmp_path, ledger)
    assert result["status"] == "failed" and result["exit_code"] == 3
    assert result["diagnostics"]["stdout_bytes"] and result["diagnostics"]["stderr_bytes"]
    assert "timeout" in result["diagnostics"]["categories"]
    assert {"file": "m1_route_browser.cjs", "line": 139} in result["diagnostics"]["code_locations"]
    assert result["diagnostics"]["raw_output_saved"] is False
    assert "private-secret" not in str(ledger) and "private-value" not in str(ledger)


@pytest.mark.parametrize(
    ("exit_code", "status", "expected", "traceable"),
    [
        (0, "complete", "complete", True),
        (0, "unavailable", "partial", True),
        (0, "failed", "failed", True),
        (1, "failed", "failed", True),
        (1, "complete", "failed", False),
        (1, "unavailable", "failed", False),
    ],
)
def test_later_failure_never_counts_as_admission_but_bound_capture_survives(
    tmp_path, exit_code, status, expected, traceable
):
    gate = module()
    ledger = gate.new_ledger()

    def admitted_capture(_):
        return {
            "interaction": {"status": status},
            "run_id": "first",
            "chapter_hash": "same",
            "first_sealed": True,
        }

    result = gate.execute(
        "route-kind",
        ["sh", "-c", f"exit {exit_code}"],
        tmp_path,
        {},
        admitted_capture,
        tmp_path,
        ledger,
    )
    assert result["status"] == expected
    assert result.get("traceable_first_capture", False) is traceable
    assert ("route-kind" in ledger["observations"]) is traceable
    gate.finish(ledger)
    assert ledger["admission"] == "not_ready"


def test_trace_continues_after_failed_interaction_only_if_first_capture_bound(
    tmp_path, monkeypatch
):
    gate = module()
    ledger = gate.new_ledger()
    called = []

    def fake_execute(name, command, cwd, env, validate, path, journal, *args):
        called.append(name)
        journal["execution"][name]["status"] = "failed"
        if name == "route":
            journal["execution"][name]["traceable_first_capture"] = True
            journal["observations"][name] = {
                "run_id": "r",
                "chapter_hash": "same",
                "interaction": {"status": "failed"},
            }

    monkeypatch.setitem(gate.run_author_arms.__globals__, "execute", fake_execute)
    gate.run_author_arms(tmp_path, tmp_path, {}, ledger)
    assert "trace" in called
    assert all(name not in called for name in ("trace-partial", "trace-kind", "trace-judgment"))
    assert ledger["execution"]["route"]["status"] == "failed"
    assert ledger["admission"] == "not_ready"


def test_failed_later_action_nonzero_keeps_only_independently_sealed_first_report(tmp_path):
    gate = module()
    out = tmp_path / "route"
    _, _, final = make_route_fixture(gate, out)
    # Non-formal unit control: it simulates outcome markers only and does not
    # claim browser activity. The first report must remain byte-bound.
    first_control = "fail-after-feedback"
    binding = gate.read(out, "first-binding.json")
    binding["interaction_control"] = first_control
    gate.save(out / "first-binding.json", binding)
    first = gate.read(out, "first-summary.json")
    first["D"]["interaction_control"] = first_control
    gate.save(out / "first-summary.json", first)
    seal_fixture(gate, out)
    final["D"].update(
        interaction_status="failed",
        interaction_stage="challenge_readback",
        interaction_control=first_control,
    )
    gate.save(out / "route-summary.json", final)
    action = gate.read(out, "interaction.json")
    action.update(
        status="failed",
        stage="challenge_readback",
        feedback_http=200,
        challenge_run="different-child",
        reason="later measurement error",
    )
    gate.save(out / "interaction.json", action)
    before = gate.sha(out / "first-seal.json")
    ledger = gate.new_ledger()
    step = gate.execute(
        "route",
        ["sh", "-c", "exit 1"],
        tmp_path,
        {},
        gate.route_data,
        out,
        ledger,
        "complete",
        None,
        first_control,
    )
    assert step["status"] == "failed" and step["traceable_first_capture"]
    assert gate.sha(out / "first-seal.json") == before
    observation = ledger["observations"]["route"]
    assert observation["interaction"]["status"] == "failed"
    assert observation["interaction"]["feedback_http"] == 200
    assert observation["interaction"]["stage"] == "challenge_readback"
    assert gate.new_ledger()["formal_quality"]["status"] == "blocked"
    with pytest.raises(ValueError, match="first seal identity"):
        gate.route_data(out, "complete")
    # A final failure marker cannot rescue a missing independent original.
    (out / "first-binding.json").unlink()
    rejected = gate.new_ledger()
    step = gate.execute(
        "route",
        ["sh", "-c", "exit 1"],
        tmp_path,
        {},
        gate.route_data,
        out,
        rejected,
        "complete",
        None,
        first_control,
    )
    assert step["status"] == "failed" and not step.get("traceable_first_capture")
    assert "route" not in rejected["observations"]


def test_route_gate_checks_each_bound_optical_witness_png(tmp_path):
    gate = module()
    out = tmp_path / "route"
    make_route_fixture(gate, out)
    assert gate.route_data(out)["interaction"]["status"] == "unavailable"
    mask = out / "paint-witness/0-judgment.png"
    original = mask.read_bytes()
    mask.write_bytes(original + b"altered")
    with pytest.raises(ValueError, match="Optical witness bytes differ"):
        gate.route_data(out)
    mask.unlink()
    with pytest.raises(ValueError, match="Missing or linked optical witness"):
        gate.route_data(out)
