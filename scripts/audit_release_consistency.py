#!/usr/bin/env python3
"""Fail closed when public release facts drift from repository sources.

This audit is intentionally dependency-free and does not inspect generated
fonts or execute shaping tests.  Every public claim is enclosed by a named
``release-consistency`` marker.  The contract below assigns facts to each
marker, so the audit only examines explicit claim blocks instead of guessing
from unrelated numbers elsewhere in a document.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
OPEN_MARKER = re.compile(
    r"<!--\s*release-consistency:([a-z0-9-]+)\s*-->"
)
CLOSE_MARKER = "<!-- /release-consistency -->"
SEMVER = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
COMMIT_HASH = re.compile(r"[0-9a-f]{40}")
MONTHS = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


@dataclass(frozen=True)
class Fact:
    key: str
    value: str
    kind: str


@dataclass(frozen=True)
class ClaimSpec:
    marker: str
    path: Path
    facts: tuple[str, ...]


@dataclass(frozen=True)
class MarkedBlock:
    marker: str
    content: str
    line: int


@dataclass(frozen=True)
class AuditResult:
    facts: dict[str, str]
    claims_checked: int
    errors: tuple[str, ...]


# Marker names are stable public-document interfaces.  A claim may move within
# its file without changing the contract, but removing a marker or changing a
# displayed release fact fails closed.
CLAIMS = (
    ClaimSpec(
        "readme-stage1-characters",
        Path("README.md"),
        ("stage1_character_rules",),
    ),
    ClaimSpec(
        "readme-stage1-phrases",
        Path("README.md"),
        ("stage1_phrase_rules",),
    ),
    ClaimSpec(
        "readme-regional-overrides",
        Path("README.md"),
        (
            "regional_phrase_rules",
            "semantic_override_rules",
            "stage_overlap_generated_bridges",
        ),
    ),
    ClaimSpec(
        "readme-regression-coverage",
        Path("README.md"),
        (
            "semantic_override_rules",
            "semantic_cases",
            "competitor_incidents",
            "chromium_release_cases",
            "chromium_diagnostic_cases",
        ),
    ),
    ClaimSpec(
        "readme-stage-overlaps",
        Path("README.md"),
        (
            "stage_overlap_multichar_candidates",
            "stage_overlap_protected_candidates",
            "stage_overlap_accepted_candidates",
            "stage_overlap_multichar_unclassified",
            "stage_overlap_generated_bridges",
        ),
    ),
    ClaimSpec(
        "readme-release-python",
        Path("README.md"),
        ("release_python",),
    ),
    ClaimSpec(
        "readme-release-version",
        Path("README.md"),
        ("project_version",),
    ),
    ClaimSpec(
        "fontlog-version",
        Path("FONTLOG.txt"),
        ("project_version", "release_date"),
    ),
    ClaimSpec(
        "fontlog-opencc-pin",
        Path("FONTLOG.txt"),
        ("opencc_commit",),
    ),
    ClaimSpec(
        "fontlog-stage1-phrases",
        Path("FONTLOG.txt"),
        ("stage1_phrase_rules",),
    ),
    ClaimSpec(
        "fontlog-regional-phrases",
        Path("FONTLOG.txt"),
        ("regional_phrase_rules",),
    ),
    ClaimSpec(
        "fontlog-semantic-overrides",
        Path("FONTLOG.txt"),
        ("semantic_override_rules",),
    ),
    ClaimSpec(
        "fontlog-case-counts",
        Path("FONTLOG.txt"),
        ("semantic_cases", "competitor_incidents"),
    ),
    ClaimSpec(
        "fontlog-stage-overlaps",
        Path("FONTLOG.txt"),
        (
            "stage_overlap_family_policies",
            "stage_overlap_family_exceptions",
            "stage_overlap_generated_bridges",
            "stage_overlap_multichar_unclassified",
        ),
    ),
    ClaimSpec(
        "fontlog-browser-cases",
        Path("FONTLOG.txt"),
        ("chromium_release_cases", "chromium_diagnostic_cases"),
    ),
    ClaimSpec(
        "technical-rule-budget",
        Path("docs/TECHNICAL.md"),
        (
            "stage1_phrase_rules",
            "regional_phrase_rules",
            "semantic_override_rules",
            "stage_overlap_generated_bridges",
        ),
    ),
    ClaimSpec(
        "technical-stage-shadows",
        Path("docs/TECHNICAL.md"),
        ("stage_shadow_classifications",),
    ),
    ClaimSpec(
        "technical-stage-overlaps",
        Path("docs/TECHNICAL.md"),
        (
            "stage_overlap_regional_patterns",
            "stage_overlap_unreachable_patterns",
            "stage_overlap_multichar_candidates",
            "stage_overlap_protected_candidates",
            "stage_overlap_accepted_candidates",
            "stage_overlap_multichar_unclassified",
            "stage_overlap_generated_bridges",
            "stage_overlap_onechar_diagnostics",
        ),
    ),
    ClaimSpec(
        "technical-opencc-audit",
        Path("docs/TECHNICAL.md"),
        (
            "semantic_override_rules",
            "stage_overlap_generated_bridges",
        ),
    ),
    ClaimSpec(
        "technical-opencc-pin",
        Path("docs/TECHNICAL.md"),
        ("opencc_commit",),
    ),
    ClaimSpec(
        "technical-browser-cases",
        Path("docs/TECHNICAL.md"),
        ("chromium_release_cases", "chromium_diagnostic_cases"),
    ),
    ClaimSpec(
        "technical-release-python",
        Path("docs/TECHNICAL.md"),
        ("release_python",),
    ),
    ClaimSpec(
        "checklist-release-python",
        Path("docs/RELEASE_CHECKLIST.md"),
        ("release_python",),
    ),
    ClaimSpec(
        "checklist-regression-counts",
        Path("docs/RELEASE_CHECKLIST.md"),
        (
            "semantic_override_rules",
            "semantic_cases",
            "competitor_incidents",
        ),
    ),
    ClaimSpec(
        "checklist-stage-shadows",
        Path("docs/RELEASE_CHECKLIST.md"),
        ("stage_shadow_classifications",),
    ),
    ClaimSpec(
        "checklist-stage-overlaps",
        Path("docs/RELEASE_CHECKLIST.md"),
        (
            "stage_overlap_family_policies",
            "stage_overlap_protect_policies",
            "stage_overlap_accept_policies",
            "stage_overlap_family_exceptions",
            "stage_overlap_generated_bridges",
            "stage_overlap_multichar_unclassified",
        ),
    ),
    ClaimSpec(
        "checklist-browser-cases",
        Path("docs/RELEASE_CHECKLIST.md"),
        ("chromium_release_cases", "chromium_diagnostic_cases"),
    ),
    ClaimSpec(
        "competitor-updated-date",
        Path("docs/COMPETITOR-INCIDENTS.md"),
        ("release_date",),
    ),
    ClaimSpec(
        "competitor-case-count",
        Path("docs/COMPETITOR-INCIDENTS.md"),
        ("competitor_incidents",),
    ),
    ClaimSpec(
        "semantic-stage-overlaps",
        Path("docs/SEMANTIC_POLICY.md"),
        (
            "stage_overlap_family_policies",
            "stage_overlap_protect_policies",
            "stage_overlap_accept_policies",
            "stage_overlap_family_exceptions",
            "stage_overlap_multichar_candidates",
            "stage_overlap_multichar_unclassified",
        ),
    ),
)


def load_json(root: Path, relative: Path) -> dict[str, object]:
    path = root / relative
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"{relative}: cannot read JSON: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"{relative}: top level must be an object")
    return value


def require_string(
    value: object,
    label: str,
    errors: list[str],
) -> str:
    if not isinstance(value, str) or not value:
        errors.append(f"{label} must be a non-empty string")
        return ""
    return value


def count_tsv(root: Path, relative: Path, columns: int) -> int:
    path = root / relative
    count = 0
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        values = line.split("\t")
        if len(values) != columns or not all(values):
            raise ValueError(
                f"{relative}:{line_number}: expected {columns} "
                "non-empty TSV columns"
            )
        count += 1
    return count


def count_tsv_column(
    root: Path,
    relative: Path,
    columns: int,
    column: int,
) -> dict[str, int]:
    counts: dict[str, int] = {}
    path = root / relative
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        values = line.split("\t")
        if len(values) != columns or not all(values):
            raise ValueError(
                f"{relative}:{line_number}: expected {columns} "
                "non-empty TSV columns"
            )
        value = values[column]
        counts[value] = counts.get(value, 0) + 1
    return counts


def twp_summary(
    provenance: dict[str, object],
    errors: list[str],
) -> dict[str, object]:
    summaries = provenance.get("summaries")
    if not isinstance(summaries, list):
        errors.append("rules/provenance.json summaries must be an array")
        return {}
    matches = [
        item
        for item in summaries
        if isinstance(item, dict) and item.get("variant") == "TWP"
    ]
    if len(matches) != 1:
        errors.append(
            "rules/provenance.json must contain exactly one TWP summary"
        )
        return {}
    return matches[0]


def require_count_binding(
    actual: int,
    recorded: object,
    label: str,
    errors: list[str],
) -> None:
    if recorded != actual:
        errors.append(
            f"{label} is stale: source TSV has {actual}, "
            f"provenance records {recorded!r}"
        )


def derive_facts(root: Path) -> tuple[dict[str, Fact], list[str]]:
    errors: list[str] = []
    project = load_json(root, Path("project.json"))
    build_lock = load_json(root, Path("build.lock.json"))
    sources_lock = load_json(root, Path("sources.lock.json"))
    provenance = load_json(root, Path("rules/provenance.json"))
    engine_cases = load_json(root, Path("tests/engine_cases.json"))
    stage_overlap_baseline = load_json(
        root,
        Path("tests/stage_overlap_baseline.json"),
    )

    version = require_string(
        project.get("version"),
        "project.json version",
        errors,
    )
    if version and SEMVER.fullmatch(version) is None:
        errors.append(f"project.json version is not SemVer: {version!r}")
    if version and SEMVER.fullmatch(version) is not None:
        major, minor, _ = version.split(".")
        expected_revision = float(f"{major}.{minor}")
        if project.get("font_revision") != expected_revision:
            errors.append(
                "project.json font_revision does not match version: "
                f"expected {expected_revision}, got "
                f"{project.get('font_revision')!r}"
            )

    release_date = require_string(
        project.get("release_date"),
        "project.json release_date",
        errors,
    )
    parsed_date: date | None = None
    if release_date:
        try:
            parsed_date = date.fromisoformat(release_date)
        except ValueError:
            errors.append(
                f"project.json release_date is invalid: {release_date!r}"
            )
    if parsed_date is not None:
        expected_version_date = (
            f"{MONTHS[parsed_date.month]} "
            f"{parsed_date.day}, {parsed_date.year}"
        )
        if project.get("version_date") != expected_version_date:
            errors.append(
                "project.json version_date is stale: expected "
                f"{expected_version_date!r}, got "
                f"{project.get('version_date')!r}"
            )
    else:
        expected_version_date = ""

    python_path = root / ".python-version"
    try:
        python_lines = [
            line.strip()
            for line in python_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    except OSError as error:
        errors.append(f".python-version cannot be read: {error}")
        python_lines = []
    if len(python_lines) != 1:
        errors.append(".python-version must contain exactly one version")
    release_python = python_lines[0] if len(python_lines) == 1 else ""
    if build_lock.get("release_python") != release_python:
        errors.append(
            "build.lock.json release_python does not match "
            f".python-version: {build_lock.get('release_python')!r} "
            f"!= {release_python!r}"
        )

    opencc = sources_lock.get("opencc")
    if not isinstance(opencc, dict):
        errors.append("sources.lock.json opencc must be an object")
        opencc = {}
    opencc_commit = require_string(
        opencc.get("commit"),
        "sources.lock.json opencc.commit",
        errors,
    )
    if opencc_commit and COMMIT_HASH.fullmatch(opencc_commit) is None:
        errors.append(
            "sources.lock.json opencc.commit must be a 40-character "
            "lowercase hexadecimal commit"
        )
    provenance_commit = provenance.get("opencc_commit")
    if provenance_commit != opencc_commit:
        errors.append(
            "rules/provenance.json opencc_commit does not match "
            f"sources.lock.json: {provenance_commit!r} != "
            f"{opencc_commit!r}"
        )
    locked_opencc_version = require_string(
        opencc.get("version"),
        "sources.lock.json opencc.version",
        errors,
    )
    if (
        opencc_commit
        and isinstance(locked_opencc_version, str)
        and opencc_commit[:7] not in locked_opencc_version
    ):
        errors.append(
            "sources.lock.json opencc.version does not identify the "
            f"locked commit {opencc_commit[:7]}"
        )

    counts: dict[str, int] = {}
    count_specs = {
        "stage1_character_rules": (
            Path("rules/ST/characters.tsv"),
            2,
        ),
        "stage1_phrase_rules": (
            Path("rules/ST/phrases.tsv"),
            2,
        ),
        "regional_phrase_rules": (
            Path("rules/TWP/regional-phrases.tsv"),
            2,
        ),
        "semantic_override_rules": (
            Path("rules/TWP/overrides.tsv"),
            2,
        ),
        "semantic_cases": (
            Path("tests/semantic_cases.tsv"),
            5,
        ),
        "competitor_incidents": (
            Path("tests/competitor_incidents.tsv"),
            7,
        ),
        "stage_shadow_classifications": (
            Path("tests/stage_shadow_classifications.tsv"),
            5,
        ),
        "stage_overlap_curated_cases": (
            Path("tests/stage_overlap_cases.tsv"),
            8,
        ),
        "stage_overlap_family_policies": (
            Path("tests/stage_overlap_family_policies.tsv"),
            5,
        ),
    }
    for key, (path, columns) in count_specs.items():
        try:
            counts[key] = count_tsv(root, path, columns)
        except (OSError, ValueError) as error:
            errors.append(str(error))
            counts[key] = 0

    try:
        family_decisions = count_tsv_column(
            root,
            Path("tests/stage_overlap_family_policies.tsv"),
            5,
            3,
        )
    except (OSError, ValueError) as error:
        errors.append(str(error))
        family_decisions = {}
    expected_family_decisions = {"protect", "accept-boundary"}
    if set(family_decisions) != expected_family_decisions:
        errors.append(
            "stage-overlap family policies must contain exactly protect "
            "and accept-boundary decisions"
        )
    counts["stage_overlap_protect_policies"] = family_decisions.get(
        "protect",
        0,
    )
    counts["stage_overlap_accept_policies"] = family_decisions.get(
        "accept-boundary",
        0,
    )

    if (
        stage_overlap_baseline.get("schema_version") != 4
        or stage_overlap_baseline.get("algorithm")
        != "strict-partial-stage-regional-overlap-v4"
    ):
        errors.append("stage-overlap baseline contract is invalid")
    overlap_buckets = stage_overlap_baseline.get("overlap_buckets")
    multichar = (
        overlap_buckets.get("overlap-2-plus")
        if isinstance(overlap_buckets, dict)
        else None
    )
    if not isinstance(multichar, dict):
        errors.append(
            "stage-overlap baseline has no overlap-2-plus bucket"
        )
        multichar = {}
    stage_baseline_fields = {
        "stage_overlap_regional_patterns": "regional_pattern_count",
        "stage_overlap_unreachable_patterns": (
            "unreachable_regional_entry_count"
        ),
        "stage_overlap_family_exceptions": (
            "family_policy_exception_count"
        ),
        "stage_overlap_generated_bridges": "generated_bridge_count",
        "stage_overlap_onechar_diagnostics": None,
    }
    for fact_key, baseline_key in stage_baseline_fields.items():
        if fact_key == "stage_overlap_onechar_diagnostics":
            onechar = (
                overlap_buckets.get("overlap-1")
                if isinstance(overlap_buckets, dict)
                else None
            )
            value = (
                onechar.get("candidate_count")
                if isinstance(onechar, dict)
                else None
            )
        else:
            value = stage_overlap_baseline.get(baseline_key)
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(
                f"stage-overlap baseline {fact_key} is not an integer"
            )
            value = 0
        counts[fact_key] = value
    multichar_fields = {
        "stage_overlap_multichar_candidates": "candidate_count",
        "stage_overlap_protected_candidates": "protected_count",
        "stage_overlap_accepted_candidates": "accepted_boundary_count",
        "stage_overlap_multichar_unclassified": "unclassified_count",
    }
    for fact_key, baseline_key in multichar_fields.items():
        value = multichar.get(baseline_key)
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(
                f"stage-overlap baseline {fact_key} is not an integer"
            )
            value = 0
        counts[fact_key] = value
    require_count_binding(
        counts["stage_overlap_curated_cases"],
        stage_overlap_baseline.get("curated_case_count"),
        "stage-overlap baseline curated_case_count",
        errors,
    )
    require_count_binding(
        counts["stage_overlap_family_policies"],
        stage_overlap_baseline.get("family_policy_count"),
        "stage-overlap baseline family_policy_count",
        errors,
    )
    if (
        counts["stage_overlap_protect_policies"]
        + counts["stage_overlap_accept_policies"]
        != counts["stage_overlap_family_policies"]
    ):
        errors.append(
            "stage-overlap family policy decision counts do not add up"
        )
    if (
        counts["stage_overlap_protected_candidates"]
        + counts["stage_overlap_accepted_candidates"]
        + counts["stage_overlap_multichar_unclassified"]
        != counts["stage_overlap_multichar_candidates"]
    ):
        errors.append(
            "stage-overlap multi-character decision counts do not add up"
        )

    chromium = engine_cases.get("chromium")
    if (
        engine_cases.get("schema_version") != 1
        or not isinstance(chromium, dict)
    ):
        errors.append("tests/engine_cases.json Chromium contract is invalid")
        chromium = {}
    browser_features = chromium.get("features")
    browser_modes = chromium.get("modes")
    browser_cases = chromium.get("cases")
    diagnostic_group = chromium.get("cross_script_diagnostics")
    diagnostic_cases = (
        diagnostic_group.get("cases")
        if isinstance(diagnostic_group, dict)
        else None
    )
    browser_lists = (
        ("features", browser_features),
        ("modes", browser_modes),
        ("cases", browser_cases),
        ("diagnostic cases", diagnostic_cases),
    )
    for label, values in browser_lists:
        if not isinstance(values, list) or not values:
            errors.append(
                "tests/engine_cases.json Chromium "
                f"{label} must be a non-empty array"
            )
    if all(
        isinstance(values, list) and bool(values)
        for _, values in browser_lists
    ):
        counts["chromium_release_cases"] = (
            len(browser_features)
            * len(browser_modes)
            * len(browser_cases)
        )
        counts["chromium_diagnostic_cases"] = (
            len(browser_features) * len(diagnostic_cases)
        )
    else:
        counts["chromium_release_cases"] = 0
        counts["chromium_diagnostic_cases"] = 0

    stage1 = provenance.get("stage1")
    if not isinstance(stage1, dict):
        errors.append("rules/provenance.json stage1 must be an object")
        stage1 = {}
    summary = twp_summary(provenance, errors)
    require_count_binding(
        counts["stage1_character_rules"],
        stage1.get("character_rules"),
        "rules/provenance.json stage1.character_rules",
        errors,
    )
    require_count_binding(
        counts["stage1_phrase_rules"],
        stage1.get("phrase_rules"),
        "rules/provenance.json stage1.phrase_rules",
        errors,
    )
    require_count_binding(
        counts["regional_phrase_rules"],
        summary.get("regional_phrase_rules"),
        "rules/provenance.json TWP regional_phrase_rules",
        errors,
    )

    facts = {
        "project_version": Fact(
            "project_version",
            version,
            "version",
        ),
        "release_date": Fact(
            "release_date",
            release_date,
            "date",
        ),
        "version_date": Fact(
            "version_date",
            expected_version_date,
            "text",
        ),
        "release_python": Fact(
            "release_python",
            release_python,
            "version",
        ),
        "opencc_commit": Fact(
            "opencc_commit",
            opencc_commit,
            "hash",
        ),
    }
    for key, value in counts.items():
        facts[key] = Fact(key, f"{value:,}", "count")
    return facts, errors


def parse_marked_blocks(path: Path) -> tuple[dict[str, MarkedBlock], list[str]]:
    errors: list[str] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        return {}, [f"{path}: cannot read document: {error}"]

    blocks: dict[str, MarkedBlock] = {}
    position = 0
    while True:
        opening = OPEN_MARKER.search(text, position)
        if opening is None:
            break
        marker = opening.group(1)
        closing_at = text.find(CLOSE_MARKER, opening.end())
        if closing_at < 0:
            errors.append(
                f"{path}:{text.count(chr(10), 0, opening.start()) + 1}: "
                f"marker {marker!r} has no closing marker"
            )
            break
        nested = OPEN_MARKER.search(text, opening.end(), closing_at)
        if nested is not None:
            errors.append(
                f"{path}:{text.count(chr(10), 0, nested.start()) + 1}: "
                "release-consistency markers cannot be nested"
            )
        line = text.count("\n", 0, opening.start()) + 1
        if marker in blocks:
            errors.append(
                f"{path}:{line}: duplicate marker {marker!r}"
            )
        else:
            blocks[marker] = MarkedBlock(
                marker=marker,
                content=text[opening.end() : closing_at],
                line=line,
            )
        position = closing_at + len(CLOSE_MARKER)
    return blocks, errors


def fact_pattern(fact: Fact) -> re.Pattern[str]:
    escaped = re.escape(fact.value)
    if fact.kind == "count":
        return re.compile(rf"(?<![\d,]){escaped}(?![\d,])")
    if fact.kind == "version":
        return re.compile(rf"(?<![\d.]){escaped}(?![\d.])")
    return re.compile(escaped)


def evaluate_claims(
    root: Path,
    facts: dict[str, Fact],
) -> tuple[int, list[str]]:
    errors: list[str] = []
    claims_by_path: dict[Path, list[ClaimSpec]] = {}
    for claim in CLAIMS:
        claims_by_path.setdefault(claim.path, []).append(claim)

    checked = 0
    expected_markers = {claim.marker for claim in CLAIMS}
    for relative, claims in claims_by_path.items():
        blocks, block_errors = parse_marked_blocks(root / relative)
        errors.extend(block_errors)
        expected_in_file = {claim.marker for claim in claims}
        unexpected = sorted(set(blocks) - expected_markers)
        for marker in unexpected:
            errors.append(
                f"{relative}:{blocks[marker].line}: unexpected "
                f"release-consistency marker {marker!r}"
            )

        for claim in claims:
            block = blocks.get(claim.marker)
            if block is None:
                errors.append(
                    f"{relative}: missing release-consistency marker "
                    f"{claim.marker!r}"
                )
                continue
            checked += 1
            for fact_key in claim.facts:
                fact = facts.get(fact_key)
                if fact is None:
                    errors.append(
                        f"{relative}:{block.line}: marker "
                        f"{claim.marker!r} references unknown fact "
                        f"{fact_key!r}"
                    )
                    continue
                if not fact.value or fact_pattern(fact).search(
                    block.content
                ) is None:
                    errors.append(
                        f"{relative}:{block.line}: marker "
                        f"{claim.marker!r} must show "
                        f"{fact_key}={fact.value or '<missing>'}"
                    )

        misplaced = sorted(
            marker
            for marker in set(blocks) & expected_markers
            if marker not in expected_in_file
        )
        for marker in misplaced:
            errors.append(
                f"{relative}:{blocks[marker].line}: marker {marker!r} "
                "is in the wrong document"
            )
    return checked, errors


def audit_repository(root: Path = ROOT) -> AuditResult:
    try:
        facts, source_errors = derive_facts(root)
    except (OSError, ValueError) as error:
        return AuditResult({}, 0, (str(error),))
    checked, claim_errors = evaluate_claims(root, facts)
    return AuditResult(
        facts={key: fact.value for key, fact in facts.items()},
        claims_checked=checked,
        errors=tuple(source_errors + claim_errors),
    )


def self_test() -> None:
    count = Fact("count", "30", "count")
    assert fact_pattern(count).search("共 30 個案例")
    assert fact_pattern(count).search("30")
    assert fact_pattern(count).search("130") is None
    version = Fact("version", "1.1.0", "version")
    assert fact_pattern(version).search("v1.1.0-rc.1")
    assert fact_pattern(version).search("11.1.0") is None

    synthetic = (
        "<!-- release-consistency:sample -->\n"
        "30\n"
        "<!-- /release-consistency -->\n"
    )
    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "sample.md"
        path.write_text(synthetic, encoding="utf-8")
        blocks, errors = parse_marked_blocks(path)
        assert not errors
        assert blocks["sample"].content.strip() == "30"
    print("release-consistency self-test: PASS")


def print_text(result: AuditResult) -> None:
    facts = " ".join(
        f"{key}={value}"
        for key, value in sorted(result.facts.items())
    )
    print(
        "release-consistency audit: "
        f"claims={result.claims_checked} {facts}"
    )
    if result.errors:
        for error in result.errors:
            print(f"ERROR: {error}")
    else:
        print("release-consistency audit: PASS")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="machine-readable JSON or concise text output",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run dependency-free parser checks and exit",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.self_test:
        self_test()
        return 0
    result = audit_repository()
    if args.format == "json":
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "status": "failed" if result.errors else "passed",
                    "facts": result.facts,
                    "claims_checked": result.claims_checked,
                    "errors": list(result.errors),
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print_text(result)
    return 1 if result.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
