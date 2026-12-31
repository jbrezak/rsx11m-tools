# gcc/

This directory holds the PDP-11 cross compiler that `make-world.sh` builds for the machine it runs on.  It is empty in a fresh checkout: only this file is in git.

After a build there is one directory per system, `gcc/<system>/` (`darwin-arm64`, `linux-x86_64`, `linux-arm64` ...), so builds for several systems sit side by side:

| file | what |
|---|---|
| `xgcc`, `xg++` | the C and C++ compiler drivers (target `pdp11-aout`, `-mdec-asm` output for MACRO-11) |
| `cc1`, `cc1plus` | the compilers proper |
| `include/` | the compiler's own headers |
| `VERSION` | the GCC version and the exception model |

It is GCC 16.2.0 with C and C++ (no libstdc++), built with `--enable-sjlj-exceptions`, so `-fexceptions` works.  The ten patches that make it a PDP-11/RSX-11M compiler are `tools/gcc-pdp11-*.patch`; `doc/gcc-rsx11m.md` describes them and the compiler as built.

## Build it

```sh
./make-world.sh --no-rust --no-tests    # the tools and this compiler, nothing else
./make-world.sh                         # everything: tools, GCC, Rust path, tests, verification
./make-world.sh --docker --no-rust      # the same inside a container (ci/Dockerfile)
```

What the machine needs (curl or wget, tar with xz, bzip2, patch, m4, perl, file, a C and C++ compiler, make) is in the top-level README, "What a machine needs".  The first build takes hours; the work directory `build/gcc-pdp11` is kept, so the next run only redoes what changed.

To build the compiler without make-world:

```sh
tools/build-gcc-pdp11.sh [WORKDIR]      # result: WORKDIR/obj/gcc/xgcc, cc1, cc1plus
export RSXCC_GCC=WORKDIR/obj/gcc
```

Settings of `build-gcc-pdp11.sh`: `GCC_VERSION`, `GCC_SHA512` (checks the downloaded tarball), `GCC_LANGS=c` (C only), `GCC_SJLJ=0` (the old no-exception-model; it is chosen once per work directory), `JOBS`.

## Use it

The wrappers in `bin/<system>/` (`rsxcc`, `rsx11m-build`) find `gcc/<system>/` on their own.  Otherwise point `RSXCC_GCC` at a directory that holds `xgcc`, or give `--gcc` to `tools/rsxcc.py` or `tools/mkcross.py`.  `ci/verify-toolchain.sh` checks the result; make-world runs it.
