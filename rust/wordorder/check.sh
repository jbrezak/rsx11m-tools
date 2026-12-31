#!/bin/sh
# check.sh - the word-order known-answer check (handoff 3.1 contract,
# rust/README.md open item 6, approach-2): host-side inspection of the
# generated C, the same qualification path the R4 word-order experiment
# used.  No The target, no task images - the exported C is the artifact.
#
# What it proves:
#   1. pdp11 export - multi-word integer scalars in statics carry the
#      native xgcc scalar layout (high word first, LE within word) in
#      every hex run: the byte-array image, the struct padding and the
#      trailing bytes of the relocation path.  Single-word data (u16,
#      u8) stays positional.
#   2. host export - the same crate for the host target keeps the rustc
#      little-endian image untouched: the re-encode in the backend's
#      codegen_static is pdp11-only, because this backend compiles host
#      code too (the bootstrap tools go through it) and on a
#      little-endian host the native and rustc views agree.
#
# The mangled symbol tail is `<crate-len><crate><name-len><name>`
# (e.g. 2wo3T32 for static T32 in crate wo); the metadata hash in the
# prefix is not matched, so editing wo.rs cannot break a check.
#
# Needs: the Rustic toolchain (rustup-linked `rustic`; override with
# RUSTC_RSX).  The core subset is cached in build/core (rust/core).
set -e
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-$here/build}
mkdir -p "$out"

# --- core subset (cached; r4probe-style invocation) ---
if [ ! -f "$out/core/libcore.rmeta" ]; then
    sh "$here/../core/build.sh" "$out/core"
fi

RUSTC_RSX=${RUSTC_RSX:-rustup run rustic rustc}

compile() { # <target-json-or-empty> <cs-dir> <obj-dir>
    rm -rf "$2" "$3"
    mkdir -p "$2" "$3"
    if [ -n "$1" ]; then
        RUSTC_CSOURCES_DIR="$2" $RUSTC_RSX \
            --target "$1" \
            --extern core="$out/core/libcore.rmeta" \
            --extern compiler_builtins="$out/core/libcompiler_builtins.rmeta" \
            --crate-type lib --out-dir "$3" \
            -Cpanic=abort --edition 2021 \
            "$here/wo.rs"
    else
        RUSTC_CSOURCES_DIR="$2" $RUSTC_RSX \
            --crate-type lib --out-dir "$3" \
            -Cpanic=abort --edition 2021 \
            "$here/wo.rs"
    fi
    # The host export also drops native_stubs.c into the csources dir
    # (the glob pollution hello/build.sh documents); the pdp11 path
    # skips it.  Either way, exactly one crate C file is the product.
    files=$(ls "$2"/*.c | grep -v '/native_stubs\.c$')
    n=$(echo "$files" | wc -l | tr -d ' ')
    if [ "$n" -ne 1 ]; then
        echo "check.sh: $3 exported $n C files (expected 1)" >&2
        exit 1
    fi
    echo "$files"
}

fail=0
check() { # <cfile> <label> <fixed-substring>
    if grep -qF "$3" "$1"; then
        echo "wordorder: PASS $2"
    else
        echo "wordorder: FAIL $2 - no: $3" >&2
        fail=1
    fi
}

# --- 1. pdp11 export: native scalar layout ---
c11=$(compile "$here/../target.json" "$out/csources11" "$out/o11")
# u32 0x12345678: words 0x1234 (high) then 0x5678, LE within word
check "$c11" "u32 high-word-first" '2wo3T32[4] = { 0x34, 0x12, 0x78, 0x56 }'
# u64 0x1122334455667788: four words reversed, LE within each
check "$c11" "u64 words reversed" '2wo3T64[8] = { 0x22, 0x11, 0x44, 0x33, 0x66, 0x55, 0x88, 0x77 }'
# [u32; 2]: each element re-encoded, positions kept
check "$c11" "array of u32 per-element" '2wo5ARR32[8] = { 0x34, 0x12, 0x78, 0x56, 0xbc, 0x9a, 0xf0, 0xde }'
# [u16; 2]: single word - the two views agree, image untouched
check "$c11" "u16 array positional" '2wo5ARR16[4] = { 0x34, 0x12, 0x78, 0x56 }'
# [u8; 4]: byte data positional
check "$c11" "u8 array positional" '2wo5BYTES[4] = { 0x01, 0x02, 0x03, 0x04 }'
# char 'A' (0x41): Int(I32) primitive - words reversed
check "$c11" "char re-encoded" '2wo2CH[4] = { 0x00, 0x00, 0x41, 0x00 }'
# i32 -2 (0xFFFFFFFE): signed bit pattern reversed like unsigned
check "$c11" "negative i32 re-encoded" '2wo3NEG[4] = { 0xff, 0xff, 0xfe, 0xff }'
# tuple (u32, u16): field walk at layout offsets
check "$c11" "tuple field walk" '2wo5TUPLE[6] = { 0x34, 0x12, 0x78, 0x56, 0xbc, 0x9a }'
# named struct: same walk through Adt fields
check "$c11" "struct field walk" '2wo6STRUCT[6] = { 0x34, 0x12, 0x78, 0x56, 0xbc, 0x9a }'
# (u32, &u8): the relocation path's padding bytes are re-encoded too
check "$c11" "reloc padding re-encoded" '.f0 = { 0x34, 0x12, 0x78, 0x56 }'

# --- 2. host export: rustc LE image untouched (arch gate) ---
ch=$(compile "" "$out/csources_host" "$out/ohost")
check "$ch" "host u32 stays LE" '2wo3T32[4] = { 0x78, 0x56, 0x34, 0x12 }'
check "$ch" "host u64 stays LE" '2wo3T64[8] = { 0x88, 0x77, 0x66, 0x55, 0x44, 0x33, 0x22, 0x11 }'
check "$ch" "host char stays LE" '2wo2CH[4] = { 0x41, 0x00, 0x00, 0x00 }'
check "$ch" "host bytes positional" '2wo5BYTES[4] = { 0x01, 0x02, 0x03, 0x04 }'

if [ "$fail" -ne 0 ]; then
    echo "wordorder: FAILURES above" >&2
    exit 1
fi
echo "wordorder: all checks passed"