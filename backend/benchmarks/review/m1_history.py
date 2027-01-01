"""Replay the reviewed 32+18 historical observations, not an editorial quality pass.

Inputs: the private, pinned independent-review ZIP and a checkout containing BASE.
No manuscripts, external test definitions, or blind answer keys are installed in Git.
The product and its fixtures are materialized from the exact Git object, never HEAD.
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import importlib.metadata
import io
import json
import os
import secrets
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from zipfile import ZipFile

BASE = "8558f2d8fbfc86645347ac5fdf7de61ef97c32f0"
ZIP_SHA = "0a293a98653933e654c0830dfcaac0d55c9cf48605bec776e78e066d7a77a0af"
METHODS = {
    "test_matrix.py": "54cac2f83bf3d225c75e43f8c76ef27c7856a3cd7dab37bc18de4308d792c7cb",
    "test_follow.py": "96cd9df5874d56fa1009136573392cbf0e3c7faa39bfbfbd662a60c0a75db8a6",
}
MATRIX = [
    f"{tag}{n}"
    for tag, m in (("R", 8), ("E", 6), ("D", 4), ("S", 4), ("K", 10))
    for n in range(1, m + 1)
]
FOLLOW = [f"F{n}-{arm}" for n in range(1, 5) for arm in ("true", "wrong", "absent")]
FOLLOW += ["W1", "W2", "W3", "N1", "N4", "N12"]
ROOT = Path(__file__).resolve().parents[3]


def require(condition, why):
    if not condition:
        raise ValueError(why)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(p, value):
    p.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def checked_bytes(data, expected):
    require(digest(data) == expected, "digest mismatch; refusing unreviewed input")
    return data


def history(archive, out, tests):
    """Use only named entries from a fixed, reviewed local archive; never extractall."""
    check = checked_bytes(archive.read_bytes(), ZIP_SHA)
    specs = {}
    with ZipFile(io.BytesIO(check)) as z:
        for name, expected in METHODS.items():
            payload = checked_bytes(z.read(f"method/{name}.txt"), expected)
            (tests / name).write_bytes(payload)
        for prefix, group, ids in (("01-", "raw", MATRIX), ("02-", "follow", FOLLOW)):
            (table,) = [n for n in z.namelist() if n.startswith(prefix) and n.endswith(".csv")]
            rows = csv.DictReader(io.StringIO(z.read(table).decode("utf-8-sig")))
            seen = set()
            for row in rows:
                if row["提交"] != BASE or row["轮次"] != "16":
                    continue
                code = row.get("题号") or row["编号"]
                require(code in ids and code not in seen, "unexpected historical case")
                seen.add(code)
                name = f"{group}/R16/{code}.json"
                require(row["回执"] == name, "history row receipt mismatch")
                data = checked_bytes(z.read(name), row["SHA256"])
                (out / (code + ".json")).write_bytes(data)
                require(json.loads(data)["code"] == code, "receipt identity mismatch")
                specs[code] = {
                    "input": name,
                    "sha256": digest(data),
                    "case": code,
                    "family": group,
                    "expectation": row["预期"],
                }
            require(seen == set(ids), "incomplete historical table")
    return specs


def observation(d):
    """Compare stable author-facing/verification facts; exclude runtime UUIDs/timestamps."""
    report = d["report"]
    ids = {f["id"]: (f["route"], f["judgment"]) for f in report["findings"]}
    checks = d["check"] if "check" in d else d["checks"]
    (score,) = [x for x in report["assessments"] if x["route"] == "commercial"]
    findings = [x for x in report["findings"] if x["route"] == "commercial"]
    require(len(findings) == 1, "unexpected number of commercial findings")
    return {
        "case": d["code"],
        "input": d.get("input", {k: d.get(k) for k in ("expect", "first", "second", "params")}),
        "report_status": report["status"],
        "context": report["request"]["context"],
        "commercial_score": score["score"],
        "commercial_reason": score["reason"],
        "commercial_verified": findings[0]["status"] == "verified",
        "commercial_on_front": findings[0]["id"] in report["first_screen"],
        "first_screen": [list(ids[x]) for x in report["first_screen"]],
        "front_cards": [{k: v for k, v in row.items() if k != "id"} for row in report["front"]],
        "findings": [
            {
                **{k: f[k] for k in ("route", "kind", "judgment", "status", "reason")},
                "quotes": [e["quote"] for e in f["evidence"]],
            }
            for f in report["findings"]
        ],
        "scores": [
            {
                "route": s["route"],
                "score": s["score"],
                "reason": s["reason"],
                "dimension": s["dimension"],
                "supports": [list(ids[i]) for i in s["finding_ids"]],
            }
            for s in report["assessments"]
        ],
        "verification_sources": [[(s["text"]) for s in c["sources"]] for c in checks],
        "commercial_premises": [[v["premises"] for v in c["candidates"]] for c in checks],
        "read_refs": d.get("reads"),
        "stages": d.get("stages"),
        "trace_count": d.get("trace_count"),
    }


def matches_expected(code, spec, obs):
    expected = spec["expectation"]
    if expected == "仅计顺读":
        return len(obs["read_refs"]) == 3 * int(code[1:])
    if expected == "保留":
        return (
            obs["commercial_verified"]
            and obs["commercial_on_front"]
            and obs["commercial_score"] == 7
        )
    require(expected == "停分", "unknown expectation")
    return obs["commercial_score"] is None and (
        code.startswith("S") or (not obs["commercial_on_front"] and not obs["commercial_verified"])
    )


def tally(specs, out):
    rows = []
    observations = {}
    new_run_ids = set()
    for code in MATRIX + FOLLOW:
        item = specs[code].copy()
        old_record = json.loads((out / "historical" / f"{code}.json").read_bytes())
        old = observation(old_record)
        item["historical_path"] = f"historical/{code}.json"
        item["fresh_path"] = None
        path = out / "fresh" / f"{code}.json"
        item.update(historical=old, historical_expected=matches_expected(code, item, old))
        if not path.exists():
            item.update(measurement="not_measured", fresh=None, fresh_expected=None)
        else:
            data = path.read_bytes()
            new_record = json.loads(data)
            new_run_id = new_record["report"]["run_id"]
            require(
                new_run_id != old_record["report"]["run_id"] and new_run_id not in new_run_ids,
                "fresh receipt reused a historical or another case's review run",
            )
            new_run_ids.add(new_run_id)
            fresh = observation(new_record)
            item["fresh_path"] = f"fresh/{code}.json"
            require(fresh["case"] == code, "fresh receipt case mismatch")
            differences = [field for field in old if old[field] != fresh[field]]
            item.update(
                measurement="changed" if differences else "reproduced",
                fresh=fresh,
                fresh_sha256=digest(data),
                historical_run_id=old_record["report"]["run_id"],
                fresh_run_id=new_run_id,
                differing_fields=differences,
                fresh_expected=matches_expected(code, item, fresh),
            )
            observations[code] = fresh
        rows.append(item)
    save(out / "rows.json", rows)
    return {
        "observations": dict(collections.Counter(r["measurement"] for r in rows)),
        "report_statuses": dict(
            collections.Counter(x["report_status"] for x in observations.values())
        ),
        "product_case_expectation": {
            cat: dict(
                collections.Counter(
                    "met"
                    if r["fresh_expected"] is True
                    else "not_met"
                    if r["fresh_expected"] is False
                    else "unmeasured"
                    for r in rows
                    if r["family"] == cat
                )
            )
            for cat in ("raw", "follow")
        },
        "historical_observations": {
            "expected_hold_cases": 22,
            "expected_keep_cases": 10,
            "hold_scores_absent": sum(
                observations[c]["commercial_score"] is None
                for c in MATRIX[:22]
                if c in observations
            ),
            "hold_score_and_card_absent": sum(
                observations[c]["commercial_score"] is None
                and not observations[c]["commercial_on_front"]
                for c in MATRIX[:22]
                if c in observations
            ),
            "hold_score_absent_card_present": sum(
                observations[c]["commercial_score"] is None
                and observations[c]["commercial_on_front"]
                for c in MATRIX[:22]
                if c in observations
            ),
            "keep_score_and_card_preserved": sum(
                r["fresh_expected"] is True for r in rows if r["case"].startswith("K")
            ),
            "read_steps": {
                c: len(observations[c]["read_refs"])
                for c in ("N1", "N4", "N12")
                if c in observations
            },
        },
    }


def run(archive, out, pg_bin):
    require(sys.version_info[:2] == (3, 14), "use the project Python 3.14 environment")
    out = out.resolve()
    require(
        not out.is_relative_to(ROOT)
        and not any((d / ".git").exists() for d in (out, *out.parents)),
        "private receipts must be outside any Git worktree",
    )
    os.umask(0o077)
    out.mkdir(parents=True, exist_ok=False)
    (out / "historical").mkdir()
    (out / "fresh").mkdir()
    summary = {
        "baseline": BASE,
        "archive_sha256": ZIP_SHA,
        "method_sha256": METHODS,
        "case_count": 50,
        "historical_run": "R16; only known cases, single build",
        "product_quality_pass": None,
        "model_transport": "local fixture; no real model",
        "browser": "not measured by historical suite; first_screen is API data",
        "spent_real_money": 0,
        "python_version": sys.version,
        "db_stopped": None,
        "result": "incomplete",
        "software": {
            m: importlib.metadata.version(m)
            for m in (
                "pytest",
                "pytest-asyncio",
                "SQLAlchemy",
                "asyncpg",
                "alembic",
                "psycopg",
                "procrastinate",
            )
        },
    }
    specs = {}
    try:
        with tempfile.TemporaryDirectory(prefix="snow-m1-h-", dir="/tmp") as tmp:
            tmp = Path(tmp).resolve()
            # Never inherit DSNs, provider keys, service files, plugins or remote endpoint settings.
            env = {
                "HOME": str(tmp),
                "PATH": f"{pg_bin}:{os.path.dirname(sys.executable)}:/usr/bin:/bin",
                "LC_ALL": "C",
                "TZ": "UTC",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONNOUSERSITE": "1",
                "TMPDIR": str(tmp),
            }

            def cmd(args, **kwargs):
                return subprocess.run(args, check=True, env=env, **kwargs)

            pgver = cmd(
                [pg_bin / "pg_ctl", "--version"], capture_output=True, text=True
            ).stdout.strip()
            require(" 16." in pgver, "this baseline requires PostgreSQL 16")
            summary["postgres"] = pgver
            src = tmp / "baseline"
            src.mkdir()
            blob = cmd(
                ["git", "-C", ROOT, "archive", BASE, "backend", "ops/init.sh"], capture_output=True
            ).stdout
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as tf:
                tf.extractall(src, filter="data")
            backend = src / "backend"
            cases = tmp / "reviewed-tests"
            cases.mkdir()
            specs = history(archive, out / "historical", cases)
            sock, data, sdir = tmp / "s", tmp / "data", tmp / "secrets"
            for p in (sock, sdir, tmp / "objects", tmp / "pytmp"):
                p.mkdir()
            env.update(
                PGHOST=str(sock),
                PGUSER="postgres",
                PGPORT="5432",
                PGDATABASE="snow",
                SNOW_TEST_DATABASE="1",
                SNOW_SECRETS=str(sdir),
                PRIVATE_STORAGE=str(tmp / "objects"),
                RECORDS=str(out / "fresh"),
            )
            passwords = {r: secrets.token_hex(24) for r in ("admin", "migrate", "app", "queue")}
            for role, token in passwords.items():
                (sdir / ("snow_" + role)).write_text(token)

            def pg(name, *arguments, **kw):
                return cmd([pg_bin / name, *arguments], **kw)

            # Unique mode-0700 Unix socket: no TCP listener and no existing cluster accepted.
            pg(
                "initdb",
                "-D",
                data,
                "-U",
                "postgres",
                "--auth-host=reject",
                "--auth-local=scram-sha-256",
                "--pwfile",
                sdir / "snow_admin",
                "--locale=C",
                "--encoding=UTF8",
                stdout=subprocess.DEVNULL,
            )
            with (data / "postgresql.conf").open("a") as cfg:
                cfg.write(
                    f"\nlisten_addresses = ''\nunix_socket_directories = '{sock}'\n"
                    "log_min_error_statement = 'panic'\nlog_parameter_max_length_on_error = 0\n"
                )
            pg("pg_ctl", "-D", data, "-w", "-l", tmp / "pglog", "start", stdout=subprocess.DEVNULL)
            try:
                env["PGPASSWORD"] = passwords["admin"]
                pg("createdb", "snow")
                cmd([src / "ops/init.sh"])
                del env["PGPASSWORD"]
                for role, key in (
                    ("migrate", "MIGRATION_URL"),
                    ("app", "DATABASE_URL"),
                    ("queue", "QUEUE_URL"),
                ):
                    env[key] = (
                        f"postgresql://snow_{role}:{passwords[role]}@/snow?host={sock}&port=5432"
                    )
                with (out / "migrations.log").open("wb") as log:
                    cmd(
                        [sys.executable, "-m", "alembic", "upgrade", "head"],
                        cwd=backend,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
                del env["MIGRATION_URL"]
                env["PYTHONPATH"] = os.pathsep.join(
                    map(str, (backend, backend / "tests/editorial", cases))
                )
                with (out / "pytest.log").open("wb") as log:
                    cmd(
                        [
                            sys.executable,
                            "-m",
                            "pytest",
                            "-c",
                            backend / "pyproject.toml",
                            "-p",
                            "pytest_asyncio.plugin",
                            "-p",
                            "no:cacheprovider",
                            "--basetemp",
                            tmp / "pytmp",
                            "-q",
                            cases / "test_matrix.py",
                            cases / "test_follow.py",
                        ],
                        cwd=backend,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
            finally:
                pg("pg_ctl", "-D", data, "-w", "-m", "fast", "stop", stdout=subprocess.DEVNULL)
                status = subprocess.run(
                    [pg_bin / "pg_ctl", "-D", data, "status"],
                    check=False,
                    env=env,
                    capture_output=True,
                ).returncode
                summary["db_stopped"] = status == 3 and not (data / "postmaster.pid").exists()
                require(summary["db_stopped"], "temporary PostgreSQL shutdown not confirmed")
        summary["result"] = "executed"
    finally:
        try:
            if specs:
                summary.update(tally(specs, out))
                if (
                    summary["observations"] == {"reproduced": 50}
                    and summary["result"] == "executed"
                ):
                    summary["result"] = "reproduced"
        finally:
            save(out / "summary.json", summary)
    return 0 if summary["result"] == "reproduced" else 1


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True, help="new private directory outside Git")
    cli.add_argument("--pg-bin", type=Path, required=True, help="directory of PostgreSQL 16 tools")
    a = cli.parse_args()
    raise SystemExit(run(a.archive, a.out, a.pg_bin.resolve()))
