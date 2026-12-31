#!/bin/sh
# package.sh STAGE OUT VERSION: the release tarball and its checksums.  Reproducible: sorted names, no owners, SOURCE_DATE_EPOCH for times.
set -eu
stage=$1; out=$2; ver=$3
platform=${PLATFORM:-ubuntu24.04-x86_64}   # make-world.sh sets it: ubuntu24.04-x86_64 on that system, else the system type
name=rsx11m-tools-$ver-$platform
mkdir -p "$out"
cat > "$stage/MANIFEST.txt" <<M
rsx11m-tools $ver
platform: $platform (needs python3 3.10 or later)
gcc: $(cat "$stage/gcc/VERSION" 2>/dev/null || echo none)
contents: bin/ (macro11 dumpobj link11 lbr mkpkg mkcross rsxcc bp2c rsxtest ...), tools/, lbr11/, gcc/ (xgcc xg++ cc1 cc1plus include), doc/, licenses/
system libraries: $(python3 -c "import json,sys; p=json.load(open('$stage/tools/system/PROVENANCE.json')); s=p['system']; print('%s %s %s, harvested %s, %d files' % (s['label'], s['os'], s['os_version'], p['harvest']['date'], len(p['files'])))" 2>/dev/null || echo "none (set RSX_SYSTEM to a directory with olb/ and mlb/)")
M
cat > "$stage/rsx11m-env.sh" <<'E'
# . /path/to/rsx11m-tools/rsx11m-env.sh
RSX11M_TOOLS=$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd); export RSX11M_TOOLS
PATH="$RSX11M_TOOLS/bin:$PATH"; export PATH
RSXCC_GCC="$RSX11M_TOOLS/gcc"; export RSXCC_GCC
[ -d "$RSX11M_TOOLS/tools/system/olb" ] && { RSX_SYSTEM="$RSX11M_TOOLS/tools/system"; export RSX_SYSTEM; }
E
rm -rf "/tmp/$name" && cp -R "$stage" "/tmp/$name"
(cd /tmp && tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@${SOURCE_DATE_EPOCH:-0}" -cf - "$name" | gzip -9n > "$out/$name.tar.gz")
(cd "$out" && sha256sum "$name.tar.gz" > "$name.tar.gz.sha256" && ls -l && cat "$name.tar.gz.sha256")
# the same tarball under a name without the version: https://github.com/OWNER/REPO/releases/latest/download/rsx11m-tools-ubuntu24.04-x86_64.tar.gz
latest="rsx11m-tools-$platform.tar.gz"
cp "$out/$name.tar.gz" "$out/$latest" && (cd "$out" && sha256sum "$latest" > "$latest.sha256")
