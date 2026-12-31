#!/bin/sh
# build-gcc-pdp11.sh - build the GCC 16.2.0 cross compiler (C and C++ front ends, no libstdc++) for pdp11-aout
# that rsxcc.py drives.
#
#   tools/build-gcc-pdp11.sh [WORKDIR]        (default: ./gcc-pdp11)
#
# Result: WORKDIR/obj/gcc/xgcc, cc1 and cc1plus (xg++).  GCC_LANGS=c builds the C compiler only.  Point the tools at it with
#   export RSXCC_GCC=WORKDIR/obj/gcc          (or mkcross.py --gcc, rsxcc.py --gcc)
#
# Ten source patches are applied here (README.md, "The PDP-11 GCC and its patches").  gcc-pdp11-mulsi.patch turns off the widening multiply that GCC's inline 32-bit
# multiply expansion allocates wrongly (long a * b is then a call to __mulsi3 in rsxlib/libgcc.c).
# gcc-pdp11-cmpsi.patch removes the two- and four-word compare insns, which set the signed flags from the low words (long x < 0
# was true for 100000); GCC then compares wide integers by parts.
# gcc-pdp11-frameptr.patch: functions that make calls get a frame pointer; without it reload addresses incoming arguments from SP
# with the offset from before a pending (deferred-pop) push and reads the wrong word (Scene::draw at -Os).
# gcc-pdp11-labels.patch: without it GCC's -mdec-asm output writes
# .L3 and .LC3 both as 4$, and any module with a string literal and a branch fails to assemble.
# Needs: curl or wget, tar with xz, make, a C++ compiler, patch.  Takes a few minutes on 8 cores.
set -eu

VERSION=${GCC_VERSION:-16.2.0}
here=$(cd "$(dirname "$0")" && pwd)
work=${1:-$PWD/gcc-pdp11}
jobs=${JOBS:-$( (sysctl -n hw.ncpu || nproc) 2>/dev/null || echo 4)}
url=https://ftp.gnu.org/gnu/gcc/gcc-$VERSION/gcc-$VERSION.tar.xz

mkdir -p "$work"
cd "$work"

if [ ! -f "gcc-$VERSION.tar.xz" ]; then
    echo "fetching $url"
    if command -v curl >/dev/null 2>&1; then curl -fsSL -o "gcc-$VERSION.tar.xz" "$url"
    else wget -q -O "gcc-$VERSION.tar.xz" "$url"; fi
fi
# gnu.org publishes gcc-$VERSION.tar.xz.sig and sha512.sum next to the tarball; check whichever you trust
if [ -n "${GCC_SHA512:-}" ]; then
    if command -v sha512sum >/dev/null 2>&1; then echo "$GCC_SHA512  gcc-$VERSION.tar.xz" | sha512sum -c -
    else echo "$GCC_SHA512  gcc-$VERSION.tar.xz" | shasum -a 512 -c -; fi
else
    echo "note: set GCC_SHA512 to verify the tarball (sha512sum of gcc-$VERSION.tar.xz)"
fi

if [ ! -d src ]; then
    mkdir src
    tar xJf "gcc-$VERSION.tar.xz" -C src --strip-components=1
    (cd src && ./contrib/download_prerequisites)      # gmp, mpfr, mpc, isl; the script checks their hashes
    (cd src && patch -p1 < "$here/gcc-pdp11-labels.patch")
    (cd src && patch -p1 < "$here/gcc-pdp11-mulsi.patch")
    (cd src && patch -p1 < "$here/gcc-pdp11-cmpsi.patch")
    (cd src && patch -p1 < "$here/gcc-pdp11-frameptr.patch")
fi

# gcc-pdp11-dwarf.patch: -g writes DWARF 4 text (rsxcc carries it through macro11 as ;@DW1 comments).  It is applied
# to an existing tree too, once; the macro it adds to pdp11.h says it is already in.
if ! grep -q DWARF2_ASM_LINE_DEBUG_INFO src/gcc/config/pdp11/pdp11.h; then
    (cd src && patch -p1 < "$here/gcc-pdp11-dwarf.patch")
fi

# gcc-pdp11-lshr.patch: variable x >> 0 was wrong.  Also applied to an existing tree, once (the comment it adds is the marker).
if ! grep -q "Skip the shifts for 0" src/gcc/config/pdp11/pdp11.md; then
    (cd src && patch -p1 < "$here/gcc-pdp11-lshr.patch")
fi

# gcc-pdp11-movsi.patch: a long loaded through an address in the first register of its destination pair lost the address.
if ! grep -q "overwrites the address register has to be moved last" src/gcc/config/pdp11/pdp11.cc; then
    (cd src && patch -p1 < "$here/gcc-pdp11-movsi.patch")
fi

# gcc-pdp11-exdce-ashift.patch: ext-dce's liveness backpropagation mishandled a negative ASHIFT count (pdp11 encodes x >> K as
# x << -K); it stripped zero-extends whose upper bits were in fact live, miscompiling checked arithmetic at -Os.  A generic GCC
# file (gcc/ext-dce.cc), not a pdp11 backend file; the bug is latent upstream and only fires for negative-count ASHIFT.  Also
# applied to an existing tree, once (the comment it adds is the marker).
if ! grep -q "A negative ASHIFT count is a right shift" src/gcc/ext-dce.cc; then
    (cd src && patch -p1 < "$here/gcc-pdp11-exdce-ashift.patch")
fi

# gcc-pdp11-asciz.patch: an empty string literal was written as a bare .asciz, which assembles to no byte.
if ! grep -q "A lone NUL (the empty string literal)" src/gcc/config/pdp11/pdp11.cc; then
    (cd src && patch -p1 < "$here/gcc-pdp11-asciz.patch")
fi

# gcc-pdp11-vtable.patch: the vtable of a class without a key function is internal in each translation unit (no weak symbols on this target).
if ! grep -q "pdp11 (no weak symbols, and a task builder" src/gcc/cp/decl2.cc; then
    (cd src && patch -p1 < "$here/gcc-pdp11-vtable.patch")
fi

mkdir -p obj
cd obj
# The compiler is configured --enable-sjlj-exceptions (the production model since 2026-12-27), so -fexceptions works (setjmp/longjmp
# style, see doc/RSXTL-design.md); code built with -fno-exceptions is identical to the old model's.  GCC_SJLJ=0
# configures the old no-EH model instead.  The configuration is chosen once per tree: use a work directory of its own to switch.
sjlj="--enable-sjlj-exceptions"
[ "${GCC_SJLJ:-1}" = 0 ] && sjlj=""
if [ ! -f Makefile ] || ! grep -q "enable-languages=${GCC_LANGS:-c,c++} ${sjlj:+.*sjlj}" config.log 2>/dev/null; then
    rm -f config.cache gcc/config.cache gcc/config.status
    ../src/configure --target=pdp11-aout --prefix="$work/install" --enable-languages=${GCC_LANGS:-c,c++} $sjlj \
        --disable-bootstrap --disable-multilib --disable-nls --without-headers
fi
make -j"$jobs" all-gcc
echo
echo "built: $work/obj/gcc/xgcc"
echo "export RSXCC_GCC=$work/obj/gcc"
