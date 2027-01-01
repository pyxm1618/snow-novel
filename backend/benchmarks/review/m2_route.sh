#!/usr/bin/env bash
# Use a fresh, local isolated cluster; candidate-specific replacement replies.
set -euo pipefail
umask 077
[[ $# -eq 2 ]] || { echo "usage: m2_route.sh NEW_PRIVATE_DIRECTORY normal|hold-fact|hold-grade" >&2; exit 2; }
case "$2" in normal|hold-fact|hold-grade) ;; *) exit 2 ;; esac
root=$(cd "$(dirname "$0")/../../.." && pwd -P)
out=$(python - "$root" "$1" <<'PY'
from pathlib import Path
import os, sys
root, raw = map(Path, sys.argv[1:])
assert not os.path.lexists(raw)
out = raw.parent.resolve(strict=True) / raw.name
assert not any((p / ".git").exists() for p in (out, *out.parents))
out.mkdir(mode=0o700)
print(out)
PY
)
unset SNOW_M1_OMIT_INSPECTIONS SNOW_M1_BROWSER_FAULT SNOW_M1_INTERACTION_CONTROL SNOW_M1_CHECK_CONTROL
mods=${SNOW_M1_WEB_MODULES:-$root/web/node_modules}
export SNOW_M1_WEB_MODULES=$(cd "$mods" && pwd -P)
export SNOW_M1_ROUTE_OUT="$out" SNOW_M2_ROUTE_CONTROL="$2" COOKIE_SECURE=false PYTHONDONTWRITEBYTECODE=1
export SNOW_TEST_PARENT=$(mktemp -d /tmp/snow-m2-route.XXXXXXXX)
cleanup() {
  local status="$?"
  python - "$SNOW_TEST_PARENT" "$out" <<'PY'
import json, pathlib, shutil, subprocess, sys
parent, out = map(pathlib.Path, sys.argv[1:])
assert parent.parent == pathlib.Path('/tmp') and parent.name.startswith('snow-m2-route.')
clusters = sorted(parent.glob('*/data/PG_VERSION'))
checks = [
    subprocess.run(["pg_ctl", "-D", p.parent, "status"], capture_output=True, check=False).returncode == 3
    and not (p.parent / "postmaster.pid").exists()
    for p in clusters
]
(out / "pg-shutdown.json").write_text(json.dumps({"clusters": len(checks), "stopped": bool(checks) and all(checks)}))
if not checks or not all(checks):
    raise SystemExit("PG is not confirmed stopped; preserve for inspection")
shutil.rmtree(parent)  # only this wrapper's unique disposable cluster + temporary test copy
PY
  exit "$status"
}
trap cleanup EXIT
export PYTEST_ADDOPTS="-p no:cacheprovider --basetemp=$SNOW_TEST_PARENT/test benchmarks/review/m2_route_test.py"
cd "$root"
bash ops/ci.sh backend
