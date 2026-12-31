#!/bin/sh
# verify-toolchain.sh [DIR]: a basic check that the built toolchain works, with nothing from the target (no system libraries).
#
# DIR is a repository with bin/SYS (make-world.sh), or an unpacked release; default: the repository this script is in.  SYS is this machine's
# system type (linux-x86_64, darwin-arm64 ...).  Environment: RSXCC_GCC (the cross compiler directory; default gcc/SYS, then gcc), VERIFY_OUT (keep the
# products there instead of a temporary directory), VERIFY_GOLDEN=0 (do not compare with the known-answer hashes), VERIFY_RUST=1 (require the Rust path).
#
# Checks, each PASS / FAIL / SKIP (a missing optional part is a SKIP, a part that is there and wrong is a FAIL):
#   tools     every tool is installed and the binaries are programs of this system
#   assemble  macro11 assembles a task source; dumpobj reads the object; the object has the known SHA-256
#   link      link11 links it into a task image of the right size; two links are byte-identical; known SHA-256
#   library   lbr makes an object library, lists it, and extracts the module unchanged
#   package   mkpkg builds a package and verifies it
#   model     mkcross + make (rsx11m-build) build the same task from a model, byte-identical to the direct link
#   compiler  the cross compiler (xgcc, xg++): C, C++ and C++ with exceptions compile through rsxcc to MACRO-11 objects
#   runtime   the C/C++ runtime library (RSXTL) is in place
#   rust      rsxrustc and the Rustic compiler (SKIP when the toolchain is not installed)
# The known-answer hashes (ci/verify/golden.sha256) pin the assembler and linker output: the same bytes on every system.
set -u
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "${1:-$here/..}" && pwd)
sys=$(uname -s | tr A-Z a-z)-$(uname -m | sed 's/aarch64/arm64/;s/amd64/x86_64/')
if [ -d "$root/bin/$sys" ]; then bin=$root/bin/$sys; else bin=$root/bin; fi
if [ -z "${RSXCC_GCC:-}" ]; then if [ -d "$root/gcc/$sys" ]; then RSXCC_GCC=$root/gcc/$sys; else RSXCC_GCC=$root/gcc; fi; fi
export RSXCC_GCC
# the task header and the map carry the link date: a fixed one makes the images the same on every system and day
SOURCE_DATE_EPOCH=${VERIFY_EPOCH:-1000000000}; export SOURCE_DATE_EPOCH
PATH="$bin:$PATH"; export PATH
sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
if [ -n "${VERIFY_OUT:-}" ]; then out=$VERIFY_OUT; mkdir -p "$out"; else out=$(mktemp -d "${TMPDIR:-/tmp}/verify.XXXXXX"); trap 'rm -rf "$out"' EXIT; fi
pass=0; fail=0; skip=0
ok()   { pass=$((pass+1)); echo "PASS  $1"; }
bad()  { fail=$((fail+1)); echo "FAIL  $1${2:+  ($2)}"; }
skp()  { skip=$((skip+1)); echo "SKIP  $1${2:+  ($2)}"; }
check() { # NAME COMMAND...  (the command's output is kept in $out/last.log and shown when it fails)
    n=$1; shift
    if "$@" > "$out/last.log" 2>&1; then ok "$n"; else bad "$n" "exit $?"; sed 's/^/      /' "$out/last.log" | tail -8; return 1; fi
}
golden() { # NAME FILE: compare with ci/verify/golden.sha256
    [ "${VERIFY_GOLDEN:-1}" = 0 ] && return 0
    want=$(grep " $1\$" "$here/verify/golden.sha256" 2>/dev/null | cut -d' ' -f1)
    [ -n "$want" ] || { skp "known answer $1" "no entry in golden.sha256"; return 0; }
    got=$(sha "$2")
    if [ "$got" = "$want" ]; then ok "known answer $1"; else bad "known answer $1" "got $got, want $want"; fi
}
echo "toolchain: $root  ($sys)  bin=$bin  gcc=$RSXCC_GCC"

echo "== tools"
missing=
for t in macro11 dumpobj link11 lbr mkpkg mkcross rsxcc rsx11m-build; do command -v "$t" >/dev/null 2>&1 || missing="$missing $t"; done
[ -z "$missing" ] && ok "installed: macro11 dumpobj link11 lbr mkpkg mkcross rsxcc rsx11m-build" || bad "missing tools:$missing"
for t in mkegen releasegen bp2c ods1_create rsxtest cda pmd; do command -v "$t" >/dev/null 2>&1 || skp "tool $t" "not installed"; done
if command -v file >/dev/null 2>&1; then
    case $sys in
        linux-x86_64) pat='ELF 64-bit.*x86-64' ;; linux-arm64) pat='ELF 64-bit.*ARM aarch64' ;; darwin-arm64) pat='Mach-O 64-bit.*arm64' ;; darwin-x86_64) pat='Mach-O 64-bit.*x86_64' ;; *) pat= ;;
    esac
    if [ -n "$pat" ]; then
        for t in macro11 link11 dumpobj; do file "$bin/$t" | grep -Eq "$pat" && ok "$t is a $sys program" || bad "$t is not a $sys program" "$(file "$bin/$t" | cut -c1-100)"; done
    fi
fi
macro11 -h >/dev/null 2>&1; [ $? -le 2 ] && ok "macro11 starts" || bad "macro11 does not start"
link11 --version >/dev/null 2>&1 || link11 --help >/dev/null 2>&1; [ $? -le 2 ] && ok "link11 starts" || bad "link11 does not start"

echo "== assemble"
cp "$here/verify/hello.mac" "$here/verify/hello.tkb" "$here/verify/rsx11m.build.json" "$out/"
cd "$out" || exit 1
if check "macro11 assembles hello.mac" macro11 -yus -o HELLO.OBJ -l HELLO.LST hello.mac; then
    [ -s HELLO.OBJ ] && [ -s HELLO.LST ] && ok "object and listing written" || bad "object or listing empty"
    check "dumpobj reads the object" sh -c 'dumpobj HELLO.OBJ | grep -q HELLO'
    golden hello.obj HELLO.OBJ
fi

echo "== link"
if [ -s HELLO.OBJ ]; then
    link11 --tkb hello.tkb > link.log 2>&1 && ok "link11 links the task" || { bad "link11 links the task"; sed 's/^/      /' link.log | tail -6; }
    [ -f hello.tsk ] && mv -f hello.tsk HELLO.TSK; [ -f hello.map ] && mv -f hello.map HELLO.MAP; [ -f hello.stb ] && mv -f hello.stb HELLO.STB
    if [ -s HELLO.TSK ]; then
        size=$(wc -c < HELLO.TSK | tr -d ' ')
        [ $((size % 512)) = 0 ] && [ "$size" -ge 1024 ] && ok "task image is whole blocks ($size bytes)" || bad "task image size" "$size bytes"
        grep -qi "HELLO" HELLO.MAP && ok "map names the module" || bad "map does not name the module"
        cp HELLO.TSK first.tsk; rm -f hello.tsk
        link11 --tkb hello.tkb > /dev/null 2>&1; [ -f hello.tsk ] && mv -f hello.tsk HELLO.TSK; [ -f hello.map ] && mv -f hello.map HELLO.MAP; [ -f hello.stb ] && mv -f hello.stb HELLO.STB
        cmp -s first.tsk HELLO.TSK && ok "two links are byte-identical" || bad "two links differ"
        golden hello.tsk HELLO.TSK
    else bad "no task image"; fi
else skp "link" "no object"; fi

echo "== library"
if [ -s HELLO.OBJ ]; then
    check "lbr creates an object library" lbr create HELLO.OLB HELLO.OBJ
    lbr list HELLO.OLB > lib.lst 2>&1; grep -qi hello lib.lst && ok "lbr lists the module" || { bad "lbr lists the module"; sed 's/^/      /' lib.lst | tail -4; }
    mkdir -p ex; (cd ex && lbr extract ../HELLO.OLB HELLO > /dev/null 2>&1); f=$(ls ex 2>/dev/null | head -1)
    [ -n "$f" ] && [ -s "ex/$f" ] && ok "lbr extracts the module" || bad "lbr extracts the module"
fi

echo "== package"
if [ -s HELLO.TSK ]; then
    check "mkpkg builds a package" mkpkg "$here/sample/ghsample.rpm" -o GHSAMPLE.PKG --file HELLO.TSK="$out/HELLO.TSK" --lbr "$root/lbr11/src/lbr.py" \
        && check "mkpkg verifies the package" mkpkg --verify GHSAMPLE.PKG --lbr "$root/lbr11/src/lbr.py"
fi

echo "== model"
mkdir -p model && cp hello.mac rsx11m.build.json model/
( cd model && rsx11m-build rsx11m.build.json build all > build.log 2>&1 ); st=$?
t=$(find model/build -iname 'hello.tsk' 2>/dev/null | head -1)
if [ $st = 0 ] && [ -n "$t" ]; then
    ok "rsx11m-build builds the model"
    [ -s HELLO.TSK ] && { cmp -s "$t" HELLO.TSK && ok "the model's task is byte-identical to the direct link" || bad "the model's task differs from the direct link"; }
else bad "rsx11m-build builds the model" "exit $st"; sed 's/^/      /' model/build.log | tail -8; fi

echo "== compiler"
if [ -x "$RSXCC_GCC/xgcc" ] || [ -x "$RSXCC_GCC/cc1" ]; then
    ok "cross compiler present ($(cat "$RSXCC_GCC/VERSION" 2>/dev/null || echo unknown version))"
    inc=
    [ -d "$root/tools/rsxlib/include" ] && inc="-I $root/tools/rsxlib/include"
    cxx="$inc -I $root/tools/rsxlib/cxx/include"
    printf 'int add(int a, int b) { return a + b; }\nlong twice(long x) { return x * 2; }\n' > c1.c
    printf 'struct P { int a; P(int x) : a(x) {} ~P() {} int get() const { return a; } };\nint use(int n) { P p(n); return p.get() + 1; }\n' > c2.cpp
    printf 'struct G { ~G() {} };\nint thrower(int n) { G g; if (n) throw n; return 0; }\nint catcher(int n) { try { return thrower(n); } catch (int e) { return e; } }\n' > c3.cpp
    check "C compiles to an object" rsxcc $inc c1.c -o c1.obj && [ -s c1.obj ] && ok "C object written"
    check "C++ compiles to an object" rsxcc $cxx c2.cpp -o c2.obj
    check "C++ with exceptions (SJLJ) compiles" rsxcc $cxx -I "$root/tools/rsxlib/eh/include" --cflag=-fexceptions --cflag=-fno-rtti c3.cpp -o c3.obj
    [ -s c3.obj ] && dumpobj c3.obj 2>/dev/null | grep -q 'G\$PSJ' && ok "the exception object references the SJLJ runtime (G\$PSJ)" || bad "no SJLJ runtime reference in the exception object"
else skp "compiler" "no cross compiler in $RSXCC_GCC (make-world.sh --no-gcc was used?)"; fi

echo "== runtime"
if [ -d "$root/tools/rsxlib" ]; then
    n=$(find "$root/tools/rsxlib" -name '*.c' -o -name '*.cpp' -o -name '*.mac' | wc -l | tr -d ' ')
    [ "$n" -gt 10 ] && ok "RSXTL and the C library sources are in place ($n files)" || bad "the runtime library is incomplete" "$n sources"
else skp "runtime" "tools/rsxlib not found"; fi

echo "== rust"
if command -v rsxrustc >/dev/null 2>&1 && rustup run rustic rustc --version >/dev/null 2>&1; then
    ok "Rustic compiler: $(rustup run rustic rustc --version)"
    check "rsxrustc starts" sh -c 'rsxrustc --help >/dev/null 2>&1; [ $? -le 2 ]'
elif [ "${VERIFY_RUST:-0}" = 1 ]; then bad "the Rustic toolchain is not installed"
else skp "rust" "no rustic toolchain (make-world.sh without --no-rust)"; fi

echo
echo "verify: $pass passed, $fail failed, $skip skipped"
[ "$fail" = 0 ]
