#!/bin/sh
# build-sample.sh RELEASE_DIR OUT_DIR: build the sample task and package with nothing but the unpacked release (and python3).
# This is what a downstream repository does after unpacking the release tarball.
set -eu
rel=$(cd "$1" && pwd); out=$2; here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out"; out=$(cd "$out" && pwd)
PATH="$rel/bin:$PATH"; export PATH
cd "$out"
macro11 -yus -o HELLO.OBJ -l HELLO.LST "$here/sample/hello.mac"
link11 --tkb "$here/sample/hello.tkb"
# link11 writes its outputs in lower case; on a case-sensitive file system give them their RSX names
for e in tsk map stb; do [ -f hello.$e ] && mv -f hello.$e HELLO.$(echo $e | tr a-z A-Z); done
[ -s HELLO.TSK ] || { echo "no HELLO.TSK"; exit 1; }
mkpkg "$here/sample/ghsample.rpm" -o GHSAMPLE.PKG --file HELLO.TSK="$out/HELLO.TSK" --lbr "$rel/lbr11/src/lbr.py"
mkpkg --list "$here/sample/ghsample.rpm" || true
ls -l HELLO.TSK GHSAMPLE.PKG
