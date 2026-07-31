#!/usr/bin/env python3
"""Verify versioned application evidence and the release platform matrix."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
REPORT_PATH = ROOT / "reports" / "manual-compatibility-report.json"
PROJECT_PATH = ROOT / "project.json"
LOCK_PATH = ROOT / "build.lock.json"

ALLOWED_CHECK_STATUSES = {"passed", "pending", "failed", "blocked"}
ALLOWED_MATRIX_STATUSES = {
    "passed",
    "partial_pass",
    "pending",
    "failed",
    "blocked",
}
REQUIRED_CHECK_IDS = (
    "font-discovery",
    "taiwan-phrase-conversion",
    "context-and-wrap",
    "video-export",
    "per-character-animation-export",
)
REQUIRED_PLATFORMS = {
    "macos-jianying": ("macOS", "剪映"),
    "macos-capcut": ("macOS", "CapCut"),
    "windows-jianying": ("Windows", "剪映"),
    "windows-capcut": ("Windows", "CapCut"),
}
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"manual compatibility gate failed: {message}")


def require_string(value: object, label: str) -> str:
    require(
        isinstance(value, str) and bool(value.strip()),
        f"{label} is required",
    )
    return value


def repository_file(relative_path: object, label: str) -> Path:
    value = require_string(relative_path, label)
    relative = Path(value)
    require(not relative.is_absolute(), f"{label} must be repository-relative")
    require(".." not in relative.parts, f"{label} must not traverse parents")
    resolved_root = ROOT.resolve()
    unresolved = resolved_root / relative
    cursor = resolved_root
    for part in relative.parts:
        cursor = cursor / part
        require(
            not cursor.is_symlink(),
            f"{label} must not contain symlinks",
        )
    path = unresolved.resolve()
    require(path.is_relative_to(resolved_root), f"{label} escapes the repository")
    require(path.is_file(), f"missing evidence file: {value}")
    return path


def require_tracked(path: Path, label: str) -> None:
    relative = path.relative_to(ROOT.resolve()).as_posix()
    completed = subprocess.run(
        ("git", "ls-files", "--error-unmatch", "--", relative),
        cwd=ROOT,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    require(
        completed.returncode == 0,
        f"{label} must be present in the reviewed Git index",
    )


def verify_hashed_file(
    relative_path: object,
    expected_hash: object,
    label: str,
) -> Path:
    path = repository_file(relative_path, f"{label}.file")
    require(
        isinstance(expected_hash, str)
        and SHA256_PATTERN.fullmatch(expected_hash) is not None,
        f"{label}.sha256 is invalid",
    )
    actual_hash = sha256(path)
    require(
        actual_hash == expected_hash,
        f"hash mismatch for {relative_path}: {actual_hash} != {expected_hash}",
    )
    return path


def verify_platform_matrix(
    matrix: object,
) -> dict[str, dict[str, object]]:
    require(isinstance(matrix, list), "platform_matrix must be a list")
    require(
        len(matrix) == len(REQUIRED_PLATFORMS),
        "platform_matrix must contain exactly the four required platforms",
    )

    entries: dict[str, dict[str, object]] = {}
    for index, entry in enumerate(matrix):
        require(
            isinstance(entry, dict),
            f"platform_matrix[{index}] must be an object",
        )
        platform_id = require_string(
            entry.get("id"),
            f"platform_matrix[{index}].id",
        )
        require(
            platform_id in REQUIRED_PLATFORMS,
            f"unexpected platform id: {platform_id}",
        )
        require(platform_id not in entries, f"duplicate platform: {platform_id}")
        expected_os, expected_application = REQUIRED_PLATFORMS[platform_id]
        require(
            entry.get("os") == expected_os,
            f"{platform_id}.os must be {expected_os}",
        )
        require(
            entry.get("application") == expected_application,
            f"{platform_id}.application must be {expected_application}",
        )

        status = entry.get("status")
        require(
            status in ALLOWED_MATRIX_STATUSES,
            f"invalid platform status for {platform_id}: {status}",
        )
        checks = entry.get("checks")
        require(
            isinstance(checks, dict)
            and set(checks) == set(REQUIRED_CHECK_IDS),
            f"{platform_id}.checks must contain exactly the required checks",
        )
        for check_id, check_status in checks.items():
            require(
                check_status in ALLOWED_CHECK_STATUSES,
                f"invalid {platform_id}/{check_id} status: {check_status}",
            )

        passed_count = sum(
            check_status == "passed" for check_status in checks.values()
        )
        if status == "passed":
            require(
                passed_count == len(REQUIRED_CHECK_IDS),
                f"{platform_id} is passed but has incomplete checks",
            )
        elif status == "partial_pass":
            require(
                0 < passed_count < len(REQUIRED_CHECK_IDS),
                f"{platform_id} partial_pass must mix passed and incomplete checks",
            )
        elif status == "pending":
            require(
                all(value == "pending" for value in checks.values()),
                f"{platform_id} pending status disagrees with its checks",
            )
        elif status == "failed":
            require(
                "failed" in checks.values(),
                f"{platform_id} failed status has no failed check",
            )
        elif status == "blocked":
            require(
                "blocked" in checks.values(),
                f"{platform_id} blocked status has no blocked check",
            )

        if passed_count:
            for key in ("os_version", "architecture", "application_version"):
                require_string(entry.get(key), f"{platform_id}.{key}")

        evidence_ids = entry.get("evidence_ids")
        require(
            isinstance(evidence_ids, list)
            and all(
                isinstance(evidence_id, str) and bool(evidence_id)
                for evidence_id in evidence_ids
            )
            and len(evidence_ids) == len(set(evidence_ids)),
            f"{platform_id}.evidence_ids must be a unique string list",
        )
        entries[platform_id] = entry

    require(
        set(entries) == set(REQUIRED_PLATFORMS),
        "platform_matrix is missing a required platform",
    )
    return entries


def verify(
    require_complete: bool = False,
    validate_only: bool = False,
) -> dict[str, object]:
    project = json.loads(PROJECT_PATH.read_text(encoding="utf-8"))
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))

    require(report.get("schema_version") == 2, "unsupported schema version")
    report_status = report.get("status")
    require(
        report.get("date") == project.get("release_date"),
        "test date must match project release_date",
    )
    release_candidate = require_string(
        report.get("release_candidate"),
        "release_candidate",
    )
    require(
        release_candidate == project.get("version"),
        "release_candidate must match project version",
    )
    require(
        "remaining_matrix" not in report,
        "legacy remaining_matrix is not allowed; use platform_matrix",
    )

    environment = report.get("environment")
    if environment is None:
        require(
            validate_only and report_status == "pending",
            "environment may be null only in a pending validation template",
        )
    else:
        require(isinstance(environment, dict), "environment must be an object")
        for key in ("os", "architecture", "application", "application_bundle_id"):
            require_string(environment.get(key), f"environment.{key}")

    locked_fonts = lock.get("fonts")
    require(
        isinstance(locked_fonts, dict) and len(locked_fonts) == 1,
        "build lock must contain exactly one font",
    )
    locked_filename, locked_font = next(iter(locked_fonts.items()))
    require(isinstance(locked_font, dict), "invalid locked font record")
    verify_hashed_file(
        f"dist/{locked_filename}",
        locked_font.get("sha256"),
        "release font",
    )

    fonts = report.get("installed_fonts")
    require(isinstance(fonts, list), "installed_fonts must be a list")
    if not fonts:
        require(
            validate_only and report_status == "pending",
            "installed_fonts may be empty only in a pending validation template",
        )
    else:
        require(
            len(fonts) == 1,
            "exactly one installed font record is required",
        )
        font = fonts[0]
        require(isinstance(font, dict), "installed font record must be an object")
        require(font.get("family") == "伴旅圓體", "installed family name mismatch")
        require(font.get("file") == locked_filename, "installed font file mismatch")
        installed_hash = font.get("sha256")
        require(
            isinstance(installed_hash, str)
            and SHA256_PATTERN.fullmatch(installed_hash) is not None,
            "installed font hash is invalid",
        )
        installed_matches_release = installed_hash == locked_font.get("sha256")
        require(
            isinstance(font.get("matches_release_build"), bool)
            and font.get("matches_release_build") == installed_matches_release,
            "matches_release_build disagrees with the installed font hash",
        )
        if not validate_only:
            require(
                installed_matches_release,
                "installed font hash does not match build.lock.json",
            )

    fixture = report.get("fixture")
    require(isinstance(fixture, dict), "fixture must be an object")
    require(
        fixture.get("file") == "tests/capcut_s2t_fixture.srt",
        "fixture must use tests/capcut_s2t_fixture.srt",
    )
    fixture_path = verify_hashed_file(
        fixture.get("file"),
        fixture.get("sha256"),
        "fixture",
    )
    require_tracked(fixture_path, "fixture")
    require_string(fixture.get("workflow"), "fixture.workflow")

    checks = report.get("checks")
    require(isinstance(checks, list) and bool(checks), "checks are required")
    checks_by_id: dict[str, dict[str, object]] = {}
    for index, check in enumerate(checks):
        require(isinstance(check, dict), f"checks[{index}] must be an object")
        check_id = require_string(check.get("id"), f"checks[{index}].id")
        require(check_id not in checks_by_id, f"duplicate check: {check_id}")
        status = check.get("status")
        require(
            status in ALLOWED_CHECK_STATUSES,
            f"invalid status for {check_id}: {status}",
        )
        checks_by_id[check_id] = check
    for required_id in REQUIRED_CHECK_IDS:
        require(required_id in checks_by_id, f"missing required check: {required_id}")

    platform_entries = verify_platform_matrix(report.get("platform_matrix"))

    evidence = report.get("versioned_visual_evidence")
    require(isinstance(evidence, list), "versioned_visual_evidence must be a list")
    if not evidence:
        require(
            validate_only and report_status == "pending",
            "visual evidence may be empty only in a pending validation template",
        )
    evidence_by_id: dict[str, dict[str, object]] = {}
    current_evidence_ids: set[str] = set()
    for index, item in enumerate(evidence):
        require(
            isinstance(item, dict),
            f"versioned_visual_evidence[{index}] must be an object",
        )
        evidence_id = require_string(
            item.get("id"),
            f"versioned_visual_evidence[{index}].id",
        )
        require(
            evidence_id not in evidence_by_id,
            f"duplicate evidence id: {evidence_id}",
        )
        historical = item.get("historical")
        require(
            isinstance(historical, bool),
            f"{evidence_id}.historical must be boolean",
        )
        evidence_path = verify_hashed_file(
            item.get("file"),
            item.get("sha256"),
            f"evidence {evidence_id}",
        )
        evidence_by_id[evidence_id] = item

        evidence_release = require_string(
            item.get("release_candidate"),
            f"{evidence_id}.release_candidate",
        )
        expected_evidence_root = (
            ROOT
            / "docs"
            / "assets"
            / "compatibility"
            / evidence_release
        ).resolve()
        require(
            evidence_path.is_relative_to(expected_evidence_root)
            and evidence_path.suffix.lower()
            in {".jpg", ".jpeg", ".png", ".webp"},
            f"{evidence_id}.file must be a public image under "
            "docs/assets/compatibility/<release_candidate>/",
        )
        require_tracked(evidence_path, f"evidence {evidence_id}")
        evidence_font_hash = item.get("font_sha256")
        require(
            isinstance(evidence_font_hash, str)
            and SHA256_PATTERN.fullmatch(evidence_font_hash) is not None,
            f"{evidence_id}.font_sha256 is invalid",
        )
        check_ids = item.get("check_ids")
        require(
            isinstance(check_ids, list)
            and bool(check_ids)
            and all(
                isinstance(check_id, str) and check_id in REQUIRED_CHECK_IDS
                for check_id in check_ids
            )
            and len(check_ids) == len(set(check_ids)),
            f"{evidence_id}.check_ids must be a non-empty required-check list",
        )
        platform_ids = item.get("platform_ids")
        require(
            isinstance(platform_ids, list)
            and bool(platform_ids)
            and all(
                isinstance(platform_id, str)
                and platform_id in platform_entries
                for platform_id in platform_ids
            )
            and len(platform_ids) == len(set(platform_ids)),
            f"{evidence_id}.platform_ids must be a non-empty platform list",
        )

        if historical:
            continue
        current_evidence_ids.add(evidence_id)
        require(
            evidence_release == release_candidate,
            f"{evidence_id} is not bound to this release candidate",
        )
        require(
            evidence_font_hash == locked_font.get("sha256"),
            f"{evidence_id} is not bound to the locked font",
        )
        for check_id in check_ids:
            require(
                checks_by_id[check_id].get("status") == "passed",
                f"{evidence_id} links non-passing global check {check_id}",
            )
        for platform_id in platform_ids:
            platform = platform_entries[platform_id]
            require(
                evidence_id in platform["evidence_ids"],
                f"{evidence_id} is not referenced by {platform_id}",
            )
            for check_id in check_ids:
                require(
                    platform["checks"][check_id] == "passed",
                    f"{evidence_id} links non-passing "
                    f"{platform_id}/{check_id}",
                )

    if not validate_only:
        require(
            current_evidence_ids,
            "RC requires at least one non-historical current visual artifact",
        )
    for platform_id, entry in platform_entries.items():
        for evidence_id in entry["evidence_ids"]:
            require(
                evidence_id in current_evidence_ids,
                f"{platform_id} references missing or historical evidence "
                f"{evidence_id}",
            )
            require(
                platform_id in evidence_by_id[evidence_id]["platform_ids"],
                f"{platform_id}/{evidence_id} evidence link is not reciprocal",
            )

    required_statuses = {
        check_id: checks_by_id[check_id]["status"]
        for check_id in REQUIRED_CHECK_IDS
    }
    passed_checks = {
        check_id
        for check_id, status in required_statuses.items()
        if status == "passed"
    }
    if not validate_only:
        require(
            passed_checks,
            "RC requires at least one passed compatibility check",
        )
    failed_checks = [
        check_id
        for check_id, status in required_statuses.items()
        if status == "failed"
    ]
    require(
        not failed_checks,
        "known compatibility failures are not releasable: "
        + ", ".join(failed_checks),
    )
    failed_platforms = [
        platform_id
        for platform_id, entry in platform_entries.items()
        if entry["status"] == "failed"
        or "failed" in entry["checks"].values()
    ]
    require(
        not failed_platforms,
        "platforms with known compatibility failures are not releasable: "
        + ", ".join(failed_platforms),
    )

    evidence_covered_checks = {
        check_id
        for evidence_id in current_evidence_ids
        for check_id in evidence_by_id[evidence_id]["check_ids"]
    }
    unsupported_global_passes = passed_checks - evidence_covered_checks
    require(
        not unsupported_global_passes,
        "passed checks lack current evidence: "
        + ", ".join(sorted(unsupported_global_passes)),
    )
    for platform_id, entry in platform_entries.items():
        platform_passes = {
            check_id
            for check_id, status in entry["checks"].items()
            if status == "passed"
        }
        platform_coverage = {
            check_id
            for evidence_id in entry["evidence_ids"]
            for check_id in evidence_by_id[evidence_id]["check_ids"]
        }
        unsupported_platform_passes = platform_passes - platform_coverage
        require(
            not unsupported_platform_passes,
            f"{platform_id} passed checks lack current evidence: "
            + ", ".join(sorted(unsupported_platform_passes)),
        )

    blockers = report.get("blockers")
    require(
        isinstance(blockers, list)
        and all(
            isinstance(blocker, str) and bool(blocker.strip())
            for blocker in blockers
        )
        and len(blockers) == len(set(blockers)),
        "blockers must be a unique non-empty string list",
    )
    if report_status == "passed":
        require(not blockers, "status=passed requires an empty blockers list")
    elif report_status in {"partial_pass", "pending", "blocked"}:
        require(
            bool(blockers),
            f"status={report_status} requires at least one explicit blocker",
        )
    else:
        require(
            report_status == "failed",
            f"invalid report status: {report_status}",
        )

    if validate_only:
        require(
            report_status != "failed",
            "a report with known compatibility failures is not valid for CI",
        )
    elif require_complete:
        require(
            report_status == "passed",
            f"stable release requires status=passed, got {report_status}",
        )
        incomplete_checks = [
            check_id
            for check_id, status in required_statuses.items()
            if status != "passed"
        ]
        require(
            not incomplete_checks,
            f"incomplete checks: {', '.join(incomplete_checks)}",
        )
        incomplete_platforms = [
            platform_id
            for platform_id, entry in platform_entries.items()
            if entry["status"] != "passed"
        ]
        require(
            not incomplete_platforms,
            "incomplete platforms: " + ", ".join(incomplete_platforms),
        )
        missing_platform_evidence = [
            platform_id
            for platform_id, entry in platform_entries.items()
            if not entry["evidence_ids"]
        ]
        require(
            not missing_platform_evidence,
            "stable platforms lack current evidence: "
            + ", ".join(missing_platform_evidence),
        )
        for platform_id, entry in platform_entries.items():
            covered_checks = {
                check_id
                for evidence_id in entry["evidence_ids"]
                for check_id in evidence_by_id[evidence_id]["check_ids"]
            }
            missing_evidence_checks = (
                set(REQUIRED_CHECK_IDS) - covered_checks
            )
            require(
                not missing_evidence_checks,
                f"{platform_id} lacks current evidence for: "
                + ", ".join(sorted(missing_evidence_checks)),
            )
    else:
        require(
            report_status in {"passed", "partial_pass"},
            f"RC report status is not releasable: {report_status}",
        )
        if report_status == "passed":
            require(
                len(passed_checks) == len(REQUIRED_CHECK_IDS),
                "status=passed but required checks are incomplete",
            )
        else:
            require(
                len(passed_checks) < len(REQUIRED_CHECK_IDS),
                "status=partial_pass but all required checks passed",
            )

    result_label = (
        "MANUAL COMPATIBILITY REPORT VALID"
        if validate_only
        else "MANUAL COMPATIBILITY PASS"
    )
    print(
        f"{result_label} "
        f"status={report_status} checks={len(checks)} "
        f"platforms={len(platform_entries)} "
        f"current_evidence={len(current_evidence_ids)}"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--require-complete",
        action="store_true",
        help="require every application/platform check before a stable tag",
    )
    mode.add_argument(
        "--validate-only",
        action="store_true",
        help="validate report structure and evidence without declaring an RC",
    )
    args = parser.parse_args()
    verify(
        require_complete=args.require_complete,
        validate_only=args.validate_only,
    )


if __name__ == "__main__":
    main()
