#!/bin/sh
# build.sh - the rsx11m-tty safe terminal/clock service tier (handoff
# section 5's `rsx11m` service shape): a lib crate over the rsx11m-sys
# raw tier, compiled against the target core subset.  Same shape as
# rsx11m-rt/build.sh, plus the raw-tier dependency:
#
#   librsx11m_tty.rmeta - host-side type-checking metadata; consumers
#                         pass --extern rsx11m_tty=<this rmeta>.
#   rsx11m_tty.c        - the exported C (the service bodies + the
#                         poff monomorphisations they instantiate); the
#                         consumer sets RUSTC_CSOURCES_DIR so the export
#                         lands where it can compile it beside the core
#                         C.  Without the variable the C lands in
#                         <outdir>/csources/.
#
# Plain stable #![no_std] - no RUSTC_BOOTSTRAP.  The core subset and the
# raw tier arrive as --extern metadata; RSX_CORE_DIR / RSX_SYS_DIR point
# at prebuilt pairs, else this script builds them (core into
# <outdir>/core, rsx11m-sys into <outdir>/sys) - the same reuse-each-
# probe-does-for-itself pattern rsx11m-rt/build.sh carries for core.
#
# Usage: rsx11m-tty/build.sh [outdir]   (default: rust/rsx11m-tty/build)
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

# --- rsx11m-sys raw tier (reused when RSX_SYS_DIR points at one) ---
sys=${RSX_SYS_DIR:-$out/sys}
if [ ! -f "$sys/librsx11m_sys.rmeta" ]; then
    RSX_CORE_DIR="$core" sh "$here/../rsx11m-sys/build.sh" "$sys"
fi

# -Ldependency for the core dir: rsx11m-sys is a dependency here, and a
# dependency's own deps (sys's core) resolve through the search paths,
# not --extern (rustc_metadata locator.rs; the cguprobe -Ldependency
# precedent).  The core dir is the one shared by every tier.
$RUSTC_RSX \
    --target "$target" \
    --crate-name rsx11m_tty \
    --crate-type lib \
    --extern core="$core/libcore.rmeta" \
    --extern compiler_builtins="$core/libcompiler_builtins.rmeta" \
    --extern rsx11m_sys="$sys/librsx11m_sys.rmeta" \
    -Ldependency="$core" \
    --out-dir "$out" \
    -Cpanic=abort \
    -Coverflow-checks=off \
    --edition 2021 \
    "$here/src/lib.rs"

test -f "$out/librsx11m_tty.rmeta"
echo "rsx11m-tty/build.sh: built $out/librsx11m_tty.rmeta"