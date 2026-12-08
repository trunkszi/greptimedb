"""Stage sources so stock clang-tidy can parse around P2996 annotations."""

import json
import os
import re
from pathlib import Path

from . import utils


def strip_reflection_annotations(text: str) -> str:
    """Keep source positions stable while removing only P2996 annotation attributes."""
    result, index, size = list(text), 0, len(text)
    while index < size:
        if token := re.match(r'//[^\n]*|/\*[\s\S]*?\*/|(?:u8|u|U|L)?R"([^ ()\\\t\r\n]*)\(', text[index:]):
            if token.group(1) is not None:
                end = text.find(")" + token.group(1) + '"', index + token.end())
                index = size if end < 0 else end + len(token.group(1)) + 2
            else:
                index += token.end()
            continue
        prefix = re.match(r"(?:u8|u|U|L)(?=['\"])", text[index:])
        if prefix:
            index += prefix.end()
        is_sep = not prefix and text[index] == "'" and 0 < index < size - 1
        if is_sep and text[index - 1].isalnum() and text[index + 1].isalnum():
            index += 1
            continue
        if text[index] in "\"'":
            quote, index = text[index], index + 1
            while index < size:
                if text[index] == quote:
                    index += 1
                    break
                index += 2 if text[index] == "\\" else 1
            continue
        if not (start := re.match(r"\[\[\s*=", text[index:])):
            index += 1
            continue
        begin, index, depth = index, index + start.end(), 0
        while index < size:
            if token := re.match(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/', text[index:]):
                index += token.end()
                continue
            if depth == 0 and text.startswith("]]", index):
                index += 2
                for pos in range(begin, index):
                    if result[pos] not in "\r\n":
                        result[pos] = " "
                break
            depth += (text[index] == "[") - (text[index] == "]")
            index += 1
        else:
            raise ValueError("Unterminated reflection annotation")
    return "".join(result)


def _include_roots(entries: list[dict]) -> set[Path]:
    roots: set[Path] = set()
    for entry in entries:
        arguments = iter(entry["arguments"])
        for arg in arguments:
            for flag in ("-isystem", "-iquote", "-I"):
                if arg == flag or arg.startswith(flag):
                    value = next(arguments, "") if arg == flag else arg[len(flag) :]
                    candidate = (Path(entry["directory"]) / value).resolve()
                    if value and candidate.is_dir():
                        roots.add(candidate)
                    break
    return roots


def _mirror_files(root: Path, destination: Path):
    for current, dirs, names in os.walk(root, followlinks=True):
        cpath = Path(current)
        if cpath.resolve().is_relative_to(destination.resolve()):
            dirs.clear()
            continue
        anc = {p.resolve() for p in cpath.parents} | {cpath.resolve()}
        dirs[:] = [
            n
            for n in dirs
            if not n.startswith(".") and n not in {"build", "__pycache__"} and (cpath / n).resolve() not in anc
        ]
        for name in names:
            yield cpath / name


def stage_sources(entries: list[dict], destination: Path) -> list[dict]:
    """Mirror annotation-bearing include trees as well as selected project sources."""
    root, mirror = utils.PROJECT_ROOT.resolve(), destination / "source"
    roots = {root / name for name in ("src", "tests", "examples", "benches") if (root / name).is_dir()}
    suffixes = {".h", ".hpp", ".hh", ".hxx", ".cc", ".cpp", ".inc", ".ipp", ".tpp"}
    for d in _include_roots(entries) - roots:
        if any(f.suffix in suffixes and re.search(rb"\[\[\s*=", f.read_bytes()) for f in _mirror_files(d, destination)):
            roots.add(d)
    if (root / ".clang-tidy").is_file():
        mirror.mkdir(parents=True, exist_ok=True)
        (mirror / ".clang-tidy").write_bytes((root / ".clang-tidy").read_bytes())
    rewrites: dict[Path, Path] = {}
    for number, original in enumerate(sorted(roots)):
        in_repo = original.is_relative_to(root)
        target = mirror / original.relative_to(root) if in_repo else destination / "includes" / str(number)
        rewrites[original] = target
        for file in _mirror_files(original, destination):
            output = target / file.relative_to(original)
            output.parent.mkdir(parents=True, exist_ok=True)
            data = file.read_bytes()
            if file.suffix in suffixes:
                text = data.decode()
                if "uarch" in file.parts:
                    text = tidy_uarch_compat(file.as_posix().rsplit("/uarch/", 1)[1], text)
                text = tidy_bit_members(text)
                if re.search(r"\[\[\s*=", text):
                    text = strip_reflection_annotations(text)
                data = text.encode()
            output.write_bytes(data)
    (destination / "paths.json").write_text(json.dumps({str(k): str(v) for k, v in rewrites.items()}))

    def remap(value: str, directory: str) -> str:
        absolute = (Path(directory) / value).resolve()
        for original in sorted(rewrites, key=lambda p: len(p.parts), reverse=True):
            if absolute.is_relative_to(original):
                return str(rewrites[original] / absolute.relative_to(original))
        return value

    translated = []
    for entry in entries:
        arguments = iter(entry["arguments"])
        result: list[str] = []
        for arg in arguments:
            for flag in ("-isystem", "-iquote", "-I"):
                if arg == flag:
                    result.extend([flag, remap(next(arguments), entry["directory"])])
                elif arg.startswith(flag):
                    result.append(flag + remap(arg[len(flag) :], entry["directory"]))
                else:
                    continue
                break
            else:
                result.append(remap(arg, entry["directory"]) if arg == entry["file"] else arg)
        translated.append({**entry, "file": remap(entry["file"], entry["directory"]), "arguments": result})
    return translated


def tidy_bit_members(text: str) -> str:
    """Retain annotated bit descriptors when stock Clang cannot reflect their members."""
    annotation = r"\[\[=\s*(?:uarch::)?(?:bits::)?(?P<kind>Flag|Field)\{(?P<args>[^}]+)\}\s*\]\]"
    declaration = r"[\w:<>]+\s+(?P<name>\w+)"

    def member(match):
        low, *width = (part.strip() for part in match["args"].split(","))
        descriptor = f"{low}, {width[0] if width else '1'}, {'true' if match['kind'] == 'Flag' else 'false'}"
        name = match["name"]
        return (
            match[0]
            + f" static constexpr uarch::bits::StagedMember<decltype({name})> TidyMember_{name}{{{descriptor}}};"
        )

    for pattern in (annotation + r"\s+" + declaration + r"[^;]*;", declaration + r"\s*" + annotation + r"[^;]*;"):
        text = re.sub(pattern, member, text)
    return re.sub(r"\^\^([\w:]*Spec)::(\w+)", r"\1::TidyMember_\2", text)


def tidy_uarch_compat(relative: str, text: str) -> str:
    """Bypass reflection proofs only in analyzer copies; retain runtime bit operations."""
    layout = """#pragma once
#include <cstddef>
#include <cstdint>
#include <string_view>
#include <type_traits>
namespace uarch::layout {
struct register_leaf_tag {}; inline constexpr register_leaf_tag register_leaf{};
enum class AbiClass : std::uint8_t { None, Integer, Sse, Memory };
struct AbiShape { AbiClass lo{AbiClass::Integer}, hi{AbiClass::Integer}; std::uint8_t registers{2}; };
template<class T> consteval AbiShape sysv_classify() { return {}; }
template<class T> consteval AbiShape aapcs64_classify() { return {}; }
"""
    concepts = "NoPadding RegisterPassable RegisterLeaf ZeroRegisterCapability GprPair CacheLineDense CacheLineSized IsolatedSized CallTrivial"
    layout += "\n".join(f"template<class T, auto... A> concept {name} = true;" for name in concepts.split())
    functions = "assert_no_padding assert_register_pass assert_gpr_pair assert_layout assert_cache_line assert_isolated check_layout"
    layout += "\n" + "\n".join(
        f"template<class T, auto... A> consteval bool {name}() {{ return true; }}" for name in functions.split()
    )
    layout += "\ntemplate<class T, auto... A> consteval std::string_view layout_report() { return {}; }\n}\n"
    if relative == "core/layout/abi_class.hpp":
        return layout
    if relative in {f"core/layout/{name}.hpp" for name in ["assertions", "no_padding", "register_passable"]}:
        return "#pragma once\n#include <uarch/core/layout/abi_class.hpp>\n"
    if relative == "core/reflect.hpp":
        return "#pragma once\n"
    if relative == "core/layout/soa_columns.hpp":
        return "#pragma once\n#include <cstddef>\nnamespace uarch::layout { template<class T, auto... M> concept SoaMember = true; template<class T, std::size_t N> class SoaColumns; }\n"
    if relative == "core/flow/reduce_lanes.hpp":
        return text.replace(
            "template for (constexpr auto lane : detail::lane_indices<N>)",
            "for (std::size_t lane = 0; lane < N; ++lane)",
        )
    if relative == "tiers/tier_id.hpp":
        entries = re.findall(r"(\w+)\[\[=\s*(TierMeta\{[^}]+\})\]\]", text)
        if not entries:
            raise ValueError("Cannot stage uarch tier metadata: unsupported declaration layout")
        start, end = text.index("namespace detail {"), text.index("}  // namespace detail")
        metadata = "inline constexpr std::array kMetadata{" + ",".join(value for _, value in entries) + "};\n"
        ids = "inline constexpr std::array kTierIds{" + ",".join("TierId::" + name for name, _ in entries) + "};\n"
        return text[:start] + "namespace detail {\n" + metadata + ids + text[end:]
    if relative == "arch/tier.hpp":
        pattern = r"template for \(constexpr auto e[^\n]+\) \{\s*if \(self.id_ == \[:e:\]\)\s*return [^;]+;\s*\}"
        names = ["Scalar", "X86V3", "X86V3SlowPdep", "X86V4", "Aarch64Neon"]
        cases = (
            "switch (self.id_) {"
            + "".join(
                f"case tiers::TierId::{name}: return std::forward<Visitor>(visitor)(detail::TokenFactory::make<{name}>());"
                for name in names
            )
            + "}"
        )
        return re.sub(pattern, lambda _: cases, text)
    if relative in {"core/bits/bit_word.hpp", "core/bits/bit_pattern.hpp"}:
        if relative.endswith("bit_word.hpp"):
            begin, end = text.index("template <class Spec>"), text.index("class BitWord {")
            text = (
                text[:begin]
                + """template<class Spec> consteval std::string audit_spec() { return {}; }
template<class T> struct StagedMember { using Value = T; unsigned low, width; bool flag; constexpr bool operator==(const StagedMember&) const = default; };
namespace detail {
template<class Spec, auto M> concept OwnMember = true;
template<class Spec, auto M> consteval auto Descriptor() { return M; }
template<auto M> using MemberValue = typename decltype(M)::Value;
}
template<class Spec>
"""
                + text[end:]
            )
        text = text.replace("std::meta::info", "auto")
        text = text.replace(
            "static_assert(audit_spec<Spec>().empty(), reflect::freeze_string(audit_spec<Spec>()));",
            "static_assert(audit_spec<Spec>().empty());",
        )
        text = re.sub(
            r"reflect::annotation_count_of<(Flag|Field)>\((\w+)\)",
            lambda m: f"({m[2]}.flag ? {('1 : 0' if m[1] == 'Flag' else '0 : 1')})",
            text,
        )
    return text
