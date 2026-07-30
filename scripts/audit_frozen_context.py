#!/usr/bin/env python3
"""Fuzz contextual shaping against the frozen staged rule reference."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
from pathlib import Path

import fontTools
import uharfbuzz
from fontTools.ttLib import TTFont

from build_fonts import (
    StagedReferenceConverter,
    convert_with_longest_match,
    effective_phrase_entries,
)
from test_fonts import Shaper, normalize_actual, read_tsv


ROOT = Path(__file__).resolve().parent.parent
SEPARATORS = ("", "", "", " ", "，", "、", "和", "的")
FONT_FILES = {
    "TWP": "DelivlogRoundedS2T-Regular.ttf",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"frozen context audit failed: {message}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact(path: Path, relative_path: str) -> dict[str, object]:
    require(path.is_file(), f"missing input: {relative_path}")
    return {
        "path": relative_path,
        "sha256": sha256_file(path),
        "size": path.stat().st_size,
    }


def reference_data(code: str, base_cmap: dict[int, str]):
    stage_entries = read_tsv(ROOT / "rules" / "ST" / "phrases.tsv")
    stage_characters = dict(
        read_tsv(ROOT / "rules" / "ST" / "characters.tsv")
    )
    override_path = ROOT / "rules" / code / "overrides.tsv"
    overrides = read_tsv(override_path) if override_path.exists() else []
    semantic_stage_entries = [
        (
            source,
            convert_with_longest_match(
                source,
                stage_entries,
                stage_characters,
            ),
        )
        for source, _ in overrides
    ]
    effective_stage = effective_phrase_entries(
        stage_entries,
        semantic_stage_entries,
    )
    regional_entries = read_tsv(
        ROOT / "rules" / code / "regional-phrases.tsv"
    )
    regional_overrides = [
        (intermediate, target)
        for (_, target), (_, intermediate) in zip(
            overrides,
            semantic_stage_entries,
        )
    ]
    effective_regional = effective_phrase_entries(
        regional_entries,
        regional_overrides,
    )
    regional_characters = dict(
        read_tsv(ROOT / "rules" / code / "regional-characters.tsv")
    )
    regression_entries = read_tsv(
        ROOT / "rules" / code / "regression-phrases.tsv"
    )
    unsupported_stage_sources = {
        source
        for source, _ in read_tsv(
            ROOT / "rules" / "ST" / "unsupported-phrases.tsv"
        )
    }
    direct_final = [
        (source, target)
        for source, target in regression_entries
        if source in unsupported_stage_sources
    ]
    fallback_characters = dict(
        read_tsv(ROOT / "rules" / code / "fallback-characters.tsv")
    )
    direct_final_characters = {
        source: target
        for source, target in fallback_characters.items()
        if (
            len(stage_characters.get(source, source)) != 1
            or ord(stage_characters.get(source, source)) not in base_cmap
        )
    }
    return {
        "stage_entries": effective_stage,
        "stage_characters": stage_characters,
        "regional_entries": effective_regional,
        "regional_characters": regional_characters,
        "direct_final": direct_final,
        "direct_final_characters": direct_final_characters,
        "regression_entries": regression_entries,
        "overrides": overrides,
        "fallback_characters": fallback_characters,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=20260729)
    args = parser.parse_args()
    require(args.cases > 0, "--cases must be positive")

    sources_lock_path = ROOT / "sources.lock.json"
    provenance_path = ROOT / "rules" / "provenance.json"
    build_lock_path = ROOT / "build.lock.json"
    sources_lock = json.loads(sources_lock_path.read_text(encoding="utf-8"))
    build_lock = json.loads(build_lock_path.read_text(encoding="utf-8"))
    actual_dependencies = {
        "fonttools": fontTools.__version__,
        "uharfbuzz": uharfbuzz.__version__,
    }
    require(
        actual_dependencies == build_lock["dependencies"],
        "audit Python dependencies do not match build.lock.json",
    )

    base_path = ROOT / "sources" / "jf-openhuninn-2.1.ttf"
    base_source_lock = sources_lock["jf_open_huninn"]
    base_font_record = artifact(base_path, base_source_lock["output"])
    require(
        base_font_record["sha256"] == base_source_lock["sha256"],
        "base font does not match sources.lock.json",
    )
    base_font = TTFont(base_path, lazy=True)
    base_cmap = dict(base_font.getBestCmap())
    base_font.close()
    base_shaper = Shaper(base_path)

    results = {}
    for offset, code in enumerate(FONT_FILES):
        data = reference_data(code, base_cmap)
        randomizer = random.Random(args.seed + offset)
        phrase_sources = [
            source for source, _ in data["regression_entries"]
        ] + [source for source, _ in data["overrides"]]
        sources = []
        for _ in range(args.cases):
            pieces = [
                randomizer.choice(phrase_sources)
                for _ in range(randomizer.randint(1, 4))
            ]
            sentence = pieces[0]
            for piece in pieces[1:]:
                sentence += randomizer.choice(SEPARATORS) + piece
            sources.append(sentence)

        font_path = ROOT / "dist" / FONT_FILES[code]
        font_record = artifact(
            font_path,
            f"dist/{FONT_FILES[code]}",
        )
        locked_fonts = build_lock["fonts"]
        require(
            set(locked_fonts) == {FONT_FILES[code]},
            "build.lock.json must contain exactly the single public font",
        )
        font_shaper = Shaper(font_path)
        glyph_count = len(font_shaper.ttfont.getGlyphOrder())
        font_record["glyph_count"] = glyph_count
        require(
            {
                "sha256": font_record["sha256"],
                "size": font_record["size"],
                "glyph_count": glyph_count,
            }
            == locked_fonts[FONT_FILES[code]],
            f"{FONT_FILES[code]} does not match build.lock.json",
        )
        output_cmap = font_shaper.ttfont.getBestCmap()
        fallback_characters = data["fallback_characters"]
        reference = StagedReferenceConverter(
            stage_phrase_entries=data["stage_entries"],
            stage_character_rules=data["stage_characters"],
            regional_phrase_entries=data["regional_entries"],
            regional_character_rules=data["regional_characters"],
            direct_final_entries=data["direct_final"],
            direct_final_character_rules=data["direct_final_characters"],
        )
        checked = 0
        skipped = 0
        failures = []
        for source in sources:
            expected = reference.convert(source)
            if not all(ord(character) in output_cmap for character in source):
                skipped += 1
                continue
            if not all(ord(character) in base_cmap for character in expected):
                skipped += 1
                continue
            shaped = font_shaper.shape_infos(source)
            actual_glyphs = normalize_actual(
                [name for name, _ in shaped],
                char_rules=fallback_characters,
                base_cmap=base_cmap,
            )
            expected_glyphs = base_shaper.shape(expected)
            clusters = [cluster for _, cluster in shaped]
            clusters_preserved = (
                set(clusters) == set(range(len(source)))
                and clusters == sorted(clusters)
            )
            checked += 1
            if actual_glyphs != expected_glyphs or not clusters_preserved:
                failures.append(
                    {
                        "source": source,
                        "expected": expected,
                        "expected_glyphs": expected_glyphs,
                        "actual_glyphs": actual_glyphs,
                        "clusters": clusters,
                    }
                )
                if len(failures) >= 20:
                    break

        font_shaper.close()
        if failures:
            raise AssertionError(
                f"{code}: frozen contextual mismatches: "
                + json.dumps(failures[:3], ensure_ascii=False)
            )
        require(
            checked == args.cases and skipped == 0,
            f"{code}: expected {args.cases} checked cases with no skips; "
            f"checked={checked}, skipped={skipped}",
        )
        results[code] = {
            "generated_cases": args.cases,
            "checked_cases": checked,
            "skipped_missing_glyphs": skipped,
            "semantic_override_rules": len(data["overrides"]),
            "failures": 0,
        }
        print(f"{code}: PASS ({checked} frozen contextual cases)")

    base_shaper.close()
    code = next(iter(FONT_FILES))
    rule_paths = {
        "stage_characters": ROOT / "rules" / "ST" / "characters.tsv",
        "stage_phrases": ROOT / "rules" / "ST" / "phrases.tsv",
        "stage_unsupported_phrases": (
            ROOT / "rules" / "ST" / "unsupported-phrases.tsv"
        ),
        "regional_characters": (
            ROOT / "rules" / code / "regional-characters.tsv"
        ),
        "regional_phrases": (
            ROOT / "rules" / code / "regional-phrases.tsv"
        ),
        "regression_phrases": (
            ROOT / "rules" / code / "regression-phrases.tsv"
        ),
        "semantic_overrides": ROOT / "rules" / code / "overrides.tsv",
        "fallback_characters": (
            ROOT / "rules" / code / "fallback-characters.tsv"
        ),
    }
    rule_records = {
        label: artifact(path, path.relative_to(ROOT).as_posix())
        for label, path in rule_paths.items()
    }
    report = {
        "schema_version": 2,
        "status": "passed",
        "seed": args.seed,
        "opencc_commit": sources_lock["opencc"]["commit"],
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "fonttools": fontTools.__version__,
            "uharfbuzz": uharfbuzz.__version__,
        },
        "inputs": {
            "sources_lock": artifact(
                sources_lock_path,
                "sources.lock.json",
            ),
            "rules_provenance": artifact(
                provenance_path,
                "rules/provenance.json",
            ),
            "build_lock": artifact(
                build_lock_path,
                "build.lock.json",
            ),
            "harness": artifact(
                Path(__file__).resolve(),
                "scripts/audit_frozen_context.py",
            ),
            "harness_dependencies": {
                "build_fonts": artifact(
                    ROOT / "scripts" / "build_fonts.py",
                    "scripts/build_fonts.py",
                ),
                "test_fonts": artifact(
                    ROOT / "scripts" / "test_fonts.py",
                    "scripts/test_fonts.py",
                ),
            },
            "font": font_record,
            "base_font": base_font_record,
            "rules": rule_records,
        },
        "results": results,
    }
    output = ROOT / "reports" / "frozen-context-audit.json"
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
