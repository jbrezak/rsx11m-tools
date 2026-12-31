#!/bin/sh
# make-world.sh - build the whole toolchain for the machine this script runs on, and test it.
#
#   ./make-world.sh                 everything, here: macro11 dumpobj link11 lbr and the Python tool wrappers -> bin/SYS/, the PDP-11 GCC cross compiler
#                                   (C, C++) -> gcc/SYS/, the Rust path (the pinned Rustic toolchain, bin/SYS/rsxrustc), then the tests and the verification
#   ./make-world.sh --docker [ARCH] the same, inside a container made from ci/Dockerfile.ARCH (ci/Dockerfile when ARCH is left out: Ubuntu 24.04); the results
#                                   come back into bin/SYS and gcc/SYS, SYS being the container's system type.  Another ARCH is another Dockerfile.
#
# The switches narrow what is built and tested (they apply the same with --docker):
#   --no-gcc        no GCC cross compiler (the slow part: hours the first time, then incremental)
#   --no-rust       no Rust path: no Rustic toolchain, and no Rust check in the verification
#   --tools         tools only: --no-gcc --no-rust
#   --no-tests      skip the test suites (macro11, link11, lbr11, pytest) and the toolchain verification (ci/verify-toolchain.sh)
#   --release VER   also the release tarball and its checksum in dist/ (the suite is run again against the packaged tree)
#   --stream        --docker only: send the source into the container as a tar stream instead of mounting the workspace (the default when the
#                   docker daemon is remote, or --prefix is not the repository)
#   --force         replace a bin/SYS or gcc/SYS this script did not make
#   --prefix DIR    put bin/SYS and gcc/SYS under DIR instead of the repository root (the wrappers then find the tools only in a copy of the tree)
#   (--native, --gcc and --rust are accepted and ignored: they are what the old command lines said)
#
# make-world always builds for the system it runs on: bin/SYS and gcc/SYS, SYS = OS-architecture (darwin-arm64, linux-x86_64, linux-arm64 ...), so builds
# for several systems sit side by side.  To get another system, run make-world in an environment of that system: --docker with a Dockerfile for it.
# Put bin/SYS on PATH and `rsx11m-build MODEL.json` builds a model.  The target's own system libraries are not part of this (tools/systemlibs.py,
# doc/system-libs.md).  What a machine needs is in README.md ("Build everything").
#
# GCC builds in $GCC_WORK (default build/gcc-pdp11 in the repository; in a container a docker volume), so a second run only redoes what changed.
# The source is this working tree, as it is: tracked and untracked files git does not ignore (with --docker it is sent into the container).
# Rust needs the `rustic` rustup toolchain, built from two pinned public checkouts (rust/README.md "Building"; the compiler patches are rust/rustic-patches): tools/build-rustic-rsx.sh
# runs when the toolchain is not there yet (checkouts in $RUSTIC_DIR, default ~/Source/rustic; rustup, git, a C toolchain and python3 needed).  With --docker the checkouts travel into the container (tools/rustic-payload.sh: the
# local commits as a bundle on top of the public rust repository, cloned once into the docker volume) and the Rustic build is kept there between runs.
#
# Environment: JOBS (compile jobs; 0 = all cores), GCC_VERSION, GCC_WORK, RUSTIC_DIR; DOCKER_BUILD_ARGS (extra `docker build` options), DOCKER_RUN_ARGS
# (extra `docker run` options, e.g. "--cpus 4").  A remote docker host works (DOCKER_HOST or a docker context): the source goes in as a tar stream and the
# results come back with `docker cp` (a local daemon mounts the workspace instead).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
prefix=; mode=native; darch=; stream=; gcc=1; rust=1; tests=1; version=; force=; fwd=
while [ $# -gt 0 ]; do
    case $1 in
        --docker)
            mode=docker
            if [ $# -gt 1 ] && [ "${2#-}" = "$2" ]; then darch=$2; shift; fi ;;
        --native|--gcc|--rust) ;;
        --stream) stream=1 ;;
        --no-gcc) gcc=0; fwd="$fwd --no-gcc" ;;
        --no-rust) rust=0; fwd="$fwd --no-rust" ;;
        --tools) gcc=0; rust=0; fwd="$fwd --tools" ;;
        --no-tests) tests=0; fwd="$fwd --no-tests" ;;
        --release) shift; [ $# -gt 0 ] || { echo "make-world: --release needs a version" >&2; exit 2; }; version=$1; fwd="$fwd --release $1" ;;
        --force) force=1; fwd="$fwd --force" ;;
        --prefix) shift; [ $# -gt 0 ] || { echo "make-world: --prefix needs a directory" >&2; exit 2; }; prefix=$1 ;;
        -h|--help) sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "make-world: unknown option $1 (see --help)" >&2; exit 2 ;;
    esac
    shift
done
[ "${JOBS:-}" != 0 ] || unset JOBS   # 0 = all cores

[ -n "$prefix" ] || prefix=$here
mkdir -p "$prefix"; prefix=$(cd "$prefix" && pwd)
MARK=.make-world
# bin/SYS and gcc/SYS are replaced only when this script made them (the marker file), or with --force
# the system type: OS-architecture, as bin/SYS and gcc/SYS name it
systype() {   # OS ARCH
    os=$(printf '%s' "$1" | tr 'A-Z' 'a-z'); arch=$2
    case $arch in aarch64) arch=arm64 ;; amd64) arch=x86_64 ;; esac
    echo "$os-$arch"
}
replace() {   # SRC DST
    if [ -e "$2" ] && [ ! -e "$2/$MARK" ] && [ -z "$force" ]; then
        if [ -d "$2" ] && [ -z "$(ls -A "$2" 2>/dev/null)" ]; then :; else
            echo "make-world: $2 exists and was not made by make-world.sh; move it away or use --force" >&2; return 1
        fi
    fi
    rm -rf "$2"; mv "$1" "$2"; date -u +%Y-%m-%dT%H:%M:%SZ > "$2/$MARK"
}

work=$(mktemp -d "${TMPDIR:-/tmp}/make-world.XXXXXX")
tag=rsx11m-world-$$
cleanup() {
    rm -rf "$work"
    if [ "$mode" = docker ]; then docker rm -f "$tag" >/dev/null 2>&1 || true; fi
}
trap cleanup EXIT

if [ "$mode" = docker ]; then
    command -v docker >/dev/null 2>&1 || { echo "make-world: docker is not installed" >&2; exit 1; }
    docker info >/dev/null 2>&1 || { echo "make-world: cannot reach a docker daemon" >&2; exit 1; }
    cd "$here"
    dfile=ci/Dockerfile${darch:+.$darch}
    [ -f "$dfile" ] || { echo "make-world: no $dfile for --docker ${darch:-(default)}: add a Dockerfile that sets up the build environment" >&2; exit 2; }
    img=rsx11m-world-env:${darch:-default}
    vol=rsx11m-world-cache-${darch:-default}
    # the source is the working tree as it is: every file git does not ignore (no credentials, no build products).  A local daemon mounts the
    # workspace (ci/in-container.sh copies those files to /src, builds there and copies bin/SYS, gcc/SYS and dist/ back); a remote daemon cannot see
    # this directory, and --prefix elsewhere has nowhere to mount: the source is streamed in as a tar and the results come back with `docker cp`.
    if [ -z "$stream" ]; then
        host=${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null || true)}
        case $host in ""|unix://*) ;; *) stream=1; echo "make-world: the docker daemon is remote ($host): the source is streamed in" ;; esac
        [ "$prefix" = "$here" ] || stream=1
    fi
    echo "== container environment from $dfile"
    docker build ${DOCKER_BUILD_ARGS:-} -t "$img" - < "$dfile"
    rev=$(git rev-list --count HEAD 2>/dev/null || true); com=$(git log --pretty=format:%h -n 1 2>/dev/null || true)
    sys=$(systype "$(docker run --rm "$img" uname -s)" "$(docker run --rm "$img" uname -m)")
    if [ -n "$stream" ]; then mnt=; cmd="sh /src/ci/in-container.sh$fwd"; else
        mnt="-v $here:/workspace"; [ "$(uname -s)" != Linux ] || mnt="$mnt -e HOST_UID=$(id -u) -e HOST_GID=$(id -g)"; cmd="sh /workspace/ci/in-container.sh$fwd"; fi
    # shellcheck disable=SC2086
    docker create --name "$tag" -v "$vol:/cache" $mnt -e GCC_WORK=/cache/gcc-pdp11 -e RUSTIC_DIR=/cache/rustic -e RUSTIC_PAYLOAD=/tmp/.rustic-in \
        -e JOBS="${JOBS:-}" -e GCC_VERSION="${GCC_VERSION:-}" -e LINK11_REV="$rev" -e LINK11_COMMIT="$com" ${DOCKER_RUN_ARGS:-} "$img" sh -c "$cmd" >/dev/null
    if [ -n "$stream" ]; then
        git ls-files -z --cached --others --exclude-standard | tr '\0' '\n' | while IFS= read -r f; do [ -e "$f" ] && printf '%s\n' "$f"; done \
            | COPYFILE_DISABLE=1 tar -cf - -T - | docker cp - "$tag:/src"
    fi
    if [ "$rust" = 1 ]; then sh tools/rustic-payload.sh pack "${RUSTIC_DIR:-$HOME/Source/rustic}" | docker cp - "$tag:/tmp"; fi
    echo "== make-world$fwd in the container (${stream:+source streamed}${stream:-workspace mounted}; the GCC and Rustic builds are kept in the docker volume $vol)"
    docker start -a "$tag"
    if [ -n "$stream" ]; then
        mkdir -p "$work/out"
        docker cp "$tag:/src/bin/." "$work/out/bin"
        [ "$gcc" = 0 ] || docker cp "$tag:/src/gcc/." "$work/out/gcc"
        if [ -n "$version" ]; then mkdir -p "$here/dist"; docker cp "$tag:/src/dist/." "$here/dist/"; echo "== release in dist/"; ls -l "$here/dist"; fi
        for d in bin gcc; do
            [ -d "$work/out/$d" ] || continue
            s=$(ls "$work/out/$d" | head -1)
            mkdir -p "$prefix/$d"; replace "$work/out/$d/$s" "$prefix/$d/$s"
        done
    fi
else
    cd "$here"
    sys=$(systype "$(uname -s)" "$(uname -m)")
    export LINK11_REV=${LINK11_REV:-$(git rev-list --count HEAD 2>/dev/null || true)} LINK11_COMMIT=${LINK11_COMMIT:-$(git log --pretty=format:%h -n 1 2>/dev/null || true)}
    echo "== tools for $sys with ci/build-tools.sh"
    pytest=$tests
    if [ "$tests" = 1 ] && ! python3 -c 'import pytest' >/dev/null 2>&1; then
        echo "make-world: python3 has no pytest: the Python tests are skipped (pip install pytest, or apt install python3-pytest)" >&2
        pytest=0
    fi
    CI_TESTS=$tests CI_PYTEST=$pytest JOBS=${JOBS:-} sh ci/build-tools.sh "$here" "$work/stage"
    mkdir -p "$work/out"
    if [ "$gcc" = 1 ]; then
        echo "== GCC pdp11-aout cross compiler (hours the first time)"
        gccver=${GCC_VERSION:-16.2.0}
        [ "$gccver" != 16.2.0 ] || export GCC_SHA512=${GCC_SHA512:-c51c30ca7422d0cbecf504b2e0f33c3aca31e0f90a76b65217f465163fa6fa17b3f5de39e145c47e5bab90ac0ce7fff3b03c8d553ae36e01faaea5a50f8648d1}
        gccwork=${GCC_WORK:-$here/build/gcc-pdp11}
        mkdir -p "$(dirname "$gccwork")"
        # the build log goes to a file; a line every two minutes keeps an idle connection (a remote docker daemon over ssh) from dropping the build
        ( while sleep 120; do echo "[gcc] $(tail -n 1 "$work/gcc-build.log" 2>/dev/null | cut -c1-100)"; done ) & hb=$!
        if GCC_VERSION=$gccver JOBS=${JOBS:-$( (nproc || sysctl -n hw.ncpu) 2>/dev/null || echo 2)} nice -n 19 sh tools/build-gcc-pdp11.sh "$gccwork" > "$work/gcc-build.log" 2>&1; then st=0; else st=$?; fi
        kill $hb 2>/dev/null || true
        [ "$st" = 0 ] || { tail -60 "$work/gcc-build.log"; exit 1; }
        # what rsxcc uses: the drivers (xgcc, xg++), the compilers (cc1, cc1plus) and the compiler's own headers; -S only, so no assembler or linker
        mkdir -p "$work/out/gcc/include"
        ( cd "$gccwork/obj/gcc" && cp xgcc xg++ cc1 cc1plus "$work/out/gcc/" && cp include/*.h "$work/out/gcc/include/" )
        ( cd "$work/out/gcc" && strip xgcc xg++ cc1 cc1plus 2>/dev/null || true )
        echo "GCC $gccver pdp11-aout, --enable-sjlj-exceptions" > "$work/out/gcc/VERSION"
    fi
    if [ -n "$version" ]; then
        # the tarball is made from the stage with the compiler in it, and the whole suite runs again against that packaged tree
        [ ! -d "$work/out/gcc" ] || cp -R "$work/out/gcc" "$work/stage/gcc"
        case $sys in linux-x86_64) PLATFORM=ubuntu24.04-x86_64 ;; *) PLATFORM=$sys ;; esac
        PLATFORM=$PLATFORM sh ci/package.sh "$work/stage" "$work/dist" "$version"
        if [ "$tests" = 1 ] && [ "$pytest" = 1 ]; then
            echo "== the suite against the packaged tree"
            PATH="$work/stage/bin:$PATH" RSXCC_GCC="$work/stage/gcc" RSX_SYSTEM="$work/stage/tools/system" python3 -m pytest tests -q -p no:cacheprovider \
                || { echo "make-world: the suite failed against the packaged tree" >&2; exit 1; }
        fi
        mkdir -p "$here/dist"; cp "$work/dist/"* "$here/dist/"; echo "== release in dist/"; ls -l "$here/dist"
    fi
    mv "$work/stage/bin" "$work/out/bin"
    mkdir -p "$prefix/bin"
    replace "$work/out/bin" "$prefix/bin/$sys"
    if [ -d "$work/out/gcc" ]; then mkdir -p "$prefix/gcc"; replace "$work/out/gcc" "$prefix/gcc/$sys"; fi
    if [ "$rust" = 1 ]; then
        echo "== Rust path"
        # rustup usually lives in ~/.cargo/bin, which is not always on PATH
        [ -d "$HOME/.cargo/bin" ] && PATH="$HOME/.cargo/bin:$PATH"
        # in a container the checkouts arrive as a payload (tools/rustic-payload.sh)
        payload=${RUSTIC_PAYLOAD:-}
        if [ -n "$payload" ] && [ -d "$payload" ]; then sh "$here/tools/rustic-payload.sh" unpack "$payload" "${RUSTIC_DIR:?}"; else payload=; fi
        if rustup run rustic rustc --version >/dev/null 2>&1 && [ -z "$payload" ]; then
            echo "rustic toolchain: $(rustup run rustic rustc --version)"
        elif command -v rustup >/dev/null 2>&1 && [ -d "${RUSTIC_DIR:-$HOME/Source/rustic}/rust/.git" ]; then
            sh "$here/tools/build-rustic-rsx.sh" -d "${RUSTIC_DIR:-$HOME/Source/rustic}"
        else
            echo "make-world: no rustic toolchain, and rustup or the checkouts in ${RUSTIC_DIR:-$HOME/Source/rustic} are missing to build it (rust/README.md, Building; --no-rust leaves the Rust path out)" >&2
            exit 1
        fi
    fi
    if [ "$tests" = 1 ]; then
        if [ "$prefix" = "$here" ]; then
            echo "== verify the toolchain"
            VERIFY_RUST=$( [ "$rust" = 1 ] && echo 1 || true ) sh "$here/ci/verify-toolchain.sh" "$here" || { echo "make-world: the toolchain verification failed" >&2; exit 1; }
        else
            echo "(no verification: --prefix puts bin/ outside the tree; run ci/verify-toolchain.sh DIR)"
        fi
    fi
fi

echo "== done"
ls -l "$prefix/bin/$sys"
[ ! -d "$prefix/gcc/$sys" ] || echo "gcc: $(cat "$prefix/gcc/$sys/VERSION" 2>/dev/null)"
if [ "$mode" = docker ] && [ "$sys" != "$(systype "$(uname -s)" "$(uname -m)")" ]; then
    echo "note: bin/$sys and gcc/$sys are $sys programs; this machine is $(systype "$(uname -s)" "$(uname -m)"): use them in a container of that system"
fi
echo "PATH=$prefix/bin/$sys:\$PATH   (rsx11m-build MODEL.json builds a model)"
