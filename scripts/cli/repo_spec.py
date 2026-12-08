"""Configure the shared CLI for the GreptimeDB C++ SDK."""

from .engine_contract import RepoSpec
from .verify_hooks import greptimedb_verify_hook

REPO_SPEC = RepoSpec(
    name="greptimedb",
    description="GreptimeDB C++ SDK",
    cmake_options={"tests": "GREPTIMEDB_BUILD_TESTING", "bench": "GREPTIMEDB_BUILD_BENCHMARKS"},
    sanitizer_cache_var=None,
    toolchain_cache_var=None,
    supports_relwithdebinfo=False,
    tool_env_overrides={
        "clang-tidy": ("GREPTIMEDB_CLANG_TIDY_BIN", "CLANG_TIDY"),
        "clang-format": ("GREPTIMEDB_CLANG_FORMAT_BIN",),
        "toolchain_root": ("GREPTIMEDB_TOOLCHAIN_ROOT",),
    },
    format_roots=("src", "tests", "benches", "examples"),
    doc_default_paths=("README.md", "README.zh-CN.md"),
    verify_hook=greptimedb_verify_hook,
)
