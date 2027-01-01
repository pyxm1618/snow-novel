"""Version-specific replay for the pre-existing anonymous single-chapter intake.

The original M1 verifier remains unchanged. Real requests, browser D and any
applicable expanded-source C are separate evidence. This utility never sends a
model request or reports acceptance of actual author quality.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from benchmarks.exercise import require
from benchmarks.review import blind
from benchmarks.review.m2_known import TOOL_BASE

ROOT = Path(__file__).resolve().parents[3]


def git(path, *args):
    return subprocess.check_output(
        ["git", "-C", path, *args], text=True, stderr=subprocess.PIPE
    ).strip()


def builds(plan, baseline, candidate):
    base, cand = (Path(p).resolve(strict=True) for p in (baseline, candidate))
    require(
        base != cand and plan.current == TOOL_BASE and plan.current != plan.candidate,
        "Need reviewed baseline and distinct candidate",
    )
    for folder, expected in ((base, plan.current), (cand, plan.candidate)):
        require(
            git(folder, "rev-parse", "--show-toplevel") == str(folder)
            and git(folder, "rev-parse", "HEAD") == expected
            and not git(folder, "status", "--porcelain", "-uall"),
            "Both actual checkouts must be clean and match the frozen builds",
        )
    subprocess.run(
        ["git", "-C", cand, "merge-base", "--is-ancestor", TOOL_BASE, plan.candidate],
        check=True,
        capture_output=True,
    )
    return {"current": base, "candidate": cand}


# This small static program runs inside each exact product checkout. Its own
# version of blind.independent reconstructs that build's original requests,
# validates actual receipts and replays its own full product pipeline.
CHILD = r"""
import json, sys
from benchmarks.review import blind
x = json.load(sys.stdin)
try:
    plan = blind.Plan.model_validate(x["plan"])
    used = set(x["used"])
    if x["arm"] == "candidate":
        from benchmarks.review.m2_evidence import independent
    else:
        independent = blind.independent
    text, usage = independent(plan, x["capture"], x["arm"], x["ticket"], used)
    json.dump({"text": text, "usage": usage, "used": sorted(used)}, sys.stdout)
except (RuntimeError, ValueError, TypeError, KeyError, IndexError, ArithmeticError) as err:
    # No private content, provider payload, path or exception arguments in stdout.
    json.dump({"error": type(err).__name__}, sys.stdout)
"""


def dispatch(plan, capture, arm, ticket, used, folders, direct):
    if arm == "direct":
        return direct(plan, capture, arm, ticket, used)
    folder = folders[arm]
    expected = getattr(plan, arm)
    require(capture.get("build") == expected, "Capture build differs from assignment")
    env = {
        k: os.environ[k]
        for k in ("HOME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR")
        if k in os.environ
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    data = {
        "plan": plan.model_dump(),
        "capture": capture,
        "arm": arm,
        "ticket": ticket,
        "used": sorted(used),
    }
    process = subprocess.run(
        [sys.executable, "-c", CHILD],
        cwd=folder / "backend",
        env=env,
        input=json.dumps(data, ensure_ascii=False),
        capture_output=True,
        text=True,
        check=False,
    )
    require(process.returncode == 0, "Version-specific replay process failed")
    result = json.loads(process.stdout)
    require(
        "error" not in result and set(result) == {"text", "usage", "used"},
        "Version-specific product replay rejected",
    )
    updated = set(result["used"])
    require(used <= updated and len(updated) > len(used), "Replay omitted receipt identity ledger")
    used.update(updated)
    require(
        git(folder, "rev-parse", "HEAD") == expected
        and not git(folder, "status", "--porcelain", "-uall"),
        "Replay checkout drifted",
    )
    return result["text"], result["usage"]


def execute(stage, folder, baseline, candidate, seals):
    os.umask(0o077)
    require(sys.version_info[:2] == (3, 14), "Use the lock-matched Python3.14")
    folder = folder.resolve(strict=True)
    require(
        not any((p / ".git").exists() for p in (folder, *folder.parents)),
        "Private blind data must not enter a Git checkout",
    )
    plan = blind.Plan.model_validate(blind.read(folder / "plan.json"))
    folders = builds(plan, baseline, candidate)
    require(
        folders["candidate"] == ROOT,
        "Invoke from the exact candidate checkout so the evaluated protocol is unambiguous",
    )
    stages = {
        "freeze": (blind.freeze, 0),
        "anonymize": (blind.anonymize, 1),
        "firsts": (blind.firsts, 1),
        "tally": (blind.tally, 2),
    }
    action, n = stages[stage]
    require(len(seals) == n, "Wrong number of seals")
    original = blind.independent

    def verify(plan, capture, arm, ticket, used):
        return dispatch(plan, capture, arm, ticket, used, folders, original)

    blind.independent = verify
    try:
        result = action(folder, *seals)
    finally:
        blind.independent = original
    builds(plan, baseline, candidate)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["freeze", "anonymize", "firsts", "tally"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("seals", nargs="*")
    parser.add_argument("--baseline-checkout", type=Path, required=True)
    parser.add_argument("--candidate-checkout", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        print(
            execute(
                args.stage, args.folder, args.baseline_checkout, args.candidate_checkout, args.seals
            )
        )
    except (
        RuntimeError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        parser.exit(2, "Comparison intake rejected (" + type(exc).__name__ + ")\n")
