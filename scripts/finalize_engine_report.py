#!/usr/bin/env python3
"""Bind a native shaping report to the exact locked font binaries."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = ROOT / "build.lock.json"
SOURCES_LOCK_PATH = ROOT / "sources.lock.json"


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


def validate_directwrite_results(report: dict[str, object]) -> None:
    results = report.get("results")
    require(isinstance(results, list), "DirectWrite results are missing")
    require(
        len(results) == report["tests"],
        "DirectWrite result count does not match tests",
    )

    seen = set()
    feature_coverage: dict[str, set[str]] = {}
    has_reduction = False
    has_expansion = False
    for index, result in enumerate(results):
        require(
            isinstance(result, dict),
            f"DirectWrite result {index} is not an object",
        )
        label = result.get("label")
        feature = result.get("feature")
        require(
            isinstance(label, str) and bool(label),
            f"DirectWrite result {index} has no label",
        )
        require(
            feature in {"liga", "trad", "features-off"},
            f"DirectWrite result {label} has an invalid feature",
        )
        identity = (label, feature)
        require(
            identity not in seen,
            f"duplicate DirectWrite result: {label}/{feature}",
        )
        seen.add(identity)
        feature_coverage.setdefault(label, set()).add(feature)

        for key in (
            "source_units",
            "expected_units",
            "expected_visible_glyphs",
            "visible_glyphs",
            "raw_glyphs",
        ):
            require(
                is_nonnegative_integer(result.get(key)),
                f"DirectWrite result {label}/{feature} has invalid {key}",
            )
        require(
            result["source_units"] > 0,
            f"DirectWrite result {label}/{feature} has empty source",
        )
        require(
            result["raw_glyphs"] >= result["source_units"],
            f"DirectWrite result {label}/{feature} lost source glyph slots",
        )
        require(
            result["visible_glyphs"]
            == result["expected_visible_glyphs"],
            f"DirectWrite result {label}/{feature} has a count mismatch",
        )
        require(
            result["expected_visible_glyphs"]
            == result["expected_units"],
            f"DirectWrite result {label}/{feature} has unstable target glyphs",
        )
        for key in (
            "passed",
            "glyphs_match",
            "clusters_preserved",
            "expected_stable",
        ):
            require(
                isinstance(result.get(key), bool),
                f"DirectWrite result {label}/{feature} has invalid {key}",
            )
            require(
                result[key],
                f"DirectWrite result {label}/{feature} did not pass {key}",
            )

        if feature != "features-off":
            has_reduction = (
                has_reduction
                or result["visible_glyphs"] < result["source_units"]
            )
            has_expansion = (
                has_expansion
                or result["visible_glyphs"] > result["source_units"]
            )

    require(
        feature_coverage.get("features-off-control") == {"features-off"},
        "DirectWrite features-off control is missing",
    )
    for label, features in feature_coverage.items():
        if label == "features-off-control":
            continue
        require(
            features == {"liga", "trad"},
            f"DirectWrite result {label} lacks liga/trad parity",
        )
    require(has_reduction, "DirectWrite has no length-reduction coverage")
    require(has_expansion, "DirectWrite has no length-expansion coverage")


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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--harness", type=Path, required=True)
    parser.add_argument(
        "--reference-font",
        type=Path,
        action="append",
        default=[],
    )
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()

    report_path = args.report.resolve()
    harness_path = args.harness.resolve()
    require(harness_path.is_file(), f"missing test harness: {args.harness}")
    require(
        harness_path.is_relative_to(ROOT),
        "test harness must be inside the repository",
    )
    reference_paths = [path.resolve() for path in args.reference_font]
    for original, path in zip(args.reference_font, reference_paths):
        require(path.is_file(), f"missing reference font: {original}")
        require(
            path.is_relative_to(ROOT),
            "reference fonts must be inside the repository",
        )
    if args.engine == "DirectWrite":
        require(
            len(reference_paths) == 1,
            "DirectWrite requires exactly one reference font",
        )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    require(report.get("schema_version") == 1, "unsupported report schema")
    require(report.get("engine") == args.engine, "engine name mismatch")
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
    if args.engine == "DirectWrite":
        validate_directwrite_results(report)

    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    fonts = {}
    for filename, expected in sorted(lock["fonts"].items()):
        path = ROOT / "dist" / filename
        require(path.is_file(), f"missing font: {filename}")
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

    build_lock_sha256 = sha256(LOCK_PATH)
    harness = {
        "path": harness_path.relative_to(ROOT).as_posix(),
        "sha256": sha256(harness_path),
        "size": harness_path.stat().st_size,
    }
    references = {
        path.relative_to(ROOT).as_posix(): {
            "sha256": sha256(path),
            "size": path.stat().st_size,
        }
        for path in reference_paths
    }
    sources_lock_sha256 = None
    if references:
        sources_lock = json.loads(
            SOURCES_LOCK_PATH.read_text(encoding="utf-8")
        )
        sources_lock_sha256 = sha256(SOURCES_LOCK_PATH)
        if args.engine == "DirectWrite":
            expected_source = sources_lock["jf_open_huninn"]
            expected_path = expected_source["output"]
            require(
                set(references) == {expected_path},
                "DirectWrite reference is not the locked base font",
            )
            require(
                references[expected_path]["sha256"]
                == expected_source["sha256"],
                "DirectWrite reference does not match sources.lock.json",
            )
    if args.verify_only:
        require_recorded_platform(args.engine, report.get("platform"))
        require(
            report.get("build_lock_sha256") == build_lock_sha256,
            "report build lock binding is stale",
        )
        require(
            report.get("fonts") == fonts,
            "report font binding is stale",
        )
        require(
            report.get("harness") == harness,
            "report harness binding is stale",
        )
        require(
            report.get("references", {}) == references,
            "report reference-font binding is stale",
        )
        if references:
            require(
                report.get("sources_lock_sha256")
                == sources_lock_sha256,
                "report source lock binding is stale",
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
    if references:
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
