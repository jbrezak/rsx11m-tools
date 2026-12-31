#!/bin/sh
# build-tools.sh SRC STAGE: build macro11, dumpobj, link11, run their tests and the host-only Python tests, and lay the tools out under STAGE:
#
#   STAGE/bin/        macro11 dumpobj link11 (binaries) and wrappers: lbr mkpkg mkcross rsxcc bp2c rsxtest mke2make mktree mkegen releasegen ...
#   STAGE/tools/      the Python tools, rsxlib (the C/C++ runtime library sources) and the GCC patches
#   STAGE/lbr11/src/  lbr.py
#   STAGE/doc/        the documents that describe the tools
# The GCC cross compiler is added by package.sh (STAGE/gcc), built apart: it is slow and changes rarely.
# CI_TESTS=0 skips the macro11, link11 and lbr11 tests, CI_PYTEST=0 the Python tests.  The same script runs in the Docker image (make-world.sh) and by hand.  It needs a C/C++ compiler, make, cmake and python3.
set -eu
src=$(cd "$1" && pwd); stage=$2
jobs=${JOBS:-$(nproc 2>/dev/null || echo 2)}
bd=$(mktemp -d)
# run a step, show the tail of its output, and fail the build if the step failed (dash has no pipefail)
step() { label=$1; shift; "$@" > "$bd/step.log" 2>&1 && st=0 || st=$?; tail -${STEP_TAIL:-12} "$bd/step.log"; [ "$st" = 0 ] || { echo "FAILED: $label (exit $st)"; exit "$st"; }; }
mkdir -p "$stage/bin" "$stage/tools" "$stage/lbr11/src" "$stage/doc" "$stage/licenses"
cd "$src"

echo "== macro11"
make -C macro11/src clean >/dev/null 2>&1 || true
step "macro11 build" make -C macro11/src -j"$jobs" CFLAGS="-O2" macro11 dumpobj
[ "${CI_TESTS:-1}" = 0 ] || step "macro11 tests" make -C macro11/src CFLAGS="-O2" tests

echo "== link11"
step "link11 configure" cmake -S link11 -B "$bd/link11" -DCMAKE_BUILD_TYPE=Release -DPCLINK11_TESTS=$( [ "${CI_TESTS:-1}" = 0 ] && echo OFF || echo ON )
step "link11 build" cmake --build "$bd/link11" -j"$jobs"
[ "${CI_TESTS:-1}" = 0 ] || step "link11 tests" ctest --test-dir "$bd/link11" --output-on-failure

echo "== lbr11"
[ "${CI_TESTS:-1}" = 0 ] || step "lbr11 tests" python3 -m unittest discover -s lbr11/test

echo "== layout"
cp macro11/src/macro11 macro11/src/dumpobj "$stage/bin/"
cp "$bd/link11/link11" "$stage/bin/link11"
strip "$stage/bin/macro11" "$stage/bin/dumpobj" "$stage/bin/link11"
cp lbr11/src/lbr.py "$stage/lbr11/src/"
# the tools: python sources, the runtime library, the compiler patches and the build script, the name tables
for f in tools/*.py tools/*.json tools/*.sh tools/gcc-pdp11-*.patch tools/rsxnames.def; do [ -f "$f" ] && cp "$f" "$stage/tools/"; done
cp -R tools/rsxlib "$stage/tools/rsxlib"
mkdir -p "$stage/tools/system"; for f in COPYRIGHT.md MANIFEST OWNERS.json PROVENANCE.json SOURCE.txt; do [ -f "tools/system/$f" ] && cp "tools/system/$f" "$stage/tools/system/$f"; done   # the notes only: the target's files are not the release's to ship (tools/system/COPYRIGHT.md)
find "$stage" -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
cp doc/*.md doc/*.1 "$stage/doc/" 2>/dev/null || true
cp macro11/LICENSE "$stage/licenses/MACRO11-LICENSE" 2>/dev/null || true
cp link11/LICENSE "$stage/licenses/LINK11-LICENSE" 2>/dev/null || true

# wrappers: each runs its Python tool from the release, wherever it is unpacked; rsxcc and mkcross find the compiler in STAGE/gcc
# The wrappers find the release (or the repository, when bin/<system>/ is in a checkout: make-world.sh) from their own place: the directory above bin/,
# or two above when bin/ has a system directory (bin/linux-x86_64/); the compiler is gcc/<system>/ when there is one, else gcc/.
where='b=$(cd "$(dirname "$0")" && pwd); d=${b%/*}; [ -f "$d/tools/mkcross.py" ] || d=${d%/*}
s=$(uname -s | tr A-Z a-z)-$(uname -m | sed "s/aarch64/arm64/;s/amd64/x86_64/")
[ -z "${RSXCC_GCC:-}" ] && { [ -d "$d/gcc/$s" ] && RSXCC_GCC=$d/gcc/$s || RSXCC_GCC=$d/gcc; }; export RSXCC_GCC'
wrap() {   # name, script path relative to the release
    { echo '#!/bin/sh'; echo "$where"; echo "exec python3 \"\$d/$2\" \"\$@\""; } > "$stage/bin/$1"
    chmod +x "$stage/bin/$1"
}
wrap lbr lbr11/src/lbr.py
for t in mkcross mkpkg mke2make mktree mkegen rsxcc rsxrustc rsxtest bp2c releasegen lint11 lintreport mkadapt pubdebug buildstatus cda pmd mapsize asn1cg idl2ndr bnf2tpars md2txt ods1_create ods1_reader ods1_diag; do
    [ -f "tools/$t.py" ] && wrap "$t" "tools/$t.py"
done

# rsx11m-build MODEL [BUILDDIR] [make args]  (RSX_MKCROSS_ARGS adds mkcross options, e.g. --map X11$LIB=DIR for another project's artifacts): the whole cross build of a model in one command - mkcross with the release's macro11, link11,
# lbr, mkpkg and GCC, then make.  A model with .rpm bundles ends in the .PKG files under BUILDDIR/pkg.
cat > "$stage/bin/rsx11m-build" <<'W'
#!/bin/sh
b=$(cd "$(dirname "$0")" && pwd); d=${b%/*}; [ -f "$d/tools/mkcross.py" ] || d=${d%/*}
s=$(uname -s | tr A-Z a-z)-$(uname -m | sed "s/aarch64/arm64/;s/amd64/x86_64/")
[ -d "$d/gcc/$s" ] && g=$d/gcc/$s || g=$d/gcc
[ $# -ge 1 ] || { echo "usage: rsx11m-build rsx11m.build.json [builddir] [make args]" >&2; exit 2; }
model=$1; shift
build=build; [ $# -ge 1 ] && { build=$1; shift; }
root=$(cd "$(dirname "$model")" && pwd)
cd "$root" || exit 1
sys=${RSX_SYSTEM:-$d/tools/system}
extra=
[ -d "$sys/olb" ] && extra="--lib-dir $sys/olb --mlb-root $sys/mlb --source-root $sys/sources --syslib RSXMAC"
python3 "$d/tools/mkcross.py" $extra ${RSX_MKCROSS_ARGS:-} --model "$model" --workspace-root "$root" --build-dir "$build" --macro11 "$b/macro11" \
    --link11 "$b/link11" --lbr "python3 -I $d/lbr11/src/lbr.py" --mkpkg "$d/tools/mkpkg.py" --gcc "${RSXCC_GCC:-$g}" \
    --output "$root/$build.mk" || exit 1
exec make -f "$root/$build.mk" "$@"
W
chmod +x "$stage/bin/rsx11m-build"

if [ "${CI_PYTEST:-1}" != 0 ]; then
    echo "== python tests (host-only subset)"
    PATH="$stage/bin:$PATH" step "python tests" python3 -m pytest ${CI_PYTEST_ARGS:-tests -q -p no:cacheprovider}
fi
rm -rf "$bd"
ls -l "$stage/bin"
