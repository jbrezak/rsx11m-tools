#!/bin/sh
#
# build-rustic-rsx.sh - build the pinned Rustic toolchain that the
# rustc_codegen_c path (rust/ in this repo) compiles with.  Handoff 4.2:
# pinned rustc/backend and host toolchain, reproducibility; no target
# compiler binaries are checked in - this script builds them from the
# pinned external checkouts.
#
# Usage:
#   tools/build-rustic-rsx.sh [-d DIR]
#
#   -d DIR   parent directory holding the {rust, rustc_codegen_c}
#            checkouts (default: $HOME/Source/rustic - the handoff's
#            "keep rustc sources as pinned external checkout, do not
#            vendor large code").
#
# What it does:
#   1. Verifies both checkouts sit at the pinned commits (pin table in
#      rust/README.md) with clean tracked trees.
#   2. Lays out the build tree the backend README describes: the
#      compiler/rustc_codegen_c symlink and the two bootstrap.toml
#      settings this path needs (CI-LLVM off, codegen-backends = ["c"]).
#   3. Builds stage 2 (compiler + library) through the backend's `y`
#      wrapper - x.py with build-script SIMD disabled, so blake3 &c.
#      produce portable output.
#   4. Registers the result as the `rustic` rustup toolchain and prints
#      its version.
#
# RUSTIC_TOOLCHAIN names the rustup toolchain (default rustic); a test build uses another name so that it does not replace the real one.
#
# Re-running is safe: the build is incremental and the toolchain link
# is re-pointed.  Everything lands under DIR/rust/build (ignored by
# the rust checkout's .gitignore); nothing is copied into this repo.
#
# Host requirements: git, rustup (for the toolchain link), and a C
# toolchain + python3 for the rust bootstrap.  The build downloads the
# pinned stage-0 rustc per the rust tree's own stage0.txt.

set -eu

# Pinned revisions - keep in sync with the table in rust/README.md.
RUST_BASE="eb91ef4252f"  # rustic-compiler/rust, branch rustic-1.94.1 (public)
RUST_PIN="e05a0ffbb15"   # RUST_BASE + the 2 patches in rust/rustic-patches (as local commits)
BACKEND_PIN="0ac61b7 1e679f0"  # jbrezak/rustc_codegen_c branch rsx11-pdp11 (0ac61b7); 1e679f0 = same tree, earlier local hash

DIR="$HOME/Source/rustic"
while getopts "d:h" opt; do
    case "$opt" in
        d) DIR="$OPTARG" ;;
        h) sed -n '3,30p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) exit 2 ;;
    esac
done

RUST="$DIR/rust"
BACKEND="$DIR/rustc_codegen_c"

die() { echo "build-rustic-rsx: $*" >&2; exit 1; }

[ -d "$RUST/.git" ] || die "no rust checkout at $RUST (clone rustic-compiler/rust, branch rustic-1.94.1; the script applies rust/rustic-patches)"
[ -d "$BACKEND/.git" ] || die "no backend checkout at $BACKEND (clone jbrezak/rustc_codegen_c, branch rsx11-pdp11)"

# 1. Pin verification: HEAD at the pinned commit, no tracked-tree edits.
#    Untracked files are tolerated (the rust tree carries the
#    compiler/rustc_codegen_c symlink as an untracked entry).
check_pin() {
    repo="$1"; pin="$2"; name="$3"
    head=$(git -C "$repo" rev-parse HEAD)
    ok=0
    for p in $pin; do
        case "$head" in "$p"*) ok=1 ;; esac
    done
    [ "$ok" = 1 ] || die "$name checkout is at $head, expected one of: $pin
     (rust/README.md pin table)"
    git -C "$repo" diff --quiet || die "$name has uncommitted tracked changes"
    git -C "$repo" diff --cached --quiet || die "$name has staged changes"
    echo "pin ok: $name $head"
}
# The rust checkout is either the public RUST_BASE (the two patches in
# rust/rustic-patches are then applied as commits, once) or already at RUST_PIN
# or on top of the patched base.
PATCHES="$(cd "$(dirname "$0")/.." && pwd)/rust/rustic-patches"
rhead=$(git -C "$RUST" rev-parse HEAD)
case "$rhead" in
    "$RUST_BASE"*)
        git -C "$RUST" diff --quiet && git -C "$RUST" diff --cached --quiet || die "rust has uncommitted tracked changes"
        echo "applying $PATCHES/*.patch to the public base"
        git -C "$RUST" -c user.name=rsx11m-build -c user.email=build@localhost am --committer-date-is-author-date "$PATCHES"/*.patch >/dev/null || { git -C "$RUST" am --abort; die "patches do not apply to $rhead"; }
        RUST_PIN="$(git -C "$RUST" rev-parse --short=11 HEAD)" ;;
esac
# A checkout patched by this script has other hashes than RUST_PIN: accept it
# when the commit two below HEAD is the base.
if [ "$(git -C "$RUST" rev-parse HEAD~2 2>/dev/null | cut -c1-11)" = "$RUST_BASE" ]; then
    RUST_PIN="$(git -C "$RUST" rev-parse --short=11 HEAD)"
fi
check_pin "$RUST" "$RUST_PIN" rust
check_pin "$BACKEND" "$BACKEND_PIN" backend

# rustup usually lives in ~/.cargo/bin, which is not always on PATH.
[ -d "$HOME/.cargo/bin" ] && PATH="$HOME/.cargo/bin:$PATH"
command -v rustup >/dev/null 2>&1 || die "rustup not found - it registers the built toolchain"

# 2. Build-tree layout.
if [ ! -e "$RUST/compiler/rustc_codegen_c" ]; then
    ln -s ../../rustc_codegen_c "$RUST/compiler/rustc_codegen_c"
    echo "layout: symlinked compiler/rustc_codegen_c"
elif [ ! -L "$RUST/compiler/rustc_codegen_c" ]; then
    die "$RUST/compiler/rustc_codegen_c exists but is not the expected symlink"
fi

BOOT="$RUST/bootstrap.toml"
if [ ! -f "$BOOT" ]; then
    # The CI-LLVM workaround and the C backend selection, verbatim from
    # rust/README.md ("Pinned revisions"): the pruned CI-LLVM artifact
    # for this tree's LLVM sha is never needed because codegen-backends
    # = ["c"] disables the llvm backend; download-ci-llvm = false also
    # stops the stage-0 sysroot path from probing for it.
    cat > "$BOOT" <<'EOF'
change-id = "ignore"
[llvm]
download-ci-llvm = false
[rust]
codegen-backends = ["c"]
# no rust-lld: bootstrap enables it by default on x86_64 Linux (the self-contained linker), and the LLD step builds LLVM, which this path never needs
lld = false
EOF
    echo "layout: wrote bootstrap.toml"
else
    grep -q 'download-ci-llvm = false' "$BOOT" || die "$BOOT lacks 'download-ci-llvm = false' (CI-LLVM workaround; see rust/README.md)"
    grep -q 'codegen-backends = \["c"\]' "$BOOT" || die "$BOOT lacks codegen-backends = [\"c\"]"
    # x86_64 Linux builds LLVM for rust-lld unless rust.lld is off (a bootstrap.toml made before this line was added)
    grep -q '^lld = false' "$BOOT" || { awk '{print} /^codegen-backends = / {print "lld = false"}' "$BOOT" > "$BOOT.new" && mv "$BOOT.new" "$BOOT"; }
    echo "layout: bootstrap.toml ok"
fi

# 3. Stage-2 build (incremental).
echo "building stage 2 (this takes a while on first run)..."
cd "$RUST"
./compiler/rustc_codegen_c/y build --stage=2 compiler library

# 4. Register and verify.
TC="${RUSTIC_TOOLCHAIN:-rustic}"
rustup toolchain uninstall "$TC" >/dev/null 2>&1 || true
rustup toolchain link "$TC" "$RUST/build/host/stage2"
echo "toolchain: $(rustup run "$TC" rustc --version)"
echo "done - rustup run $TC rustc is the RSX compiler"