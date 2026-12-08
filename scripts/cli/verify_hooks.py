"""Run SDK-specific source and analyzer gates."""

from .engine_contract import VerifyGateResult, VerifyRequest
from .tidy_analyzer import run_analyzer

_GATES = ("all", "analyzer", "contracts", "tier1")


def greptimedb_verify_hook(request: VerifyRequest) -> VerifyGateResult:
    if request.gate not in _GATES:
        raise ValueError(f"Unknown verification gate: {request.gate}; choose {', '.join(_GATES)}")
    artifacts, summary = (), {}
    if request.gate != "analyzer":
        gate = request.project_root / ".github/scripts/check-source-contracts.sh"
        if request.list_only:
            request.out.info("Source contracts", target=str(gate))
        else:
            request.out.run_command(["bash", gate], cwd=request.project_root)
        summary["contracts"] = str(gate)
    if request.gate != "contracts":
        result = run_analyzer(request)
        artifacts = result.artifacts
        summary.update(result.summary)
    return VerifyGateResult(request.gate, request.preset, str(request.build_dir), artifacts, summary)
