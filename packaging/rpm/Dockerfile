# Native RPM build environment for ibus-auritype (pure Wayland / Xinchuang ready).
# Default target: Fedora 41; override via --build-arg BASE_IMAGE=rockylinux:9
# or --build-arg BASE_IMAGE=openeuler/openeuler:22.03-lts-sp4.

ARG BASE_IMAGE=fedora:41
FROM ${BASE_IMAGE}

ARG RUST_TOOLCHAIN=stable
ARG INSTALL_RUST=1

RUN set -eux; \
    if command -v dnf >/dev/null 2>&1; then \
      dnf -y install \
        rpm-build \
        rpmdevtools \
        binutils \
        findutils \
        gcc \
        make \
        pkgconf-pkg-config \
        python3 \
        tar \
        gzip \
        xz \
        curl \
        ca-certificates \
        cairo-devel \
        cairo-gobject-devel \
        fontconfig-devel \
        glib2-devel \
        pango-devel; \
      dnf clean all; \
    else \
      echo "ERROR: unsupported RPM base image (no dnf found)" >&2; \
      exit 1; \
    fi

ENV RUSTUP_HOME=/opt/rustup \
    CARGO_HOME=/opt/cargo \
    PATH=/opt/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

RUN set -eux; \
    if [ "${INSTALL_RUST}" = "1" ]; then \
      curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \
        | sh -s -- -y --profile minimal --default-toolchain "${RUST_TOOLCHAIN}" --no-modify-path; \
      rustc --version; \
      cargo --version; \
    fi

WORKDIR /work
