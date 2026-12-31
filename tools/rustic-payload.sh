#!/bin/sh
# rustic-payload.sh - carry the pinned Rustic checkouts into a container (make-world.sh --docker), without their history.
#
#   tools/rustic-payload.sh pack DIR            write a tar stream to stdout: .rustic-in/ with rustc_codegen_c (the backend, as it is) and the rust checkout
#                                               as a thin git bundle of its local commits (HEAD since origin/rustic-1.94.1) plus the commit name
#   tools/rustic-payload.sh unpack PAYLOAD DEST make DEST/rust and DEST/rustc_codegen_c from it: the rust checkout is cloned once from the public rust
#                                               repository (kept in DEST, in a docker volume), the local commits come from the bundle, so the commit
#                                               hashes stay the pinned ones (tools/build-rustic-rsx.sh checks them)
# DIR is the parent of the two checkouts (default $HOME/Source/rustic, as in build-rustic-rsx.sh).
set -eu
UPSTREAM=https://github.com/rustic-compiler/rust.git
UPBRANCH=origin/rustic-1.94.1
die() { echo "rustic-payload: $*" >&2; exit 1; }
case ${1:-} in
pack)
    dir=${2:-$HOME/Source/rustic}
    [ -d "$dir/rust/.git" ] && [ -d "$dir/rustc_codegen_c/.git" ] || die "no rust and rustc_codegen_c checkouts in $dir"
    tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
    p=$tmp/.rustic-in; mkdir -p "$p"
    head=$(git -C "$dir/rust" rev-parse HEAD)
    base=$(git -C "$dir/rust" merge-base HEAD "$UPBRANCH") || die "$dir/rust has no $UPBRANCH to take the local commits from"
    echo "$head" > "$p/rust.head"
    [ "$head" = "$base" ] || git -C "$dir/rust" bundle create "$p/rust.bundle" HEAD "^$base" >/dev/null 2>&1
    cp -R "$dir/rustc_codegen_c" "$p/rustc_codegen_c"
    COPYFILE_DISABLE=1 tar -cf - -C "$tmp" .rustic-in ;;
unpack)
    payload=${2:?payload}; dest=${3:?dest}
    mkdir -p "$dest"
    head=$(cat "$payload/rust.head")
    if [ ! -d "$dest/rust/.git" ]; then
        echo "rustic: cloning $UPSTREAM (once; kept in $dest)"
        git clone -q --no-checkout "$UPSTREAM" "$dest/rust"
    fi
    git -C "$dest/rust" cat-file -e "$head^{commit}" 2>/dev/null || {
        [ -f "$payload/rust.bundle" ] && git -C "$dest/rust" fetch -q "$payload/rust.bundle" HEAD:refs/payload/head
        git -C "$dest/rust" cat-file -e "$head^{commit}" 2>/dev/null || { git -C "$dest/rust" fetch -q origin; }
    }
    git -C "$dest/rust" cat-file -e "$head^{commit}" 2>/dev/null || die "commit $head is neither upstream nor in the bundle"
    git -C "$dest/rust" checkout -q -f "$head"
    rm -rf "$dest/rustc_codegen_c"; cp -R "$payload/rustc_codegen_c" "$dest/rustc_codegen_c" ;;
*) die "usage: rustic-payload.sh pack DIR | unpack PAYLOAD DEST" ;;
esac
