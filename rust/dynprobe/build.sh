#!/bin/sh
# build.sh - the trait/vtable probe (dynprobe): the first crate to emit
# a vtable.  Images DYNP.TSK (flat) and DYNPI.TSK (split I/D) run on
# The target and print the six known-answer checks (rust/dynprobe findings
# in rust/README.md).
#
# The pipeline is the cguprobe's with two changes: the crate leg runs
# through tools/rsxrustc.py WITHOUT -Ccodegen-units (R7a qualifies the
# vtable + fat-pointer machinery, not CGU partitioning - that was
# cguprobe; the default single-CGU shape keeps the vtable struct and
# its dispatch in one unit, the cleanest qualification), and the image
# links ONE Rust-side unit object (the driver's DYNPROBE.OBJ) plus the
# core C and the rsx11m-rt C.
#
# Stages:
#   1a. target core subset (+ its C export) -> $out/core + $out/core_cs
#   1b. rsx11m-rt against that core (+ its C export)
#       -> $out/rt + $out/rt_cs
#   1c. the probe via the driver: --extern rsx11m_rt (the bridge),
#       -Ldependency for the core dir -> DYNPROBE.OBJ + rsxrustc.json
#   2.  SYSLIB adapters + freestanding C library -> gcc.olb
#   3.  core C -> DYNPCORE.OBJ, rt C -> DYNPRT.OBJ (rsxcc)
#   4.  link11: START.OBJ + DYNPROBE.OBJ + DYNPCORE.OBJ + DYNPRT.OBJ +
#       GCC.OLB + SYSLIB -> DYNP.TSK, then --id -> DYNPI.TSK
#
# The TKB is static and expects the single-CGU shape; stage 1c verifies
# the manifest against it (a different unit count is a
# toolchain-behavior change, not a silent relink).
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
mkdir -p "$out/core_cs"
RUSTC_CSOURCES_DIR="$out/core_cs" sh "$here/../core/build.sh" "$out/core"

# --- Stage 1b: the rsx11m-rt tier (same core, its own C export) ---
mkdir -p "$out/rt_cs"
RSX_CORE_DIR="$out/core" RUSTC_CSOURCES_DIR="$out/rt_cs" \
    sh "$here/../rsx11m-rt/build.sh" "$out/rt"

# --- Stage 1c: the probe via the driver ---
export MACRO11=$bin/macro11
export RSXCC_GCC=${RSXCC_GCC:-$root/tools/gcc-pdp11/obj/gcc}
python3 "$tools/rsxrustc.py" "$here/Cargo.toml" \
    --emit-obj "$out" --core-dir "$out/core" --emit-c \
    --rustflag=--extern=rsx11m_rt="$out/rt/librsx11m_rt.rmeta" \
    --rustflag=-Ldependency="$out/core"

# the partition must match the TKB's expected shape (the single-CGU run:
# one unit object).  A different count means the toolchain's
# partitioning changed - a finding to record, not a silent relink.
want=$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["units"]))' "$out/rsxrustc.json")
tkb_objs=$(sed -n 's/^DYNP\.TSK,.*=START\.OBJ,\([^,]*\),.*/\1/p' "$here/dynprobe.tkb")
tkb_n=$(echo "$tkb_objs" | wc -w | tr -d ' ')
if [ "$want" != "$tkb_n" ]; then
    echo "build.sh: the driver produced $want unit(s); dynprobe.tkb expects $tkb_n." >&2
    echo "build.sh: the partitioning changed - record the finding (rust/README.md" >&2
    echo "build.sh: 'dynprobe'), then update dynprobe.tkb." >&2
    exit 1
fi

# --- Stage 2: adapters + C library (same recipe as tests/gcc/build.sh) ---
cd "$out"
python3 "$tools/mkadapt.py" --out adapt >/dev/null
for f in adapt/G*.mac; do "$bin/macro11" -yus -o "${f%.mac}.obj" "$f"; done
for f in stdio string libgcc; do
    python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
        "$lib/$f.c" -o "$(printf '%s' "l$f" | cut -c1-9).obj"
done
python3 "$bin/lbr.py" create-olb gcc.olb \
    adapt/G*.obj lstdio.obj lstring.obj llibgcc.obj

# --- Stage 3: core C + rt C -> .OBJs (the probe's object came from the
# driver in stage 1c) ---
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/core_cs/core_*.c -o dynpcore.obj
python3 "$tools/rsxcc.py" -I adapt -I "$lib/include" \
    "$out"/rt_cs/rsx11m_rt_*.c -o dynprt.obj

# --- Stage 4: startup + link (flat, then split I/D) ---
"$bin/macro11" -yus -o start.obj "$tools/rsxlib/start.mac"
cp "$here/dynprobe.tkb" .
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --tkb dynprobe.tkb

# ID task: NAME + "I" (tests/gcc convention: TASK=NAME[:5]I), same
# objects, link11 --id.
sed -e 's/^DYNP\.TSK,DYNP\.MAP=/DYNPI.TSK,DYNPI.MAP=/' \
    -e 's/^TASK=DYNP$/TASK=DYNPI/' dynprobe.tkb > dynprobe.tki
LB=$root/system/current/olb GCC=gcc.olb "$bin/link11" --id --tkb dynprobe.tki

echo "build.sh: built $out/DYNP.TSK and $out/DYNPI.TSK"