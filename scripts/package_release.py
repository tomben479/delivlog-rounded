#!/usr/bin/env python3
"""Create and verify a deterministic, evidence-bound release archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path

from validate_release_tag import is_release_candidate_tag
from validate_release_tag import validate as validate_release_metadata
from verify_manual_compatibility import verify as verify_compatibility


ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = ROOT / "build.lock.json"
RELEASE_DIR = ROOT / "release"
MANIFEST_NAME = "MANIFEST.json"
CHECKSUMS_NAME = "CHECKSUMS-SHA256.txt"

USER_BASE_FILES = (
    Path("README.md"),
    Path("LICENSE"),
    Path("LICENSES/Apache-2.0.txt"),
    Path("THIRD-PARTY-NOTICES.md"),
    Path("FONTLOG.txt"),
)

BASE_FILES = (
    Path("README.md"),
    Path("LICENSE"),
    Path("LICENSES/Apache-2.0.txt"),
    Path("THIRD-PARTY-NOTICES.md"),
    Path("FONTLOG.txt"),
    Path("CONTRIBUTING.md"),
    Path("Makefile"),
    Path("project.json"),
    Path("build.lock.json"),
    Path("sources.lock.json"),
    Path("requirements.lock.txt"),
    Path("requirements-dev.lock.txt"),
    Path("docs/RELEASE_CHECKLIST.md"),
    Path("docs/SEMANTIC_POLICY.md"),
    Path("docs/TECHNICAL.md"),
    Path("docs/assets/chromium-ci/browser-gate.png"),
    Path("scripts/package_release.py"),
    Path("scripts/reproducibility_gate.py"),
    Path("scripts/verify_manual_compatibility.py"),
    Path("scripts/validate_release_tag.py"),
    Path("tests/browser_check.html"),
    Path("tests/coretext_check.swift"),
    Path("tests/directwrite_check.cpp"),
    Path("reports/build-report.json"),
    Path("reports/test-report.json"),
    Path("reports/opencc-context-audit.json"),
    Path("reports/frozen-context-audit.json"),
    Path("reports/quality-report.json"),
    Path("reports/namecheck-report.json"),
    Path("reports/manual-compatibility-report.json"),
    Path("reports/reproducibility-report.json"),
    Path("reports/coretext-report.json"),
    Path("reports/directwrite-report.json"),
    Path("reports/browser-report.json"),
    Path("rules/provenance.json"),
)
ENGINE_REPORTS = {
    "CoreText": Path("reports/coretext-report.json"),
    "DirectWrite": Path("reports/directwrite-report.json"),
    "Chromium": Path("reports/browser-report.json"),
}
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"release package gate failed: {message}")


def load_json(relative_path: Path) -> dict[str, object]:
    path = ROOT / relative_path
    require(path.is_file(), f"missing release input: {relative_path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), f"{relative_path} must contain an object")
    return value


def repository_file(relative_path: object, label: str) -> Path:
    require(
        isinstance(relative_path, str) and bool(relative_path),
        f"{label}.path is required",
    )
    relative = Path(relative_path)
    require(not relative.is_absolute(), f"{label}.path must be repository-relative")
    require(".." not in relative.parts, f"{label}.path must not traverse parents")
    resolved_root = ROOT.resolve()
    path = (resolved_root / relative).resolve()
    require(
        path.is_relative_to(resolved_root),
        f"{label}.path escapes the repository",
    )
    require(path.is_file(), f"missing {label}: {relative_path}")
    return path


def verify_artifact_record(
    record: object,
    label: str,
) -> Path:
    require(isinstance(record, dict), f"{label} must be an artifact object")
    path = repository_file(record.get("path"), label)
    expected_hash = record.get("sha256")
    require(
        isinstance(expected_hash, str)
        and SHA256_PATTERN.fullmatch(expected_hash) is not None,
        f"{label}.sha256 is invalid",
    )
    require(
        sha256_file(path) == expected_hash,
        f"{label} hash is stale",
    )
    size = record.get("size")
    require(
        isinstance(size, int)
        and not isinstance(size, bool)
        and size == path.stat().st_size,
        f"{label} size is stale",
    )
    return path


def verify_embedded_artifact_record(
    record: object,
    label: str,
    *,
    expected_path: str | None = None,
) -> None:
    require(
        isinstance(record, dict)
        and set(record) == {"path", "sha256", "size"},
        f"{label} must be an exact embedded artifact record",
    )
    logical_path = record.get("path")
    require(
        isinstance(logical_path, str)
        and bool(logical_path)
        and not Path(logical_path).is_absolute()
        and ".." not in Path(logical_path).parts,
        f"{label}.path must be a safe logical path",
    )
    if expected_path is not None:
        require(logical_path == expected_path, f"{label}.path is unexpected")
    expected_hash = record.get("sha256")
    require(
        isinstance(expected_hash, str)
        and SHA256_PATTERN.fullmatch(expected_hash) is not None,
        f"{label}.sha256 is invalid",
    )
    size = record.get("size")
    require(
        isinstance(size, int)
        and not isinstance(size, bool)
        and size > 0,
        f"{label}.size must be positive",
    )


def iter_artifact_records(
    value: object,
    label: str,
):
    if isinstance(value, dict):
        if {"path", "sha256", "size"} <= set(value):
            yield label, value
            return
        for key, child in value.items():
            yield from iter_artifact_records(child, f"{label}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from iter_artifact_records(child, f"{label}[{index}]")


def locked_fonts(
    lock: dict[str, object],
) -> dict[str, dict[str, object]]:
    require(lock.get("schema_version") == 1, "unsupported build lock schema")
    fonts = lock.get("fonts")
    require(
        isinstance(fonts, dict) and len(fonts) == 1,
        "build lock must contain exactly one public font",
    )
    for filename, expected in fonts.items():
        require(
            isinstance(filename, str)
            and Path(filename).name == filename
            and filename.endswith(".ttf"),
            f"invalid locked font filename: {filename!r}",
        )
        require(
            isinstance(expected, dict)
            and set(expected) == {"sha256", "size", "glyph_count"},
            f"invalid build lock record for {filename}",
        )
    return fonts


def verify_exact_dist(
    fonts: dict[str, dict[str, object]],
) -> list[Path]:
    actual_paths = {
        path.relative_to(ROOT / "dist").as_posix(): path
        for path in (ROOT / "dist").rglob("*")
        if path.is_file() and path.suffix.lower() == ".ttf"
    }
    expected_names = set(fonts)
    actual_names = set(actual_paths)
    require(
        actual_names == expected_names,
        "dist TTF set differs from build.lock.json "
        f"(missing={sorted(expected_names - actual_names)}, "
        f"unexpected={sorted(actual_names - expected_names)})",
    )
    for filename, expected in fonts.items():
        path = actual_paths[filename]
        actual = {
            "sha256": sha256_file(path),
            "size": path.stat().st_size,
        }
        require(
            actual["sha256"] == expected.get("sha256")
            and actual["size"] == expected.get("size"),
            f"{filename} does not match build.lock.json",
        )
    return [
        Path("dist") / filename
        for filename in sorted(fonts)
    ]


def expected_font_records(
    fonts: dict[str, dict[str, object]],
) -> dict[str, dict[str, object]]:
    return {
        filename: {
            "sha256": expected["sha256"],
            "size": expected["size"],
            "glyph_count": expected["glyph_count"],
        }
        for filename, expected in sorted(fonts.items())
    }


def verify_build_report(
    project: dict[str, object],
    fonts: dict[str, dict[str, object]],
) -> None:
    report = load_json(Path("reports/build-report.json"))
    require(report.get("project") == project.get("name"), "stale build report project")
    require(report.get("version") == project.get("version"), "stale build report version")
    require(
        report.get("source_lock") == load_json(Path("sources.lock.json")),
        "build report source lock is stale",
    )
    entries = report.get("fonts")
    require(isinstance(entries, list), "build report has no font records")
    actual = {}
    for entry in entries:
        require(isinstance(entry, dict), "invalid build report font record")
        filename = entry.get("file")
        require(
            isinstance(filename, str) and filename not in actual,
            "duplicate or invalid build report font",
        )
        actual[filename] = {
            "sha256": entry.get("sha256"),
            "size": entry.get("file_size"),
            "glyph_count": entry.get("glyph_count"),
        }
    require(
        actual == expected_font_records(fonts),
        "build report is not bound to the locked font set",
    )


def verify_test_report(fonts: dict[str, dict[str, object]]) -> None:
    report = load_json(Path("reports/test-report.json"))
    require(report.get("schema_version") == 1, "unsupported test report schema")
    require(report.get("status") == "passed", "font regression report did not pass")
    require(report.get("quick") is False, "release cannot use a quick test report")
    require(
        report.get("build_lock_sha256") == sha256_file(LOCK_PATH),
        "test report build lock binding is stale",
    )
    results = report.get("results")
    require(isinstance(results, dict) and bool(results), "test report has no results")
    actual_fonts = {}
    for profile, result in results.items():
        require(isinstance(result, dict), f"invalid test result: {profile}")
        filename = result.get("font")
        require(
            isinstance(filename, str) and filename not in actual_fonts,
            f"duplicate or invalid test-report font: {filename!r}",
        )
        actual_fonts[filename] = {
            "sha256": result.get("font_sha256"),
            "glyph_count": result.get("glyph_count"),
        }
    require(
        actual_fonts
        == {
            filename: {
                "sha256": expected["sha256"],
                "glyph_count": expected["glyph_count"],
            }
            for filename, expected in fonts.items()
        },
        "test report font bindings do not match build.lock.json",
    )
    for profile, result in results.items():
        for key in ("shaping_cases", "cluster_cases", "semantic_cases"):
            require(
                isinstance(result.get(key), int)
                and not isinstance(result.get(key), bool)
                and result[key] > 0,
                f"test result {profile} has no {key}",
            )


def verify_context_reports(
    lock: dict[str, object],
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    frozen = load_json(Path("reports/frozen-context-audit.json"))
    require(frozen.get("schema_version") == 2, "unsupported frozen audit schema")
    require(frozen.get("status") == "passed", "frozen context audit did not pass")
    frozen_inputs = frozen.get("inputs")
    require(isinstance(frozen_inputs, dict), "frozen audit has no bound inputs")
    expected_frozen_input_keys = {
        "base_font",
        "build_lock",
        "font",
        "harness",
        "harness_dependencies",
        "rules",
        "rules_provenance",
        "sources_lock",
    }
    require(
        set(frozen_inputs) == expected_frozen_input_keys,
        "frozen audit input contract is incomplete",
    )
    expected_frozen_rule_keys = {
        "fallback_characters",
        "regional_characters",
        "regional_phrases",
        "regression_phrases",
        "semantic_overrides",
        "stage_characters",
        "stage_phrases",
        "stage_unsupported_phrases",
    }
    require(
        isinstance(frozen_inputs["rules"], dict)
        and set(frozen_inputs["rules"]) == expected_frozen_rule_keys,
        "frozen audit rule input contract is incomplete",
    )
    require(
        isinstance(frozen_inputs["harness_dependencies"], dict)
        and set(frozen_inputs["harness_dependencies"])
        == {"build_fonts", "test_fonts"},
        "frozen audit harness dependency contract is incomplete",
    )
    frozen_input_paths = set()
    frozen_artifact_count = 0
    for label, record in iter_artifact_records(
        frozen_inputs,
        "frozen.inputs",
    ):
        frozen_input_paths.add(
            verify_artifact_record(record, label).relative_to(ROOT.resolve())
        )
        frozen_artifact_count += 1
    require(
        frozen_artifact_count == 16,
        "frozen audit input artifact count changed",
    )
    require(
        frozen_inputs["build_lock"].get("sha256") == sha256_file(LOCK_PATH),
        "frozen audit is not bound to the current build lock",
    )
    require(
        frozen_inputs["font"].get("path")
        == f"dist/{next(iter(fonts))}"
        and frozen_inputs["font"].get("sha256")
        == next(iter(fonts.values()))["sha256"]
        and frozen_inputs["font"].get("size")
        == next(iter(fonts.values()))["size"]
        and frozen_inputs["font"].get("glyph_count")
        == next(iter(fonts.values()))["glyph_count"],
        "frozen audit is not bound to the locked font",
    )
    frozen_platform = frozen.get("platform")
    require(
        isinstance(frozen_platform, dict)
        and {
            "fonttools": frozen_platform.get("fonttools"),
            "uharfbuzz": frozen_platform.get("uharfbuzz"),
        }
        == lock.get("dependencies"),
        "frozen audit dependencies do not match build.lock.json",
    )
    sources = load_json(Path("sources.lock.json"))
    source_opencc = sources.get("opencc")
    require(isinstance(source_opencc, dict), "sources.lock OpenCC record is invalid")
    provenance = load_json(Path("rules/provenance.json"))
    require(
        frozen.get("opencc_commit") == source_opencc.get("commit"),
        "frozen audit OpenCC commit does not match sources.lock.json",
    )
    require(
        provenance.get("opencc_commit") == source_opencc.get("commit"),
        "rules provenance OpenCC commit does not match sources.lock.json",
    )
    results = frozen.get("results")
    require(
        isinstance(results, dict) and set(results) == {"TWP"},
        "frozen context audit must contain the single release profile",
    )
    frozen_result = results["TWP"]
    require(isinstance(frozen_result, dict), "invalid frozen context result")
    require(
        frozen_result.get("generated_cases") == 10_000
        and frozen_result.get("checked_cases") == 10_000
        and frozen_result.get("skipped_missing_glyphs") == 0
        and frozen_result.get("failures") == 0,
        "frozen context audit must be exactly 10,000 checked cases with no skips",
    )

    report = load_json(Path("reports/opencc-context-audit.json"))
    require(report.get("schema_version") == 2, "unsupported OpenCC audit schema")
    require(report.get("status") == "passed", "OpenCC context audit did not pass")
    require(report.get("profile") == "TWP", "OpenCC audit profile is not TWP")
    inputs = report.get("inputs")
    require(isinstance(inputs, dict), "OpenCC audit has no bound inputs")
    expected_input_keys = {
        "base_font",
        "build_lock",
        "fallback_characters",
        "font",
        "harness",
        "harness_dependencies",
        "regression_phrases",
        "rules_provenance",
        "semantic_overrides",
        "sources_lock",
    }
    require(
        set(inputs) == expected_input_keys,
        "OpenCC audit input contract is incomplete",
    )
    input_paths = set()
    artifact_count = 0
    for label, record in iter_artifact_records(inputs, "opencc.inputs"):
        input_paths.add(
            verify_artifact_record(record, label).relative_to(ROOT.resolve())
        )
        artifact_count += 1
    require(artifact_count == 10, "OpenCC audit input artifact count changed")
    require(
        inputs["build_lock"].get("sha256") == sha256_file(LOCK_PATH),
        "OpenCC audit build lock binding is stale",
    )
    sole_font_name, sole_font = next(iter(fonts.items()))
    require(
        inputs["font"].get("path") == f"dist/{sole_font_name}"
        and inputs["font"].get("sha256") == sole_font.get("sha256")
        and inputs["font"].get("size") == sole_font.get("size")
        and inputs["font"].get("glyph_count") == sole_font.get("glyph_count"),
        "OpenCC audit font binding is stale",
    )
    opencc = report.get("opencc")
    require(isinstance(opencc, dict), "OpenCC runtime provenance is missing")
    expected_opencc_keys = {
        "repository",
        "expected_commit",
        "actual_commit",
        "source_worktree_clean",
        "source_describe",
        "locked_version",
        "version",
        "executable",
        "runtime_libraries",
        "config",
        "source_config",
        "runtime_data",
        "source_dictionaries",
    }
    require(
        set(opencc) == expected_opencc_keys,
        "OpenCC runtime provenance contract is incomplete",
    )
    require(
        opencc.get("expected_commit") == source_opencc.get("commit")
        and opencc.get("actual_commit") == source_opencc.get("commit"),
        "OpenCC audit commit does not match sources.lock.json",
    )
    require(
        opencc.get("repository") == source_opencc.get("repository")
        and opencc.get("locked_version") == source_opencc.get("version"),
        "OpenCC repository or locked version does not match sources.lock.json",
    )
    require(
        opencc.get("source_worktree_clean") is True,
        "OpenCC source worktree was not clean",
    )

    locked_version = source_opencc.get("version")
    actual_version = opencc.get("version")
    source_describe = opencc.get("source_describe")
    locked_match = re.fullmatch(
        r"(\d+\.\d+\.\d+)\.dev(\d+)\+g([0-9a-f]+)",
        str(locked_version),
    )
    actual_match = re.fullmatch(
        r"(\d+\.\d+\.\d+)\.dev(\d+)\+g([0-9a-f]+)",
        str(actual_version),
    )
    describe_match = re.fullmatch(
        r"(?:v|ver\.)(\d+\.\d+\.\d+)-(\d+)-g([0-9a-f]+)",
        str(source_describe),
    )
    commit = str(source_opencc.get("commit"))
    require(
        locked_match is not None
        and actual_match is not None
        and describe_match is not None
        and locked_match.group(1, 2) == actual_match.group(1, 2)
        and actual_match.group(1, 2) == describe_match.group(1, 2)
        and commit.startswith(locked_match.group(3))
        and commit.startswith(actual_match.group(3))
        and commit.startswith(describe_match.group(3)),
        "OpenCC version and source description do not identify the pinned commit",
    )

    config_hashes = provenance.get("config_sha256")
    require(
        isinstance(config_hashes, dict)
        and set(config_hashes) == {"s2t.json", "s2tw.json", "s2twp.json"},
        "rules provenance config hashes are incomplete",
    )
    expected_config_hash = config_hashes["s2twp.json"]
    for key, expected_path in (
        ("config", "share/opencc/s2twp.json"),
        ("source_config", "data/config/s2twp.json"),
    ):
        record = opencc.get(key)
        verify_embedded_artifact_record(
            record,
            f"opencc.{key}",
            expected_path=expected_path,
        )
        require(
            record["sha256"] == expected_config_hash,
            f"OpenCC {key} does not match rules/provenance.json",
        )

    source_hashes = provenance.get("source_sha256")
    source_dictionaries = opencc.get("source_dictionaries")
    require(
        isinstance(source_hashes, dict)
        and isinstance(source_dictionaries, dict)
        and set(source_dictionaries) == set(source_hashes),
        "OpenCC source dictionary set does not match rules provenance",
    )
    for filename, expected_hash in source_hashes.items():
        logical_prefix = (
            "build/data"
            if filename == "STPhrases_GeneratedFromRegionalPhrases.txt"
            else "data/dictionary"
        )
        record = source_dictionaries[filename]
        verify_embedded_artifact_record(
            record,
            f"opencc.source_dictionaries.{filename}",
            expected_path=f"{logical_prefix}/{filename}",
        )
        require(
            record["sha256"] == expected_hash,
            f"OpenCC source dictionary hash is stale: {filename}",
        )

    runtime_data = opencc.get("runtime_data")
    expected_runtime_names = {
        Path(filename).with_suffix(".ocd2").name
        for filename in source_hashes
    }
    require(
        isinstance(runtime_data, dict)
        and set(runtime_data) == expected_runtime_names,
        "OpenCC runtime dictionary set is incomplete",
    )
    for filename, record in runtime_data.items():
        verify_embedded_artifact_record(
            record,
            f"opencc.runtime_data.{filename}",
            expected_path=f"share/opencc/{filename}",
        )

    verify_embedded_artifact_record(
        opencc.get("executable"),
        "opencc.executable",
        expected_path="bin/opencc",
    )
    runtime_libraries = opencc.get("runtime_libraries")
    require(
        isinstance(runtime_libraries, dict) and bool(runtime_libraries),
        "OpenCC runtime library set is empty",
    )
    for filename, record in runtime_libraries.items():
        require(
            isinstance(filename, str) and Path(filename).name == filename,
            "OpenCC runtime library key is invalid",
        )
        verify_embedded_artifact_record(
            record,
            f"opencc.runtime_libraries.{filename}",
            expected_path=f"lib/{filename}",
        )

    opencc_platform = report.get("platform")
    require(
        isinstance(opencc_platform, dict)
        and {
            "fonttools": opencc_platform.get("fonttools"),
            "uharfbuzz": opencc_platform.get("uharfbuzz"),
        }
        == lock.get("dependencies"),
        "OpenCC audit dependencies do not match build.lock.json",
    )
    audit_python = opencc_platform.get("python")
    require(
        isinstance(audit_python, str)
        and audit_python == lock.get("release_python"),
        "OpenCC audit Python does not match build.lock.json",
    )

    results = report.get("results")
    require(
        isinstance(results, dict) and set(results) == {"TWP"},
        "OpenCC audit must contain the single release profile",
    )
    result = results["TWP"]
    require(isinstance(result, dict), "invalid OpenCC result")
    require(
        result.get("target_checked_cases") == 10_000
        and result.get("checked_cases") == 10_000
        and result.get("unique_checked_inputs") == 10_000
        and result.get("skipped_missing_glyphs") == 0
        and result.get("failures") == 0,
        "OpenCC audit must be exactly 10,000 unique checked cases with no skips",
    )
    semantic = report.get("semantic_overrides")
    require(isinstance(semantic, dict), "OpenCC semantic override audit is missing")
    require(
        semantic.get("tested_rules") == semantic.get("font_matches_local_policy")
        and semantic.get("tested_rules") == inputs["semantic_overrides"].get("rules")
        and semantic.get("failures") == 0,
        "OpenCC semantic override coverage is incomplete",
    )
    return frozen_input_paths | input_paths


def verify_quality_report(
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    report = load_json(Path("reports/quality-report.json"))
    require(report.get("schema_version") == 1, "unsupported quality report schema")
    require(report.get("status") == "passed", "quality report did not pass")
    baseline_path = verify_artifact_record(
        report.get("fontbakery_baseline"),
        "quality.fontbakery_baseline",
    )
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    require(
        baseline.get("schema_version") == 1
        and isinstance(baseline.get("findings"), dict),
        "FontBakery baseline contract is invalid",
    )
    fontbakery_report = verify_artifact_record(
        report.get("fontbakery_report"),
        "quality.fontbakery_report",
    )
    require(
        str(ROOT.resolve()) not in fontbakery_report.read_text(
            encoding="utf-8"
        ),
        "raw FontBakery report leaks the repository absolute path",
    )
    entries = report.get("fonts")
    require(isinstance(entries, list), "quality report has no font records")
    actual_fonts = {}
    for entry in entries:
        require(
            isinstance(entry, dict) and entry.get("ots") == "passed",
            "quality report contains a font that failed OTS",
        )
        filename = entry.get("font")
        require(
            isinstance(filename, str) and filename not in actual_fonts,
            f"duplicate or invalid quality-report font: {filename!r}",
        )
        actual_fonts[filename] = entry.get("sha256")
        require(
            entry.get("finding_fingerprints") == baseline["findings"],
            f"{filename} FontBakery findings are not baseline-bound",
        )
    require(
        actual_fonts
        == {
            filename: expected["sha256"]
            for filename, expected in fonts.items()
        },
        "quality report font bindings do not match build.lock.json",
    )
    return {
        baseline_path.relative_to(ROOT.resolve()),
        fontbakery_report.relative_to(ROOT.resolve()),
    }


def verify_reproducibility_report(
    lock: dict[str, object],
    fonts: dict[str, dict[str, object]],
) -> None:
    report = load_json(Path("reports/reproducibility-report.json"))
    require(report.get("schema_version") == 1, "unsupported reproducibility schema")
    require(report.get("status") == "passed", "reproducibility report did not pass")
    require(
        report.get("build_lock_sha256") == sha256_file(LOCK_PATH),
        "reproducibility report build lock binding is stale",
    )
    python_version = report.get("python")
    require(
        isinstance(python_version, str)
        and ".".join(python_version.split(".")[:2]) == lock.get("release_python"),
        "reproducibility report Python does not match build.lock.json",
    )
    dependencies = lock.get("dependencies")
    require(
        isinstance(dependencies, dict)
        and report.get("fonttools") == dependencies.get("fonttools")
        and report.get("uharfbuzz") == dependencies.get("uharfbuzz"),
        "reproducibility report dependencies do not match build.lock.json",
    )
    require(
        isinstance(report.get("platform"), str) and bool(report["platform"]),
        "reproducibility report has no platform provenance",
    )
    builds = report.get("builds")
    require(isinstance(builds, list) and len(builds) == 2, "two rebuilds are required")
    require(
        [build.get("python_hash_seed") for build in builds] == ["1", "2"],
        "reproducibility report must use hash seeds 1 and 2",
    )
    expected = expected_font_records(fonts)
    for build in builds:
        require(
            isinstance(build, dict) and build.get("fonts") == expected,
            "reproducibility output does not match build.lock.json",
        )


def verify_engine_reports(
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    expected = expected_font_records(fonts)
    lock_hash = sha256_file(LOCK_PATH)
    sources = load_json(Path("sources.lock.json"))
    bound_inputs = set()
    for engine, path in ENGINE_REPORTS.items():
        report = load_json(path)
        require(report.get("schema_version") == 1, f"unsupported {engine} schema")
        require(report.get("engine") == engine, f"{engine} report name mismatch")
        require(report.get("status") == "passed", f"{engine} report did not pass")
        require(report.get("failures") == 0, f"{engine} report contains failures")
        require(
            isinstance(report.get("tests"), int)
            and not isinstance(report.get("tests"), bool)
            and report["tests"] > 0,
            f"{engine} report has no tests",
        )
        require(
            report.get("build_lock_sha256") == lock_hash,
            f"{engine} report build lock binding is stale",
        )
        require(
            report.get("fonts") == expected,
            f"{engine} report font binding is stale",
        )
        platform = report.get("platform")
        require(
            isinstance(platform, str) and bool(platform),
            f"{engine} report has no platform provenance",
        )
        if engine == "CoreText":
            require(platform.startswith("macOS-"), "CoreText report is not from macOS")
        elif engine == "DirectWrite":
            require(
                platform.startswith("Windows-"),
                "DirectWrite report is not from Windows",
            )
        bound_inputs.add(
            verify_artifact_record(
                report.get("harness"),
                f"{engine}.harness",
            ).relative_to(ROOT.resolve())
        )
        references = report.get("references", {})
        if engine == "DirectWrite":
            source = sources.get("jf_open_huninn")
            require(
                isinstance(source, dict),
                "sources.lock base-font record is invalid",
            )
            reference_path = source.get("output")
            reference = repository_file(reference_path, "DirectWrite.reference")
            expected_references = {
                reference_path: {
                    "sha256": source.get("sha256"),
                    "size": reference.stat().st_size,
                }
            }
            require(
                references == expected_references
                and sha256_file(reference) == source.get("sha256"),
                "DirectWrite base-font reference binding is stale",
            )
            require(
                report.get("sources_lock_sha256")
                == sha256_file(ROOT / "sources.lock.json"),
                "DirectWrite sources.lock binding is stale",
            )
        else:
            require(
                references == {},
                f"{engine} report has unexpected reference fonts",
            )
        visual_evidence = report.get("visual_evidence")
        if engine == "Chromium":
            require(
                isinstance(visual_evidence, dict)
                and visual_evidence.get("path")
                == "docs/assets/chromium-ci/browser-gate.png",
                "Chromium report has no canonical visual evidence",
            )
            bound_inputs.add(
                verify_artifact_record(
                    visual_evidence,
                    "Chromium.visual_evidence",
                ).relative_to(ROOT.resolve())
            )
        else:
            require(
                visual_evidence is None,
                f"{engine} report has unexpected visual evidence",
            )
    return bound_inputs


def verify_release_reports(
    project: dict[str, object],
    lock: dict[str, object],
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    verify_build_report(project, fonts)
    verify_test_report(fonts)
    dynamic_inputs = verify_context_reports(lock, fonts)
    dynamic_inputs.update(verify_quality_report(fonts))
    verify_reproducibility_report(lock, fonts)
    dynamic_inputs.update(verify_engine_reports(fonts))
    return dynamic_inputs


def release_files(
    fonts: dict[str, dict[str, object]],
    manual_report: dict[str, object],
    bound_inputs: set[Path],
) -> tuple[Path, ...]:
    paths = set(BASE_FILES)
    paths.update(Path("dist") / filename for filename in fonts)
    paths.update(bound_inputs)
    paths.update(
        path.relative_to(ROOT)
        for path in (ROOT / "scripts").glob("*.py")
        if path.is_file()
    )
    paths.update(
        path.relative_to(ROOT)
        for path in (ROOT / "rules").rglob("*")
        if path.is_file()
    )
    paths.update(
        path.relative_to(ROOT)
        for path in (ROOT / "tests").rglob("*")
        if path.is_file()
    )

    fixture = manual_report["fixture"]
    paths.add(Path(fixture["file"]))
    for item in manual_report["versioned_visual_evidence"]:
        paths.add(Path(item["file"]))

    missing = [str(path) for path in sorted(paths) if not (ROOT / path).is_file()]
    require(not missing, f"missing release inputs: {', '.join(missing)}")
    return tuple(sorted(paths, key=lambda path: path.as_posix()))


def archive_relative(path: Path) -> str:
    if path.parts[0] == "dist":
        return path.name
    return path.as_posix()


def add_bytes(
    archive: zipfile.ZipFile,
    archive_path: str,
    data: bytes,
    fixed_zip_time: tuple[int, int, int, int, int, int],
) -> None:
    info = zipfile.ZipInfo(archive_path, fixed_zip_time)
    # Stored members avoid zlib-version-dependent output bytes. The release
    # archive is intentionally a little larger so its SHA-256 is reproducible
    # across the pinned Python platforms.
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data)


def build_payload(
    files: tuple[Path, ...],
) -> tuple[dict[str, bytes], list[dict[str, object]]]:
    payload: dict[str, bytes] = {}
    manifest_files = []
    for source in files:
        archive_path = archive_relative(source)
        require(
            archive_path not in {MANIFEST_NAME, CHECKSUMS_NAME},
            f"reserved archive path: {archive_path}",
        )
        require(archive_path not in payload, f"duplicate archive path: {archive_path}")
        data = (ROOT / source).read_bytes()
        payload[archive_path] = data
        manifest_files.append(
            {
                "path": archive_path,
                "source": source.as_posix(),
                "size": len(data),
                "sha256": sha256_bytes(data),
            }
        )
    return payload, manifest_files


def verify_archive(
    output: Path,
    package_name: str,
    payload: dict[str, bytes],
    manifest_data: bytes,
    checksum_data: bytes,
) -> None:
    generated = {
        MANIFEST_NAME: manifest_data,
        CHECKSUMS_NAME: checksum_data,
    }
    expected = {
        f"{package_name}/{path}": data
        for path, data in {**payload, **generated}.items()
    }
    with zipfile.ZipFile(output) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), "ZIP contains duplicate members")
        require(set(names) == set(expected), "ZIP member set is incomplete")
        for name, data in expected.items():
            require(archive.read(name) == data, f"ZIP member mismatch: {name}")

    checksum_lines = checksum_data.decode("utf-8").splitlines()
    expected_checksum_lines = [
        f"{sha256_bytes(data)}  {path}"
        for path, data in sorted(
            {**payload, MANIFEST_NAME: manifest_data}.items()
        )
    ]
    require(
        checksum_lines == expected_checksum_lines,
        "internal checksum file is incomplete",
    )


def create_archive(
    *,
    package_name: str,
    package_kind: str,
    files: tuple[Path, ...],
    version: object,
    release_tag: str,
    fixed_zip_time: tuple[int, int, int, int, int, int],
) -> dict[str, object]:
    payload, manifest_files = build_payload(files)
    manifest = {
        "schema_version": 1,
        "package": package_name,
        "package_kind": package_kind,
        "version": version,
        "release_tag": release_tag,
        "build_lock_sha256": sha256_file(LOCK_PATH),
        "payload_files": manifest_files,
        "generated_files": [MANIFEST_NAME, CHECKSUMS_NAME],
    }
    manifest_data = (
        json.dumps(
            manifest,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    checksummed_files = {**payload, MANIFEST_NAME: manifest_data}
    checksum_data = (
        "\n".join(
            f"{sha256_bytes(data)}  {path}"
            for path, data in sorted(checksummed_files.items())
        )
        + "\n"
    ).encode("utf-8")

    output = RELEASE_DIR / f"{package_name}.zip"
    with zipfile.ZipFile(output, "w") as archive:
        for path, data in sorted(payload.items()):
            add_bytes(
                archive,
                f"{package_name}/{path}",
                data,
                fixed_zip_time,
            )
        add_bytes(
            archive,
            f"{package_name}/{MANIFEST_NAME}",
            manifest_data,
            fixed_zip_time,
        )
        add_bytes(
            archive,
            f"{package_name}/{CHECKSUMS_NAME}",
            checksum_data,
            fixed_zip_time,
        )
    verify_archive(
        output,
        package_name,
        payload,
        manifest_data,
        checksum_data,
    )

    output_hash = sha256_file(output)
    external_checksum = output.with_name(output.name + ".sha256")
    external_checksum_data = f"{output_hash}  {output.name}\n"
    external_checksum.write_text(external_checksum_data, encoding="utf-8")
    require(
        external_checksum.read_text(encoding="utf-8") == external_checksum_data
        and sha256_file(output) == output_hash,
        f"{package_kind} external ZIP checksum verification failed",
    )
    return {
        "kind": package_kind,
        "archive": output.name,
        "size": output.stat().st_size,
        "sha256": output_hash,
        "external_checksum": {
            "file": external_checksum.name,
            "sha256": sha256_file(external_checksum),
        },
        "manifest": {
            "path": MANIFEST_NAME,
            "sha256": sha256_bytes(manifest_data),
            "payload_files": len(manifest_files),
            "archive_members": len(payload) + 2,
        },
        "checksums": {
            "path": CHECKSUMS_NAME,
            "sha256": sha256_bytes(checksum_data),
            "covered_members": len(checksummed_files),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--tag",
        required=True,
        help="release tag; stable tags enforce the complete platform matrix",
    )
    args = parser.parse_args()

    require(bool(args.tag.strip()), "release tag must not be empty")
    project = validate_release_metadata(args.tag, announce=False)
    require_complete = not is_release_candidate_tag(args.tag)
    manual_report = verify_compatibility(require_complete=require_complete)

    version = project["version"]
    user_package_name = f"DelivlogRoundedS2T-{args.tag}"
    evidence_package_name = f"{user_package_name}-evidence"
    release_year, release_month, release_day = map(
        int,
        str(project["release_date"]).split("-"),
    )
    fixed_zip_time = (
        release_year,
        release_month,
        release_day,
        0,
        0,
        0,
    )

    lock = load_json(Path("build.lock.json"))
    fonts = locked_fonts(lock)
    verify_exact_dist(fonts)
    bound_inputs = verify_release_reports(project, lock, fonts)
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    user_files = tuple(
        sorted(
            set(USER_BASE_FILES)
            | {Path("dist") / filename for filename in fonts},
            key=lambda path: path.as_posix(),
        )
    )
    missing_user_files = [
        str(path)
        for path in user_files
        if not (ROOT / path).is_file()
    ]
    require(
        not missing_user_files,
        "missing user package inputs: " + ", ".join(missing_user_files),
    )
    evidence_files = release_files(fonts, manual_report, bound_inputs)
    archives = {
        "user": create_archive(
            package_name=user_package_name,
            package_kind="user-install",
            files=user_files,
            version=version,
            release_tag=args.tag,
            fixed_zip_time=fixed_zip_time,
        ),
        "evidence": create_archive(
            package_name=evidence_package_name,
            package_kind="source-and-evidence",
            files=evidence_files,
            version=version,
            release_tag=args.tag,
            fixed_zip_time=fixed_zip_time,
        ),
    }

    font_checksums = [
        {
            "file": filename,
            "sha256": expected["sha256"],
            "size": expected["size"],
            "glyph_count": expected["glyph_count"],
        }
        for filename, expected in sorted(fonts.items())
    ]
    report = {
        "schema_version": 3,
        "version": version,
        "release_tag": args.tag,
        "release_kind": "stable" if require_complete else "release-candidate",
        "archives": archives,
        "font_checksums": font_checksums,
    }
    (ROOT / "reports" / "release-report.json").write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
