"""Check the public repository policy and verification dispatch."""

from dataclasses import replace

import pytest

from cli import verify_hooks
from cli.engine_contract import VerifyGateResult, VerifyRequest, load_repo_spec
from cli.preset import resolve_preset


@pytest.fixture
def policy(monkeypatch):
    for key in ("TOOLCHAIN_ROOT", "UARCH_TOOLCHAIN_ROOT", "CLANG_TIDY_BIN"):
        monkeypatch.delenv(key, raising=False)
    return load_repo_spec()


def test_policy_resolves_debug_and_sanitizer_presets(policy):
    assert policy.name == "greptimedb"
    assert policy.cmake_options == {"tests": "GREPTIMEDB_BUILD_TESTING", "bench": "GREPTIMEDB_BUILD_BENCHMARKS"}
    assert resolve_preset(debug=True, compiler="gcc-musl", spec=policy) == "gcc-musl-debug"
    assert resolve_preset(dev=True, spec=policy) == "clang-glibc-asan-ubsan"
    with pytest.raises(ValueError, match="RelWithDebInfo"):
        resolve_preset(relwithdebinfo=True, spec=policy)


def test_verify_routes_contracts_before_all_analyzer_work(tmp_path, monkeypatch, policy):
    calls = []

    class Output:
        def run_command(self, argv, **kwargs):
            calls.append(argv[1].name)

    def analyzer(request):
        calls.append("analyzer")
        return VerifyGateResult(request.gate, request.preset, str(request.build_dir), ("coverage",), {"checked": 3})

    monkeypatch.setattr(verify_hooks, "run_analyzer", analyzer)
    req = VerifyRequest(tmp_path, tmp_path, "clang-glibc-debug", "tier1", all_targets=True, out=Output())
    result = policy.verify_hook(req)
    assert calls == ["check-source-contracts.sh", "analyzer"]
    assert result.artifacts == ("coverage",) and result.summary["checked"] == 3
    calls.clear()
    assert policy.verify_hook(replace(req, gate="analyzer")).artifacts == ("coverage",)
    assert calls == ["analyzer"]
