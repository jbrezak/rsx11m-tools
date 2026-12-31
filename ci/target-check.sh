#!/bin/sh
# target-check.sh OUT [ROOT]: run the sample tasks that test-release.sh built (OUT/HELLO.TSK, OUT/HELLC.TSK) on the real target.
# Run it where the target is reachable and its credentials are (ROOT/target.env: TARGET_HOST, TARGET_USER, TARGET_PASSWORD), never in
# the container or in a public workflow.  ROOT defaults to $RSX_ROOT.
set -eu
out=$(cd "$1" && pwd); root=${2:-${RSX_ROOT:-$HOME/Source/build-root}}
here=$(cd "$(dirname "$0")" && pwd)
tree=$(mktemp -d); res=$(mktemp -d)
trap 'rm -rf "$tree" "$res"' EXIT
mkdir -p "$tree/ghsampl"
cp "$out/HELLO.TSK" "$tree/ghsampl/hello.tsk"
cp "$out/HELLC.TSK" "$tree/ghsampl/hellc.tsk"
python3 "$here/../tools/rsxtest.py" --model "$here/sample/rsx11m.build.json" --root "$here/sample" --env-file "$root/target.env" \
    --tree "$tree" --results "$res" 'ghsample.*'
