#!/bin/sh
# build-c-sample.sh RELEASE OUT: a C task built from a model with mkcross and make: the release's cross compiler, macro11, link11 and the
# system libraries of tools/system (no option names them: mkcross finds them).  Writes OUT/HELLC.TSK.
set -eu
rel=$(cd "$1" && pwd); out=$2; here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out/c"; out=$(cd "$out/c" && pwd)
PATH="$rel/bin:$PATH"; export PATH
RSXCC_GCC=${RSXCC_GCC:-$rel/gcc}; export RSXCC_GCC
cp "$here/sample/c/hello.c" "$here/sample/c/rsx11m.build.json" "$out/"
cd "$out"
rsx11m-build rsx11m.build.json build all
tsk=$(find build -iname 'hellc.tsk' | head -1)
[ -n "$tsk" ] && [ -s "$tsk" ] || { echo "no HELLC.TSK"; exit 1; }
cp "$tsk" "$out/../HELLC.TSK"
ls -l "$out/../HELLC.TSK"
