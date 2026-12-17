#!/usr/bin/env bash
# Provision reflection toolchains and resolve the public dependency overlay.
set -euo pipefail

detect_distro_tag() {
    local distro="ubuntu22"
    if [[ -r /etc/os-release ]]; then
        local id="" id_like=""
        id="$(awk -F= '$1=="ID"{gsub(/"/,"",$2); print $2}' /etc/os-release)"
        id_like="$(awk -F= '$1=="ID_LIKE"{gsub(/"/,"",$2); print $2}' /etc/os-release)"
        local identity=" ${id} ${id_like} "
        if [[ "$identity" == *" alinux "* ]]; then distro="alinux3"
        elif [[ "$identity" == *" amzn "* ]]; then distro="amazonlinux2"
        elif [[ "$identity" =~ [[:space:]](rhel|rocky|centos|almalinux|fedora)[[:space:]] ]]; then distro="centos7"
        fi
    fi
    printf '%s\n' "$distro"
}

fetch() {
    if [[ -s "$2" ]]; then return 0; fi
    curl --fail --location --retry 3 --connect-timeout 30 --output "$2" "$1"
}

install_one_toolchain() {
    local tc="$1"
    local root="${TOOLCHAIN_ROOT:-$HOME/.local/toolchain}/$tc"
    local cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/toolchains"
    local compiler_name="" compiler_repo="" target_triple=""
    case "$tc" in
        gcc-glibc) compiler_name=x86_64-unknown-linux-gnu-g++; compiler_repo=gcc-cross; target_triple=x86_64-unknown-linux-gnu ;;
        clang-glibc) compiler_name=clang++; compiler_repo=clang-cross; target_triple=x86_64-unknown-linux-gnu ;;
        gcc-musl) compiler_name=x86_64-unknown-linux-musl-g++; compiler_repo=gcc-cross; target_triple=x86_64-unknown-linux-musl ;;
        clang-musl) compiler_name=x86_64-unknown-linux-musl-clang++; compiler_repo=clang-cross; target_triple=x86_64-unknown-linux-musl ;;
        *) echo "Unsupported toolchain: $tc" >&2; return 2 ;;
    esac
    if [[ ! -x "$root/bin/$compiler_name" ]]; then
        mkdir -p "$cache_dir"
        local distro_tag asset url unpack executable
        distro_tag="${TOOLCHAIN_DISTRO:-$(detect_distro_tag)}"
        asset="${target_triple}-${distro_tag}.tar.xz"
        url="https://github.com/trunkszi/${compiler_repo}/releases/download/v0.0.1/${asset}"
        fetch "$url" "$cache_dir/${tc}-${asset}"
        fetch "${url}.sha256" "$cache_dir/${tc}-${asset}.sha256"
        printf '%s  %s\n' "$(awk '{print $1}' "$cache_dir/${tc}-${asset}.sha256")" "$cache_dir/${tc}-${asset}" | sha256sum --check
        unpack="$(mktemp -d "$cache_dir/unpack.XXXXXX")"
        tar -xJf "$cache_dir/${tc}-${asset}" -C "$unpack"
        chmod -R u+w "$unpack"
        executable="$(find "$unpack" -path "*/bin/$compiler_name" -print -quit)"
        mkdir -p "$root"
        cp -a "${executable%/bin/*}/." "$root/"
        chmod -R u+w "$root"
        rm -rf "$unpack"
    fi
    if [[ "$tc" == clang-glibc ]]; then
        local sysroot="$root/x86_64-unknown-linux-gnu/sysroot"
        chmod u+w "$root" "$root/bin" "$root/bin/clang.cfg" "$root/bin/clang++.cfg" 2>/dev/null || true
        printf '%s\n' "--sysroot=$sysroot" "--gcc-toolchain=$root" > "$root/bin/clang.cfg"
        printf '%s\n' "--sysroot=$sysroot" "--gcc-toolchain=$root" '-stdlib=libc++' \
            "-Wl,-rpath,$sysroot/usr/lib" "-Wl,-rpath,$root/lib/x86_64-unknown-linux-gnu" \
            > "$root/bin/clang++.cfg"
    fi
    "$root/bin/$compiler_name" --version | head -n 1
}

configure_vcpkg_ssh() {
    local key_content="${VCPKG_DEPLOY_KEY:-}"
    if [[ -z "$key_content" ]]; then
        return 1
    fi
    mkdir -p "$HOME/.ssh"
    chmod 700 "$HOME/.ssh"
    if [[ ! -f "$HOME/.ssh/known_hosts" ]] || ! grep -q '^github\.com ' "$HOME/.ssh/known_hosts"; then
        ssh-keyscan -t ed25519 github.com >> "$HOME/.ssh/known_hosts" 2>/dev/null
        chmod 644 "$HOME/.ssh/known_hosts"
    fi
    local key_file="$HOME/.ssh/ci_vcpkg_key"
    printf '%s\n' "$key_content" > "$key_file"
    chmod 600 "$key_file"
    if [[ ! -f "$HOME/.ssh/config" ]] || ! grep -q '^Host github-ci-vcpkg$' "$HOME/.ssh/config"; then
        cat >> "$HOME/.ssh/config" <<EOF
Host github-ci-vcpkg
    HostName github.com
    User git
    IdentityFile $key_file
    IdentitiesOnly yes
    StrictHostKeyChecking yes
EOF
        chmod 600 "$HOME/.ssh/config"
    fi
    export GIT_SSH_COMMAND="ssh -F $HOME/.ssh/config -o UserKnownHostsFile=$HOME/.ssh/known_hosts -o BatchMode=yes -o ConnectTimeout=15"
    return 0
}

resolve_overlay_ports() (
    local overlay_ref="${TRUNKSZI_VCPKG_OVERLAY_REF-b8cfd4b96924dab2cfd8844246d87daa967da383}"
    local TRUNKSZI_VCPKG_OVERLAY_URL="https://github.com/trunkszi/vcpkg.git"
    if [[ ! "$overlay_ref" =~ ^[0-9a-f]{40}$ ]]; then
        echo "TRUNKSZI_VCPKG_OVERLAY_REF must be a 40-digit lowercase commit SHA" >&2
        return 1
    fi
    if [[ -n "${VCPKG_OVERLAY_PORTS:-}" ]]; then
        printf '%s\n' "$VCPKG_OVERLAY_PORTS"
        return
    fi

    local cache="${TRUNKSZI_CI_CACHE_DIR:-$HOME/.cache/trunkszi-ci}/vcpkg"
    local snapshot="$cache/$overlay_ref" staging actual changes fetch_url="$TRUNKSZI_VCPKG_OVERLAY_URL"
    mkdir -p "$cache" || return
    exec 9>"$cache/$overlay_ref.lock" || return
    flock -w 180 9 || return
    if [[ ! -e "$snapshot" && ! -L "$snapshot" ]]; then
        if configure_vcpkg_ssh; then
            fetch_url="git@github-ci-vcpkg:trunkszi/vcpkg.git"
        fi
        staging="$(mktemp -d "$cache/.checkout.XXXXXXXX")" || return
        trap 'rm -rf -- "$staging"' EXIT
        export GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
        git init --quiet "$staging" &&
            git -C "$staging" -c credential.helper= fetch --quiet --no-tags --depth=1 "$fetch_url" "$overlay_ref" &&
            git -C "$staging" checkout --quiet --detach FETCH_HEAD &&
            actual="$(git -C "$staging" rev-parse --verify HEAD)" &&
            [[ "$actual" == "$overlay_ref" ]] &&
            mv -T -- "$staging" "$snapshot" || return 1
    fi
    if [[ -L "$snapshot" || ! -d "$snapshot/.git" ]] ||
        ! actual="$(git -C "$snapshot" rev-parse --verify HEAD)" ||
        [[ "$actual" != "$overlay_ref" ]] ||
        ! changes="$(git -C "$snapshot" status --porcelain --untracked-files=all --ignored)" ||
        [[ -n "$changes" ]]; then
        echo "Invalid vcpkg overlay snapshot: $snapshot" >&2
        return 1
    fi
    printf '%s\n' "$snapshot"
)

main() {
    mkdir -p "$HOME/.cache/vcpkg/archives" "$HOME/.cache/ccache"
    local toolchain="${GREPTIMEDB_TOOLCHAIN:-${GRPCXX_TOOLCHAIN:-gcc-glibc}}"
    install_one_toolchain "$toolchain"
    if [[ "$toolchain" != gcc-glibc ]]; then install_one_toolchain gcc-glibc; fi
    VCPKG_OVERLAY_PORTS="$(resolve_overlay_ports)"
    export VCPKG_OVERLAY_PORTS
    if [[ -n "${GITHUB_ENV:-}" ]]; then
        printf 'VCPKG_OVERLAY_PORTS=%s\n' "$VCPKG_OVERLAY_PORTS" >> "$GITHUB_ENV"
    fi
}
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
