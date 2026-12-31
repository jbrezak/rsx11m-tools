# The build environment for make-world.sh --docker (Ubuntu 24.04): what the toolchain needs to build and test itself, nothing of the toolchain.
# make-world.sh sends the source in and runs ./make-world.sh inside this image; the results come back into bin/SYS and gcc/SYS.
# Another system is another file here: ci/Dockerfile.ARCH, used by `make-world.sh --docker ARCH`.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential cmake python3 python3-pytest libgtest-dev git curl ca-certificates xz-utils bzip2 patch m4 perl file \
    && rm -rf /var/lib/apt/lists/*
# the Rust path (tools/build-rustic-rsx.sh): rustup registers the Rustic toolchain; the stage-0 compiler is downloaded by the rust build itself
RUN curl -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain none --profile minimal
ENV PATH=/root/.cargo/bin:$PATH
WORKDIR /src
