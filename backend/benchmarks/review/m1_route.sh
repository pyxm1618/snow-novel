#!/usr/bin/env bash
# The public author route, with a fresh local PG and an in-process offline provider.
set -euo pipefail
umask 077
usage() { echo "usage: m1_route.sh NEW_PRIVATE_OUTPUT_DIR [--omit-inspections | --browser-fault reverse-kind|reverse-judgment|transparent-judgment|reverse-version|reverse-chapter | --check-control pending-verdict|support-only | --interaction-control fail-after-feedback]" >&2; exit 2; }
unset SNOW_M1_OMIT_INSPECTIONS SNOW_M1_BROWSER_FAULT SNOW_M1_INTERACTION_CONTROL SNOW_M1_CHECK_CONTROL
[[ $# -ge 1 ]] || usage
case "$#" in
  1) ;;
  2) [[ "$2" = "--omit-inspections" ]] || usage; export SNOW_M1_OMIT_INSPECTIONS=1 ;;
  3) case "$2:$3" in
       --browser-fault:reverse-kind|--browser-fault:reverse-judgment|--browser-fault:transparent-judgment|--browser-fault:reverse-version|--browser-fault:reverse-chapter) export SNOW_M1_BROWSER_FAULT="$3" ;;
       --check-control:pending-verdict|--check-control:support-only) export SNOW_M1_CHECK_CONTROL="$3" ;;
       --interaction-control:fail-after-feedback) export SNOW_M1_INTERACTION_CONTROL="$3" ;;
       *) usage ;;
     esac ;;
  *) usage ;;
esac
root=$(cd "$(dirname "$0")/../../.." && pwd -P)
out=$(python - "$root" "$1" <<'PY'
from pathlib import Path
import sys
root, dest = map(lambda x: Path(x).resolve(), sys.argv[1:])
if dest.is_relative_to(root) or (dest.exists() and (not dest.is_dir() or any(dest.iterdir()))):
    raise SystemExit("Need a new/empty private evidence directory outside the checkout")
dest.mkdir(mode=0o700, parents=True, exist_ok=True)
print(dest)
PY
)
echo "Isolated author-route evidence: $out"
mods=${SNOW_M1_WEB_MODULES:-$root/web/node_modules}
export SNOW_M1_WEB_MODULES=$(cd "$mods" && pwd -P)
export SNOW_M1_ROUTE_OUT="$out" COOKIE_SECURE=false PYTHONDONTWRITEBYTECODE=1
# ops/ci.sh makes and closes its own socket; clean only this wrapper's newly created cluster.
export SNOW_TEST_PARENT=$(mktemp -d /tmp/snow-m1-route.XXXXXXXX)
cleanup() {
  local rest="$?"
  python - "$SNOW_TEST_PARENT" <<'PY'
import pathlib, shutil, sys
p=pathlib.Path(sys.argv[1])
assert p.parent == pathlib.Path('/tmp') and p.name.startswith('snow-m1-route.')
if any(p.glob('*/data/postmaster.pid')):
    raise SystemExit("PG still active: leave temporary cluster for inspection")
shutil.rmtree(p)
PY
  exit "$rest"
}
trap cleanup EXIT
export PYTEST_ADDOPTS="-p no:cacheprovider --basetemp=$SNOW_TEST_PARENT/test benchmarks/review/m1_route_test.py"
cd "$root"
bash ops/ci.sh backend
