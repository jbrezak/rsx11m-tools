#!/bin/sh
# build.sh - the rsx11m-rt run-time tier (handoff section 5): a lib crate
# (putline + the G$WTQ and G$XIT externs + the #[panic_handler]) compiled
# against the target core subset, exactly like rust/core/build.sh's two
# placeholder crates:
#
#   librsx11m_rt.rmeta - host-side type-checking metadata; consumers pass
#                        --extern rsx11m_rt=<this rmeta>.
#   rsx11m_rt.c        - the exported C (the handler + putline bodies,
#                        which the consumer's panic branches and output
#                        calls reach); the consumer sets
#                        RUSTC_CSOURCES_DIR so the export lands where it
#                        can compile it beside the core C (the proven
#                        ABICORE.OBJ pattern).  Without the variable the
#                        C lands in <outdir>/csources/.
#
# Plain stable #![no_std] - no RUSTC_BOOTSTRAP (unlike core/build.sh,
# which builds #![no_core] crates with unstable attributes).  The core
# subset arrives as --extern metadata like every downstream crate's;
# RSX_CORE_DIR points at a prebuilt pair, else this script builds one
# into <outdir>/core (each probe build.sh does the same for itself).
#
# Usage: rsx11m-rt/build.sh [outdir]   (default: rust/rsx11m-rt/build)
set -e
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-$here/build}
mkdir -p "$out"

RUSTC_RSX=${RUSTC_RSX:-rustup run rustic rustc}
target="$here/../target.json"

# --- core subset (reused when the caller points RSX_CORE_DIR at one) ---
core=${RSX_CORE_DIR:-$out/core}
if [ ! -f "$core/libcore.rmeta" ] || [ ! -f "$core/libcompiler_builtins.rmeta" ]; then
    sh "$here/../core/build.sh" "$core"
fi

$RUSTC_RSX \
    --target "$target" \
    --crate-name rsx11m_rt \
    --crate-type lib \
    --extern core="$core/libcore.rmeta" \
    --extern compiler_builtins="$core/libcompiler_builtins.rmeta" \
    --out-dir "$out" \
    -Cpanic=abort \
    -Coverflow-checks=off \
    --edition 2021 \
    "$here/src/lib.rs"

test -f "$out/librsx11m_rt.rmeta"
echo "rsx11m-rt/build.sh: built $out/librsx11m_rt.rmeta"