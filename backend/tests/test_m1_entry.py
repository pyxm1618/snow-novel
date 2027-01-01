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
    assert ledger["execution_counts"]["not_tested"] == 5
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
