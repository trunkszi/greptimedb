"""Check the public repository policy and verification dispatch."""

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


def test_verify_reports_all_valid_gates_for_unknown_gate(tmp_path, policy):
    request = VerifyRequest(tmp_path, tmp_path, "clang-glibc-debug", "bogus", all_targets=True)
    with pytest.raises(ValueError, match=r"^Unknown verification gate: bogus; choose all, analyzer, contracts, tier1$"):
        policy.verify_hook(request)


@pytest.mark.parametrize(
    ("gate", "expected_calls"),
    [
        ("all", ["check-source-contracts.sh", "analyzer"]),
        ("tier1", ["check-source-contracts.sh", "analyzer"]),
        ("contracts", ["check-source-contracts.sh"]),
        ("analyzer", ["analyzer"]),
    ],
)
def test_verify_routes_requested_gate(tmp_path, monkeypatch, policy, gate, expected_calls):
    calls = []

    class Output:
        def run_command(self, argv, **kwargs):
            calls.append(argv[1].name)

    def analyzer(request):
        calls.append("analyzer")
        return VerifyGateResult(request.gate, request.preset, str(request.build_dir), ("coverage",), {"checked": 3})

    monkeypatch.setattr(verify_hooks, "run_analyzer", analyzer)
    request = VerifyRequest(tmp_path, tmp_path, "clang-glibc-debug", gate, all_targets=True, out=Output())
    result = policy.verify_hook(request)
    expected_summary = {}
    if gate != "analyzer":
        expected_summary["contracts"] = str(tmp_path / ".github/scripts/check-source-contracts.sh")
    if gate != "contracts":
        expected_summary["checked"] = 3
    assert calls == expected_calls
    assert result.summary == expected_summary
    assert result.artifacts == (() if gate == "contracts" else ("coverage",))
