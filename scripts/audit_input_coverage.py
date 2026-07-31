#!/usr/bin/env python3
"""Audit GB2312 input coverage and reviewed direct-glyph fallbacks.

This gate does not invent outlines. It may only approve a missing Simplified
source when the locked jf open 粉圓 base already contains a reviewed Taiwan
Traditional target glyph. Remaining gaps stay explicit in the JSON report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import unicodedata
from pathlib import Path

import fontTools
import uharfbuzz as hb
from fontTools.ttLib import TTFont


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FONT = ROOT / "dist" / "DelivlogRoundedS2T-Regular.ttf"
DEFAULT_BASE = ROOT / "sources" / "jf-openhuninn-2.1.ttf"
DEFAULT_REPORT = ROOT / "reports" / "input-coverage-report.json"
BUILD_LOCK_PATH = ROOT / "build.lock.json"
POLICY_PATH = ROOT / "tests" / "input_coverage_cases.tsv"
DIRECT_CHARACTER_PATH = ROOT / "tests" / "direct_character_cases.tsv"
STAGE_PHRASES_PATH = ROOT / "rules" / "ST" / "phrases.tsv"
FALLBACK_CHARACTERS_PATH = (
    ROOT / "rules" / "TWP" / "fallback-characters.tsv"
)
OVERRIDES_PATH = ROOT / "rules" / "TWP" / "overrides.tsv"
UNSUPPORTED_PATH = (
    ROOT / "rules" / "TWP" / "unsupported-final-characters.tsv"
)
PROVENANCE_PATH = ROOT / "rules" / "provenance.json"
SOURCES_LOCK_PATH = ROOT / "sources.lock.json"
LOCKED_UNIHAN = {
    "version": "17.0.0",
    "url": "https://www.unicode.org/Public/17.0.0/ucd/Unihan.zip",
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
}
UNIHAN_ZIP_PATH = ROOT / LOCKED_UNIHAN["output"]
UNIHAN_DATA_PATH = ROOT / LOCKED_UNIHAN["data_output"]
UNICODE_LICENSE_PATH = ROOT / LOCKED_UNIHAN["license_file"]
UNIHAN_BASIS = "Unihan kTraditionalVariant"
TAIWAN_EXCEPTION_BASIS = "OpenCC plus Taiwan variant"
TAIWAN_EXCEPTION_ALLOWLIST = {
    "叁": {
        "target": "參",
        "frozen_opencc_target": "叄",
        "reference": (
            "https://dict.variants.moe.edu.tw/"
            "dictView.jsp?ID=5140&la=0"
        ),
    },
    "棂": {
        "target": "櫺",
        "frozen_opencc_target": "欞",
        "reference": (
            "https://dict.revised.moe.edu.tw/"
            "dictView.jsp?ID=3722&la=0&powerMode=0"
        ),
    },
    "飚": {
        "target": "飆",
        "frozen_opencc_target": "飈",
        "reference": (
            "https://dict.revised.moe.edu.tw/"
            "dictView.jsp?ID=440&la=0&powerMode=0"
        ),
    },
}
UNIHAN_CODEPOINT = re.compile(r"U\+([0-9A-F]{4,6})")
FEATURE_PATHS = {
    "required": {"liga": False, "trad": False},
    "liga": {"liga": True, "trad": False},
    "trad": {"liga": False, "trad": True},
}
LEGAL_BLANK_INPUTS = {"\u3000"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"input coverage audit failed: {message}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact_record(path: Path) -> dict[str, object]:
    resolved = path.resolve()
    return {
        "path": resolved.relative_to(ROOT.resolve()).as_posix(),
        "sha256": sha256(resolved),
        "size": resolved.stat().st_size,
    }


def character_set_sha256(characters: set[str] | list[str]) -> str:
    payload = "".join(sorted(characters, key=ord)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def read_mapping(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not raw_line or raw_line.startswith("#"):
            continue
        fields = raw_line.split("\t")
        require(
            len(fields) == 2 and all(fields),
            f"{path}:{line_number}: expected two non-empty columns",
        )
        source, target = fields
        require(source not in entries, f"{path}:{line_number}: duplicate source")
        entries[source] = target
    return entries


def read_policies(path: Path) -> list[dict[str, str]]:
    entries = []
    seen = set()
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not raw_line or raw_line.startswith("#"):
            continue
        fields = raw_line.split("\t")
        require(
            len(fields) == 6 and all(fields),
            f"{path}:{line_number}: expected six non-empty columns",
        )
        source, target, scope, basis, reference, rationale = fields
        require(
            len(source) == len(target) == 1,
            f"{path}:{line_number}: only one-to-one mappings are allowed",
        )
        require(source not in seen, f"{path}:{line_number}: duplicate source")
        require(
            scope in {"GB2312", "extended-common"},
            f"{path}:{line_number}: invalid scope {scope!r}",
        )
        seen.add(source)
        entries.append(
            {
                "source": source,
                "target": target,
                "scope": scope,
                "basis": basis,
                "reference": reference,
                "rationale": rationale,
            }
        )
    require(bool(entries), f"{path}: no reviewed policies")
    return entries


def unihan_character(token: str, label: str) -> str:
    match = UNIHAN_CODEPOINT.fullmatch(token)
    require(match is not None, f"invalid Unihan code point in {label}: {token}")
    codepoint = int(match.group(1), 16)
    require(codepoint <= 0x10FFFF, f"out-of-range code point in {label}")
    character = chr(codepoint)
    require(
        not (0xD800 <= codepoint <= 0xDFFF),
        f"surrogate code point in {label}",
    )
    return character


def read_unihan_variants(
    path: Path,
    property_name: str,
) -> dict[str, set[str]]:
    variants: dict[str, set[str]] = {}
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not raw_line or raw_line.startswith("#"):
            continue
        fields = raw_line.split("\t")
        require(
            len(fields) == 3 and all(fields),
            f"{path}:{line_number}: malformed Unihan row",
        )
        source_token, field_property, raw_targets = fields
        if field_property != property_name:
            continue
        source = unihan_character(
            source_token,
            f"{path}:{line_number} source",
        )
        targets = variants.setdefault(source, set())
        for raw_target in raw_targets.split():
            target_token = raw_target.split("<", 1)[0]
            targets.add(
                unihan_character(
                    target_token,
                    f"{path}:{line_number} target",
                )
            )
    require(
        bool(variants),
        f"{path}: no {property_name} mappings",
    )
    return variants


def verify_policy_evidence(
    policies: list[dict[str, str]],
    *,
    unihan_variants: dict[str, set[str]],
    unsupported: dict[str, str],
    unihan_url: str,
) -> tuple[dict[str, dict[str, object]], dict[str, int]]:
    evidence: dict[str, dict[str, object]] = {}
    unihan_count = 0
    exception_sources: set[str] = set()
    for policy in policies:
        source = policy["source"]
        target = policy["target"]
        basis = policy["basis"]
        reference = policy["reference"]
        if basis == UNIHAN_BASIS:
            require(
                reference == unihan_url,
                f"{source}->{target}: Unihan policy must reference "
                "the locked archive",
            )
            targets = unihan_variants.get(source, set())
            require(
                target in targets,
                f"{source}->{target}: not present in "
                f"{LOCKED_UNIHAN['property']}",
            )
            sorted_targets = sorted(targets, key=ord)
            evidence[source] = {
                "kind": "unihan-property",
                "property": LOCKED_UNIHAN["property"],
                "source_targets": sorted_targets,
                "source_target_codepoints": [
                    f"U+{ord(character):04X}"
                    for character in sorted_targets
                ],
            }
            unihan_count += 1
            continue

        require(
            basis == TAIWAN_EXCEPTION_BASIS,
            f"{source}->{target}: unsupported evidence basis {basis!r}",
        )
        allow = TAIWAN_EXCEPTION_ALLOWLIST.get(source)
        require(
            allow is not None,
            f"{source}->{target}: Taiwan exception is not allowlisted",
        )
        require(
            target == allow["target"]
            and reference == allow["reference"]
            and unsupported.get(source)
            == allow["frozen_opencc_target"],
            f"{source}->{target}: Taiwan exception evidence is stale",
        )
        exception_sources.add(source)
        evidence[source] = {
            "kind": "reviewed-taiwan-exception",
            "frozen_opencc_target": allow["frozen_opencc_target"],
            "allowlist_reference": allow["reference"],
        }

    require(
        exception_sources == set(TAIWAN_EXCEPTION_ALLOWLIST),
        "Taiwan exception allowlist and reviewed policy rows disagree",
    )
    return evidence, {
        "unihan_policy_mappings": unihan_count,
        "taiwan_exception_mappings": len(exception_sources),
    }


def gb2312_repertoire() -> list[str]:
    characters = []
    seen = set()
    for lead in range(0xA1, 0xF8):
        for trail in range(0xA1, 0xFF):
            try:
                character = bytes((lead, trail)).decode("gb2312")
            except UnicodeDecodeError:
                continue
            if len(character) == 1 and character not in seen:
                seen.add(character)
                characters.append(character)
    return characters


def is_han(character: str) -> bool:
    codepoint = ord(character)
    return 0x4E00 <= codepoint <= 0x9FFF


def missing_non_han_category(character: str) -> str:
    name = unicodedata.name(character, "")
    if name.startswith("BOX DRAWINGS"):
        return "box-drawing"
    if (
        "FULL STOP" in name
        or name.startswith("PARENTHESIZED IDEOGRAPH")
    ):
        return "enclosed-numbering"
    return "math-or-punctuation"


def shape_glyphs(
    font: hb.Font,
    source: str,
    features: dict[str, bool],
) -> tuple[list[int], list[int], list[int], list[int]]:
    buffer = hb.Buffer()
    buffer.add_str(source)
    buffer.guess_segment_properties()
    hb.shape(font, buffer, features)
    return (
        [info.codepoint for info in buffer.glyph_infos],
        [info.cluster for info in buffer.glyph_infos],
        [position.x_advance for position in buffer.glyph_positions],
        [position.y_advance for position in buffer.glyph_positions],
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--font", type=Path, default=DEFAULT_FONT)
    parser.add_argument("--base-font", type=Path, default=DEFAULT_BASE)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help=(
            "record reviewed mappings that still need a rebuild; "
            "release gates must omit this option"
        ),
    )
    args = parser.parse_args()

    font_path = args.font.resolve()
    base_path = args.base_font.resolve()
    require(font_path.is_file(), f"missing candidate font: {font_path}")
    require(base_path.is_file(), f"missing base font: {base_path}")

    build_lock = json.loads(BUILD_LOCK_PATH.read_text(encoding="utf-8"))
    require(
        isinstance(build_lock, dict)
        and build_lock.get("schema_version") == 1,
        "build.lock.json is invalid",
    )
    runtime = {
        "python": platform.python_version(),
        "fonttools": fontTools.__version__,
        "uharfbuzz": hb.__version__,
    }
    require(
        runtime["python"] == build_lock.get("release_python"),
        "runtime Python does not match build.lock.json",
    )
    require(
        {
            "fonttools": runtime["fonttools"],
            "uharfbuzz": runtime["uharfbuzz"],
        }
        == build_lock.get("dependencies"),
        "runtime dependencies do not match build.lock.json",
    )

    sources_lock = json.loads(SOURCES_LOCK_PATH.read_text(encoding="utf-8"))
    require(isinstance(sources_lock, dict), "sources.lock must be an object")
    base_source = sources_lock.get("jf_open_huninn")
    require(
        isinstance(base_source, dict)
        and isinstance(base_source.get("output"), str)
        and isinstance(base_source.get("sha256"), str),
        "sources.lock base-font record is invalid",
    )
    require(
        base_path == (ROOT / base_source["output"]).resolve(),
        "base font path does not match sources.lock",
    )
    require(
        sha256(base_path) == base_source["sha256"],
        "base font does not match sources.lock",
    )
    require(
        sources_lock.get("unicode_unihan") == LOCKED_UNIHAN,
        "sources.lock Unicode 17.0 Unihan record is invalid",
    )
    for path, expected_hash, label in (
        (
            UNIHAN_ZIP_PATH,
            LOCKED_UNIHAN["sha256"],
            "locked Unihan ZIP",
        ),
        (
            UNIHAN_DATA_PATH,
            LOCKED_UNIHAN["data_sha256"],
            "locked Unihan data",
        ),
        (
            UNICODE_LICENSE_PATH,
            LOCKED_UNIHAN["license_sha256"],
            "Unicode license",
        ),
    ):
        require(path.is_file(), f"missing {label}: {path}")
        require(sha256(path) == expected_hash, f"{label} hash is stale")
    require(
        UNIHAN_DATA_PATH.stat().st_size == LOCKED_UNIHAN["data_size"],
        "locked Unihan data size is stale",
    )
    unihan_variants = read_unihan_variants(
        UNIHAN_DATA_PATH,
        LOCKED_UNIHAN["property"],
    )

    policies = read_policies(POLICY_PATH)
    overrides = read_mapping(OVERRIDES_PATH)
    direct_characters = read_mapping(DIRECT_CHARACTER_PATH)
    require(
        direct_characters
        == {
            policy["source"]: policy["target"]
            for policy in policies
        },
        "direct-character registry and reviewed policies disagree",
    )
    unsupported = read_mapping(UNSUPPORTED_PATH)
    policy_evidence, policy_evidence_counts = verify_policy_evidence(
        policies,
        unihan_variants=unihan_variants,
        unsupported=unsupported,
        unihan_url=LOCKED_UNIHAN["url"],
    )
    stage_phrases = read_mapping(STAGE_PHRASES_PATH)
    fallback_characters = read_mapping(FALLBACK_CHARACTERS_PATH)
    repertoire = gb2312_repertoire()
    repertoire_set = set(repertoire)
    require(
        LEGAL_BLANK_INPUTS <= repertoire_set,
        "legal blank-input policy is outside GB2312",
    )
    han_repertoire = [character for character in repertoire if is_han(character)]

    with TTFont(font_path, lazy=True) as candidate:
        candidate_cmap = dict(candidate.getBestCmap())
        candidate_glyph_order = candidate.getGlyphOrder()
        candidate_notdef = candidate_glyph_order[0]
        candidate_glyph_ids = {
            glyph_name: glyph_id
            for glyph_id, glyph_name in enumerate(candidate_glyph_order)
        }
        candidate_supported_codepoints = {
            codepoint
            for codepoint, glyph_name in candidate_cmap.items()
            if glyph_name != candidate_notdef
            and candidate.getGlyphID(glyph_name) != 0
        }
        candidate_ink_glyph_ids = {
            glyph_id
            for glyph_id, glyph_name in enumerate(candidate_glyph_order)
            if glyph_name in candidate["glyf"]
            and candidate["glyf"][glyph_name].numberOfContours != 0
        }
        candidate_glyph_count = len(candidate_glyph_order)
    with TTFont(base_path, lazy=True) as base:
        base_cmap = dict(base.getBestCmap())
        base_notdef = base.getGlyphOrder()[0]
        base_supported_codepoints = {
            codepoint
            for codepoint, glyph_name in base_cmap.items()
            if glyph_name != base_notdef and base.getGlyphID(glyph_name) != 0
        }

    font_data = font_path.read_bytes()
    candidate_face = hb.Face(font_data)
    candidate_hb_font = hb.Font(candidate_face)
    candidate_hb_font.scale = (candidate_face.upem, candidate_face.upem)

    shaping_supported: set[str] = set()
    invalid_claimed_inputs: list[dict[str, object]] = []
    for source in repertoire:
        glyphs, clusters, x_advances, y_advances = shape_glyphs(
            candidate_hb_font,
            source,
            FEATURE_PATHS["required"],
        )
        visible_glyphs = [
            glyph_id
            for glyph_id in glyphs
            if glyph_id in candidate_ink_glyph_ids
        ]
        transparent_placeholders = all(
            glyph_id in candidate_ink_glyph_ids
            or (x_advance == 0 and y_advance == 0)
            for glyph_id, x_advance, y_advance in zip(
                glyphs,
                x_advances,
                y_advances,
            )
        )
        valid = (
            bool(glyphs)
            and all(glyph_id != 0 for glyph_id in glyphs)
            and clusters == [0] * len(glyphs)
            and len(x_advances) == len(glyphs)
            and sum(x_advances) > 0
            and len(y_advances) == len(glyphs)
            and (
                source in LEGAL_BLANK_INPUTS
                or (bool(visible_glyphs) and transparent_placeholders)
            )
        )
        if valid:
            shaping_supported.add(source)
        elif ord(source) in candidate_supported_codepoints:
            invalid_claimed_inputs.append(
                {
                    "source": source,
                    "source_codepoint": f"U+{ord(source):04X}",
                    "glyphs": glyphs,
                    "clusters": clusters,
                    "x_advances": x_advances,
                    "y_advances": y_advances,
                }
            )
    require(
        not invalid_claimed_inputs,
        "candidate cmap claims inputs without a valid required-path "
        "glyph: "
        + "".join(
            entry["source"]
            for entry in invalid_claimed_inputs[:20]
        ),
    )

    reviewed = []
    shaping_cases = 0
    pending_sources = set()
    for policy in policies:
        source = policy["source"]
        target = policy["target"]
        if policy["scope"] == "GB2312":
            require(source in repertoire_set, f"{source} is not in GB2312")
        else:
            require(
                source not in repertoire_set,
                f"{source} is unexpectedly already in GB2312",
            )
        require(is_han(source), f"{source} is not a Han input")
        frozen_intermediate = unsupported.get(source, source)
        require(
            ord(source) not in base_supported_codepoints
            or any(
                ord(character) not in base_supported_codepoints
                for character in frozen_intermediate
            ),
            f"{source} and its frozen intermediate are already usable "
            "in the locked base font",
        )
        require(
            ord(target) in base_supported_codepoints,
            f"reviewed target {target} is absent from the locked base font",
        )
        require(
            overrides.get(source) == target,
            f"reviewed mapping {source}->{target} is absent from overrides",
        )
        require(
            ord(target) in candidate_supported_codepoints,
            f"candidate cmap misses reviewed target {target}",
        )
        paths = {}
        if ord(source) in candidate_supported_codepoints:
            expected_glyph = candidate_cmap[ord(target)]
            expected_glyph_id = candidate_glyph_ids[expected_glyph]
            require(
                expected_glyph_id in candidate_ink_glyph_ids,
                f"reviewed target {target} has no visible outline",
            )
            for feature_name, features in FEATURE_PATHS.items():
                glyphs, clusters, x_advances, y_advances = shape_glyphs(
                    candidate_hb_font,
                    source,
                    features,
                )
                require(
                    glyphs == [expected_glyph_id]
                    and len(x_advances) == 1
                    and x_advances[0] > 0,
                    f"{source}->{target} failed {feature_name}: {glyphs}",
                )
                require(
                    clusters == [0],
                    f"{source}->{target} has unstable {feature_name} clusters",
                )
                paths[feature_name] = {
                    "visible_glyphs": glyphs,
                    "clusters": clusters,
                    "x_advances": x_advances,
                    "y_advances": y_advances,
                }
                shaping_cases += 1
            mapping_status = "verified"
        else:
            require(
                args.plan_only,
                f"candidate cmap still misses reviewed source {source}",
            )
            pending_sources.add(source)
            mapping_status = "pending-rebuild"
        reviewed.append(
            {
                **policy,
                "source_codepoint": f"U+{ord(source):04X}",
                "target_codepoint": f"U+{ord(target):04X}",
                "frozen_opencc_target": unsupported.get(source, source),
                "mapping_evidence": policy_evidence[source],
                "status": mapping_status,
                "feature_paths": paths,
            }
        )

    expected_supported = {
        character
        for character in repertoire
        if ord(character) in base_supported_codepoints
    }
    expected_supported.update(
        source
        for source in fallback_characters
        if source in repertoire_set
    )
    expected_supported.update(
        character
        for source in stage_phrases
        for character in source
        if character in repertoire_set
    )
    expected_supported.update(
        character
        for source in overrides
        for character in source
        if character in repertoire_set
    )
    expected_supported.update(
        policy["source"]
        for policy in policies
        if policy["scope"] == "GB2312"
    )
    candidate_supported = {
        character
        for character in repertoire
        if character in shaping_supported
    }
    missing = [
        character
        for character in repertoire
        if character not in candidate_supported
    ]
    unexpected_missing = sorted(
        expected_supported
        - candidate_supported
        - pending_sources,
        key=ord,
    )
    require(
        not unexpected_missing,
        "candidate regressed required GB2312 coverage: "
        + "".join(unexpected_missing[:20]),
    )
    additional_supported = candidate_supported - expected_supported
    missing_han = [character for character in missing if is_han(character)]
    missing_non_han = [
        character for character in missing if not is_han(character)
    ]
    remaining_han = []
    for source in missing_han:
        target = unsupported.get(source, source)
        if target != source:
            reason = "frozen-target-missing-from-base"
        else:
            reason = "no-frozen-single-character-conversion"
        remaining_han.append(
            {
                "source": source,
                "source_codepoint": f"U+{ord(source):04X}",
                "frozen_target": target,
                "frozen_target_codepoints": [
                    f"U+{ord(character):04X}" for character in target
                ],
                "reason": reason,
            }
        )

    non_han_categories: dict[str, list[str]] = {}
    for character in missing_non_han:
        category = missing_non_han_category(character)
        non_han_categories.setdefault(category, []).append(character)

    projected_missing = [
        character for character in missing if character not in pending_sources
    ]
    projected_missing_han = [
        character for character in projected_missing if is_han(character)
    ]
    projected_frozen_target_missing = sum(
        unsupported.get(source, source) != source
        for source in projected_missing_han
    )
    projected_no_frozen_conversion = (
        len(projected_missing_han) - projected_frozen_target_missing
    )
    projected_remaining_han = [
        entry
        for entry in remaining_han
        if entry["source"] not in pending_sources
    ]

    report = {
        "schema_version": 2,
        "status": "planned" if pending_sources else "passed",
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            **runtime,
        },
        "font": {
            **artifact_record(font_path),
            "glyph_count": candidate_glyph_count,
        },
        "inputs": {
            "base_font": artifact_record(base_path),
            "build_lock": artifact_record(BUILD_LOCK_PATH),
            "harness": artifact_record(Path(__file__).resolve()),
            "policy": artifact_record(POLICY_PATH),
            "direct_character_registry": artifact_record(
                DIRECT_CHARACTER_PATH
            ),
            "stage_phrases": artifact_record(STAGE_PHRASES_PATH),
            "fallback_characters": artifact_record(
                FALLBACK_CHARACTERS_PATH
            ),
            "semantic_overrides": artifact_record(OVERRIDES_PATH),
            "frozen_unsupported_characters": artifact_record(
                UNSUPPORTED_PATH
            ),
            "rules_provenance": artifact_record(PROVENANCE_PATH),
            "sources_lock": artifact_record(SOURCES_LOCK_PATH),
            "unihan_zip": artifact_record(UNIHAN_ZIP_PATH),
            "unihan_data": artifact_record(UNIHAN_DATA_PATH),
            "unicode_license": artifact_record(UNICODE_LICENSE_PATH),
        },
        "unihan_evidence": {
            "version": LOCKED_UNIHAN["version"],
            "property": LOCKED_UNIHAN["property"],
            "variant_sources": len(unihan_variants),
            "variant_targets": sum(
                len(targets) for targets in unihan_variants.values()
            ),
            **policy_evidence_counts,
        },
        "gb2312": {
            "characters": len(repertoire),
            "han_characters": len(han_repertoire),
            "non_han_characters": len(repertoire) - len(han_repertoire),
        },
        "coverage_baseline": {
            "derivation": (
                "locked base cmap union frozen stage-source characters, "
                "fallback-character inputs, semantic-override source "
                "characters and reviewed direct mappings"
            ),
            "required_supported_characters": len(expected_supported),
            "required_supported_sha256": character_set_sha256(
                expected_supported
            ),
            "candidate_supported_characters": len(candidate_supported),
            "candidate_supported_sha256": character_set_sha256(
                candidate_supported
            ),
            "additional_supported_characters": len(additional_supported),
            "additional_supported_sha256": character_set_sha256(
                additional_supported
            ),
            "unexpected_missing_characters": len(unexpected_missing),
            "unexpected_missing": unexpected_missing,
            "candidate_missing_sha256": character_set_sha256(missing),
            "notdef_codepoint_mappings_count_as_supported": False,
            "support_requires_required_path_shaping": True,
        },
        "required_shaping": {
            "feature": "required rclt with liga/trad disabled",
            "checked_characters": len(repertoire),
            "checked_han_characters": len(han_repertoire),
            "checked_non_han_characters": (
                len(repertoire) - len(han_repertoire)
            ),
            "cmap_claimed_supported_characters": sum(
                ord(character) in candidate_supported_codepoints
                for character in repertoire
            ),
            "verified_supported_characters": len(
                shaping_supported
            ),
            "verified_supported_han_characters": sum(
                character in shaping_supported
                for character in han_repertoire
            ),
            "verified_supported_non_han_characters": sum(
                character in shaping_supported
                for character in repertoire
                if not is_han(character)
            ),
            "missing_or_unmapped_characters": (
                len(repertoire) - len(shaping_supported)
            ),
            "invalid_claimed_characters": len(invalid_claimed_inputs),
            "invalid_claimed_entries": invalid_claimed_inputs,
            "legal_blank_inputs": [
                {
                    "source": character,
                    "codepoint": f"U+{ord(character):04X}",
                    "reason": "GB2312 IDEOGRAPHIC SPACE",
                }
                for character in sorted(LEGAL_BLANK_INPUTS, key=ord)
            ],
            "requirements": [
                "one or more non-zero glyph IDs",
                "positive total horizontal shaping advance",
                "visible outline except allowlisted space",
                "all non-outline placeholders have zero advance",
                "all source clusters retain zero",
            ],
        },
        "candidate_coverage": {
            "supported_characters": len(repertoire) - len(missing),
            "missing_characters": len(missing),
            "coverage_percent": round(
                100 * (len(repertoire) - len(missing)) / len(repertoire),
                6,
            ),
            "supported_han_characters": (
                len(han_repertoire) - len(missing_han)
            ),
            "missing_han_characters": len(missing_han),
            "han_coverage_percent": round(
                100
                * (len(han_repertoire) - len(missing_han))
                / len(han_repertoire),
                6,
            ),
            "missing_non_han_characters": len(missing_non_han),
        },
        "reviewed_direct_mappings": {
            "count": len(reviewed),
            "verified": len(reviewed) - len(pending_sources),
            "pending_rebuild": len(pending_sources),
            "shaping_cases": shaping_cases,
            "entries": reviewed,
        },
        "projected_after_reviewed_mappings": {
            "supported_characters": (
                len(repertoire) - len(projected_missing)
            ),
            "missing_characters": len(projected_missing),
            "coverage_percent": round(
                100
                * (len(repertoire) - len(projected_missing))
                / len(repertoire),
                6,
            ),
            "supported_han_characters": (
                len(han_repertoire) - len(projected_missing_han)
            ),
            "missing_han_characters": len(projected_missing_han),
            "han_coverage_percent": round(
                100
                * (len(han_repertoire) - len(projected_missing_han))
                / len(han_repertoire),
                6,
            ),
            "missing_non_han_characters": len(missing_non_han),
            "frozen_target_missing_from_base": (
                projected_frozen_target_missing
            ),
            "no_frozen_single_character_conversion": (
                projected_no_frozen_conversion
            ),
        },
        "remaining_gaps": {
            "han": {
                "count": len(projected_missing_han),
                "after_reviewed_mappings": True,
                "frozen_target_missing_from_base": (
                    projected_frozen_target_missing
                ),
                "no_frozen_single_character_conversion": (
                    projected_no_frozen_conversion
                ),
                "entries": projected_remaining_han,
            },
            "non_han": {
                "count": len(missing_non_han),
                "categories": {
                    category: {
                        "count": len(characters),
                        "characters": characters,
                        "codepoints": [
                            f"U+{ord(character):04X}"
                            for character in characters
                        ],
                    }
                    for category, characters in sorted(
                        non_han_categories.items()
                    )
                },
            },
            "policy": [
                (
                    "Missing frozen targets require new outlines in the "
                    "upstream rounded style; unrelated semantic variants are "
                    "not substituted."
                ),
                (
                    "Inputs with no frozen one-character conversion remain "
                    "unmapped until a word-level policy or a matching licensed "
                    "glyph is reviewed."
                ),
                (
                    "Missing symbols and box drawing characters cannot safely "
                    "borrow unrelated Han or punctuation glyphs."
                ),
            ],
        },
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"INPUT COVERAGE {report['status'].upper()} "
        f"reviewed={len(reviewed)} "
        f"pending={len(pending_sources)} "
        f"shaping={shaping_cases} "
        f"missing_han={len(missing_han)} "
        f"projected_missing_han={len(projected_missing_han)} "
        f"missing_non_han={len(missing_non_han)}"
    )


if __name__ == "__main__":
    main()
