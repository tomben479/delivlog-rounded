#!/usr/bin/env python3
"""Single-source contracts for native and browser shaping evidence.

The test harnesses may use different languages, but a release only passes when
their machine-readable results exactly cover ``tests/engine_cases.json``.
This module is dependency-free so both the finalizer and package verifier can
apply the same fail-closed checks.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any


class ContractError(ValueError):
    """Raised when an engine manifest or report violates the contract."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ContractError(message)


def is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def require_exact_keys(
    value: object,
    expected: set[str],
    label: str,
) -> dict[str, Any]:
    require(isinstance(value, dict), f"{label} must be an object")
    require(
        set(value) == expected,
        f"{label} keys differ "
        f"(missing={sorted(expected - set(value))}, "
        f"unexpected={sorted(set(value) - expected)})",
    )
    return value


def require_text(value: object, label: str) -> str:
    require(isinstance(value, str) and bool(value), f"{label} must be text")
    return value


def require_references(value: object, label: str) -> list[str]:
    require(isinstance(value, list), f"{label} must be an array")
    require(
        all(
            isinstance(reference, str)
            and reference.startswith("https://")
            and len(reference) > len("https://")
            for reference in value
        ),
        f"{label} must contain only non-empty HTTPS URLs",
    )
    require(
        len(value) == len(set(value)),
        f"{label} contains duplicate URLs",
    )
    return value


def _validate_text_case(
    case: object,
    *,
    label: str,
    expected_keys: set[str],
) -> dict[str, Any]:
    record = require_exact_keys(case, expected_keys, label)
    identifier = require_text(record["id"], f"{label}.id")
    require(
        identifier.replace("-", "").isalnum()
        and identifier == identifier.lower(),
        f"{label}.id must be a lowercase kebab identifier",
    )
    source = require_text(record["source"], f"{label}.source")
    expected = require_text(record["expected"], f"{label}.expected")
    require(
        utf16_units(source) == len(source)
        and utf16_units(expected) == len(expected),
        f"{label} must contain only BMP fixtures",
    )
    return record


def validate_engine_manifest(manifest: object) -> dict[str, Any]:
    root = require_exact_keys(
        manifest,
        {"schema_version", "reference_font", "native", "chromium"},
        "engine manifest",
    )
    require(root["schema_version"] == 1, "unsupported engine manifest schema")
    reference_font = require_text(
        root["reference_font"],
        "engine manifest.reference_font",
    )
    reference_path = Path(reference_font)
    require(
        not reference_path.is_absolute()
        and ".." not in reference_path.parts
        and reference_path.suffix.lower() == ".ttf",
        "engine manifest.reference_font must be a safe TTF path",
    )

    native = require_exact_keys(
        root["native"],
        {
            "features",
            "cases",
            "required_conversion_control",
            "coretext_line_break_cases",
        },
        "engine manifest.native",
    )
    require(
        native["features"] == ["liga", "trad"],
        "native feature order must be exactly liga/trad",
    )
    native_cases = native["cases"]
    require(
        isinstance(native_cases, list) and len(native_cases) == 30,
        "native contract must contain exactly 30 cases",
    )
    native_ids: set[str] = set()
    has_reduction = False
    has_expansion = False
    for index, value in enumerate(native_cases):
        label = f"engine manifest.native.cases[{index}]"
        case = _validate_text_case(
            value,
            label=label,
            expected_keys={"id", "source", "expected", "expected_glyphs"},
        )
        require(case["id"] not in native_ids, f"duplicate native id: {case['id']}")
        native_ids.add(case["id"])
        glyphs = case["expected_glyphs"]
        require(
            isinstance(glyphs, list)
            and len(glyphs) == len(case["expected"])
            and all(isinstance(glyph, str) and glyph for glyph in glyphs),
            f"{label}.expected_glyphs must cover every target code point",
        )
        has_reduction = has_reduction or len(case["expected"]) < len(case["source"])
        has_expansion = has_expansion or len(case["expected"]) > len(case["source"])
    require(has_reduction, "native cases contain no length reduction")
    require(has_expansion, "native cases contain no length expansion")

    control = _validate_text_case(
        native["required_conversion_control"],
        label="engine manifest.native.required_conversion_control",
        expected_keys={"id", "source", "expected", "expected_glyphs"},
    )
    require(
        control["id"] not in native_ids,
        "native required-conversion id duplicates a shaping case",
    )
    require(
        isinstance(control["expected_glyphs"], list)
        and len(control["expected_glyphs"]) == len(control["expected"])
        and all(
            isinstance(glyph, str) and glyph
            for glyph in control["expected_glyphs"]
        ),
        "native required-conversion glyph list is incomplete",
    )

    line_break_cases = native["coretext_line_break_cases"]
    require(
        isinstance(line_break_cases, list) and len(line_break_cases) == 1,
        "CoreText contract must contain exactly one line-break case",
    )
    line_break_ids: set[str] = set()
    for index, value in enumerate(line_break_cases):
        label = f"engine manifest.native.coretext_line_break_cases[{index}]"
        case = require_exact_keys(value, {"id", "source", "widths"}, label)
        identifier = require_text(case["id"], f"{label}.id")
        require(
            identifier not in native_ids
            and identifier != control["id"]
            and identifier not in line_break_ids,
            f"duplicate CoreText line-break id: {identifier}",
        )
        line_break_ids.add(identifier)
        source = require_text(case["source"], f"{label}.source")
        require(
            utf16_units(source) == len(source),
            f"{label}.source must contain only BMP fixtures",
        )
        widths = case["widths"]
        require(
            isinstance(widths, list)
            and bool(widths)
            and all(is_number(width) and float(width) > 0 for width in widths)
            and list(widths) == sorted(widths),
            f"{label}.widths must be positive ascending numbers",
        )

    chromium = require_exact_keys(
        root["chromium"],
        {
            "features",
            "modes",
            "cases",
            "layout_contract",
            "cross_script_diagnostics",
            "required_conversion_control",
            "competitor_incident_references",
        },
        "engine manifest.chromium",
    )
    require(
        chromium["features"] == ["Required", "Liga", "Trad"],
        "Chromium feature order must be exactly Required/Liga/Trad",
    )
    modes = chromium["modes"]
    require(
        isinstance(modes, list) and len(modes) == 2,
        "Chromium contract must contain exactly two modes",
    )
    mode_ids: set[str] = set()
    expected_modes = [
        ("normal", "normal", 0),
        ("letter-spacing", "letter-spacing 2px", 2),
    ]
    for index, (value, expected_mode) in enumerate(zip(modes, expected_modes)):
        label = f"engine manifest.chromium.modes[{index}]"
        mode = require_exact_keys(
            value,
            {"id", "label", "letter_spacing_px", "references"},
            label,
        )
        actual = (
            require_text(mode["id"], f"{label}.id"),
            require_text(mode["label"], f"{label}.label"),
            mode["letter_spacing_px"],
        )
        require(actual == expected_mode, f"{label} is not the locked mode")
        require(mode["id"] not in mode_ids, f"duplicate Chromium mode: {mode['id']}")
        mode_ids.add(mode["id"])
        require_references(mode["references"], f"{label}.references")

    chromium_cases = chromium["cases"]
    require(
        isinstance(chromium_cases, list) and len(chromium_cases) == 9,
        "Chromium release gate must contain exactly nine cases",
    )
    chromium_ids: set[str] = set()
    chromium_has_reduction = False
    chromium_has_expansion = False
    for index, value in enumerate(chromium_cases):
        label = f"engine manifest.chromium.cases[{index}]"
        case = _validate_text_case(
            value,
            label=label,
            expected_keys={"id", "source", "expected", "references"},
        )
        require(
            case["id"] not in chromium_ids,
            f"duplicate Chromium case id: {case['id']}",
        )
        chromium_ids.add(case["id"])
        require_references(case["references"], f"{label}.references")
        chromium_has_reduction = (
            chromium_has_reduction
            or len(case["expected"]) < len(case["source"])
        )
        chromium_has_expansion = (
            chromium_has_expansion
            or len(case["expected"]) > len(case["source"])
        )
    require(chromium_has_reduction, "Chromium cases contain no length reduction")
    require(chromium_has_expansion, "Chromium cases contain no length expansion")

    layout = require_exact_keys(
        chromium["layout_contract"],
        {
            "probe_width_px",
            "line_boundary_model",
            "minimum_pixel_similarity",
            "maximum_width_difference_px",
            "maximum_range_difference_px",
            "letter_spacing_delta_tolerance_px",
        },
        "engine manifest.chromium.layout_contract",
    )
    require(
        layout["probe_width_px"] == 360
        and layout["line_boundary_model"]
        == "proportional-nearest-source-cluster-v1",
        "Chromium layout model is not the locked release model",
    )
    for key in (
        "minimum_pixel_similarity",
        "maximum_width_difference_px",
        "maximum_range_difference_px",
        "letter_spacing_delta_tolerance_px",
    ):
        require(
            is_number(layout[key]) and float(layout[key]) > 0,
            f"Chromium layout contract has invalid {key}",
        )

    diagnostics = require_exact_keys(
        chromium["cross_script_diagnostics"],
        {"mode", "reason", "cases"},
        "engine manifest.chromium.cross_script_diagnostics",
    )
    diagnostic_mode = require_exact_keys(
        diagnostics["mode"],
        {"id", "label", "letter_spacing_px", "references"},
        "engine manifest.chromium.cross_script_diagnostics.mode",
    )
    require(
        (
            diagnostic_mode["id"],
            diagnostic_mode["label"],
            diagnostic_mode["letter_spacing_px"],
        )
        == ("cross-script", "cross-script", 0),
        "Chromium diagnostic mode is not locked",
    )
    require_references(
        diagnostic_mode["references"],
        "engine manifest.chromium.cross_script_diagnostics.mode.references",
    )
    require_text(
        diagnostics["reason"],
        "engine manifest.chromium.cross_script_diagnostics.reason",
    )
    diagnostic_cases = diagnostics["cases"]
    require(
        isinstance(diagnostic_cases, list) and len(diagnostic_cases) == 4,
        "Chromium contract must contain exactly four diagnostics",
    )
    diagnostic_ids: set[str] = set()
    for index, value in enumerate(diagnostic_cases):
        label = (
            "engine manifest.chromium.cross_script_diagnostics"
            f".cases[{index}]"
        )
        case = _validate_text_case(
            value,
            label=label,
            expected_keys={
                "id",
                "source",
                "expected",
                "run_boundary_fallback",
                "references",
            },
        )
        require(
            case["id"] not in diagnostic_ids
            and case["id"] not in chromium_ids,
            f"duplicate Chromium diagnostic id: {case['id']}",
        )
        diagnostic_ids.add(case["id"])
        fallback = require_text(
            case["run_boundary_fallback"],
            f"{label}.run_boundary_fallback",
        )
        require(
            utf16_units(fallback) == len(fallback),
            f"{label}.run_boundary_fallback must contain only BMP fixtures",
        )
        require_references(case["references"], f"{label}.references")

    chromium_control = _validate_text_case(
        chromium["required_conversion_control"],
        label="engine manifest.chromium.required_conversion_control",
        expected_keys={"id", "source", "expected"},
    )
    require(
        chromium_control["id"] not in chromium_ids
        and chromium_control["id"] not in diagnostic_ids,
        "Chromium required-conversion id is duplicated",
    )

    incident_references = require_exact_keys(
        chromium["competitor_incident_references"],
        {
            "punctuation_after_ellipsis",
            "letter_spacing",
            "line_breaking",
        },
        "engine manifest.chromium.competitor_incident_references",
    )
    for key, references in incident_references.items():
        require(
            bool(
                require_references(
                    references,
                    "engine manifest.chromium"
                    f".competitor_incident_references.{key}",
                )
            ),
            f"competitor provenance is empty: {key}",
        )
    return root


def derived_engine_counts(manifest: dict[str, Any]) -> dict[str, int]:
    validated = validate_engine_manifest(manifest)
    native = validated["native"]
    chromium = validated["chromium"]
    native_features = len(native["features"])
    chromium_features = len(chromium["features"])
    chromium_modes = len(chromium["modes"])
    return {
        "native_cases": len(native["cases"]),
        "coretext_tests": (
            len(native["cases"]) * native_features
            + 1
            + len(native["coretext_line_break_cases"]) * native_features
        ),
        "directwrite_tests": len(native["cases"]) * native_features + 1,
        "chromium_gating_tests": (
            len(chromium["cases"])
            * chromium_features
            * chromium_modes
        ),
        "chromium_diagnostic_tests": (
            len(chromium["cross_script_diagnostics"]["cases"])
            * chromium_features
        ),
    }


def _expected_native_results(
    manifest: dict[str, Any],
    *,
    include_line_breaks: bool,
) -> dict[tuple[str, str, str], dict[str, Any]]:
    native = manifest["native"]
    expected: dict[tuple[str, str, str], dict[str, Any]] = {}
    for case in native["cases"]:
        for feature in native["features"]:
            expected[("shaping", case["id"], feature)] = case
    control = native["required_conversion_control"]
    expected[("required-conversion", control["id"], "required-conversion")] = (
        control
    )
    if include_line_breaks:
        for case in native["coretext_line_break_cases"]:
            for feature in native["features"]:
                expected[("line-break", case["id"], feature)] = case
    return expected


def _validate_result_identity(
    result: object,
    index: int,
    engine: str,
) -> tuple[dict[str, Any], tuple[str, str, str]]:
    require(
        isinstance(result, dict),
        f"{engine} result {index} must be an object",
    )
    kind = require_text(result.get("kind"), f"{engine} result {index}.kind")
    identifier = require_text(result.get("id"), f"{engine} result {index}.id")
    feature = require_text(
        result.get("feature"),
        f"{engine} result {index}.feature",
    )
    return result, (kind, identifier, feature)


def _validate_native_text_fields(
    result: dict[str, Any],
    fixture: dict[str, Any],
    label: str,
) -> None:
    require(result.get("source") == fixture["source"], f"{label} source drift")
    require(
        result.get("expected") == fixture["expected"],
        f"{label} expected text drift",
    )
    require(
        result.get("source_utf16_units") == utf16_units(fixture["source"]),
        f"{label} source length is stale",
    )
    require(
        result.get("expected_codepoints") == len(fixture["expected"]),
        f"{label} target length is stale",
    )


def validate_coretext_results(
    report: dict[str, Any],
    manifest: dict[str, Any],
) -> None:
    expected = _expected_native_results(manifest, include_line_breaks=True)
    results = report.get("results")
    require(isinstance(results, list), "CoreText results are missing")
    require(
        len(results) == len(expected),
        "CoreText result count differs from the manifest",
    )
    seen: set[tuple[str, str, str]] = set()
    failures = 0
    for index, raw_result in enumerate(results):
        result, identity = _validate_result_identity(
            raw_result,
            index,
            "CoreText",
        )
        require(identity not in seen, f"duplicate CoreText result: {identity}")
        seen.add(identity)
        require(identity in expected, f"unexpected CoreText result: {identity}")
        fixture = expected[identity]
        label = f"CoreText {identity}"
        kind = identity[0]
        if kind == "line-break":
            require(result.get("source") == fixture["source"], f"{label} source drift")
            require(result.get("widths") == fixture["widths"], f"{label} width drift")
            expected_breaks = result.get("reference_breaks")
            actual_breaks = result.get("actual_breaks")
            require(
                isinstance(expected_breaks, list)
                and len(expected_breaks) == len(fixture["widths"])
                and all(is_integer(value) and value > 0 for value in expected_breaks),
                f"{label} has invalid reference boundaries",
            )
            require(
                isinstance(actual_breaks, list)
                and all(is_integer(value) and value > 0 for value in actual_breaks),
                f"{label} has invalid actual boundaries",
            )
            require(
                actual_breaks == expected_breaks,
                f"{label} differs from the locked base font",
            )
            passed = result.get("passed") is True
        else:
            _validate_native_text_fields(result, fixture, label)
            require(
                result.get("expected_glyphs") == fixture["expected_glyphs"],
                f"{label} expected glyph evidence drift",
            )
            require(
                result.get("actual_glyphs") == fixture["expected_glyphs"],
                f"{label} glyph sequence mismatch",
            )
            require(
                result.get("invalid_glyphs") == [],
                f"{label} contains unresolved intermediate glyphs",
            )
            expected_indices = list(range(utf16_units(fixture["source"])))
            require(
                result.get("cluster_indices") == expected_indices,
                f"{label} does not preserve every source cluster",
            )
            for key in (
                "glyphs_match",
                "invalid_glyphs_absent",
                "clusters_preserved",
                "passed",
            ):
                require(result.get(key) is True, f"{label} did not pass {key}")
            passed = result["passed"]
        failures += int(not passed)
    require(seen == set(expected), "CoreText exact identity set is incomplete")
    require(report.get("tests") == len(expected), "CoreText tests count is stale")
    require(report.get("failures") == failures, "CoreText failures count is stale")
    require(failures == 0, "CoreText contains failed results")


def _strictly_increasing_integers(
    value: object,
    *,
    label: str,
    start: int | None = None,
    end: int | None = None,
) -> list[int]:
    require(
        isinstance(value, list)
        and len(value) >= 2
        and all(is_integer(item) for item in value),
        f"{label} must be an integer boundary array",
    )
    require(
        all(left < right for left, right in zip(value, value[1:])),
        f"{label} must be strictly increasing",
    )
    if start is not None:
        require(value[0] == start, f"{label} must start at {start}")
    if end is not None:
        require(value[-1] == end, f"{label} must end at {end}")
    return value


def validate_directwrite_results(
    report: dict[str, Any],
    manifest: dict[str, Any],
) -> None:
    expected = _expected_native_results(manifest, include_line_breaks=False)
    results = report.get("results")
    require(isinstance(results, list), "DirectWrite results are missing")
    require(
        len(results) == len(expected),
        "DirectWrite result count differs from the manifest",
    )
    seen: set[tuple[str, str, str]] = set()
    failures = 0
    for index, raw_result in enumerate(results):
        result, identity = _validate_result_identity(
            raw_result,
            index,
            "DirectWrite",
        )
        require(identity not in seen, f"duplicate DirectWrite result: {identity}")
        seen.add(identity)
        require(identity in expected, f"unexpected DirectWrite result: {identity}")
        fixture = expected[identity]
        label = f"DirectWrite {identity}"
        _validate_native_text_fields(result, fixture, label)
        source_units = utf16_units(fixture["source"])
        expected_units = utf16_units(fixture["expected"])
        require(
            result.get("expected_utf16_units") == expected_units,
            f"{label} expected UTF-16 length is stale",
        )
        expected_glyphs = result.get("expected_glyph_ids")
        visible_glyphs = result.get("visible_glyph_ids")
        require(
            isinstance(expected_glyphs, list)
            and len(expected_glyphs) == len(fixture["expected"])
            and all(is_integer(glyph) and glyph > 0 for glyph in expected_glyphs),
            f"{label} has invalid expected glyph IDs",
        )
        require(
            visible_glyphs == expected_glyphs,
            f"{label} visible glyph IDs do not match the reference",
        )
        raw_glyphs = result.get("raw_glyphs")
        require(
            is_integer(raw_glyphs) and raw_glyphs >= source_units,
            f"{label} has an invalid raw glyph count",
        )
        cluster_map = result.get("cluster_map")
        require(
            isinstance(cluster_map, list)
            and len(cluster_map) == source_units
            and all(
                is_integer(cluster)
                and 0 <= cluster < raw_glyphs
                for cluster in cluster_map
            )
            and all(
                left < right
                for left, right in zip(cluster_map, cluster_map[1:])
            ),
            f"{label} does not preserve every source cluster",
        )
        require(
            result.get("expected_visible_glyphs") == len(expected_glyphs)
            and result.get("visible_glyphs") == len(visible_glyphs),
            f"{label} glyph counts are stale",
        )
        for key in (
            "glyphs_match",
            "clusters_preserved",
            "expected_stable",
            "passed",
        ):
            require(result.get(key) is True, f"{label} did not pass {key}")
        failures += int(not result["passed"])
    require(seen == set(expected), "DirectWrite exact identity set is incomplete")
    require(report.get("tests") == len(expected), "DirectWrite tests count is stale")
    require(
        report.get("failures") == failures,
        "DirectWrite failures count is stale",
    )
    require(failures == 0, "DirectWrite contains failed results")


def project_target_boundaries(
    target_boundaries: list[int],
    source_length: int,
    target_length: int,
) -> list[int]:
    projected: list[int] = []
    for boundary in target_boundaries:
        value = math.floor(
            (boundary * source_length / target_length) + 0.5
        )
        if not projected or value != projected[-1]:
            projected.append(value)
    if projected[0] != 0:
        projected.insert(0, 0)
    if projected[-1] != source_length:
        projected.append(source_length)
    return projected


def _direction(value: float) -> str:
    if value < 0:
        return "negative"
    if value > 0:
        return "positive"
    return "zero"


def _close(actual: object, expected: float, tolerance: float = 1e-6) -> bool:
    return is_number(actual) and abs(float(actual) - expected) <= tolerance


def _validate_chromium_layout(
    result: dict[str, Any],
    *,
    fixture: dict[str, Any],
    mode: dict[str, Any],
    layout_contract: dict[str, Any],
    label: str,
    require_pass: bool,
) -> None:
    source = fixture["source"]
    expected = fixture["expected"]
    source_length = len(source)
    target_length = len(expected)
    spacing = mode["letter_spacing_px"]
    require(result.get("source") == source, f"{label} source drift")
    require(result.get("expected") == expected, f"{label} expected drift")
    require(
        result.get("source_codepoints") == source_length,
        f"{label} source length is stale",
    )
    require(
        result.get("target_codepoints") == target_length,
        f"{label} target length is stale",
    )
    require(
        result.get("length_changing") is (source_length != target_length),
        f"{label} length-changing flag is stale",
    )
    require(
        result.get("letter_spacing_px") == spacing,
        f"{label} letter spacing drift",
    )
    theoretical = (source_length - target_length) * spacing
    actual_width = result.get("actual_width")
    expected_width = result.get("expected_width")
    signed_delta = result.get("signed_width_delta")
    require(
        is_number(actual_width)
        and is_number(expected_width)
        and _close(
            signed_delta,
            float(actual_width) - float(expected_width),
        ),
        f"{label} signed width delta is stale",
    )
    require(
        _close(result.get("theoretical_spacing_delta"), theoretical),
        f"{label} theoretical spacing delta is stale",
    )
    delta_error = abs(float(signed_delta) - theoretical)
    require(
        _close(result.get("spacing_delta_error"), delta_error),
        f"{label} spacing delta error is stale",
    )
    require(
        result.get("spacing_delta_direction") == _direction(float(signed_delta))
        and result.get("theoretical_spacing_direction")
        == _direction(float(theoretical)),
        f"{label} spacing direction is stale",
    )
    model_applied = spacing != 0 and source_length != target_length
    require(
        result.get("cluster_spacing_model_applied") is model_applied,
        f"{label} spacing-model flag is stale",
    )
    require(
        _close(
            result.get("cluster_spacing_allowance"),
            abs(target_length - source_length) * spacing,
        ),
        f"{label} spacing allowance is stale",
    )

    line_breaks = require_exact_keys(
        result.get("line_breaks"),
        {
            "model",
            "actual_source_boundaries",
            "expected_target_boundaries",
            "projected_expected_source_boundaries",
            "equal",
        },
        f"{label}.line_breaks",
    )
    require(
        line_breaks["model"] == layout_contract["line_boundary_model"],
        f"{label} line-boundary model drift",
    )
    actual_boundaries = _strictly_increasing_integers(
        line_breaks["actual_source_boundaries"],
        label=f"{label}.line_breaks.actual_source_boundaries",
        start=0,
        end=source_length,
    )
    target_boundaries = _strictly_increasing_integers(
        line_breaks["expected_target_boundaries"],
        label=f"{label}.line_breaks.expected_target_boundaries",
        start=0,
        end=target_length,
    )
    projected = project_target_boundaries(
        target_boundaries,
        source_length,
        target_length,
    )
    require(
        line_breaks["projected_expected_source_boundaries"] == projected,
        f"{label} projected target boundaries are stale",
    )
    boundaries_equal = actual_boundaries == projected
    require(
        line_breaks["equal"] is boundaries_equal
        and result.get("line_breaks_equal") is boundaries_equal,
        f"{label} line-boundary verdict is stale",
    )

    pixel = result.get("pixel_comparison")
    require(
        isinstance(pixel, dict)
        and is_number(pixel.get("similarity")),
        f"{label} pixel comparison is incomplete",
    )
    range_comparison = require_exact_keys(
        result.get("range_comparison"),
        {
            "actual_bounds",
            "expected_bounds",
            "bounds_difference",
            "bounds_maximum_difference",
            "codepoint_rects_comparable",
            "codepoint_maximum_difference",
            "equal",
        },
        f"{label}.range_comparison",
    )
    fields = {"left", "top", "width", "height"}
    actual_bounds = require_exact_keys(
        range_comparison["actual_bounds"],
        fields,
        f"{label}.range_comparison.actual_bounds",
    )
    expected_bounds = require_exact_keys(
        range_comparison["expected_bounds"],
        fields,
        f"{label}.range_comparison.expected_bounds",
    )
    bounds_difference = require_exact_keys(
        range_comparison["bounds_difference"],
        fields,
        f"{label}.range_comparison.bounds_difference",
    )
    require(
        all(
            is_number(actual_bounds[field])
            and is_number(expected_bounds[field])
            and _close(
                bounds_difference[field],
                abs(
                    float(actual_bounds[field])
                    - float(expected_bounds[field])
                ),
            )
            for field in fields
        ),
        f"{label} range bounds or differences are invalid",
    )
    bounds_maximum = max(float(bounds_difference[field]) for field in fields)
    require(
        _close(
            range_comparison["bounds_maximum_difference"],
            bounds_maximum,
        ),
        f"{label} maximum range difference is stale",
    )
    same_character_count = source_length == target_length
    codepoint_maximum = range_comparison["codepoint_maximum_difference"]
    require(
        range_comparison["codepoint_rects_comparable"]
        is same_character_count
        and (
            (not same_character_count and codepoint_maximum is None)
            or (same_character_count and is_number(codepoint_maximum))
        ),
        f"{label} code-point range evidence is inconsistent",
    )
    maximum_range_difference = float(
        layout_contract["maximum_range_difference_px"]
    )
    range_equal = bounds_maximum < maximum_range_difference and (
        codepoint_maximum is None
        or float(codepoint_maximum) < maximum_range_difference
    )
    require(
        range_comparison["equal"] is range_equal,
        f"{label} range-comparison verdict is stale",
    )
    require(
        isinstance(result.get("clusters_addressable"), bool),
        f"{label} has no cluster-addressability verdict",
    )
    width_difference = result.get("width_difference")
    require(
        _close(width_difference, abs(float(signed_delta))),
        f"{label} absolute width difference is stale",
    )
    if require_pass:
        require(boundaries_equal, f"{label} line boundaries differ")
        require(
            result["clusters_addressable"] is True,
            f"{label} source clusters are not addressable",
        )
        if model_applied:
            require(
                delta_error
                < float(layout_contract["letter_spacing_delta_tolerance_px"]),
                f"{label} letter-spacing delta differs from theory",
            )
            require(
                result["spacing_delta_direction"]
                == result["theoretical_spacing_direction"],
                f"{label} letter-spacing delta has the wrong direction",
            )
        else:
            require(
                float(pixel["similarity"])
                >= float(layout_contract["minimum_pixel_similarity"]),
                f"{label} pixel similarity is below threshold",
            )
            require(
                float(width_difference)
                < float(layout_contract["maximum_width_difference_px"]),
                f"{label} width differs from the target",
            )
            require(
                range_comparison["equal"] is True,
                f"{label} range geometry differs from the target",
            )
        require(result.get("passed") is True, f"{label} did not pass")


def validate_chromium_results(
    report: dict[str, Any],
    manifest: dict[str, Any],
) -> None:
    chromium = manifest["chromium"]
    features = chromium["features"]
    modes = {mode["id"]: mode for mode in chromium["modes"]}
    fixtures = {case["id"]: case for case in chromium["cases"]}
    expected: dict[
        tuple[str, str, str],
        tuple[dict[str, Any], dict[str, Any]],
    ] = {}
    for case in chromium["cases"]:
        for mode in chromium["modes"]:
            for feature in features:
                expected[(case["id"], feature, mode["id"])] = (case, mode)

    cases = report.get("cases")
    require(isinstance(cases, list), "Chromium release-gate cases are missing")
    require(
        len(cases) == len(expected),
        "Chromium release-gate count differs from the manifest",
    )
    seen: set[tuple[str, str, str]] = set()
    failures = 0
    for index, raw_result in enumerate(cases):
        require(
            isinstance(raw_result, dict),
            f"Chromium result {index} must be an object",
        )
        case_id = require_text(
            raw_result.get("case_id"),
            f"Chromium result {index}.case_id",
        )
        feature = require_text(
            raw_result.get("feature"),
            f"Chromium result {index}.feature",
        )
        mode_id = require_text(
            raw_result.get("mode_id"),
            f"Chromium result {index}.mode_id",
        )
        identity = (case_id, feature, mode_id)
        require(identity not in seen, f"duplicate Chromium result: {identity}")
        seen.add(identity)
        require(identity in expected, f"unexpected Chromium result: {identity}")
        fixture, mode = expected[identity]
        label = f"Chromium {identity}"
        require(
            raw_result.get("mode") == mode["label"],
            f"{label} mode label drift",
        )
        require(
            raw_result.get("references") == fixture["references"],
            f"{label} case provenance drift",
        )
        require(
            raw_result.get("mode_references") == mode["references"],
            f"{label} mode provenance drift",
        )
        require(
            raw_result.get("gating") is True
            and raw_result.get("classification") == "release-gate",
            f"{label} is not a release gate",
        )
        _validate_chromium_layout(
            raw_result,
            fixture=fixture,
            mode=mode,
            layout_contract=chromium["layout_contract"],
            label=label,
            require_pass=True,
        )
        failures += int(raw_result.get("passed") is not True)
    require(seen == set(expected), "Chromium exact identity set is incomplete")
    require(report.get("tests") == len(expected), "Chromium tests count is stale")
    require(report.get("failures") == failures, "Chromium failures count is stale")
    require(failures == 0, "Chromium release-gate cases contain failures")

    thresholds = require_exact_keys(
        report.get("thresholds"),
        {
            "minimum_pixel_similarity",
            "maximum_width_difference_px",
            "maximum_range_difference_px",
            "letter_spacing_delta_tolerance_px",
        },
        "Chromium thresholds",
    )
    layout = chromium["layout_contract"]
    require(
        thresholds
        == {
            "minimum_pixel_similarity": layout["minimum_pixel_similarity"],
            "maximum_width_difference_px": layout[
                "maximum_width_difference_px"
            ],
            "maximum_range_difference_px": layout[
                "maximum_range_difference_px"
            ],
            "letter_spacing_delta_tolerance_px": layout[
                "letter_spacing_delta_tolerance_px"
            ],
        },
        "Chromium thresholds drift from the manifest",
    )
    loaded_families = report.get("loaded_font_families")
    require(
        loaded_families
        == {
            "Huninn Base": True,
            "Delivlog Required": True,
            "Delivlog Liga": True,
            "Delivlog Trad": True,
        },
        "Chromium did not load every required font family",
    )
    require(
        isinstance(report.get("user_agent"), str)
        and bool(report["user_agent"]),
        "Chromium user-agent provenance is missing",
    )

    spacing_mode = modes["letter-spacing"]
    spacing_tests = [
        result
        for result in cases
        if result.get("mode_id") == spacing_mode["id"]
    ]
    require(
        report.get("letter_spacing")
        == {
            "classification": "release-gate",
            "gating": True,
            "mode_id": spacing_mode["id"],
            "value_px": spacing_mode["letter_spacing_px"],
            "references": spacing_mode["references"],
            "tests": len(spacing_tests),
            "failures": 0,
        },
        "Chromium letter-spacing summary is incomplete",
    )

    control_fixture = chromium["required_conversion_control"]
    control = require_exact_keys(
        report.get("required_conversion_control"),
        {"case_id", "source", "expected", "pixel_comparison", "passed"},
        "Chromium required-conversion control",
    )
    require(
        control["case_id"] == control_fixture["id"]
        and control["source"] == control_fixture["source"]
        and control["expected"] == control_fixture["expected"]
        and control["passed"] is True
        and report.get("required_conversion_control_passed") is True,
        "Chromium required-conversion control is stale or failed",
    )
    require(
        isinstance(control["pixel_comparison"], dict)
        and is_number(control["pixel_comparison"].get("similarity"))
        and float(control["pixel_comparison"]["similarity"])
        >= float(layout["minimum_pixel_similarity"]),
        "Chromium required-conversion control has insufficient similarity",
    )

    diagnostic_contract = chromium["cross_script_diagnostics"]
    diagnostic_mode = diagnostic_contract["mode"]
    diagnostic_fixtures = {
        case["id"]: case for case in diagnostic_contract["cases"]
    }
    diagnostic_expected = {
        (case["id"], feature): case
        for case in diagnostic_contract["cases"]
        for feature in features
    }
    diagnostics = require_exact_keys(
        report.get("cross_script_diagnostics"),
        {
            "classification",
            "gating",
            "reason",
            "tests",
            "failures",
            "cases",
        },
        "Chromium cross-script diagnostics",
    )
    require(
        diagnostics["classification"] == "diagnostic"
        and diagnostics["gating"] is False
        and diagnostics["reason"] == diagnostic_contract["reason"],
        "Chromium cross-script diagnostic classification drift",
    )
    diagnostic_results = diagnostics["cases"]
    require(
        isinstance(diagnostic_results, list)
        and len(diagnostic_results) == len(diagnostic_expected),
        "Chromium diagnostic count differs from the manifest",
    )
    diagnostic_seen: set[tuple[str, str]] = set()
    diagnostic_failures = 0
    for index, raw_result in enumerate(diagnostic_results):
        require(
            isinstance(raw_result, dict),
            f"Chromium diagnostic {index} must be an object",
        )
        case_id = require_text(
            raw_result.get("case_id"),
            f"Chromium diagnostic {index}.case_id",
        )
        feature = require_text(
            raw_result.get("feature"),
            f"Chromium diagnostic {index}.feature",
        )
        identity = (case_id, feature)
        require(
            identity not in diagnostic_seen,
            f"duplicate Chromium diagnostic: {identity}",
        )
        diagnostic_seen.add(identity)
        require(
            identity in diagnostic_expected,
            f"unexpected Chromium diagnostic: {identity}",
        )
        fixture = diagnostic_expected[identity]
        label = f"Chromium diagnostic {identity}"
        require(
            raw_result.get("mode_id") == diagnostic_mode["id"]
            and raw_result.get("mode") == diagnostic_mode["label"]
            and raw_result.get("references") == fixture["references"]
            and raw_result.get("mode_references")
            == diagnostic_mode["references"],
            f"{label} identity or provenance drift",
        )
        require(
            raw_result.get("gating") is False
            and raw_result.get("classification") == "diagnostic"
            and raw_result.get("non_gating_reason")
            == diagnostic_contract["reason"],
            f"{label} classification is incomplete",
        )
        _validate_chromium_layout(
            raw_result,
            fixture=fixture,
            mode=diagnostic_mode,
            layout_contract=layout,
            label=label,
            require_pass=False,
        )
        require(
            raw_result.get("run_boundary_fallback")
            == fixture["run_boundary_fallback"],
            f"{label} fallback text drift",
        )
        fallback_comparison = raw_result.get(
            "run_boundary_fallback_pixel_comparison"
        )
        require(
            isinstance(fallback_comparison, dict)
            and is_number(fallback_comparison.get("similarity"))
            and is_number(
                raw_result.get("run_boundary_fallback_width_difference")
            ),
            f"{label} fallback evidence is incomplete",
        )
        passed = raw_result.get("passed")
        require(isinstance(passed, bool), f"{label} has no target verdict")
        outcome = raw_result.get("outcome")
        require(
            outcome
            in {
                "target-match",
                "engine-run-boundary-fallback",
                "other-mismatch",
            },
            f"{label} has an invalid outcome",
        )
        require(
            (passed and outcome == "target-match")
            or (not passed and outcome != "target-match"),
            f"{label} outcome contradicts its target verdict",
        )
        diagnostic_failures += int(not passed)
    require(
        diagnostic_seen == set(diagnostic_expected),
        "Chromium diagnostic identity set is incomplete",
    )
    require(
        diagnostics["tests"] == len(diagnostic_expected)
        and diagnostics["failures"] == diagnostic_failures,
        "Chromium diagnostic summary is stale",
    )
    require(
        report.get("competitor_incident_references")
        == chromium["competitor_incident_references"],
        "Chromium competitor provenance drift",
    )


def validate_engine_results(
    engine: str,
    report: dict[str, Any],
    manifest: dict[str, Any],
) -> None:
    validated_manifest = validate_engine_manifest(manifest)
    require(report.get("schema_version") == 2, "unsupported engine report schema")
    require(report.get("engine") == engine, "engine name mismatch")
    require(report.get("status") == "passed", f"{engine} report did not pass")
    require(
        is_integer(report.get("failures")) and report["failures"] == 0,
        f"{engine} report contains failures",
    )
    require(
        is_integer(report.get("tests")) and report["tests"] > 0,
        f"{engine} report has no tests",
    )
    if engine == "CoreText":
        validate_coretext_results(report, validated_manifest)
    elif engine == "DirectWrite":
        validate_directwrite_results(report, validated_manifest)
    elif engine == "Chromium":
        validate_chromium_results(report, validated_manifest)
    else:
        raise ContractError(f"unsupported engine: {engine}")
