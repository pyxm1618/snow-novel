"""Compare exact R16 to a candidate on the original *known* offline stimuli.

The separately supplied fixture adapter may answer only new protocol fields.
Its recorded answers are test controls, not independent model judgments. The
unchanged M1 replay continues to bind and reproduce the historical product.
No network access or authorization is obtained here.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from pathlib import Path

from benchmarks.review import m1_history as history

ROOT = Path(__file__).resolve().parents[3]
TOOL_BASE = "8481f0a190418bb1d0e5bfac740fa36b0e91e344"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def git(*args):
    return subprocess.check_output(
        ["git", "-C", str(ROOT), *args], stderr=subprocess.PIPE, text=True
    ).strip()


def read(path):
    return json.loads(path.read_bytes())


def identity(candidate):
    require(git("rev-parse", "HEAD") == candidate, "candidate must be the checked out commit")
    require(not git("status", "--porcelain", "-uall"), "candidate checkout is not clean")
    require(candidate != TOOL_BASE, "baseline is not a candidate")
    subprocess.run(
        ["git", "-C", ROOT, "merge-base", "--is-ancestor", TOOL_BASE, candidate],
        check=True,
    )
    return {"commit": candidate, "tree": git("rev-parse", candidate + "^{tree}")}


def private_new(path):
    path = path.absolute()
    require(not os.path.lexists(path), "evidence directory already exists")
    destination = path.parent.resolve(strict=True) / path.name
    require(
        not any((d / ".git").exists() for d in (destination, *destination.parents)),
        "private evidence must be outside Git",
    )
    destination.mkdir(mode=0o700)
    return destination


def checked_baseline(before, specs):
    summary = read(before / "summary.json")
    require(
        summary["baseline"] == history.BASE
        and summary["archive_sha256"] == history.ZIP_SHA
        and summary["method_sha256"] == history.METHODS
        and summary["result"] == "reproduced"
        and summary["observations"] == {"reproduced": 50}
        and summary["db_stopped"] is True,
        "baseline must be the actual fixed M1 run",
    )
    rows = read(before / "rows.json")
    by_case = {row["case"]: row for row in rows}
    require(
        len(rows) == len(by_case) == len(specs) == 50 and set(by_case) == set(specs),
        "wrong baseline assignments",
    )
    seen = set()
    for code, spec in specs.items():
        row = by_case[code]
        old = before / "historical" / (code + ".json")
        fresh = before / "fresh" / (code + ".json")
        require(
            sha(old) == spec["sha256"] == row["sha256"] and sha(fresh) == row["fresh_sha256"],
            "baseline receipt hash mismatch",
        )
        prior, observed = read(old), read(fresh)
        run_id = observed["report"]["run_id"]
        require(
            prior["code"] == observed["code"] == code
            and run_id not in seen
            and run_id != prior["report"]["run_id"],
            "baseline receipt identity mismatch",
        )
        seen.add(run_id)
        original = history.observation(prior)
        new = history.observation(observed)
        require(
            original == new == row["historical"] == row["fresh"]
            and history.matches_expected(code, spec, new) == row["fresh_expected"],
            "baseline observation mismatch",
        )
    return summary, by_case, seen


def comparison(out, specs, before_rows, used):
    rows = []
    for code, spec in specs.items():
        base = before_rows[code]
        row = {
            "case": code,
            "known_expectation": spec["expectation"],
            "baseline_met": base["fresh_expected"],
            "baseline": base["fresh"],
            "baseline_receipt_sha256": base["fresh_sha256"],
            "candidate": None,
            "candidate_met": None,
            "candidate_receipt_sha256": None,
            "result": "unmeasured",
        }
        path = out / "fresh" / (code + ".json")
        if path.is_file():
            row["candidate_receipt_sha256"] = sha(path)
            try:
                raw = read(path)
                run_id = raw["report"]["run_id"]
                require(
                    raw["code"] == code and run_id not in used,
                    "candidate reused or mismatched receipt",
                )
                used.add(run_id)
                observation = history.observation(raw)
                row["candidate"] = observation
                # An identical old observation is not required for the candidate.
                row["candidate_met"] = history.matches_expected(code, spec, observation)
                if row["candidate_met"] == base["fresh_expected"]:
                    row["result"] = "unchanged_met" if row["candidate_met"] else "unchanged_not_met"
                else:
                    row["result"] = (
                        "improved_control" if row["candidate_met"] else "regressed_control"
                    )
                row["differing_fields"] = [
                    k for k in base["fresh"] if base["fresh"][k] != observation[k]
                ]
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                row["result"] = "invalid_or_incompatible_receipt"
                row["reason"] = type(exc).__name__
        rows.append(row)
    history.save(out / "comparison.json", rows)
    return dict(Counter(row["result"] for row in rows))


def run(archive, before, adapter, out, pg_bin, candidate):
    os.umask(0o077)
    require(sys.version_info[:2] == (3, 14), "use the lock-matched Python3.14")
    ident = identity(candidate)
    # Hash and copy this explicit test-only adapter, outside the product tree.
    adapter = adapter.resolve(strict=True)
    require(
        not any((d / ".git").exists() for d in adapter.parents),
        "the historical adapter is a private test-only artifact",
    )
    require(adapter.name.endswith(".py"), "private pytest plugin required")
    out = private_new(out)
    summary = {
        "schema": "m2-known-1",
        "baseline": history.BASE,
        "baseline_tool": TOOL_BASE,
        "candidate": ident,
        "archive_sha256": history.ZIP_SHA,
        "method_sha256": history.METHODS,
        "adapter_sha256": sha(adapter),
        "mode": "known offline protocol controls; not model/author quality",
        "real_quality": None,
        "assigned": 50,
        "process_exit": None,
        "temporary_db_stopped": None,
        "result": None,
    }
    specs, base_rows, used = {}, {}, set()
    try:
        for directory in ("historical", "fresh", "new_protocol"):
            (out / directory).mkdir()
        with tempfile.TemporaryDirectory(prefix="snow-m2-known-", dir="/tmp") as temp:
            tmp = Path(temp)
            source, cases, stage, isolated_home = (
                tmp / x for x in ("source", "cases", "pg", "home")
            )
            for directory in (source, cases, stage, isolated_home):
                directory.mkdir()
            specs = history.history(archive.resolve(strict=True), out / "historical", cases)
            _, base_rows, used = checked_baseline(before.resolve(strict=True), specs)
            summary["baseline_summary_sha256"] = sha(before / "summary.json")
            summary["baseline_rows_sha256"] = sha(before / "rows.json")
            blob = subprocess.check_output(
                ["git", "-C", ROOT, "archive", candidate, "backend", "ops"]
            )
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as tar:
                tar.extractall(source, filter="data")
            plugin = cases / "m2_private_adapter.py"
            shutil.copyfile(adapter, plugin)
            require(sha(plugin) == summary["adapter_sha256"], "adapter copy differs")
            shutil.copyfile(plugin, out / "adapter.py")
            names = [str(cases / name) for name in history.METHODS]
            env = {
                "HOME": str(isolated_home),
                "PATH": os.pathsep.join(
                    (str(pg_bin), str(Path(sys.executable).parent), "/usr/bin", "/bin")
                ),
                "LC_ALL": "C",
                "TZ": "UTC",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONNOUSERSITE": "1",
                "SNOW_TEST_PARENT": str(stage),
                "RECORDS": str(out / "fresh"),
                "M2_ADAPTER_RECORDS": str(out / "new_protocol"),
                "PYTHONPATH": os.pathsep.join(
                    map(str, (source / "backend", source / "backend/tests/editorial", cases))
                ),
                "PYTEST_ADDOPTS": " ".join(
                    (
                        "-c " + str(source / "backend/pyproject.toml"),
                        "-p pytest_asyncio.plugin",
                        "-p m2_private_adapter",
                        "-p no:cacheprovider",
                        "--basetemp=" + str(tmp / "pytest"),
                        *names,
                    )
                ),
            }
            version = subprocess.check_output(
                [pg_bin / "postgres", "--version"], env=env, text=True
            )
            require(" 16." in version, "PostgreSQL 16 required")
            summary["postgres"] = version.strip()
            with (out / "pytest.log").open("wb") as log:
                completed = subprocess.run(
                    ["bash", source / "ops/ci.sh", "backend"],
                    cwd=source,
                    check=False,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            summary["process_exit"] = completed.returncode
            clusters = list(stage.glob("*/data/PG_VERSION"))
            stopped = []
            for file in clusters:
                data = file.parent
                rc = subprocess.run(
                    [pg_bin / "pg_ctl", "-D", data, "status"],
                    check=False,
                    env=env,
                    capture_output=True,
                ).returncode
                stopped.append(rc == 3 and not (data / "postmaster.pid").exists())
                if not stopped[-1]:
                    # This is only the freshly initialized private cluster.
                    subprocess.run(
                        [pg_bin / "pg_ctl", "-D", data, "-w", "-m", "fast", "stop"],
                        env=env,
                        check=True,
                        capture_output=True,
                    )
            summary["temporary_db_stopped"] = bool(stopped) and all(stopped)
        require(identity(candidate) == ident, "candidate changed during capture")
    finally:
        if specs and base_rows:
            summary["result"] = comparison(out, specs, base_rows, used)
        summary["artifacts"] = {
            path.relative_to(out).as_posix(): sha(path)
            for path in out.rglob("*")
            if path.is_file() and not path.is_symlink()
        }
        history.save(out / "summary.json", summary)
    print(
        json.dumps(
            {
                k: summary[k]
                for k in (
                    "assigned",
                    "process_exit",
                    "temporary_db_stopped",
                    "result",
                    "real_quality",
                )
            },
            ensure_ascii=False,
        )
    )
    return int(
        summary["process_exit"] != 0
        or summary["temporary_db_stopped"] is not True
        or not summary["result"]
        or summary["result"].get("unmeasured", 0) > 0
        or summary["result"].get("invalid_or_incompatible_receipt", 0) > 0
    )


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    for option in ("archive", "before", "adapter", "out", "pg-bin"):
        args.add_argument("--" + option, type=Path, required=True)
    args.add_argument("--candidate", required=True)
    a = args.parse_args()
    sys.exit(run(a.archive, a.before, a.adapter, a.out, a.pg_bin, a.candidate))
