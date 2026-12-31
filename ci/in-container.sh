#!/bin/sh
# in-container.sh [make-world switches]: what make-world.sh --docker runs inside the container.
#   /workspace mounted (the default): the working tree - every file git does not ignore - is copied to /src, make-world builds and tests there,
#                                     and bin/SYS, gcc/SYS and dist/ are copied back into /workspace, so nothing ignored on the host (a Mac's
#                                     build directories, objects, binaries) gets into the build
#   /workspace absent (--stream):     the source was streamed into /src; just build
set -eu
force=0; for a in "$@"; do [ "$a" != --force ] || force=1; done
mkdir -p /src
if [ -d /workspace ]; then
    ( cd /workspace && git -c safe.directory='*' ls-files -z --cached --others --exclude-standard | tr '\0' '\n' \
        | while IFS= read -r f; do [ -e "$f" ] && printf '%s\n' "$f"; done | tar -cf - -T - ) | tar -xf - -C /src
fi
cd /src
st=0; sh ./make-world.sh "$@" || st=$?
if [ -d /workspace ] && [ "$st" = 0 ]; then
    for d in bin gcc; do
        [ -d "/src/$d" ] || continue
        mkdir -p "/workspace/$d"
        for s in /src/$d/*; do
            dst=/workspace/$d/$(basename "$s")
            if [ -e "$dst" ] && [ ! -e "$dst/.make-world" ] && [ "$force" = 0 ] && [ -n "$(ls -A "$dst" 2>/dev/null)" ]; then
                echo "make-world: $dst exists and was not made by make-world.sh; move it away or use --force" >&2; st=1; continue
            fi
            rm -rf "$dst"; cp -R "$s" "$dst"
        done
    done
    if [ -d /src/dist ]; then mkdir -p /workspace/dist; cp -R /src/dist/. /workspace/dist/; fi
    # on a Linux host the files must belong to the user, not to root
    if [ -n "${HOST_UID:-}" ]; then chown -R "$HOST_UID:${HOST_GID:-$HOST_UID}" /workspace/bin /workspace/gcc /workspace/dist 2>/dev/null || true; fi
fi
exit $st
