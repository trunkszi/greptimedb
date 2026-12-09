"""Manifest contracts, native generator selection and overlay preservation."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    ("preset", "toolchain", "triplet"),
    [
        ("gcc-glibc", "gcc-glibc", "x64-linux-gcc-glibc"),
        ("clang-glibc", "clang-glibc", "x64-linux-clang-glibc"),
        ("gcc-musl", "gcc-musl", "x64-linux-gcc-musl"),
        ("clang-musl", "clang-musl", "x64-linux-clang-musl"),
        ("gcc-asan", "gcc-glibc", "x64-linux-gcc-glibc-asan"),
        ("clang-asan", "clang-glibc", "x64-linux-clang-glibc-asan"),
    ],
)
def test_manifest_preset_contract(preset, toolchain, triplet):
    manifest = json.loads((REPOSITORY / "CMakePresets.json").read_text())
    entry = next(p for p in manifest["configurePresets"] if p["name"] == preset)
    cache = entry["cacheVariables"]
    assert manifest["cmakeMinimumRequired"] == {"major": 4, "minor": 0, "patch": 0}
    assert cache["VCPKG_TARGET_TRIPLET"] == triplet
    assert cache["VCPKG_HOST_TRIPLET"] == "x64-linux-gcc-glibc"
    assert cache["VCPKG_CHAINLOAD_TOOLCHAIN_FILE"] == f"${{sourceDir}}/cmake/toolchain/{toolchain}.cmake"
    assert cache["CMAKE_TOOLCHAIN_FILE"].endswith("/.vcpkg/scripts/buildsystems/vcpkg.cmake")
    assert cache["VCPKG_OVERLAY_PORTS"] == "$penv{HOME}/.local/trunkszi-vcpkg"
    assert cache["VCPKG_INSTALLED_DIR"] == "${sourceDir}/build/${presetName}/vcpkg_installed"
    assert cache["CMAKE_MAP_IMPORTED_CONFIG_DEBUG"] == "Release;None;"
    assert cache["CMAKE_CXX_SCAN_FOR_MODULES"] == "OFF"
    assert "detect_container_overflow=0" not in (REPOSITORY / "CMakeLists.txt").read_text()
    if preset == "gcc-asan":
        for name in ("CMAKE_C_FLAGS_DEBUG", "CMAKE_CXX_FLAGS_DEBUG"):
            assert "-fsanitize=address,undefined -fno-sanitize=vptr" in cache[name]
        triplet_text = (REPOSITORY / "cmake/triplets/x64-linux-gcc-glibc-asan.cmake").read_text()
        for name in ("VCPKG_C_FLAGS", "VCPKG_CXX_FLAGS"):
            flags = next(line for line in triplet_text.splitlines() if line.startswith(f"set({name} "))
            assert "-fsanitize=address,undefined -fno-sanitize=vptr" in flags


@pytest.mark.parametrize("present", [True, False])
def test_host_generator_selection(tmp_path, present):
    installed = tmp_path / "installed with spaces"
    host = installed / "x64-linux-gcc-glibc/tools"
    if present:
        for tool in ("grpcxx/protoc-gen-grpcxx", "protobuf/protoc"):
            path = host / tool
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
    script = tmp_path / "host-tools.cmake"
    script.write_text(
        f'set(_VCPKG_INSTALLED_DIR "{installed}")\n'
        'set(VCPKG_HOST_TRIPLET "x64-linux-gcc-glibc")\n'
        f'include("{REPOSITORY}/cmake/GreptimeHostTools.cmake")\n'
        "greptimedb_find_host_tool(plugin tools/grpcxx/protoc-gen-grpcxx)\n"
        "greptimedb_find_host_tool(protoc tools/protobuf/protoc)\n"
        f'file(WRITE "{tmp_path}/result.txt" "${{plugin}}\\n${{protoc}}\\n")\n'
    )
    subprocess.run(["cmake", "-P", str(script)], check=True, capture_output=True, text=True)
    actual = (tmp_path / "result.txt").read_text().splitlines()
    assert actual == ([str(host / "grpcxx/protoc-gen-grpcxx"), str(host / "protobuf/protoc")] if present else ["", ""])


def test_port_propagates_host_triplet(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "LICENSE").touch()
    script = tmp_path / "port-host.cmake"
    script.write_text(
        "cmake_minimum_required(VERSION 4.0)\n"
        'set(HOST_TRIPLET "x64-linux-gcc-glibc")\n'
        f'set(mock_source "{source}")\n'
        f'set(CURRENT_PACKAGES_DIR "{tmp_path / "packages"}")\n'
        'set(PORT "greptimedb")\n'
        "function(vcpkg_check_linkage)\nendfunction()\n"
        "function(vcpkg_from_git)\n"
        '  set(${ARGV1} "${mock_source}" PARENT_SCOPE)\n'
        "endfunction()\n"
        "function(vcpkg_cmake_configure)\n"
        '  if(NOT "-DVCPKG_HOST_TRIPLET=${HOST_TRIPLET}" IN_LIST ARGN)\n'
        '    message(FATAL_ERROR "Missing host triplet for protocol generators")\n'
        "  endif()\n"
        "endfunction()\n"
        "function(vcpkg_cmake_install)\nendfunction()\n"
        "function(vcpkg_cmake_config_fixup)\nendfunction()\n"
        "function(vcpkg_install_copyright)\nendfunction()\n"
        f'include("{REPOSITORY / "port/portfile.cmake.in"}")\n'
    )
    subprocess.run(["cmake", "-P", str(script)], check=True, capture_output=True, text=True)


SETUP = REPOSITORY / ".github/scripts/setup-ci-deps.sh"
PUBLIC_OVERLAY = "https://github.com/trunkszi/vcpkg.git"


def _run_setup(env, body="resolve_overlay_ports"):
    script = f'source "{SETUP}"\n{body}'
    return subprocess.run(["bash", "-c", script], env=env, text=True, capture_output=True, check=False)


@pytest.fixture
def overlay_env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return {
        **{key: value for key, value in os.environ.items() if key not in {
            "VCPKG_OVERLAY_PORTS", "TRUNKSZI_VCPKG_OVERLAY_REF", "GITHUB_ENV",
        }},
        "HOME": str(home),
        "TRUNKSZI_CI_CACHE_DIR": str(tmp_path / "cache"),
    }


def test_dependency_setup_uses_overlay_override(tmp_path, overlay_env):
    override = tmp_path / "custom overlay"
    override.mkdir()
    (override / "sentinel").touch()
    github_env = tmp_path / "github-env"
    overlay_env.update(VCPKG_OVERLAY_PORTS=str(override), GITHUB_ENV=str(github_env))
    result = _run_setup(
        overlay_env,
        'install_one_toolchain() { test -d "$HOME/.cache/vcpkg/archives" && test -d "$HOME/.cache/ccache"; }\nmain',
    )
    assert result.returncode == 0, result.stderr
    assert github_env.read_text() == f"VCPKG_OVERLAY_PORTS={override}\n"
    assert list(override.iterdir()) == [override / "sentinel"]
    assert not Path(overlay_env["TRUNKSZI_CI_CACHE_DIR"]).exists()
    assert not (Path(overlay_env["HOME"]) / ".local/vcpkg").exists()


@pytest.mark.parametrize("ref", ["main", "a" * 39, "z" * 40, ""])
def test_invalid_overlay_ref_fails_closed(overlay_env, ref):
    overlay_env["TRUNKSZI_VCPKG_OVERLAY_REF"] = ref
    result = _run_setup(overlay_env)
    assert result.returncode != 0
    assert "40-digit lowercase commit SHA" in result.stderr
    assert not Path(overlay_env["TRUNKSZI_CI_CACHE_DIR"]).exists()


def test_public_snapshot_pins_and_reuses_commit(tmp_path, overlay_env):
    remote = tmp_path / "remote"
    remote.mkdir()
    git = shutil.which("git")
    subprocess.run([git, "init", "-q", str(remote)], check=True)
    port = remote / "port"
    port.write_text("pinned")
    commit = [git, "-C", str(remote), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    subprocess.run([*commit, "add", "port"], check=True)
    subprocess.run([*commit, "commit", "-qm", "snapshot"], check=True)
    ref = subprocess.check_output([git, "-C", str(remote), "rev-parse", "HEAD"], text=True).strip()
    port.write_text("newer")
    subprocess.run([*commit, "commit", "-qam", "newer upstream"], check=True)

    shim_dir = tmp_path / "bin"
    shim_dir.mkdir()
    shim = shim_dir / "git"
    fetch_record = tmp_path / "fetched"
    shim.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\nargs=(\"$@\")\n"
        f'for i in "${{!args[@]}}"; do if [[ "${{args[i]}}" == "{PUBLIC_OVERLAY}" ]]; then\n'
        '  [[ "$GIT_TERMINAL_PROMPT" == 0 && "$GIT_CONFIG_GLOBAL" == /dev/null ]]\n'
        '  [[ " $* " == *"credential.helper="* ]]\n'
        f'  echo "${{args[i+1]}}" >> "{fetch_record}"\n'
        f'  args[i]="file://{remote}"\n'
        'fi; done\n'
        f'exec "{git}" "${{args[@]}}"\n'
    )
    shim.chmod(0o755)
    overlay_env.update(PATH=f"{shim_dir}:{os.environ['PATH']}", TRUNKSZI_VCPKG_OVERLAY_REF=ref)
    result = _run_setup(overlay_env)
    snapshot = Path(overlay_env["TRUNKSZI_CI_CACHE_DIR"]) / "vcpkg" / ref
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(snapshot)
    assert (snapshot / "port").read_text() == "pinned"
    assert _run_setup(overlay_env).stdout.strip() == str(snapshot)
    assert fetch_record.read_text().splitlines() == [ref]

    (snapshot / "port").write_text("unexpected")
    corrupted = _run_setup(overlay_env)
    assert corrupted.returncode != 0
    assert "Invalid vcpkg overlay snapshot" in corrupted.stderr
    missing_ref = "f" * 40
    overlay_env["TRUNKSZI_VCPKG_OVERLAY_REF"] = missing_ref
    assert _run_setup(overlay_env).returncode != 0
    assert not (snapshot.parent / missing_ref).exists()
    assert not list(snapshot.parent.glob(".checkout.*"))
    assert not (Path(overlay_env["HOME"]) / ".local/vcpkg").exists()


@pytest.mark.parametrize("case", ["explicit", "missing", "paths", "manifest-off", "embedded"])
def test_cmake_overlay_path_contract(tmp_path, overlay_env, case):
    first = tmp_path / "first path"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    script = tmp_path / "probe.cmake"
    prefix = ""
    overlays = {
        "explicit": str(first),
        "paths": f"{first}:{second}",
        "missing": str(tmp_path / "absent"),
        "manifest-off": str(tmp_path / "absent"),
        "embedded": str(tmp_path / "absent"),
    }[case]
    if case == "manifest-off":
        prefix = "set(VCPKG_MANIFEST_MODE OFF)\n"
    elif case == "embedded":
        prefix = 'set(CMAKE_SOURCE_DIR "parent")\n'
    script.write_text(
        'cmake_minimum_required(VERSION 4.0)\n'
        f'{prefix}set(VCPKG_OVERLAY_PORTS "{overlays}")\n'
        f'include("{REPOSITORY}/cmake/GreptimedbEnsureVcpkgOverlay.cmake")\n'
        f'file(WRITE "{tmp_path}/resolved" "${{VCPKG_OVERLAY_PORTS}}")\n'
    )
    result = subprocess.run(["cmake", "-P", str(script)], env=overlay_env, text=True, capture_output=True, check=False)
    if case == "missing":
        assert result.returncode != 0
        assert "vcpkg overlay directory does not exist" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert (tmp_path / "resolved").read_text() == (f"{first};{second}" if case == "paths" else overlays)


def test_ci_apt_mirror_fallback_contract():
    import yaml

    text = (REPOSITORY / ".github/workflows/ci.yaml").read_text()
    workflow = yaml.safe_load(text)
    steps = {step["name"]: step["run"] for step in workflow["jobs"]["build-and-test"]["steps"] if "run" in step}
    provision = steps["Install toolchain and resolve public overlay"]
    for option in ('Acquire::Retries "3";', 'Acquire::http::Timeout "15";', 'Acquire::https::Timeout "15";'):
        assert option in provision
    assert provision.count("curl -fsSI --max-time 5") == 2
    assert "[[ -f /etc/apt/apt-mirrors.txt ]]" in provision
    for mirror, priority in [
        ("mirrors.edge.kernel.org", 1),
        ("ubuntu.osuosl.org", 2),
        ("mirror.csclub.uwaterloo.ca", 3),
    ]:
        assert f"https://{mirror}/ubuntu/\\tpriority:{priority}" in provision
    assert provision.index("/etc/apt/apt.conf.d/99ci-network") < provision.index("bash scripts/install-dependencies.sh")
    for forbidden in ("allow-unauthenticated", "AllowInsecureRepositories", "trusted=yes"):
        assert forbidden not in text
    tidy = steps["Install clang-tidy-23"]
    assert "command -v gpg >/dev/null ||" in tidy
    assert tidy.count("apt-get update") == 1
    assert tidy.index("/etc/apt/sources.list.d/llvm.list") < tidy.index("apt-get update")
    assert "apt-get install -y --no-install-recommends clang-tidy-23" in tidy
    assert "/etc/apt/trusted.gpg.d/apt.llvm.org.asc" in tidy
    for shell in steps.values():
        subprocess.run(["bash", "-n"], input=shell, text=True, check=True)
