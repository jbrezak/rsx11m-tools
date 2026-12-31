#!/bin/sh
# build.sh - the rsx11m-sys raw service tier (handoff section 5): a lib
# crate (the SYSLIB adapter externs + the QIO/EFN codes + the poff
# helper) compiled against the target core subset, exactly like
# rsx11m-rt/build.sh:
#
#   librsx11m_sys.rmeta - host-side type-checking metadata; consumers
#                         (rsx11m-tty, and any app over the raw tier)
#                         pass --extern rsx11m_sys=<this rmeta>.
#   rsx11m_sys.c        - the exported C (the adapter thunks the
#                         service tier calls through); the consumer sets
#                         RUSTC_CSOURCES_DIR so the export lands where it
#                         can compile it beside the core C (the proven
#                         ABICORE.OBJ pattern).  Without the variable the
#                         C lands in <outdir>/csources/.
#
# Plain stable #![no_std] - no RUSTC_BOOTSTRAP.  The core subset arrives
# as --extern metadata like every downstream crate's; RSX_CORE_DIR
# points at a prebuilt pair, else this script builds one into
# <outdir>/core (each probe build.sh does the same for itself).
#
# Usage: rsx11m-sys/build.sh [outdir]   (default: rust/rsx11m-sys/build)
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
    --crate-name rsx11m_sys \
    --crate-type lib \
    --extern core="$core/libcore.rmeta" \
    --extern compiler_builtins="$core/libcompiler_builtins.rmeta" \
    --out-dir "$out" \
    -Cpanic=abort \
    -Coverflow-checks=off \
    --edition 2021 \
    "$here/src/lib.rs"

test -f "$out/librsx11m_sys.rmeta"
echo "rsx11m-sys/build.sh: built $out/librsx11m_sys.rmeta"