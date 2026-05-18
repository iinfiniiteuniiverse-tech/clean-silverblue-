# SPDX-FileCopyrightText: Fedora Atomic Desktops maintainers
# SPDX-License-Identifier: MIT
#
# Containerfile to build Fedora Atomic Desktop bootable container images using
# bootc-base-imagectl
#
# Usage:
#   podman build --security-opt=label=disable --cap-add=all --device /dev/fuse \
#       --build-arg-file build-args-silverblue.conf -v $PWD:/run/src -t localhost/silverblue .
#
# Note: The -v $PWD:/run/src mount is required for the oci-archive output.
# See https://github.com/containers/buildah/issues/5952

# Overridden by build-args-<variant>.conf
ARG BUILDER_IMG=overridden

FROM ${BUILDER_IMG} as builder

ARG VARIANT=overridden
ARG VERSION=overridden
ARG MUTATE_OS_RELEASE=overridden
ARG DESCRIPTION=overridden

COPY . /src
RUN chmod -R a=rX,u+w /src

# Remove any leftover libdnf lockfile from interrupted runs
RUN --mount=type=cache,rw,id=atomic-desktop-build-cache,target=/cache \
    rm -rf /cache/cache/*lock*

# WIP to add support for package excludes
# See: https://gitlab.com/fedora/bootc/base-images/-/merge_requests/540
COPY bootc-base-imagectl /usr/libexec/bootc-base-imagectl

# Build the rootfs using bootc-base-imagectl
RUN --mount=type=cache,rw,id=atomic-desktop-build-cache,target=/cache \
    --mount=type=secret,id=yumrepos,target=/etc/yum.repos.d/secret.repo \
    /src/build-rootfs --srcdir=/src make-rootfs --target-rootfs /target-rootfs

# Rechunk rootfs using chunkah
# - Use more layers (128)
# - Ignore legacy ostree folders
FROM quay.io/coreos/chunkah AS chunkah
RUN --mount=from=builder,src=/target-rootfs,target=/chunkah,ro \
    --mount=type=bind,target=/run/src,rw \
        chunkah build \
            --max-layers 128 \
            --prune /ostree \
            --prune /sysroot/ostree \
            > /run/src/out.ociarchive

# Create the final image from the rechunked oci-archive
FROM oci-archive:./out.ociarchive

ARG VERSION=overridden
ARG VARIANT=overridden
ARG DESCRIPTION=overridden

# Cleanup the ociarchive file
RUN --mount=type=bind,from=builder,target=/var/tmp \
    --mount=type=bind,target=/run/src,rw \
    rm -f /run/src/out.ociarchive

# Setup labels and other metadata
LABEL containers.bootc=1
LABEL org.opencontainers.image.title="${DESCRIPTION}"
LABEL org.opencontainers.image.version="${VERSION}"
LABEL org.opencontainers.image.description="${DESCRIPTION}"
LABEL org.opencontainers.image.source="https://forge.fedoraproject.org/atomic-desktops/config"
LABEL org.opencontainers.image.licenses="MIT"
LABEL quay.expires-after="4w"
ENV container=oci
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
