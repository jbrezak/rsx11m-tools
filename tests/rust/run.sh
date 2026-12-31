#!/bin/sh
# tests/rust/run.sh [TARGET[.TEST] ...]: run the Rust PoC gate images on the
# target through rsxtest.  Images: hello (rshlo/rshloi), cprobe (the R1
# eight checks), r3probe (17 checks), r4probe (16 checks), abiprobe (the
# M4 ABI known-answer vectors, 10 checks), cguprobe (the unit-partitioning
# probe, 6 checks), dynprobe (the trait/vtable probe, 6 checks) - each
# flat and split I/D.
# Patterns select tests: run.sh rust.r4pb rust.r4pbi.
#
# The staging tree (tree/rust/) is assembled here from rust/<probe>/build -
# run the probe build.sh scripts first (rust/README "Building").  rsxtest
# then runs with its defaults: root and model from this directory, tree
# <root>/tree, results <root>/test-results.
#
# TARGET_FILES in ROOT/target.env must name a MOUNTED share: the stager
# copies through it, and MountTransport refuses a dead mount rather than
# writing into a plain directory (a dead mount once left the mount point as
# a local directory, the "staged" copies went local, and the target ran a
# stale image).  With the SCRATCH share gone (the host reboot wiped the
# server config), mount the LB share - its root is the whole DU0: volume,
# so <mount>/testme is DU0:[TESTME], the directory the stager's set def
# uses:
#   mount_smbfs //user:pass@192.0.2.193/LB ~/net/target.lb
# (target.example -> 192.0.2.193; URL-quote the password; re-check the
# mount after a host reboot.)
set -eu
patterns="$*"          # saved: the loops below reuse the positional parameters
here=$(cd "$(dirname "$0")" && pwd)
toolsroot=$(cd "$here/../.." && pwd)              # rsx11m-tools
root=${RSX_ROOT:-$HOME/Source/build-root}        # holds target.env
rust=$toolsroot/rust

# every gate image must be built (lowercase names: the share-copy quirk)
missing=
for pair in "hello rshlo rshloi" "cprobe cprobe cprobei" \
            "r3probe r3pb r3pbi" "r4probe r4pb r4pbi" \
            "abiprobe abi abii" "cguprobe cgu cgui" \
            "dynprobe dynp dynpi"; do
    set -- $pair
    probe=$1; shift
    for img in "$@"; do
        [ -f "$rust/$probe/build/$img.tsk" ] ||
            missing="$missing $probe/build/$img.tsk"
    done
done
if [ -n "$missing" ]; then
    echo "run.sh: not built:$missing" >&2
    echo "run.sh: the probe builds first (rust/README 'Building')," >&2
    echo "e.g. sh rust/r4probe/build.sh" >&2
    exit 1
fi

# TARGET_FILES must be a live mount (file:// form); the environment wins
# over target.env, the same precedence rsxtest itself applies
tf=${TARGET_FILES:-$(sed -n 's/^TARGET_FILES=//p' "$root/target.env" 2>/dev/null | head -1)}
case "$tf" in
    file://*)
        mp=${tf#file://}
        if ! python3 -c 'import os,sys; sys.exit(0 if os.path.ismount(sys.argv[1]) else 1)' \
                "$mp" 2>/dev/null; then
            echo "run.sh: TARGET_FILES ($tf) is not a mounted share." >&2
            echo "run.sh: mount it first, e.g. the LB share (DU0: root) at that" >&2
            echo "run.sh: point:  mount_smbfs //user:pass@192.0.2.193/LB $mp" >&2
            exit 1
        fi
        ;;
esac

# assemble the staging tree: a fresh mirror of the build images
tree=$here/tree/rust
rm -rf "$tree"
mkdir -p "$tree"
for pair in "hello rshlo rshloi" "cprobe cprobe cprobei" \
            "r3probe r3pb r3pbi" "r4probe r4pb r4pbi" \
            "abiprobe abi abii" "cguprobe cgu cgui" \
            "dynprobe dynp dynpi"; do
    set -- $pair
    probe=$1; shift
    for img in "$@"; do
        cp "$rust/$probe/build/$img.tsk" "$tree/$img.tsk"
    done
done

# shellcheck disable=SC2086  # patterns are simple globs, word-split on purpose
python3 "$toolsroot/tools/rsxtest.py" --model "$here/rsx11m.build.json" \
    --env-file "$root/target.env" $patterns