#!/bin/sh
# build.sh - the R4 probe (handoff R4): raw bindings and a safe
# minimal RSX API - clock (GETTIM), terminal (ASNLUN/attach/QIO
# read-write/MARK/CANMT/WFLORS/READEF/WAITFR/detach, the ttio service
# set minus the ReGIS mode query), read cancellation, and the mixed
# C/Rust boundary - built into RSX task images (R4PB.TSK flat and
# R4PBI.TSK split I/D) that run on The target and print the clock, the
# terminal evidence lines and one status line to TI:.
#
# Differences from the R2 cprobe pipeline:
#   -Coverflow-checks stays off (the R2 profile): no checked
#   arithmetic here.  But the R4 core subset additions (the
#   panic_bounds_check / panic_misaligned_pointer_dereference /
#   panic_null_pointer_dereference lang items) change the shape:
#   with a downstream #[panic_handler], rustc's CheckAlignment MIR
#   pass instruments every raw dereference with a call to the
#   misalignment lang item, whose loop{} body is codegen'd into the
#   core's exported C - so, as at R3, the core C joins the task
#   (R4CORE.OBJ).
#   The probe crate carries two layers (handoff section 5 inside one
#   crate): the raw rsx11m-sys-shape extern block (#[link_name] on
#   the G$ adapter names, the rust/hello R1 pattern) and the safe
#   rsx11m-shape terminal/clock API.  The C harness (r4main.c) drives
#   the raw sequence check by check and runs the safe-layer
#   self-test.
#
# Stages:
#   1. target core subset (../core/build.sh, with its C exported
#      for the panic lang-item bodies) -> libcore.rmeta +
#      libcompiler_builtins.rmeta + core_*.c; then the probe
#      (#![no_std], --crate-type lib, functions exported for the C
#      caller) -> csources/*.c
#   2. SYSLIB adapters + freestanding C library -> gcc.olb
#      (tests/gcc recipe)
#   3. generated C + core C + r4main.c -> rsxcc (xgcc -mdec-asm) ->
#      macro11 -> .OBJs
#   4. link11: START.OBJ + R4PB.OBJ + R4CORE.OBJ + R4MAIN.OBJ +
#      GCC.OLB + SYSLIB -> R4PB.TSK, then the same objects as an ID
#      task (link11 --id) -> R4PBI.TSK
#
# Needs: RSXCC_GCC (dir with xgcc; defaults to $RSX_ROOT/tools/gcc-pdp11/obj/gcc),
# RSX_ROOT (default $HOME/Source/build-root), and the Rustic toolchain
# (rustup-linked `rustic`; override with RUSTC_RSX).
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=${RSX_ROOT:-$HOME/Source/build-root}
tools=$root/tools/rsx11m-tools/tools
bin=$root/tools/bin
lib=$tools/rsxlib
out=${1:-$here/build}
mkdir -p "$out"

# --- Stage 1a: target core subset (+ its C export) ---
# RUSTC_CSOURCES_DIR is inherited by core/build.sh's rustc
# invocations: the core's C (preamble + the pointer-panic lang-item
# bodies the probe's instrumented dereferences call) lands in
# core_cs/.
mkdir -p "$out/core_cs"
RUSTC_CSOURCES_DIR="$out/core_cs" sh "$here/../core/build.sh" "$out/core"

# --- Stage 1b: Rust -> C export ---
# A genuine #![no_std] crate: no feature gates, no RUSTC_BOOTSTRAP - the
# core subset arrives as --extern metadata and the code is exported as C.
# --crate-type lib: the probe exports functions; there is no main (the
# C caller r4main.c provides the task entry).
RUSTC_RSX=${RUSTC_RSX:-rustup run rustic rustc}
export RUSTC_CSOURCES_DIR="$out/csources"
rm -rf "$RUSTC_CSOURCES_DIR"
mkdir -p "$RUSTC_CSOURCES_DIR"
# -D unnecessary-transmutes: word-order contract enforcement (handoff
# 3.1; R4 findings in rust/README.md).  Re-validated 2026-12-29 under
# the real builtin name - the underscore-singular form this build used
# to carry was inert (E0602; the flag never fired).  The lint fires on
# the representation-observing class the contract rejects
# (scalar<->byte-array, uNN<->iNN, char<->u32, float bit patterns;
# positive control: transmute::<[u8; 4], u32> denied, rc=1) and not on
# the proven structural patterns (pointer<->integer, fat-pointer
# decomposition have no lint arm; negative control compiles clean).
$RUSTC_RSX \
    --target "$here/../target.json" \
    --extern core="$out/core/libcore.rmeta" \
    --extern compiler_builtins="$out/core/libcompiler_builtins.rmeta" \
    --crate-type lib \
    --out-dir "$out" \
    -Cpanic=abort \
    --edition 2021 \
    -D unnecessary-transmutes \
    "$here/src/rustprobe.rs"
stage1_nc=$(ls "$RUSTC_CSOURCES_DIR"/*.c 2>/dev/null | wc -l | tr -d ' ')
if [ "$stage1_nc" -ne 1 ]; then
    echo "build.sh: stage 1 exported $stage1_nc C files (expected 1)." >&2
    exit 1
fi

# --- Stage 2: adapters + C library (same recipe as tests/gcc/build.sh) ---
export MACRO11=$bin/macro11
export RSXCC_GCC=${RSXCC_GCC:-$root/tools/gcc-pdp11/obj/gcc}
cd "$out"
python3 "$tools/mkadapt.py" --out adapt >/dev/null
for f in adapt/G*.mac; do "$bin/macro11" -yus -o "${f%.mac}.obj" "$f"; done
for f in stdio string libgcc; do
    python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
        "$lib/$f.c" -o "$(printf '%s' "l$f" | cut -c1-9).obj"
done
python3 "$bin/lbr.py" create-olb gcc.olb \
    adapt/G*.obj lstdio.obj lstring.obj llibgcc.obj

# --- Stage 3: generated C + C caller -> .OBJs ---
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/csources/*.c -o r4pb.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/core_cs/core_*.c -o r4core.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$here/src/r4main.c" -o r4main.obj

# --- Stage 4: startup + link (flat, then split I/D) ---
"$bin/macro11" -yus -o start.obj "$tools/rsxlib/start.mac"
cp "$here/r4probe.tkb" .
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --tkb r4probe.tkb

# ID task: NAME + "I" (tests/gcc convention: TASK=NAME[:5]I), same
# objects, link11 --id.
sed -e 's/^R4PB\.TSK,R4PB\.MAP=/R4PBI.TSK,R4PBI.MAP=/' \
    -e 's/^TASK=R4PB$/TASK=R4PBI/' r4probe.tkb > r4probe.tki
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --id --tkb r4probe.tki

echo "build.sh: built $out/R4PB.TSK and $out/R4PBI.TSK"