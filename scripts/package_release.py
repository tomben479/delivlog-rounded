#!/usr/bin/env python3
"""Create and verify a deterministic, evidence-bound release archive."""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.metadata
import json
import re
import subprocess
import unicodedata
import zipfile
from pathlib import Path

from audit_public_repo import (
    audit_tree as audit_public_tree,
    audit_named_bytes,
)
from audit_release_consistency import (
    audit_repository as audit_release_consistency,
)
from audit_stage_overlaps import (
    PRODUCTION_POLICY_INPUTS,
    audit_repository as audit_stage_overlaps,
    derive_repository_audit as derive_stage_overlap_audit,
)
from build_fonts import BUILD_RULE_INPUTS
from audit_stage_shadows import audit_repository as audit_stage_shadows
from engine_report_contract import (
    ContractError,
    validate_engine_manifest,
    validate_engine_results,
)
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
    Path("LICENSES/Unicode-3.0.txt"),
    Path("THIRD-PARTY-NOTICES.md"),
    Path("FONTLOG.txt"),
)

BASE_FILES = (
    Path(".gitattributes"),
    Path(".github/workflows/build.yml"),
    Path(".github/workflows/release.yml"),
    Path(".python-version"),
    Path("README.md"),
    Path("LICENSE"),
    Path("LICENSES/Apache-2.0.txt"),
    Path("LICENSES/Unicode-3.0.txt"),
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
    Path("docs/COMPETITOR-INCIDENTS.md"),
    Path("docs/assets/chromium-ci/browser-gate.png"),
    Path("scripts/audit_release_consistency.py"),
    Path("scripts/audit_stage_shadows.py"),
    Path("scripts/engine_report_contract.py"),
    Path("scripts/generate_engine_fixtures.py"),
    Path("scripts/package_release.py"),
    Path("scripts/reproducibility_gate.py"),
    Path("scripts/verify_manual_compatibility.py"),
    Path("scripts/validate_release_tag.py"),
    Path("tests/browser_check.html"),
    Path("tests/competitor_incidents.tsv"),
    Path("tests/coretext_check.swift"),
    Path("tests/directwrite_check.cpp"),
    Path("tests/engine_cases.json"),
    Path("tests/stage_shadow_classifications.tsv"),
    Path("reports/build-report.json"),
    Path("reports/test-report.json"),
    Path("reports/input-coverage-report.json"),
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
GIT_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")
QUALITY_TOOL_NAMES = (
    "fonttools",
    "fontbakery",
    "opentype-sanitizer",
)
QUALITY_REQUIRED_PASSES = {
    "opentype/xavgcharwidth",
    "base_has_width",
    "legacy_accents",
    "no_mac_entries",
    "smart_dropout",
    "whitespace_widths",
}
# These inputs are verified below and remain reproducible through the lock and
# fetch harness, but the full Unicode database is intentionally not shipped.
EXTERNAL_FETCHED_INPUT_LABELS = frozenset(
    {"unihan_zip", "unihan_data"}
)
EXPECTED_PRODUCTION_POLICY_INPUTS = (
    "scripts/audit_stage_overlaps.py",
    "scripts/conversion_pipeline.py",
    "tests/direct_character_cases.tsv",
    "tests/stage_overlap_cases.tsv",
    "tests/stage_overlap_family_policies.tsv",
)
EXPECTED_BUILD_RULE_INPUTS = (
    "rules/ST/characters.tsv",
    "rules/ST/phrases.tsv",
    "rules/ST/unsupported-characters.tsv",
    "rules/ST/unsupported-phrases.tsv",
    "rules/TWP/fallback-characters.tsv",
    "rules/TWP/regional-characters.tsv",
    "rules/TWP/regional-phrases.tsv",
    "rules/TWP/regression-phrases.tsv",
    "rules/TWP/overrides.tsv",
)
# Only these files may legitimately differ from the tagged HEAD during a
# release job. Every other packaged input is required to be committed and
# byte-identical to the tagged tree.
GENERATED_RELEASE_INPUTS = frozenset(
    {
        Path("docs/assets/chromium-ci/browser-gate.png"),
        Path("reports/browser-report.json"),
        Path("reports/build-report.json"),
        Path("reports/coretext-report.json"),
        Path("reports/directwrite-report.json"),
        Path("reports/engine_cases.generated.hpp"),
        Path("reports/fontbakery-report.json"),
        Path("reports/frozen-context-audit.json"),
        Path("reports/input-coverage-report.json"),
        Path("reports/opencc-context-audit.json"),
        Path("reports/quality-report.json"),
        Path("reports/reproducibility-report.json"),
        Path("reports/test-report.json"),
    }
)
PINNED_FETCHED_RELEASE_INPUTS = frozenset(
    {
        # This upstream font is fetched from sources.lock.json and its exact
        # bytes are verified below; it is intentionally not committed.
        Path("sources/jf-openhuninn-2.1.ttf"),
    }
)
WINDOWS_RESERVED_COMPONENTS = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{number}" for number in range(1, 10)),
        *(f"lpt{number}" for number in range(1, 10)),
    }
)
WINDOWS_FORBIDDEN_CHARACTERS = frozenset('<>:"\\|?*')


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pinned_requirement_versions(
    relative_path: Path,
    names: tuple[str, ...],
) -> dict[str, str]:
    text = (ROOT / relative_path).read_text(encoding="utf-8")
    versions = {}
    for name in names:
        match = re.search(
            rf"^{re.escape(name)}==([^ \\\\\n]+)",
            text,
            flags=re.MULTILINE,
        )
        require(
            match is not None,
            f"{relative_path} does not pin {name}",
        )
        versions[name] = match.group(1)
    return versions


def installed_ots_record() -> dict[str, object]:
    try:
        distribution = importlib.metadata.distribution(
            "opentype-sanitizer"
        )
    except importlib.metadata.PackageNotFoundError:
        require(False, "opentype-sanitizer is not installed")
        raise AssertionError("unreachable")

    candidates = []
    for package_path in distribution.files or ():
        filename = Path(str(package_path)).name.lower()
        if filename not in {"ots-sanitize", "ots-sanitize.exe"}:
            continue
        installed_path = Path(
            distribution.locate_file(package_path)
        ).resolve()
        if installed_path.is_file():
            candidates.append((package_path, installed_path))
    require(
        len(candidates) == 1,
        "installed opentype-sanitizer must contain exactly one "
        "ots-sanitize binary",
    )
    package_path, installed_path = candidates[0]
    record_hash = getattr(package_path, "hash", None)
    record_size = getattr(package_path, "size", None)
    require(
        record_hash is not None
        and getattr(record_hash, "mode", None) == "sha256"
        and isinstance(getattr(record_hash, "value", None), str)
        and isinstance(record_size, int)
        and not isinstance(record_size, bool),
        "installed ots-sanitize has no SHA-256/size wheel RECORD",
    )
    encoded = record_hash.value
    try:
        record_digest = base64.urlsafe_b64decode(
            encoded + "=" * (-len(encoded) % 4)
        ).hex()
    except (ValueError, TypeError):
        require(False, "installed ots-sanitize wheel hash is invalid")
        raise AssertionError("unreachable")
    actual_digest = sha256_file(installed_path)
    actual_size = installed_path.stat().st_size
    require(
        actual_digest == record_digest and actual_size == record_size,
        "installed ots-sanitize differs from its wheel RECORD",
    )
    return {
        "path": (
            "opentype-sanitizer/"
            + Path(str(package_path)).as_posix()
        ),
        "sha256": actual_digest,
        "size": actual_size,
        "wheel_record": {
            "algorithm": "sha256",
            "sha256": record_digest,
            "size": record_size,
        },
    }


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"release package gate failed: {message}")


def git_output(*arguments: str) -> str:
    completed = subprocess.run(
        ("git", *arguments),
        cwd=ROOT,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return completed.stdout.strip()


def release_git_identity(tag: str) -> str:
    try:
        head = git_output("rev-parse", "--verify", "HEAD^{commit}")
        tagged = git_output(
            "rev-parse",
            "--verify",
            f"refs/tags/{tag}^{{commit}}",
        )
    except subprocess.CalledProcessError as error:
        require(
            False,
            "release tag and HEAD must both resolve before packaging: "
            + error.stderr.strip(),
        )
        raise AssertionError("unreachable")
    require(
        GIT_COMMIT_PATTERN.fullmatch(head) is not None,
        "HEAD is not a full Git commit ID",
    )
    require(
        GIT_COMMIT_PATTERN.fullmatch(tagged) is not None,
        f"release tag {tag} does not resolve to a full Git commit ID",
    )
    require(
        tagged == head,
        f"release tag {tag} points to {tagged}, not HEAD {head}",
    )
    return head


def verify_declared_dependency_contracts() -> None:
    require(
        tuple(PRODUCTION_POLICY_INPUTS)
        == EXPECTED_PRODUCTION_POLICY_INPUTS,
        "production-policy dependency declaration changed without an "
        "independent release-contract update",
    )
    require(
        tuple(BUILD_RULE_INPUTS) == EXPECTED_BUILD_RULE_INPUTS,
        "build-rule dependency declaration changed without an independent "
        "release-contract update",
    )


def load_json(relative_path: Path) -> dict[str, object]:
    path = ROOT / relative_path
    require(path.is_file(), f"missing release input: {relative_path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), f"{relative_path} must contain an object")
    return value


def read_tsv_rows(
    relative_path: Path,
    columns: int,
) -> list[tuple[str, ...]]:
    path = ROOT / relative_path
    require(path.is_file(), f"missing TSV input: {relative_path}")
    rows = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        fields = tuple(line.split("\t"))
        require(
            len(fields) == columns and all(fields),
            f"{relative_path}:{line_number}: expected {columns} "
            "non-empty columns",
        )
        rows.append(fields)
    require(bool(rows), f"{relative_path}: no data rows")
    return rows


def repository_file(relative_path: object, label: str) -> Path:
    require(
        isinstance(relative_path, str) and bool(relative_path),
        f"{label}.path is required",
    )
    relative = Path(relative_path)
    require(not relative.is_absolute(), f"{label}.path must be repository-relative")
    require(".." not in relative.parts, f"{label}.path must not traverse parents")
    resolved_root = ROOT.resolve()
    unresolved = resolved_root / relative
    cursor = resolved_root
    for part in relative.parts:
        cursor = cursor / part
        require(
            not cursor.is_symlink(),
            f"{label}.path must not contain symlinks",
        )
    path = unresolved.resolve()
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


def verify_path_keyed_artifacts(
    value: object,
    expected_paths: tuple[str, ...],
    label: str,
) -> set[Path]:
    require(
        isinstance(value, dict)
        and set(value) == set(expected_paths),
        f"{label} artifact set is incomplete",
    )
    verified = set()
    for relative_path in expected_paths:
        actual_path = verify_artifact_record(
            value[relative_path],
            f"{label}.{relative_path}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == Path(relative_path),
            f"{label}.{relative_path} path is unexpected",
        )
        verified.add(actual_path)
    return verified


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
) -> set[Path]:
    report = load_json(Path("reports/build-report.json"))
    require(
        report.get("schema_version") == 2,
        "unsupported build report schema",
    )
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
    inputs = report.get("build_inputs")
    require(
        isinstance(inputs, dict)
        and set(inputs)
        == {
            "base_font",
            "build_script",
            "project",
            "sources_lock",
            "production_policy",
            "rules",
        },
        "build report input contract is incomplete",
    )
    expected_direct = {
        "base_font": Path("sources/jf-openhuninn-2.1.ttf"),
        "build_script": Path("scripts/build_fonts.py"),
        "project": Path("project.json"),
        "sources_lock": Path("sources.lock.json"),
    }
    bound_inputs = set()
    for label, expected_path in expected_direct.items():
        actual_path = verify_artifact_record(
            inputs[label],
            f"build.inputs.{label}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == expected_path,
            f"build report {label} path is unexpected",
        )
        bound_inputs.add(actual_path)
    source_lock = load_json(Path("sources.lock.json"))
    upstream_font = source_lock.get("jf_open_huninn")
    require(
        isinstance(upstream_font, dict)
        and inputs["base_font"].get("sha256")
        == upstream_font.get("sha256"),
        "build report base font does not match sources.lock.json",
    )
    bound_inputs.update(
        verify_path_keyed_artifacts(
            inputs["production_policy"],
            EXPECTED_PRODUCTION_POLICY_INPUTS,
            "build.inputs.production_policy",
        )
    )
    bound_inputs.update(
        verify_path_keyed_artifacts(
            inputs["rules"],
            EXPECTED_BUILD_RULE_INPUTS,
            "build.inputs.rules",
        )
    )
    return bound_inputs


def verify_test_report(fonts: dict[str, dict[str, object]]) -> None:
    report = load_json(Path("reports/test-report.json"))
    require(
        report.get("schema_version") == 2,
        "unsupported test report schema",
    )
    require(
        report.get("status") == "passed",
        "font regression report did not pass",
    )
    require(
        report.get("quick") is False,
        "release cannot use a quick test report",
    )
    require(
        report.get("build_lock_sha256") == sha256_file(LOCK_PATH),
        "test report build lock binding is stale",
    )

    build_lock = load_json(Path("build.lock.json"))
    dependencies = build_lock.get("dependencies")
    runtime = report.get("platform")
    require(
        isinstance(runtime, dict)
        and isinstance(runtime.get("system"), str)
        and bool(runtime["system"])
        and isinstance(runtime.get("release"), str)
        and bool(runtime["release"])
        and isinstance(runtime.get("machine"), str)
        and bool(runtime["machine"])
        and runtime.get("python") == build_lock.get("release_python")
        and isinstance(dependencies, dict)
        and {
            "fonttools": runtime.get("fonttools"),
            "uharfbuzz": runtime.get("uharfbuzz"),
        }
        == dependencies,
        "test report runtime does not match build.lock.json",
    )

    expected_test_inputs = {
        "base_font": Path("sources/jf-openhuninn-2.1.ttf"),
        "build_lock": Path("build.lock.json"),
        "project": Path("project.json"),
        "sources_lock": Path("sources.lock.json"),
        "curated_shaping_cases": Path("tests/shaping_cases.tsv"),
        "semantic_cases": Path("tests/semantic_cases.tsv"),
        "competitor_incidents": Path("tests/competitor_incidents.tsv"),
        "harness": Path("scripts/test_fonts.py"),
    }
    expected_dependencies = {
        "build_fonts": Path("scripts/build_fonts.py"),
        "conversion_pipeline": Path("scripts/conversion_pipeline.py"),
    }
    expected_rule_inputs = {
        "stage_phrases": Path("rules/ST/phrases.tsv"),
        "stage_characters": Path("rules/ST/characters.tsv"),
        "stage_unsupported_phrases": Path(
            "rules/ST/unsupported-phrases.tsv"
        ),
        "regional_phrases": Path("rules/TWP/regional-phrases.tsv"),
        "regional_characters": Path(
            "rules/TWP/regional-characters.tsv"
        ),
        "semantic_overrides": Path("rules/TWP/overrides.tsv"),
        "regression_phrases": Path(
            "rules/TWP/regression-phrases.tsv"
        ),
        "fallback_characters": Path(
            "rules/TWP/fallback-characters.tsv"
        ),
    }
    test_inputs = report.get("test_inputs")
    require(
        isinstance(test_inputs, dict)
        and set(test_inputs)
        == {
            *expected_test_inputs,
            "harness_dependencies",
            "production_policy_inputs",
            "rule_inputs",
        },
        "test report input contract is incomplete",
    )
    require(
        isinstance(test_inputs["harness_dependencies"], dict)
        and set(test_inputs["harness_dependencies"])
        == set(expected_dependencies),
        "test report harness dependency contract is incomplete",
    )
    require(
        isinstance(test_inputs["rule_inputs"], dict)
        and set(test_inputs["rule_inputs"]) == set(expected_rule_inputs),
        "test report rule input contract is incomplete",
    )
    verify_path_keyed_artifacts(
        test_inputs["production_policy_inputs"],
        EXPECTED_PRODUCTION_POLICY_INPUTS,
        "test.inputs.production_policy_inputs",
    )
    for label, expected_path in expected_test_inputs.items():
        actual_path = verify_artifact_record(
            test_inputs[label],
            f"test.inputs.{label}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == expected_path,
            f"test report {label} path is unexpected",
        )
    for label, expected_path in expected_dependencies.items():
        actual_path = verify_artifact_record(
            test_inputs["harness_dependencies"][label],
            f"test.inputs.harness_dependencies.{label}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == expected_path,
            f"test report dependency {label} path is unexpected",
        )
    for label, expected_path in expected_rule_inputs.items():
        actual_path = verify_artifact_record(
            test_inputs["rule_inputs"][label],
            f"test.inputs.rule_inputs.{label}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == expected_path,
            f"test report rule input {label} path is unexpected",
        )
    require(
        test_inputs["build_lock"].get("sha256")
        == sha256_file(LOCK_PATH),
        "test report build lock artifact is stale",
    )
    sources = load_json(Path("sources.lock.json"))
    base_source = sources.get("jf_open_huninn")
    require(
        isinstance(base_source, dict)
        and test_inputs["base_font"].get("sha256")
        == base_source.get("sha256"),
        "test report base font does not match sources.lock.json",
    )

    profile_code = "TWP"
    curated_rows = read_tsv_rows(
        expected_test_inputs["curated_shaping_cases"],
        5,
    )
    semantic_rows = read_tsv_rows(
        expected_test_inputs["semantic_cases"],
        5,
    )
    incident_rows = read_tsv_rows(
        expected_test_inputs["competitor_incidents"],
        7,
    )
    regression_rows = read_tsv_rows(
        expected_rule_inputs["regression_phrases"],
        2,
    )
    override_rows = read_tsv_rows(
        expected_rule_inputs["semantic_overrides"],
        2,
    )
    fallback_rows = read_tsv_rows(
        expected_rule_inputs["fallback_characters"],
        2,
    )
    regression_sources = {source for source, _ in regression_rows}
    overlap_audit = derive_stage_overlap_audit()
    expected_breakdown = {
        "curated": sum(row[0] == profile_code for row in curated_rows),
        "semantic": sum(row[0] == profile_code for row in semantic_rows),
        "competitor_incidents": sum(
            row[1] == profile_code for row in incident_rows
        ),
        "effective_phrase_regressions": len(regression_rows),
        "semantic_overrides_not_in_regressions": sum(
            source not in regression_sources
            for source, _ in override_rows
        ),
        "stage_overlap_bridges": len(overlap_audit.bridge_entries),
        "fallback_characters": len(fallback_rows),
    }
    require(
        all(value > 0 for value in expected_breakdown.values()),
        "test input registries contain an empty regression category",
    )
    expected_feature_paths = 3
    expected_shaping_cases = (
        expected_feature_paths * sum(expected_breakdown.values())
    )

    results = report.get("results")
    require(
        isinstance(results, dict) and set(results) == {"release"},
        "test report must contain exactly the release profile",
    )
    result = results["release"]
    require(isinstance(result, dict), "invalid release test result")
    sole_font_name, sole_font = next(iter(fonts.items()))
    require(
        result.get("font") == sole_font_name
        and result.get("font_sha256") == sole_font.get("sha256")
        and result.get("glyph_count") == sole_font.get("glyph_count"),
        "test report font binding does not match build.lock.json",
    )
    require(
        result.get("rule_profile") == profile_code
        and result.get("feature_paths_per_case")
        == expected_feature_paths
        and result.get("logical_case_breakdown")
        == expected_breakdown
        and result.get("shaping_cases") == expected_shaping_cases
        and result.get("cluster_cases") == expected_shaping_cases
        and result.get("semantic_cases")
        == expected_breakdown["semantic"] * expected_feature_paths
        and result.get("competitor_incident_cases")
        == (
            expected_breakdown["competitor_incidents"]
            * expected_feature_paths
        ),
        "test report exact case accounting is stale",
    )


def verify_input_coverage_report(
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    report = load_json(Path("reports/input-coverage-report.json"))
    require(
        report.get("schema_version") == 2,
        "unsupported input coverage report schema",
    )
    require(
        report.get("status") == "passed",
        "input coverage report did not pass",
    )

    sources = load_json(Path("sources.lock.json"))
    base_source = sources.get("jf_open_huninn")
    require(
        isinstance(base_source, dict)
        and isinstance(base_source.get("output"), str)
        and isinstance(base_source.get("sha256"), str),
        "sources.lock base-font record is invalid",
    )
    unicode_source = sources.get("unicode_unihan")
    require(
        isinstance(unicode_source, dict)
        and unicode_source
        == {
            "version": "17.0.0",
            "url": (
                "https://www.unicode.org/Public/17.0.0/ucd/"
                "Unihan.zip"
            ),
            "sha256": (
                "f7a48b2b545acfaa77b2d607ae28747404ce02bae"
                "fee16396c5d2d7a8ef34b5e"
            ),
            "output": "sources/Unihan-17.0.0.zip",
            "data_file": "Unihan_Variants.txt",
            "data_output": "sources/Unihan_Variants-17.0.0.txt",
            "data_sha256": (
                "3f23cd71872633f3350875d25bd388e83b60fa718"
                "07634c9a600ec26f38a68ab"
            ),
            "data_size": 675_169,
            "property": "kTraditionalVariant",
            "license": "Unicode-3.0",
            "license_file": "LICENSES/Unicode-3.0.txt",
            "license_sha256": (
                "23a0378bdfca56e6ad22147bdb90f5c7fca893bf"
                "3949678c51f3dafe7183d392"
            ),
        },
        "sources.lock Unicode 17.0 Unihan record is invalid",
    )

    expected_input_paths = {
        "base_font": Path(base_source["output"]),
        "build_lock": Path("build.lock.json"),
        "harness": Path("scripts/audit_input_coverage.py"),
        "policy": Path("tests/input_coverage_cases.tsv"),
        "direct_character_registry": Path(
            "tests/direct_character_cases.tsv"
        ),
        "stage_phrases": Path("rules/ST/phrases.tsv"),
        "fallback_characters": Path(
            "rules/TWP/fallback-characters.tsv"
        ),
        "semantic_overrides": Path("rules/TWP/overrides.tsv"),
        "frozen_unsupported_characters": Path(
            "rules/TWP/unsupported-final-characters.tsv"
        ),
        "rules_provenance": Path("rules/provenance.json"),
        "sources_lock": Path("sources.lock.json"),
        "unihan_zip": Path(unicode_source["output"]),
        "unihan_data": Path(unicode_source["data_output"]),
        "unicode_license": Path(unicode_source["license_file"]),
    }
    inputs = report.get("inputs")
    require(
        isinstance(inputs, dict)
        and set(inputs) == set(expected_input_paths),
        "input coverage report input contract is incomplete",
    )
    input_paths = set()
    for label, expected_path in expected_input_paths.items():
        actual_path = verify_artifact_record(
            inputs[label],
            f"input_coverage.inputs.{label}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == expected_path,
            f"input coverage {label} path is unexpected",
        )
        if label not in EXTERNAL_FETCHED_INPUT_LABELS:
            input_paths.add(actual_path)
    require(
        inputs["build_lock"].get("sha256") == sha256_file(LOCK_PATH),
        "input coverage report build lock binding is stale",
    )
    require(
        inputs["sources_lock"].get("sha256")
        == sha256_file(ROOT / "sources.lock.json"),
        "input coverage report sources lock binding is stale",
    )
    require(
        inputs["base_font"].get("sha256") == base_source["sha256"],
        "input coverage report base-font binding is stale",
    )
    require(
        inputs["unihan_zip"].get("sha256")
        == unicode_source["sha256"],
        "input coverage report Unihan ZIP binding is stale",
    )
    require(
        inputs["unihan_data"].get("sha256")
        == unicode_source["data_sha256"]
        and inputs["unihan_data"].get("size")
        == unicode_source["data_size"],
        "input coverage report Unihan data binding is stale",
    )
    require(
        inputs["unicode_license"].get("sha256")
        == unicode_source["license_sha256"],
        "input coverage report Unicode license binding is stale",
    )
    build_lock = load_json(Path("build.lock.json"))
    dependencies = build_lock.get("dependencies")
    platform_record = report.get("platform")
    require(
        isinstance(platform_record, dict)
        and isinstance(platform_record.get("system"), str)
        and bool(platform_record["system"])
        and isinstance(platform_record.get("release"), str)
        and bool(platform_record["release"])
        and isinstance(platform_record.get("machine"), str)
        and bool(platform_record["machine"])
        and platform_record.get("python")
        == build_lock.get("release_python")
        and isinstance(dependencies, dict)
        and {
            "fonttools": platform_record.get("fonttools"),
            "uharfbuzz": platform_record.get("uharfbuzz"),
        }
        == dependencies,
        "input coverage runtime does not match build.lock.json",
    )

    baseline = report.get("coverage_baseline")
    require(
        isinstance(baseline, dict)
        and isinstance(
            baseline.get("required_supported_characters"),
            int,
        )
        and isinstance(
            baseline.get("candidate_supported_characters"),
            int,
        )
        and isinstance(
            baseline.get("additional_supported_characters"),
            int,
        )
        and baseline["candidate_supported_characters"]
        == baseline["required_supported_characters"]
        + baseline["additional_supported_characters"]
        and baseline.get("unexpected_missing_characters") == 0
        and baseline.get("unexpected_missing") == []
        and baseline.get("notdef_codepoint_mappings_count_as_supported")
        is False
        and baseline.get("support_requires_required_path_shaping")
        is True
        and all(
            isinstance(baseline.get(field), str)
            and SHA256_PATTERN.fullmatch(baseline[field]) is not None
            for field in (
                "required_supported_sha256",
                "candidate_supported_sha256",
                "additional_supported_sha256",
                "candidate_missing_sha256",
            )
        ),
        "input coverage non-regression baseline is invalid",
    )

    sole_font_name, sole_font = next(iter(fonts.items()))
    font_record = report.get("font")
    font_path = verify_artifact_record(
        font_record,
        "input_coverage.font",
    ).relative_to(ROOT.resolve())
    require(
        isinstance(font_record, dict)
        and set(font_record) == {"path", "sha256", "size", "glyph_count"}
        and font_path == Path("dist") / sole_font_name
        and font_record.get("sha256") == sole_font.get("sha256")
        and font_record.get("size") == sole_font.get("size")
        and font_record.get("glyph_count") == sole_font.get("glyph_count"),
        "input coverage report font binding is stale",
    )

    gb2312 = report.get("gb2312")
    require(
        gb2312
        == {
            "characters": 7_445,
            "han_characters": 6_763,
            "non_han_characters": 682,
        },
        "input coverage report GB2312 repertoire is unexpected",
    )
    candidate = report.get("candidate_coverage")
    require(
        isinstance(candidate, dict),
        "input coverage report has no candidate coverage",
    )
    numeric_fields = (
        "supported_characters",
        "missing_characters",
        "supported_han_characters",
        "missing_han_characters",
        "missing_non_han_characters",
    )
    require(
        all(
            isinstance(candidate.get(field), int)
            and not isinstance(candidate.get(field), bool)
            and candidate[field] >= 0
            for field in numeric_fields
        ),
        "input coverage report contains invalid counts",
    )
    require(
        candidate["supported_characters"]
        + candidate["missing_characters"]
        == gb2312["characters"]
        and candidate["supported_han_characters"]
        + candidate["missing_han_characters"]
        == gb2312["han_characters"]
        and candidate["missing_characters"]
        == candidate["missing_han_characters"]
        + candidate["missing_non_han_characters"],
        "input coverage report counts are inconsistent",
    )
    require(
        candidate.get("coverage_percent")
        == round(
            100
            * candidate["supported_characters"]
            / gb2312["characters"],
            6,
        )
        and candidate.get("han_coverage_percent")
        == round(
            100
            * candidate["supported_han_characters"]
            / gb2312["han_characters"],
            6,
        ),
        "input coverage report percentages are inconsistent",
    )

    required_shaping = report.get("required_shaping")
    require(
        isinstance(required_shaping, dict)
        and required_shaping.get("feature")
        == "required rclt with liga/trad disabled"
        and required_shaping.get("checked_characters")
        == gb2312["characters"]
        and required_shaping.get("checked_han_characters")
        == gb2312["han_characters"]
        and required_shaping.get("checked_non_han_characters")
        == gb2312["non_han_characters"]
        and required_shaping.get("verified_supported_characters")
        == candidate["supported_characters"]
        and required_shaping.get("verified_supported_han_characters")
        == candidate["supported_han_characters"]
        and required_shaping.get("verified_supported_non_han_characters")
        == (
            gb2312["non_han_characters"]
            - candidate["missing_non_han_characters"]
        )
        and required_shaping.get("missing_or_unmapped_characters")
        == candidate["missing_characters"]
        and isinstance(
            required_shaping.get("cmap_claimed_supported_characters"),
            int,
        )
        and not isinstance(
            required_shaping.get("cmap_claimed_supported_characters"),
            bool,
        )
        and required_shaping["cmap_claimed_supported_characters"]
        == candidate["supported_characters"]
        and required_shaping.get("invalid_claimed_characters") == 0
        and required_shaping.get("invalid_claimed_entries") == []
        and required_shaping.get("legal_blank_inputs")
        == [
            {
                "source": "\u3000",
                "codepoint": "U+3000",
                "reason": "GB2312 IDEOGRAPHIC SPACE",
            }
        ]
        and required_shaping.get("requirements")
        == [
            "one or more non-zero glyph IDs",
            "positive total horizontal shaping advance",
            "visible outline except allowlisted space",
            "all non-outline placeholders have zero advance",
            "all source clusters retain zero",
        ],
        "input coverage required-path shaping contract is incomplete",
    )

    policy_rows = []
    for raw_line in (
        ROOT / expected_input_paths["policy"]
    ).read_text(encoding="utf-8").splitlines():
        if not raw_line or raw_line.startswith("#"):
            continue
        fields = raw_line.split("\t")
        require(
            len(fields) == 6 and all(fields),
            "input coverage policy contains an invalid row",
        )
        policy_rows.append(fields)

    unihan_policy_count = sum(
        row[3] == "Unihan kTraditionalVariant"
        for row in policy_rows
    )
    taiwan_exception_count = sum(
        row[3] == "OpenCC plus Taiwan variant"
        for row in policy_rows
    )
    unihan_evidence = report.get("unihan_evidence")
    require(
        isinstance(unihan_evidence, dict)
        and unihan_evidence.get("version") == unicode_source["version"]
        and unihan_evidence.get("property") == unicode_source["property"]
        and isinstance(unihan_evidence.get("variant_sources"), int)
        and unihan_evidence["variant_sources"] > 0
        and isinstance(unihan_evidence.get("variant_targets"), int)
        and unihan_evidence["variant_targets"]
        >= unihan_evidence["variant_sources"]
        and unihan_evidence.get("unihan_policy_mappings")
        == unihan_policy_count
        and unihan_evidence.get("taiwan_exception_mappings")
        == taiwan_exception_count,
        "input coverage Unihan evidence contract is invalid",
    )

    reviewed = report.get("reviewed_direct_mappings")
    require(
        isinstance(reviewed, dict)
        and isinstance(reviewed.get("entries"), list)
        and reviewed.get("count") == len(policy_rows)
        and reviewed.get("verified") == len(policy_rows)
        and reviewed.get("pending_rebuild") == 0
        and reviewed.get("shaping_cases") == len(policy_rows) * 3
        and len(reviewed["entries"]) == len(policy_rows),
        "input coverage reviewed mapping contract is incomplete",
    )
    seen_sources = set()
    for policy, entry in zip(policy_rows, reviewed["entries"]):
        require(
            isinstance(entry, dict),
            "input coverage reviewed mapping entry is invalid",
        )
        source, target, scope, basis, reference, rationale = policy
        require(
            {
                "source": entry.get("source"),
                "target": entry.get("target"),
                "scope": entry.get("scope"),
                "basis": entry.get("basis"),
                "reference": entry.get("reference"),
                "rationale": entry.get("rationale"),
            }
            == {
                "source": source,
                "target": target,
                "scope": scope,
                "basis": basis,
                "reference": reference,
                "rationale": rationale,
            }
            and len(source) == len(target) == 1
            and scope in {"GB2312", "extended-common"}
            and source not in seen_sources
            and entry.get("source_codepoint") == f"U+{ord(source):04X}"
            and entry.get("target_codepoint") == f"U+{ord(target):04X}"
            and entry.get("status") == "verified",
            "input coverage reviewed mapping entry is stale",
        )
        seen_sources.add(source)
        mapping_evidence = entry.get("mapping_evidence")
        require(
            isinstance(mapping_evidence, dict),
            f"input coverage {source} mapping evidence is missing",
        )
        if basis == "Unihan kTraditionalVariant":
            source_targets = mapping_evidence.get("source_targets")
            target_codepoints = mapping_evidence.get(
                "source_target_codepoints"
            )
            require(
                mapping_evidence.get("kind") == "unihan-property"
                and mapping_evidence.get("property")
                == unicode_source["property"]
                and isinstance(source_targets, list)
                and all(
                    isinstance(character, str) and len(character) == 1
                    for character in source_targets
                )
                and target in source_targets
                and len(source_targets) == len(set(source_targets))
                and target_codepoints
                == [
                    f"U+{ord(character):04X}"
                    for character in source_targets
                ],
                f"input coverage {source} Unihan evidence is invalid",
            )
        else:
            require(
                basis == "OpenCC plus Taiwan variant"
                and mapping_evidence.get("kind")
                == "reviewed-taiwan-exception"
                and mapping_evidence.get("frozen_opencc_target")
                == entry.get("frozen_opencc_target")
                and mapping_evidence.get("allowlist_reference")
                == reference,
                f"input coverage {source} Taiwan evidence is invalid",
            )
        paths = entry.get("feature_paths")
        require(
            isinstance(paths, dict)
            and set(paths) == {"required", "liga", "trad"},
            "input coverage feature-path contract is incomplete",
        )
        for feature, result in paths.items():
            require(
                isinstance(result, dict)
                and set(result)
                == {
                    "visible_glyphs",
                    "clusters",
                    "x_advances",
                    "y_advances",
                }
                and isinstance(result.get("visible_glyphs"), list)
                and len(result["visible_glyphs"]) == 1
                and isinstance(result["visible_glyphs"][0], int)
                and result["visible_glyphs"][0] > 0
                and result.get("clusters") == [0]
                and isinstance(result.get("x_advances"), list)
                and len(result["x_advances"]) == 1
                and isinstance(result["x_advances"][0], int)
                and result["x_advances"][0] > 0
                and isinstance(result.get("y_advances"), list)
                and len(result["y_advances"]) == 1
                and isinstance(result["y_advances"][0], int),
                f"input coverage {source} {feature} evidence is invalid",
            )

    projected = report.get("projected_after_reviewed_mappings")
    require(
        isinstance(projected, dict)
        and all(
            projected.get(field) == candidate.get(field)
            for field in (
                *numeric_fields,
                "coverage_percent",
                "han_coverage_percent",
            )
        ),
        "passed input coverage report still has projected changes",
    )
    require(
        isinstance(projected.get("frozen_target_missing_from_base"), int)
        and isinstance(
            projected.get("no_frozen_single_character_conversion"),
            int,
        )
        and projected["frozen_target_missing_from_base"]
        + projected["no_frozen_single_character_conversion"]
        == candidate["missing_han_characters"],
        "input coverage remaining Han categories are inconsistent",
    )

    gaps = report.get("remaining_gaps")
    require(
        isinstance(gaps, dict)
        and isinstance(gaps.get("han"), dict)
        and gaps["han"].get("after_reviewed_mappings") is True
        and gaps["han"].get("count")
        == candidate["missing_han_characters"]
        and isinstance(gaps["han"].get("entries"), list)
        and len(gaps["han"]["entries"])
        == candidate["missing_han_characters"]
        and isinstance(gaps.get("non_han"), dict)
        and gaps["non_han"].get("count")
        == candidate["missing_non_han_characters"],
        "input coverage remaining-gap contract is inconsistent",
    )
    return input_paths


def verify_context_reports(
    lock: dict[str, object],
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    frozen = load_json(Path("reports/frozen-context-audit.json"))
    require(frozen.get("schema_version") == 3, "unsupported frozen audit schema")
    require(frozen.get("status") == "passed", "frozen context audit did not pass")
    require(
        frozen.get("seed") == 20_260_729,
        "frozen context audit seed is not the release seed",
    )
    frozen_inputs = frozen.get("inputs")
    require(isinstance(frozen_inputs, dict), "frozen audit has no bound inputs")
    expected_frozen_input_keys = {
        "base_font",
        "build_lock",
        "font",
        "harness",
        "harness_dependencies",
        "production_policy_inputs",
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
        == {"build_fonts", "conversion_pipeline", "test_fonts"},
        "frozen audit harness dependency contract is incomplete",
    )
    verify_path_keyed_artifacts(
        frozen_inputs["production_policy_inputs"],
        EXPECTED_PRODUCTION_POLICY_INPUTS,
        "frozen.inputs.production_policy_inputs",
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
        frozen_artifact_count
        == 17 + len(EXPECTED_PRODUCTION_POLICY_INPUTS),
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
    require(
        frozen_platform.get("python") == lock.get("release_python"),
        "frozen audit Python does not match build.lock.json",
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
        and frozen_result.get("unique_checked_inputs") == 10_000
        and frozen_result.get("checked_cases") == 10_000
        and isinstance(frozen_result.get("candidate_cases"), int)
        and frozen_result["candidate_cases"] >= 10_000
        and isinstance(frozen_result.get("duplicate_candidates"), int)
        and frozen_result["duplicate_candidates"] >= 0
        and frozen_result["candidate_cases"]
        == 10_000 + frozen_result["duplicate_candidates"]
        and frozen_result.get("skipped_missing_glyphs") == 0
        and frozen_result.get("failures") == 0,
        "frozen context audit must be exactly 10,000 checked cases with no skips",
    )
    overlap_audit = derive_stage_overlap_audit()
    require(
        frozen_result.get("manual_semantic_override_rules") == 484
        and frozen_result.get("stage_overlap_bridge_rules")
        == len(overlap_audit.bridge_entries),
        "frozen context semantic policy accounting is stale",
    )

    report = load_json(Path("reports/opencc-context-audit.json"))
    require(report.get("schema_version") == 3, "unsupported OpenCC audit schema")
    require(report.get("status") == "passed", "OpenCC context audit did not pass")
    require(report.get("profile") == "TWP", "OpenCC audit profile is not TWP")
    require(
        report.get("seed") == 20_260_728,
        "OpenCC context audit seed is not the release seed",
    )
    inputs = report.get("inputs")
    require(isinstance(inputs, dict), "OpenCC audit has no bound inputs")
    expected_input_keys = {
        "base_font",
        "build_lock",
        "fallback_characters",
        "font",
        "harness",
        "harness_dependencies",
        "production_policy_inputs",
        "regression_phrases",
        "rules_provenance",
        "semantic_overrides",
        "sources_lock",
    }
    require(
        set(inputs) == expected_input_keys,
        "OpenCC audit input contract is incomplete",
    )
    require(
        isinstance(inputs["harness_dependencies"], dict)
        and set(inputs["harness_dependencies"])
        == {"build_fonts", "conversion_pipeline", "test_fonts"},
        "OpenCC audit harness dependency contract is incomplete",
    )
    verify_path_keyed_artifacts(
        inputs["production_policy_inputs"],
        EXPECTED_PRODUCTION_POLICY_INPUTS,
        "opencc.inputs.production_policy_inputs",
    )
    input_paths = set()
    artifact_count = 0
    for label, record in iter_artifact_records(inputs, "opencc.inputs"):
        input_paths.add(
            verify_artifact_record(record, label).relative_to(ROOT.resolve())
        )
        artifact_count += 1
    require(
        artifact_count
        == 12 + len(EXPECTED_PRODUCTION_POLICY_INPUTS),
        "OpenCC audit input artifact count changed",
    )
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
        and isinstance(result.get("candidate_cases"), int)
        and result["candidate_cases"] >= 10_000
        and isinstance(result.get("duplicate_candidates"), int)
        and result["duplicate_candidates"] >= 0
        and isinstance(
            result.get("excluded_semantic_override_candidates"),
            int,
        )
        and result["excluded_semantic_override_candidates"] >= 0
        and result["candidate_cases"]
        == (
            10_000
            + result["duplicate_candidates"]
            + result["excluded_semantic_override_candidates"]
        )
        and result.get("skipped_missing_glyphs") == 0
        and result.get("failures") == 0,
        "OpenCC audit must be exactly 10,000 unique checked cases with no skips",
    )
    semantic = report.get("semantic_overrides")
    require(isinstance(semantic, dict), "OpenCC semantic override audit is missing")
    overlap_audit = derive_stage_overlap_audit()
    expected_manual_rules = inputs["semantic_overrides"].get("rules")
    expected_bridge_rules = len(overlap_audit.bridge_entries)
    semantic_integer_fields = (
        "tested_rules",
        "font_matches_local_policy",
        "manual_rules",
        "stage_overlap_bridge_rules",
        "opencc_baseline_aligned",
        "intentional_opencc_divergences",
        "failures",
    )
    require(
        isinstance(expected_manual_rules, int)
        and not isinstance(expected_manual_rules, bool)
        and all(
            isinstance(semantic.get(field), int)
            and not isinstance(semantic.get(field), bool)
            for field in semantic_integer_fields
        )
        and semantic.get("tested_rules")
        == semantic.get("font_matches_local_policy")
        and semantic.get("manual_rules") == expected_manual_rules
        and semantic.get("stage_overlap_bridge_rules")
        == expected_bridge_rules
        and semantic.get("tested_rules")
        == expected_manual_rules + expected_bridge_rules
        and semantic.get("opencc_baseline_aligned")
        + semantic.get("intentional_opencc_divergences")
        == semantic.get("tested_rules")
        and semantic.get("failures") == 0,
        "OpenCC semantic override coverage is incomplete",
    )
    return frozen_input_paths | input_paths


def verify_quality_report(
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    report = load_json(Path("reports/quality-report.json"))
    require(
        report.get("schema_version") == 2,
        "unsupported quality report schema",
    )
    require(
        report.get("status") == "passed",
        "quality report did not pass",
    )
    require(
        report.get("build_lock_sha256") == sha256_file(LOCK_PATH),
        "quality report build lock binding is stale",
    )

    expected_inputs = {
        "build_lock": Path("build.lock.json"),
        "harness": Path("scripts/quality_gate.py"),
        "requirements_dev_lock": Path("requirements-dev.lock.txt"),
        "fontbakery_baseline": Path("tests/fontbakery-baseline.json"),
    }
    inputs = report.get("inputs")
    require(
        isinstance(inputs, dict)
        and set(inputs) == set(expected_inputs),
        "quality report input contract is incomplete",
    )
    bound_inputs = set()
    for label, expected_path in expected_inputs.items():
        actual_path = verify_artifact_record(
            inputs[label],
            f"quality.inputs.{label}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == expected_path,
            f"quality input {label} path is unexpected",
        )
        bound_inputs.add(actual_path)
    require(
        inputs["build_lock"].get("sha256") == sha256_file(LOCK_PATH),
        "quality input build lock binding is stale",
    )

    build_lock = load_json(Path("build.lock.json"))
    platform_record = report.get("platform")
    require(
        isinstance(platform_record, dict)
        and isinstance(platform_record.get("system"), str)
        and bool(platform_record["system"])
        and isinstance(platform_record.get("release"), str)
        and bool(platform_record["release"])
        and isinstance(platform_record.get("machine"), str)
        and bool(platform_record["machine"])
        and platform_record.get("python")
        == build_lock.get("release_python"),
        "quality report platform does not match build.lock.json",
    )
    locked_tool_versions = pinned_requirement_versions(
        Path("requirements-dev.lock.txt"),
        QUALITY_TOOL_NAMES,
    )
    require(
        report.get("tool_versions") == locked_tool_versions
        and locked_tool_versions["fonttools"]
        == (build_lock.get("dependencies") or {}).get("fonttools"),
        "quality tool versions do not match the release locks",
    )

    tool_artifacts = report.get("tool_artifacts")
    require(
        isinstance(tool_artifacts, dict)
        and set(tool_artifacts) == {"ots_sanitize"},
        "quality tool artifact contract is incomplete",
    )
    reported_ots = tool_artifacts["ots_sanitize"]
    require(
        isinstance(reported_ots, dict)
        and set(reported_ots)
        == {"path", "sha256", "size", "wheel_record"},
        "quality OTS artifact record is invalid",
    )
    verify_embedded_artifact_record(
        {
            key: reported_ots.get(key)
            for key in ("path", "sha256", "size")
        },
        "quality.tool_artifacts.ots_sanitize",
    )
    wheel_record = reported_ots.get("wheel_record")
    require(
        isinstance(wheel_record, dict)
        and set(wheel_record) == {"algorithm", "sha256", "size"}
        and wheel_record.get("algorithm") == "sha256"
        and wheel_record.get("sha256") == reported_ots.get("sha256")
        and wheel_record.get("size") == reported_ots.get("size"),
        "quality OTS wheel RECORD binding is invalid",
    )
    require(
        reported_ots == installed_ots_record(),
        "quality OTS evidence does not match the installed locked wheel",
    )

    baseline_path = verify_artifact_record(
        inputs["fontbakery_baseline"],
        "quality.inputs.fontbakery_baseline",
    )
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    require(
        baseline.get("schema_version") == 1
        and baseline.get("fontbakery_version")
        == locked_tool_versions["fontbakery"]
        and isinstance(baseline.get("findings"), dict),
        "FontBakery baseline contract is invalid",
    )
    baseline_findings = baseline["findings"]
    baseline_fails = sorted(
        identifier
        for identifier, finding in baseline_findings.items()
        if isinstance(finding, dict) and finding.get("status") == "FAIL"
    )
    baseline_warnings = sorted(
        identifier
        for identifier, finding in baseline_findings.items()
        if isinstance(finding, dict) and finding.get("status") == "WARN"
    )
    policy = report.get("policy")
    require(
        isinstance(policy, dict)
        and policy.get("allowed_inherited_fails") == baseline_fails
        and policy.get("allowed_warnings") == baseline_warnings
        and isinstance(policy.get("network_checks"), str)
        and bool(policy["network_checks"])
        and isinstance(policy.get("finding_policy"), str)
        and bool(policy["finding_policy"])
        and isinstance(policy.get("optional_vendor_profiles"), str)
        and bool(policy["optional_vendor_profiles"]),
        "quality policy does not match the finding baseline",
    )
    fontbakery_report = verify_artifact_record(
        report.get("fontbakery_report"),
        "quality.fontbakery_report",
    )
    require(
        fontbakery_report.relative_to(ROOT.resolve())
        == Path("reports/fontbakery-report.json")
        and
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
        actual_fonts[filename] = {
            "sha256": entry.get("sha256"),
            "size": entry.get("size"),
            "glyph_count": entry.get("glyph_count"),
        }
        require(
            entry.get("finding_fingerprints") == baseline_findings
            and entry.get("documented_inherited_fails")
            == baseline_fails
            and entry.get("documented_warnings")
            == baseline_warnings
            and entry.get("required_passes")
            == sorted(QUALITY_REQUIRED_PASSES),
            f"{filename} FontBakery findings are not baseline-bound",
        )
    require(
        actual_fonts
        == {
            filename: {
                "sha256": expected["sha256"],
                "size": expected["size"],
                "glyph_count": expected["glyph_count"],
            }
            for filename, expected in fonts.items()
        },
        "quality report font bindings do not match build.lock.json",
    )
    bound_inputs.add(fontbakery_report.relative_to(ROOT.resolve()))
    return bound_inputs


def verify_reproducibility_report(
    lock: dict[str, object],
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    report = load_json(Path("reports/reproducibility-report.json"))
    require(report.get("schema_version") == 2, "unsupported reproducibility schema")
    require(report.get("status") == "passed", "reproducibility report did not pass")
    require(
        report.get("build_lock_sha256") == sha256_file(LOCK_PATH),
        "reproducibility report build lock binding is stale",
    )
    python_version = report.get("python")
    require(
        isinstance(python_version, str)
        and python_version == lock.get("release_python"),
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
    inputs = report.get("inputs")
    expected_inputs = {
        "build_lock": Path("build.lock.json"),
        "python_version": Path(".python-version"),
        "project": Path("project.json"),
        "sources_lock": Path("sources.lock.json"),
        "harness": Path("scripts/reproducibility_gate.py"),
        "build_script": Path("scripts/build_fonts.py"),
    }
    require(
        isinstance(inputs, dict)
        and set(inputs) == {*expected_inputs, "build_inputs"},
        "reproducibility input contract is incomplete",
    )
    bound_inputs = set()
    for label, expected_path in expected_inputs.items():
        actual_path = verify_artifact_record(
            inputs[label],
            f"reproducibility.inputs.{label}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == expected_path,
            f"reproducibility {label} path is unexpected",
        )
        bound_inputs.add(actual_path)
    build_inputs = inputs["build_inputs"]
    require(
        isinstance(build_inputs, dict)
        and set(build_inputs)
        == {
            "base_font",
            "build_script",
            "project",
            "sources_lock",
            "production_policy",
            "rules",
        },
        "reproducibility build input contract is incomplete",
    )
    expected_build_direct = {
        "base_font": Path("sources/jf-openhuninn-2.1.ttf"),
        "build_script": Path("scripts/build_fonts.py"),
        "project": Path("project.json"),
        "sources_lock": Path("sources.lock.json"),
    }
    for label, expected_path in expected_build_direct.items():
        actual_path = verify_artifact_record(
            build_inputs[label],
            f"reproducibility.inputs.build_inputs.{label}",
        ).relative_to(ROOT.resolve())
        require(
            actual_path == expected_path,
            f"reproducibility build input {label} is unexpected",
        )
        bound_inputs.add(actual_path)
    bound_inputs.update(
        verify_path_keyed_artifacts(
            build_inputs["production_policy"],
            EXPECTED_PRODUCTION_POLICY_INPUTS,
            "reproducibility.inputs.build_inputs.production_policy",
        )
    )
    bound_inputs.update(
        verify_path_keyed_artifacts(
            build_inputs["rules"],
            EXPECTED_BUILD_RULE_INPUTS,
            "reproducibility.inputs.build_inputs.rules",
        )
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
    return bound_inputs


def verify_engine_reports(
    fonts: dict[str, dict[str, object]],
) -> set[Path]:
    expected = expected_font_records(fonts)
    lock_hash = sha256_file(LOCK_PATH)
    sources = load_json(Path("sources.lock.json"))
    manifest_path = Path("tests/engine_cases.json")
    manifest = validate_engine_manifest(load_json(manifest_path))
    base_source = sources.get("jf_open_huninn")
    require(
        isinstance(base_source, dict)
        and manifest["reference_font"] == base_source.get("output"),
        "engine manifest reference is not the locked base font",
    )
    reference_path = base_source["output"]
    reference = repository_file(reference_path, "engine.reference")
    expected_references = {
        reference_path: {
            "sha256": base_source.get("sha256"),
            "size": reference.stat().st_size,
        }
    }
    require(
        sha256_file(reference) == base_source.get("sha256"),
        "locked engine reference font is stale",
    )
    expected_harnesses = {
        "CoreText": Path("tests/coretext_check.swift"),
        "DirectWrite": Path("tests/directwrite_check.cpp"),
        "Chromium": Path("tests/browser_check.html"),
    }
    bound_inputs = {
        manifest_path,
        Path("scripts/engine_report_contract.py"),
    }
    for engine, path in ENGINE_REPORTS.items():
        report = load_json(path)
        try:
            validate_engine_results(engine, report, manifest)
        except ContractError as error:
            require(False, f"{engine} evidence contract failed: {error}")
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
            require(
                platform.startswith("macOS-"),
                "CoreText report is not from macOS",
            )
        elif engine == "DirectWrite":
            require(
                platform.startswith("Windows-"),
                "DirectWrite report is not from Windows",
            )

        harness_path = verify_artifact_record(
            report.get("harness"),
            f"{engine}.harness",
        ).relative_to(ROOT.resolve())
        require(
            harness_path == expected_harnesses[engine],
            f"{engine} harness path is unexpected",
        )
        bound_inputs.add(harness_path)
        manifest_artifact_path = verify_artifact_record(
            report.get("engine_manifest"),
            f"{engine}.engine_manifest",
        ).relative_to(ROOT.resolve())
        require(
            manifest_artifact_path == manifest_path,
            f"{engine} manifest path is unexpected",
        )
        contract_path = verify_artifact_record(
            report.get("report_contract"),
            f"{engine}.report_contract",
        ).relative_to(ROOT.resolve())
        require(
            contract_path == Path("scripts/engine_report_contract.py"),
            f"{engine} report-contract path is unexpected",
        )
        require(
            report.get("references") == expected_references,
            f"{engine} base-font reference binding is stale",
        )
        require(
            report.get("sources_lock_sha256")
            == sha256_file(ROOT / "sources.lock.json"),
            f"{engine} sources.lock binding is stale",
        )

        dependencies = report.get("harness_dependencies")
        generated = report.get("generated_fixtures")
        if engine == "DirectWrite":
            require(
                isinstance(dependencies, dict)
                and set(dependencies) == {"fixture_generator"},
                "DirectWrite fixture-generator binding is incomplete",
            )
            generator_path = verify_artifact_record(
                dependencies["fixture_generator"],
                "DirectWrite.fixture_generator",
            ).relative_to(ROOT.resolve())
            require(
                generator_path == Path("scripts/generate_engine_fixtures.py"),
                "DirectWrite fixture-generator path is unexpected",
            )
            require(
                isinstance(generated, dict)
                and set(generated) == {"directwrite_header"},
                "DirectWrite generated-fixture binding is incomplete",
            )
            generated_path = verify_artifact_record(
                generated["directwrite_header"],
                "DirectWrite.generated_fixture",
            ).relative_to(ROOT.resolve())
            require(
                generated_path
                == Path("reports/engine_cases.generated.hpp"),
                "DirectWrite generated-fixture path is unexpected",
            )
            require(
                report.get("fixture_manifest_sha256")
                == sha256_file(ROOT / manifest_path),
                "DirectWrite fixture manifest binding is stale",
            )
            bound_inputs.update({generator_path, generated_path})
        else:
            require(
                dependencies == {} and generated == {},
                f"{engine} has unexpected generated-fixture bindings",
            )
        if engine == "Chromium":
            require(
                report.get("reference_font_path") == reference_path,
                "Chromium reference-font path is stale",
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
    release_consistency_result = audit_release_consistency()
    require(
        not release_consistency_result.errors,
        "release-consistency audit did not pass: "
        + "; ".join(release_consistency_result.errors),
    )
    stage_shadow_result = audit_stage_shadows(fail_on_review=True)
    require(
        not stage_shadow_result.errors,
        "stage-shadow audit did not pass: "
        + "; ".join(stage_shadow_result.errors),
    )
    stage_overlap_result = audit_stage_overlaps(
        fail_on_unclassified_multichar=True
    )
    require(
        not stage_overlap_result.errors,
        "stage-overlap audit did not pass: "
        + "; ".join(stage_overlap_result.errors),
    )
    dynamic_inputs = verify_build_report(project, fonts)
    verify_test_report(fonts)
    dynamic_inputs.update(verify_input_coverage_report(fonts))
    dynamic_inputs.update(verify_context_reports(lock, fonts))
    dynamic_inputs.update(verify_quality_report(fonts))
    dynamic_inputs.update(verify_reproducibility_report(lock, fonts))
    dynamic_inputs.update(verify_engine_reports(fonts))
    dynamic_inputs.update(
        {
            Path("scripts/audit_stage_overlaps.py"),
            Path("tests/stage_overlap_baseline.json"),
            Path("tests/stage_overlap_cases.tsv"),
            Path("tests/stage_overlap_family_policies.tsv"),
        }
    )
    return dynamic_inputs


def committed_release_sources() -> set[Path]:
    committed_output = subprocess.run(
        (
            "git",
            "ls-tree",
            "-r",
            "-z",
            "--name-only",
            "HEAD",
            "--",
            "scripts",
            "rules",
            "tests",
        ),
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
    ).stdout
    committed_sources = {
        Path(raw_path.decode("utf-8"))
        for raw_path in committed_output.split(b"\0")
        if raw_path
    }
    require(
        bool(committed_sources),
        "tagged HEAD contains no committed release sources",
    )
    return committed_sources


def verify_early_static_release_state(
    manual_report: dict[str, object],
) -> None:
    paths = set(BASE_FILES)
    paths.update(committed_release_sources())
    fixture = manual_report["fixture"]
    paths.add(Path(fixture["file"]))
    for item in manual_report["versioned_visual_evidence"]:
        paths.add(Path(item["file"]))
    static_paths = tuple(
        sorted(
            (
                path
                for path in paths
                if not is_generated_release_input(path)
            ),
            key=lambda path: path.as_posix(),
        )
    )
    for path in static_paths:
        repository_file(path.as_posix(), f"static release input {path}")
    verify_static_inputs_match_head(static_paths)


def release_files(
    fonts: dict[str, dict[str, object]],
    manual_report: dict[str, object],
    bound_inputs: set[Path],
) -> tuple[Path, ...]:
    paths = set(BASE_FILES)
    paths.update(Path("dist") / filename for filename in fonts)
    paths.update(bound_inputs)
    paths.update(committed_release_sources())

    fixture = manual_report["fixture"]
    paths.add(Path(fixture["file"]))
    for item in manual_report["versioned_visual_evidence"]:
        paths.add(Path(item["file"]))

    for path in sorted(paths):
        repository_file(path.as_posix(), f"release input {path}")
    release_paths = tuple(
        sorted(paths, key=lambda path: path.as_posix())
    )
    verify_static_inputs_match_head(release_paths)
    return release_paths


def is_generated_release_input(path: Path) -> bool:
    return (
        path.parts[:1] == ("dist",)
        or path in GENERATED_RELEASE_INPUTS
        or path in PINNED_FETCHED_RELEASE_INPUTS
    )


def git_head_bytes(path: Path) -> bytes:
    relative = path.as_posix()
    committed = subprocess.run(
        ("git", "show", f"HEAD:{relative}"),
        cwd=ROOT,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    require(
        committed.returncode == 0,
        f"static release input is absent from tagged HEAD: {relative}",
    )
    return committed.stdout


def verify_static_inputs_match_head(paths: tuple[Path, ...]) -> None:
    for path in paths:
        if is_generated_release_input(path):
            continue
        working_bytes = repository_file(
            path.as_posix(),
            f"static release input {path}",
        ).read_bytes()
        require(
            git_head_bytes(path) == working_bytes,
            f"static release input differs from tagged HEAD: {path}",
        )


def archive_relative(path: Path) -> str:
    if path.parts[0] == "dist":
        return path.name
    return path.as_posix()


def portable_archive_key(path: str) -> str:
    require(path != "", "archive path must not be empty")
    require("\\" not in path, f"archive path uses a backslash: {path!r}")
    require(
        not path.startswith("/") and not path.endswith("/"),
        f"archive path must be relative and name a file: {path!r}",
    )
    components = path.split("/")
    normalized_components = []
    for component in components:
        require(
            component not in {"", ".", ".."},
            f"archive path has an unsafe component: {path!r}",
        )
        require(
            component == unicodedata.normalize("NFC", component),
            f"archive path is not NFC-normalized: {path!r}",
        )
        require(
            not component.endswith((" ", ".")),
            f"archive path has a Windows-trimmed component: {path!r}",
        )
        require(
            not any(
                ord(character) < 32
                or ord(character) == 127
                or unicodedata.category(character) == "Cs"
                for character in component
            ),
            f"archive path has a control or surrogate character: {path!r}",
        )
        require(
            not any(
                character in WINDOWS_FORBIDDEN_CHARACTERS
                for character in component
            ),
            f"archive path is not portable to Windows: {path!r}",
        )
        device_name = component.split(".", 1)[0].casefold()
        require(
            device_name not in WINDOWS_RESERVED_COMPONENTS,
            f"archive path uses a Windows device name: {path!r}",
        )
        normalized_components.append(component.casefold())
    return "/".join(normalized_components)


def verify_portable_archive_paths(paths: list[str], label: str) -> None:
    keys: dict[str, str] = {}
    for path in paths:
        key = portable_archive_key(path)
        previous = keys.get(key)
        require(
            previous is None,
            f"{label} contains a case/NFC-colliding path: "
            f"{previous!r} and {path!r}",
        )
        keys[key] = path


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
    info.create_system = 3
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data)


def build_payload(
    files: tuple[Path, ...],
) -> tuple[dict[str, bytes], list[dict[str, object]]]:
    payload: dict[str, bytes] = {}
    manifest_files = []
    for source in files:
        require(
            not source.is_absolute() and ".." not in source.parts,
            f"unsafe payload source path: {source}",
        )
        source_path = repository_file(
            source.as_posix(),
            f"payload source {source}",
        )
        archive_path = archive_relative(source)
        require(
            archive_path not in {MANIFEST_NAME, CHECKSUMS_NAME},
            f"reserved archive path: {archive_path}",
        )
        require(archive_path not in payload, f"duplicate archive path: {archive_path}")
        data = source_path.read_bytes()
        payload[archive_path] = data
        manifest_files.append(
            {
                "path": archive_path,
                "source": source.as_posix(),
                "size": len(data),
                "sha256": sha256_bytes(data),
            }
        )
    verify_portable_archive_paths(
        [*payload, MANIFEST_NAME, CHECKSUMS_NAME],
        "release payload",
    )
    privacy_errors = audit_named_bytes(list(payload.items()))
    require(
        not privacy_errors,
        "payload privacy audit failed: " + "; ".join(privacy_errors),
    )
    return payload, manifest_files


def verify_archive(
    output: Path,
    package_name: str,
    payload: dict[str, bytes],
    manifest_data: bytes,
    checksum_data: bytes,
    fixed_zip_time: tuple[int, int, int, int, int, int],
) -> None:
    generated = {
        MANIFEST_NAME: manifest_data,
        CHECKSUMS_NAME: checksum_data,
    }
    expected = {
        f"{package_name}/{path}": data
        for path, data in {**payload, **generated}.items()
    }
    verify_portable_archive_paths(
        list(expected),
        f"{package_name} ZIP",
    )
    with zipfile.ZipFile(output) as archive:
        names = archive.namelist()
        verify_portable_archive_paths(names, f"{package_name} ZIP")
        require(len(names) == len(set(names)), "ZIP contains duplicate members")
        require(set(names) == set(expected), "ZIP member set is incomplete")
        for info in archive.infolist():
            require(
                not Path(info.filename).is_absolute()
                and ".." not in Path(info.filename).parts,
                f"ZIP contains unsafe member path: {info.filename}",
            )
            require(
                info.create_system == 3
                and info.date_time == fixed_zip_time
                and info.compress_type == zipfile.ZIP_STORED
                and info.external_attr == 0o100644 << 16,
                f"ZIP member metadata is not deterministic: "
                f"{info.filename}",
            )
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
    git_commit: str,
    fixed_zip_time: tuple[int, int, int, int, int, int],
) -> dict[str, object]:
    payload, manifest_files = build_payload(files)
    manifest = {
        "schema_version": 2,
        "package": package_name,
        "package_kind": package_kind,
        "version": version,
        "release_tag": release_tag,
        "git_commit": git_commit,
        "build_lock_sha256": sha256_file(LOCK_PATH),
        "reproducibility_scope": (
            "cross-run reproducible for the pinned user payload"
            if package_kind == "user-install"
            else "deterministic container for identical run-specific "
            "evidence payload bytes"
        ),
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
        fixed_zip_time,
    )

    output_hash = sha256_file(output)
    external_checksum = output.with_name(output.name + ".sha256")
    external_checksum_data = (
        f"{output_hash}  {output.name}\n".encode("utf-8")
    )
    external_checksum.write_bytes(external_checksum_data)
    require(
        external_checksum.read_bytes() == external_checksum_data
        and sha256_file(output) == output_hash,
        f"{package_kind} external ZIP checksum verification failed",
    )
    return {
        "kind": package_kind,
        "git_commit": git_commit,
        "reproducibility_scope": manifest["reproducibility_scope"],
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
    verify_declared_dependency_contracts()
    public_audit = audit_public_tree(
        "HEAD",
        require_worktree_match=True,
        allowed_unstaged_paths=frozenset(
            path.as_posix() for path in GENERATED_RELEASE_INPUTS
        ),
    )
    require(
        not public_audit.errors,
        "public repository audit failed: "
        + "; ".join(public_audit.errors),
    )
    project = validate_release_metadata(args.tag, announce=False)
    git_commit = release_git_identity(args.tag)
    require_complete = not is_release_candidate_tag(args.tag)
    manual_report = verify_compatibility(require_complete=require_complete)
    verify_early_static_release_state(manual_report)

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
    for path in user_files:
        repository_file(path.as_posix(), f"user package input {path}")
    evidence_files = release_files(fonts, manual_report, bound_inputs)
    archives = {
        "user": create_archive(
            package_name=user_package_name,
            package_kind="user-install",
            files=user_files,
            version=version,
            release_tag=args.tag,
            git_commit=git_commit,
            fixed_zip_time=fixed_zip_time,
        ),
        "evidence": create_archive(
            package_name=evidence_package_name,
            package_kind="source-and-evidence",
            files=evidence_files,
            version=version,
            release_tag=args.tag,
            git_commit=git_commit,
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
    aggregate_checksum_members = sorted(
        [
            *fonts,
            *(archive["archive"] for archive in archives.values()),
            "release-report.json",
        ]
    )
    published_assets = sorted(
        [
            *aggregate_checksum_members,
            *(
                archive["external_checksum"]["file"]
                for archive in archives.values()
            ),
            "SHA256SUMS",
        ]
    )
    workflow_sources = {}
    for relative in (
        Path(".github/workflows/build.yml"),
        Path(".github/workflows/release.yml"),
    ):
        path = ROOT / relative
        workflow_sources[relative.as_posix()] = {
            "sha256": sha256_file(path),
            "size": path.stat().st_size,
        }
    report = {
        "schema_version": 4,
        "version": version,
        "release_tag": args.tag,
        "git_commit": git_commit,
        "release_kind": "stable" if require_complete else "release-candidate",
        "reproducibility": {
            "user_install": (
                "cross-run reproducible for the pinned user payload"
            ),
            "source_and_evidence": (
                "deterministic container for identical run-specific "
                "evidence payload bytes"
            ),
        },
        "public_repository_audit": {
            "status": "passed",
            "source": "HEAD+allowlisted-generated-evidence",
            "git_commit": git_commit,
            "checked_files": public_audit.checked_files,
            "checked_bytes": public_audit.checked_bytes,
            "allowed_generated_worktree_paths": sorted(
                path.as_posix() for path in GENERATED_RELEASE_INPUTS
            ),
        },
        "archives": archives,
        "font_checksums": font_checksums,
        "published_assets": published_assets,
        "workflow_sources": workflow_sources,
        "integrity_index": {
            "file": "SHA256SUMS",
            "algorithm": "SHA-256",
            "covered_release_assets": aggregate_checksum_members,
        },
    }
    release_report_path = ROOT / "reports" / "release-report.json"
    release_report_path.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    require(
        json.loads(release_report_path.read_text(encoding="utf-8"))
        == report,
        "release report did not round-trip byte generation",
    )
    checksum_assets = {
        filename: ROOT / "dist" / filename
        for filename in fonts
    }
    for archive in archives.values():
        checksum_assets[archive["archive"]] = (
            RELEASE_DIR / archive["archive"]
        )
    checksum_assets["release-report.json"] = release_report_path
    aggregate_checksum_data = (
        "\n".join(
            f"{sha256_file(path)}  {name}"
            for name, path in sorted(checksum_assets.items())
        )
        + "\n"
    )
    require(
        sorted(checksum_assets) == aggregate_checksum_members,
        "aggregate release checksum member set is incomplete",
    )
    aggregate_checksum_path = RELEASE_DIR / "SHA256SUMS"
    aggregate_checksum_path.write_text(
        aggregate_checksum_data,
        encoding="utf-8",
    )
    require(
        aggregate_checksum_path.read_text(encoding="utf-8")
        == aggregate_checksum_data,
        "aggregate release checksum verification failed",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
