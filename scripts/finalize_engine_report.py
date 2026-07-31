#!/usr/bin/env python3
"""Validate engine evidence and bind it to every locked release input."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path

from engine_report_contract import (
    ContractError,
    validate_engine_manifest,
    validate_engine_results,
)


ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = ROOT / "build.lock.json"
SOURCES_LOCK_PATH = ROOT / "sources.lock.json"
CONTRACT_PATH = ROOT / "scripts" / "engine_report_contract.py"
DEFAULT_MANIFEST_PATH = ROOT / "tests" / "engine_cases.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"engine report gate failed: {message}")


def is_nonnegative_integer(value: object) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= 0
    )


def repository_file(path: Path, label: str) -> Path:
    resolved = path.resolve()
    require(resolved.is_file(), f"missing {label}: {path}")
    require(
        resolved.is_relative_to(ROOT),
        f"{label} must be inside the repository",
    )
    return resolved


def artifact(path: Path) -> dict[str, object]:
    return {
        "path": path.relative_to(ROOT).as_posix(),
        "sha256": sha256(path),
        "size": path.stat().st_size,
    }


def require_recorded_platform(engine: str, value: object) -> None:
    require(
        isinstance(value, str) and bool(value),
        "engine report has no platform provenance",
    )
    if engine == "DirectWrite":
        require(
            value.startswith("Windows-"),
            "DirectWrite evidence was not produced on Windows",
        )
    elif engine == "CoreText":
        require(
            value.startswith("macOS-"),
            "CoreText evidence was not produced on macOS",
        )


def validate_report_status(engine: str, report: dict[str, object]) -> None:
    require(report.get("schema_version") == 2, "unsupported report schema")
    require(report.get("engine") == engine, "engine name mismatch")
    require(report.get("status") == "passed", "native engine did not pass")
    require(
        is_nonnegative_integer(report.get("failures"))
        and report["failures"] == 0,
        "native report contains failures",
    )
    require(
        is_nonnegative_integer(report.get("tests"))
        and report["tests"] > 0,
        "native report has no tests",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--engine",
        choices=("CoreText", "DirectWrite", "Chromium"),
        required=True,
    )
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--harness", type=Path, required=True)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST_PATH,
    )
    parser.add_argument(
        "--reference-font",
        type=Path,
        action="append",
        default=[],
    )
    parser.add_argument("--fixture-generator", type=Path)
    parser.add_argument("--generated-fixture", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()

    report_path = repository_file(args.report, "engine report")
    harness_path = repository_file(args.harness, "test harness")
    manifest_path = repository_file(args.manifest, "engine manifest")
    contract_path = repository_file(CONTRACT_PATH, "engine report contract")
    reference_paths = [
        repository_file(path, "reference font")
        for path in args.reference_font
    ]
    require(
        len(reference_paths) == 1,
        f"{args.engine} requires exactly one locked reference font",
    )

    fixture_generator = (
        repository_file(args.fixture_generator, "fixture generator")
        if args.fixture_generator is not None
        else None
    )
    generated_fixture = (
        repository_file(args.generated_fixture, "generated fixture")
        if args.generated_fixture is not None
        else None
    )
    if args.engine == "DirectWrite":
        require(
            fixture_generator is not None and generated_fixture is not None,
            "DirectWrite requires its generator and generated fixture",
        )
    else:
        require(
            fixture_generator is None and generated_fixture is None,
            f"{args.engine} does not accept generated DirectWrite fixtures",
        )

    try:
        manifest = validate_engine_manifest(
            json.loads(manifest_path.read_text(encoding="utf-8"))
        )
    except (json.JSONDecodeError, ContractError) as error:
        raise SystemExit(f"engine report gate failed: {error}") from error
    report_value = json.loads(report_path.read_text(encoding="utf-8"))
    require(isinstance(report_value, dict), "engine report must be an object")
    report: dict[str, object] = report_value
    validate_report_status(args.engine, report)
    try:
        validate_engine_results(args.engine, report, manifest)
    except ContractError as error:
        raise SystemExit(f"engine report gate failed: {error}") from error

    manifest_hash = sha256(manifest_path)
    if args.engine == "DirectWrite":
        require(
            report.get("fixture_manifest_sha256") == manifest_hash,
            "DirectWrite generated fixture came from a different manifest",
        )
    elif args.engine == "Chromium":
        require(
            report.get("reference_font_path") == manifest["reference_font"],
            "Chromium used a different reference-font path",
        )

    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    fonts = {}
    for filename, expected in sorted(lock["fonts"].items()):
        path = repository_file(ROOT / "dist" / filename, f"font {filename}")
        actual = {
            "sha256": sha256(path),
            "size": path.stat().st_size,
            "glyph_count": expected["glyph_count"],
        }
        require(
            actual == expected,
            f"{filename} does not match build.lock.json",
        )
        fonts[filename] = actual

    sources_lock = json.loads(SOURCES_LOCK_PATH.read_text(encoding="utf-8"))
    expected_source = sources_lock.get("jf_open_huninn")
    require(
        isinstance(expected_source, dict),
        "sources.lock.json has no base-font record",
    )
    expected_reference_path = expected_source.get("output")
    require(
        manifest["reference_font"] == expected_reference_path,
        "engine manifest does not name the locked base font",
    )
    references = {
        path.relative_to(ROOT).as_posix(): {
            "sha256": sha256(path),
            "size": path.stat().st_size,
        }
        for path in reference_paths
    }
    require(
        set(references) == {expected_reference_path},
        f"{args.engine} reference is not the locked base font",
    )
    require(
        references[expected_reference_path]["sha256"]
        == expected_source.get("sha256"),
        f"{args.engine} reference does not match sources.lock.json",
    )

    build_lock_sha256 = sha256(LOCK_PATH)
    sources_lock_sha256 = sha256(SOURCES_LOCK_PATH)
    harness = artifact(harness_path)
    manifest_artifact = artifact(manifest_path)
    report_contract = artifact(contract_path)
    harness_dependencies = (
        {"fixture_generator": artifact(fixture_generator)}
        if fixture_generator is not None
        else {}
    )
    generated_fixtures = (
        {"directwrite_header": artifact(generated_fixture)}
        if generated_fixture is not None
        else {}
    )

    if args.verify_only:
        require_recorded_platform(args.engine, report.get("platform"))
        require(
            report.get("build_lock_sha256") == build_lock_sha256,
            "report build lock binding is stale",
        )
        require(report.get("fonts") == fonts, "report font binding is stale")
        require(
            report.get("harness") == harness,
            "report harness binding is stale",
        )
        require(
            report.get("engine_manifest") == manifest_artifact,
            "report manifest binding is stale",
        )
        require(
            report.get("report_contract") == report_contract,
            "report contract binding is stale",
        )
        require(
            report.get("harness_dependencies") == harness_dependencies,
            "report harness-dependency binding is stale",
        )
        require(
            report.get("generated_fixtures") == generated_fixtures,
            "report generated-fixture binding is stale",
        )
        require(
            report.get("references") == references,
            "report reference-font binding is stale",
        )
        require(
            report.get("sources_lock_sha256") == sources_lock_sha256,
            "report source-lock binding is stale",
        )
        print(
            f"ENGINE REPORT VERIFY PASS engine={args.engine} "
            f"tests={report['tests']} fonts={len(fonts)}"
        )
        return

    current_system = platform.system()
    if args.engine == "DirectWrite":
        require(
            current_system == "Windows",
            "DirectWrite evidence must be finalized on Windows",
        )
    elif args.engine == "CoreText":
        require(
            current_system == "Darwin",
            "CoreText evidence must be finalized on macOS",
        )

    report["platform"] = platform.platform()
    report["build_lock_sha256"] = build_lock_sha256
    report["fonts"] = fonts
    report["harness"] = harness
    report["engine_manifest"] = manifest_artifact
    report["report_contract"] = report_contract
    report["harness_dependencies"] = harness_dependencies
    report["generated_fixtures"] = generated_fixtures
    report["references"] = references
    report["sources_lock_sha256"] = sources_lock_sha256
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        f"ENGINE REPORT PASS engine={args.engine} "
        f"tests={report['tests']} fonts={len(fonts)}"
    )


if __name__ == "__main__":
    main()
