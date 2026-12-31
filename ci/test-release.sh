#!/bin/sh
# test-release.sh RELEASE OUT: what a consumer does with the release: assemble and link the sample, make the package, verify it, compile a C
# and a C++ program with the cross compiler, and compile a BASIC-PLUS-2 program.  Writes the products to OUT.  Fails on the first problem.
# Linking C needs the system libraries (SYSLIB.OLB ...): they are the release's own tools/system.
set -eu
rel=$1; out=$2; here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out"
PATH="$rel/bin:$PATH"; export PATH
fail() { echo "FAIL: $*"; exit 1; }

echo "== the release"
[ -f "$rel/MANIFEST.txt" ] && cat "$rel/MANIFEST.txt"
for t in macro11 link11 lbr mkpkg mkcross rsxcc bp2c ods1_create mkegen releasegen rsx11m-build; do command -v "$t" >/dev/null || fail "$t is not on PATH"; done
macro11 --help >/dev/null 2>&1 || true
"$rel/gcc/xgcc" --version | head -1
echo "int main(void){return 0;}" > /tmp/t.c

echo "== MACRO-11 task and package"
sh "$here/build-sample.sh" "$rel" "$out"
mkpkg --verify "$out/GHSAMPLE.PKG" --lbr "$rel/lbr11/src/lbr.py" || fail "package verification"

echo "== the cross compiler (C and C++ to MACRO-11 objects)"
mkdir -p "$out/gcc"; cd "$out/gcc"
cat > c1.c <<'C'
int add(int a, int b) { return a + b; }
long twice(long x) { return x * 2; }
C
cat > c2.cpp <<'C'
struct P { int a; P(int x) : a(x) {} ~P() {} int get() const { return a; } };
int use(int n) { P p(n); return p.get() + 1; }
C
cat > c3.cpp <<'C'
struct G { ~G() {} };
int thrower(int n) { G g; if (n) throw n; return 0; }
int catcher(int n) { try { return thrower(n); } catch (int e) { return e; } }
C
RSXCC_INC="-I $rel/tools/rsxlib/include"
[ -d "$rel/tools/rsxlib/include" ] || fail "rsxlib missing from the release"
rsxcc $RSXCC_INC c1.c -o c1.obj || fail "C compile"
rsxcc $RSXCC_INC -I "$rel/tools/rsxlib/cxx/include" c2.cpp -o c2.obj || fail "C++ compile"
rsxcc $RSXCC_INC -I "$rel/tools/rsxlib/cxx/include" -I "$rel/tools/rsxlib/eh/include" --cflag=-fexceptions --cflag=-fno-rtti c3.cpp -o c3.obj || fail "C++ exceptions compile (SJLJ)"
ls -l c1.obj c2.obj c3.obj
dumpobj c3.obj 2>/dev/null | grep -i -c "SjLj" || true

echo "== BASIC-PLUS-2"
cd "$out"
if [ -f "$here/sample/hello.b2s" ]; then
    bp2c "$here/sample/hello.b2s" -o HELLOB.mac || fail "bp2c"
    macro11 -yus -o HELLOB.OBJ HELLOB.mac || fail "assemble bp2c output"
    ls -l HELLOB.OBJ
fi

if [ -d "$rel/tools/system/olb" ]; then
    echo "== C task: mkcross + make with the release's compiler and tools/system"
    sh "$here/build-c-sample.sh" "$rel" "$out" || fail "C sample"
    cat "$rel/tools/system/SOURCE.txt"
else
    echo "(no tools/system in the release: the C task link is skipped)"
fi
echo "release test passed"
sha256sum "$out"/*.TSK "$out"/*.PKG 2>/dev/null || true
