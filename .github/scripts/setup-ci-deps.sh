#!/usr/bin/env bash
# Provision build toolchains and missing overlay ports without rebuilding packages.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/setup-vcpkg-overlay.sh"
main() {
    mkdir -p "$HOME/.cache/vcpkg/archives" "$HOME/.cache/ccache"
    CARES_COMMIT="${CARES_COMMIT:-df298f9ab76d1aa99cce139b6555a669265e05e7}"
    NEXORA_COMMIT="${NEXORA_COMMIT:-a55fd422da5b0ff79b5544d99f8edbb7c278223b}"
    GRPCXX_COMMIT="${GRPCXX_COMMIT:-04b3eb401c82cd50af88635ad9d135655bf5f895}"
    local toolchain="${GREPTIMEDB_TOOLCHAIN:-${GRPCXX_TOOLCHAIN:-gcc-glibc}}"
    install_one_toolchain "$toolchain"
    if [[ "$toolchain" != gcc-glibc ]]; then install_one_toolchain gcc-glibc; fi
    local overlay="${VCPKG_OVERLAY_PORTS:-$HOME/.local/vcpkg}"
    mkdir -p "$overlay"
    ensure_uarch_port "$overlay"
    ensure_uring_port "$overlay"
    ensure_c_ares_single_thread_port "$overlay"
    ensure_cares_port "$overlay"
    ensure_aws_lc_port "$overlay"
    ensure_nexora_port "$overlay"
    ensure_abseil_port "$overlay"
    ensure_protobuf_port "$overlay"
    ensure_fory_port "$overlay"
    ensure_grpcxx_port "$overlay"
}
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
