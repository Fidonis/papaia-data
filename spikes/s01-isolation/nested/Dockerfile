# Nested engine with gVisor for the stand-in runs of S1, S11 and S13.
#
# The maintainer's host may not get a new container runtime (no change to the
# engine configuration). This image carries its own engine with runsc
# registered; it runs as a privileged container, so only the engine inside it
# is configured. Results from it are "gegen Nachbau geprüft": nested in the
# Docker Desktop VM, arm64, not a reference host.
FROM docker@sha256:aa3df78ecf320f5fafdce71c659f1629e96e9de0968305fe1de670e0ca9176ce

ARG GVISOR_RELEASE=20261102
ARG GVISOR_SHA512_AARCH64=574b5775b4417618f63c8506e6bb237e370df85722832a5d0c3831382155e55e59d4cfa993a1e9bbe1b1cf04346ffd48b20aaa879c6ed9a52c680f762fd19980
ARG GVISOR_SHA512_X86_64=

SHELL ["/bin/ash", "-euo", "pipefail", "-c"]
# hadolint ignore=DL3018
RUN apk add --no-cache python3 bash curl coreutils \
 && arch="$(uname -m)" \
 && case "$arch" in aarch64) sum="$GVISOR_SHA512_AARCH64";; x86_64) sum="$GVISOR_SHA512_X86_64";; esac \
 && [ -n "$sum" ] \
 && curl -fsSL -o /tmp/gvisor.tar.bz2 "https://storage.googleapis.com/gvisor/releases/release/${GVISOR_RELEASE}/${arch}/gvisor.tar.bz2" \
 && echo "${sum}  /tmp/gvisor.tar.bz2" | sha512sum -c - \
 && mkdir -p /opt/gvisor && tar -xjf /tmp/gvisor.tar.bz2 -C /opt/gvisor && rm /tmp/gvisor.tar.bz2 \
 && install -m 0755 /opt/gvisor/runsc /opt/gvisor/containerd-shim-runsc-v1 /usr/local/bin/ \
 && cp -r /opt/gvisor/gvisor-bin /usr/local/bin/gvisor-bin \
 && mkdir -p /etc/docker \
 && printf '%s\n' '{"runtimes":{"runsc":{"path":"/usr/local/bin/runsc","runtimeArgs":["--platform=systrap"]},"runsc-hardened":{"path":"/usr/local/bin/runsc","runtimeArgs":["--platform=systrap","--oci-seccomp"]}}}' > /etc/docker/daemon.json
ENV DOCKER_TLS_CERTDIR=
