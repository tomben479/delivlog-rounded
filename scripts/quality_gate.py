#!/usr/bin/env python3
"""Run release-grade OTS and FontBakery checks with explicit CJK waivers."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEV_LOCK_PATH = ROOT / "requirements-dev.lock.txt"
FONTBAKERY_BASELINE_PATH = ROOT / "tests" / "fontbakery-baseline.json"
FONT_FILE = "DelivlogRoundedS2T-Regular.ttf"
FONTBAKERY_REPORT = "fontbakery-report.json"
LEGACY_FONTBAKERY_REPORTS = (
    "fontbakery-TW.json",
    "fontbakery-TWP.json",
)
STATUS_RANK = {
    "DEBUG": 0,
    "INFO": 1,
    "PASS": 1,
    "SKIP": 1,
    "WARN": 2,
    "FAIL": 3,
    "ERROR": 4,
    "FATAL": 5,
}

# These are inherited from jf open 粉圓 2.1 and cannot be safely redesigned in
# a mapping-only derivative. They remain visible in the report and are pinned
# here so a new failure cannot silently enter the release.
ALLOWED_FAILS = {
    "case_mapping",
    "valid_glyphnames",
}
ALLOWED_WARNINGS = {
    "alt_caron",
    "cjk_chws_feature",
    "contour_count",
    "file_size",
    "ligature_carets",
    "math_signs_width",
    "overlapping_path_segments",
    "soft_hyphen",
    "typoascender_exceeds_Agrave",
    "unreachable_glyphs",
}
REQUIRED_PASSES = {
    "opentype/xavgcharwidth",
    "base_has_width",
    "legacy_accents",
    "no_mac_entries",
    "smart_dropout",
    "whitespace_widths",
}
PINNED_QUALITY_TOOLS = (
    "fontbakery",
    "opentype-sanitizer",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact_record(path: Path) -> dict[str, object]:
    resolved = path.resolve()
    try:
        display_path = resolved.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        display_path = resolved.as_posix()
    return {
        "path": display_path,
        "sha256": sha256_file(resolved),
        "size": resolved.stat().st_size,
    }


def normalize_repository_paths(value: object) -> object:
    if isinstance(value, str):
        normalized = value
        for root_text in {
            str(ROOT.resolve()),
            ROOT.resolve().as_posix(),
        }:
            normalized = normalized.replace(root_text, ".")
        return normalized
    if isinstance(value, list):
        return [normalize_repository_paths(item) for item in value]
    if isinstance(value, dict):
        return {
            key: normalize_repository_paths(item)
            for key, item in value.items()
        }
    return value


def verify_locked_tool_versions() -> dict[str, str]:
    lock_text = DEV_LOCK_PATH.read_text(encoding="utf-8")
    versions = {}
    for distribution_name in PINNED_QUALITY_TOOLS:
        match = re.search(
            rf"^{re.escape(distribution_name)}==([^ \\\\\n]+)",
            lock_text,
            flags=re.MULTILINE,
        )
        if match is None:
            raise AssertionError(
                f"{distribution_name} is not pinned in "
                f"{DEV_LOCK_PATH.name}"
            )
        locked_version = match.group(1)
        installed_version = importlib.metadata.version(distribution_name)
        if installed_version != locked_version:
            raise AssertionError(
                f"{distribution_name} version mismatch: "
                f"installed={installed_version}, locked={locked_version}"
            )
        versions[distribution_name] = installed_version
    return versions


def check_id(check: dict[str, object]) -> str:
    return str(check["key"][1]).removeprefix(
        "<FontBakeryCheck:"
    ).removesuffix(">")


def worst_status(check: dict[str, object]) -> str:
    logs = check.get("logs", [])
    return max(
        (str(log["status"]) for log in logs),
        key=lambda status: STATUS_RANK[status],
        default="SKIP",
    )


def find_ots() -> Path:
    executable = shutil.which("ots-sanitize")
    if executable:
        return Path(executable)
    candidates = [
        Path(sys.prefix) / "ots" / "ots-sanitize",
        Path(sys.prefix).parent / "ots" / "ots-sanitize",
    ]
    try:
        distribution = importlib.metadata.distribution(
            "opentype-sanitizer"
        )
        candidates.append(
            Path(distribution.locate_file("ots/ots-sanitize"))
        )
    except importlib.metadata.PackageNotFoundError:
        pass
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise RuntimeError("ots-sanitize not found; install requirements-dev.txt")


def run_fontbakery(font_path: Path, report_path: Path) -> dict[str, object]:
    report_path.unlink(missing_ok=True)
    command = [
        sys.executable,
        "-m",
        "fontbakery",
        "check-universal",
        "--loglevel",
        "ERROR",
        "--skip-network",
        "--json",
        str(report_path),
        str(font_path),
    ]
    environment = os.environ.copy()
    environment["PYTHONHASHSEED"] = "0"
    # FontBakery 1.1.0's universal profile probes an optional Google Fonts
    # glyphsets module even though this project does not run that vendor
    # profile. Suppress only that known loader warning; all other Python
    # warnings remain visible in CI.
    environment["PYTHONWARNINGS"] = (
        "ignore:Failed to load "
        "fontbakery.checks.vendorspecific.googlefonts.glyphsets."
        "shape_languages:UserWarning:fontbakery.fonts_profile"
    )
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        check=False,
    )
    if completed.returncode not in {0, 1}:
        raise RuntimeError(
            f"FontBakery exited with {completed.returncode} for "
            f"{font_path.name}"
        )
    if not report_path.exists():
        raise RuntimeError(
            f"FontBakery did not create {report_path} "
            f"(exit {completed.returncode})"
        )
    document = normalize_repository_paths(
        json.loads(report_path.read_text(encoding="utf-8"))
    )
    assert isinstance(document, dict)
    report_path.write_text(
        json.dumps(
            document,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return document


def finding_record(check: dict[str, object]) -> dict[str, object]:
    status = worst_status(check)
    severe_logs = [
        {
            "status": str(log["status"]),
            "message": log.get("message"),
        }
        for log in check.get("logs", [])
        if STATUS_RANK[str(log["status"])] >= STATUS_RANK["WARN"]
    ]
    payload = {
        "status": status,
        "logs": severe_logs,
    }
    fingerprint = hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    return {
        "status": status,
        "log_count": len(severe_logs),
        "sha256": fingerprint,
    }


def validate_fontbakery(
    font_path: Path,
    document: dict[str, object],
) -> dict[str, object]:
    statuses: dict[str, str] = {}
    unexpected = []
    findings = {}
    for section in document["sections"]:
        for check in section["checks"]:
            identifier = check_id(check)
            if identifier in statuses:
                raise AssertionError(
                    f"{font_path.name}: duplicate FontBakery check "
                    f"{identifier}"
                )
            status = worst_status(check)
            statuses[identifier] = status
            if status in {"ERROR", "FATAL"}:
                unexpected.append((identifier, status))
            elif status == "FAIL" and identifier not in ALLOWED_FAILS:
                unexpected.append((identifier, status))
            elif status == "WARN" and identifier not in ALLOWED_WARNINGS:
                unexpected.append((identifier, status))
            if status in {"FAIL", "WARN"}:
                findings[identifier] = finding_record(check)

    baseline = json.loads(
        FONTBAKERY_BASELINE_PATH.read_text(encoding="utf-8")
    )
    if (
        baseline.get("schema_version") != 1
        or baseline.get("fontbakery_version")
        != importlib.metadata.version("fontbakery")
    ):
        raise AssertionError("FontBakery finding baseline metadata is stale")
    baseline_findings = baseline.get("findings")
    if not isinstance(baseline_findings, dict):
        raise AssertionError("FontBakery finding baseline is malformed")
    baseline_fails = {
        identifier
        for identifier, record in baseline_findings.items()
        if isinstance(record, dict) and record.get("status") == "FAIL"
    }
    baseline_warnings = {
        identifier
        for identifier, record in baseline_findings.items()
        if isinstance(record, dict) and record.get("status") == "WARN"
    }
    if baseline_fails != ALLOWED_FAILS or baseline_warnings != ALLOWED_WARNINGS:
        raise AssertionError(
            "FontBakery baseline findings disagree with the checked-in policy"
        )
    if findings != baseline_findings:
        missing = sorted(set(baseline_findings) - set(findings))
        added = sorted(set(findings) - set(baseline_findings))
        changed = sorted(
            identifier
            for identifier in set(findings) & set(baseline_findings)
            if findings[identifier] != baseline_findings[identifier]
        )
        raise AssertionError(
            f"{font_path.name}: FontBakery finding baseline changed; "
            f"missing={missing}, added={added}, changed={changed}"
        )

    missing_passes = sorted(
        identifier
        for identifier in REQUIRED_PASSES
        if statuses.get(identifier) != "PASS"
    )
    if unexpected or missing_passes:
        raise AssertionError(
            f"{font_path.name}: FontBakery gate failed; "
            f"unexpected={unexpected}, required_passes={missing_passes}"
        )
    return {
        "font": font_path.name,
        "sha256": sha256_file(font_path),
        "fontbakery_result": document["result"],
        "documented_inherited_fails": sorted(
            identifier
            for identifier, status in statuses.items()
            if status == "FAIL"
        ),
        "documented_warnings": sorted(
            identifier
            for identifier, status in statuses.items()
            if status == "WARN"
        ),
        "finding_fingerprints": findings,
        "required_passes": sorted(REQUIRED_PASSES),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--font-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--report-dir", type=Path, default=ROOT / "reports")
    args = parser.parse_args()
    args.report_dir.mkdir(parents=True, exist_ok=True)

    tool_versions = verify_locked_tool_versions()
    ots = find_ots()
    font_path = args.font_dir / FONT_FILE
    if not font_path.exists():
        raise SystemExit(f"font missing: {font_path}")
    for legacy_name in LEGACY_FONTBAKERY_REPORTS:
        (args.report_dir / legacy_name).unlink(missing_ok=True)
    subprocess.run((str(ots), str(font_path)), check=True)
    fontbakery_path = args.report_dir / FONTBAKERY_REPORT
    document = run_fontbakery(font_path, fontbakery_path)
    result = validate_fontbakery(font_path, document)
    result["ots"] = "passed"
    print("release font: OTS PASS; FontBakery policy PASS")

    report = {
        "schema_version": 1,
        "status": "passed",
        "policy": {
            "allowed_inherited_fails": sorted(ALLOWED_FAILS),
            "allowed_warnings": sorted(ALLOWED_WARNINGS),
            "network_checks": (
                "skipped for deterministic builds; tool versions are "
                "verified against requirements-dev.lock.txt"
            ),
            "finding_policy": (
                "every allowed FAIL/WARN check and its normalized log payload "
                "must match tests/fontbakery-baseline.json exactly"
            ),
            "optional_vendor_profiles": (
                "not part of the universal profile; Han shaping is covered by "
                "the exhaustive HarfBuzz and native-engine gates"
            ),
        },
        "tool_versions": tool_versions,
        "fontbakery_baseline": artifact_record(
            FONTBAKERY_BASELINE_PATH
        ),
        "fontbakery_report": artifact_record(fontbakery_path),
        "fonts": [result],
    }
    output = args.report_dir / "quality-report.json"
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
