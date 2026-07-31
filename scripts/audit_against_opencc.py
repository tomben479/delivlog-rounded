#!/usr/bin/env python3
"""Audit the release font against a source-verified pinned OpenCC build."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

import fontTools
import uharfbuzz
from fontTools.ttLib import TTFont

from build_fonts import partition_semantic_overrides
from audit_stage_overlaps import (
    PRODUCTION_POLICY_INPUTS,
    derive_repository_audit,
    effective_semantic_entries,
)
from test_fonts import Shaper, normalize_actual, read_tsv


ROOT = Path(__file__).resolve().parent.parent
PROFILE = "TWP"
FONT_FILENAME = "DelivlogRoundedS2T-Regular.ttf"
CONFIG_FILENAME = "s2twp.json"
SEPARATORS = ("", "", "", " ", "，", "、", "和", "的")
GENERATED_DICTIONARIES = {"STPhrases_GeneratedFromRegionalPhrases.txt"}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"OpenCC audit gate failed: {message}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def artifact(path: Path, logical_path: str) -> dict[str, object]:
    require(path.is_file(), f"missing artifact: {path}")
    return {
        "path": logical_path,
        "sha256": sha256(path),
        "size": path.stat().st_size,
    }


def command_output(
    command: tuple[str, ...],
    *,
    environment: dict[str, str] | None = None,
) -> str:
    completed = subprocess.run(
        command,
        text=True,
        capture_output=True,
        check=True,
        env=environment,
    )
    return (completed.stdout + completed.stderr).strip()


def runtime_environment(library_dir: Path | None) -> dict[str, str]:
    environment = os.environ.copy()
    if library_dir:
        for variable in ("DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH"):
            existing = environment.get(variable)
            environment[variable] = (
                f"{library_dir}{os.pathsep}{existing}"
                if existing
                else str(library_dir)
            )
    return environment


def chunks(values: list[str], size: int = 5000) -> Iterable[list[str]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def convert_many(
    values: list[str],
    *,
    opencc_bin: Path,
    config: Path,
    environment: dict[str, str],
) -> list[str]:
    results: list[str] = []
    for batch in chunks(values):
        completed = subprocess.run(
            (str(opencc_bin), "-c", str(config)),
            input="\n".join(batch) + "\n",
            text=True,
            capture_output=True,
            check=True,
            env=environment,
        )
        converted = completed.stdout.splitlines()
        require(
            len(converted) == len(batch),
            f"OpenCC returned {len(converted)} lines for "
            f"{len(batch)} inputs",
        )
        results.extend(converted)
    return results


def referenced_runtime_files(value: object) -> set[str]:
    filenames: set[str] = set()
    if isinstance(value, dict):
        for key, nested in value.items():
            if key == "file" and isinstance(nested, str):
                filenames.add(nested)
            else:
                filenames.update(referenced_runtime_files(nested))
    elif isinstance(value, list):
        for nested in value:
            filenames.update(referenced_runtime_files(nested))
    return filenames


def verify_source_provenance(
    *,
    source_dir: Path,
    build_dir: Path,
    config_dir: Path,
    opencc_bin: Path,
    library_dir: Path | None,
    sources_lock: dict[str, object],
    provenance: dict[str, object],
) -> tuple[dict[str, object], dict[str, str]]:
    opencc_lock = sources_lock["opencc"]
    expected_commit = opencc_lock["commit"]
    require(
        provenance["opencc_commit"] == expected_commit,
        "rules/provenance.json and sources.lock.json disagree on OpenCC commit",
    )

    actual_commit = command_output(
        ("git", "-C", str(source_dir), "rev-parse", "HEAD")
    )
    require(
        actual_commit == expected_commit,
        f"OpenCC source is {actual_commit}, expected {expected_commit}",
    )
    source_status = command_output(
        (
            "git",
            "-C",
            str(source_dir),
            "status",
            "--porcelain",
            "--untracked-files=no",
        )
    )
    require(not source_status, "pinned OpenCC source has tracked modifications")
    source_describe = command_output(
        (
            "git",
            "-C",
            str(source_dir),
            "describe",
            "--tags",
            "--long",
            "--always",
        )
    )
    describe_match = re.fullmatch(
        r"(?:v|ver\.)(\d+\.\d+\.\d+)-(\d+)-g([0-9a-f]+)",
        source_describe,
    )
    require(
        describe_match is not None,
        f"could not parse pinned OpenCC git description: {source_describe}",
    )
    source_version = (
        f"{describe_match.group(1)}.dev{describe_match.group(2)}"
        f"+g{describe_match.group(3)}"
    )

    source_hashes: dict[str, dict[str, object]] = {}
    for filename, expected_hash in sorted(
        provenance["source_sha256"].items()
    ):
        if filename in GENERATED_DICTIONARIES:
            path = build_dir / "data" / filename
            logical_path = f"build/data/{filename}"
        else:
            path = source_dir / "data" / "dictionary" / filename
            logical_path = f"data/dictionary/{filename}"
        record = artifact(path, logical_path)
        require(
            record["sha256"] == expected_hash,
            f"{filename} does not match rules/provenance.json",
        )
        source_hashes[filename] = record

    environment = runtime_environment(library_dir)
    version_output = command_output(
        (str(opencc_bin), "--version"),
        environment=environment,
    )
    match = re.search(r"Version:\s*(\S+)", version_output)
    require(match is not None, "could not parse OpenCC version")
    actual_version = match.group(1)
    require(
        actual_version == source_version,
        f"OpenCC CLI version is {actual_version}, "
        f"but the pinned source describes itself as {source_version}",
    )
    locked_version_match = re.fullmatch(
        r"(\d+\.\d+\.\d+)\.dev(\d+)\+g([0-9a-f]+)",
        opencc_lock["version"],
    )
    require(
        locked_version_match is not None,
        f"invalid locked OpenCC version: {opencc_lock['version']}",
    )
    require(
        locked_version_match.group(1) == describe_match.group(1)
        and locked_version_match.group(2) == describe_match.group(2)
        and expected_commit.startswith(locked_version_match.group(3)),
        "locked OpenCC version does not identify the pinned source commit",
    )

    runtime_config = config_dir / CONFIG_FILENAME
    source_config = source_dir / "data" / "config" / CONFIG_FILENAME
    runtime_config_record = artifact(
        runtime_config,
        f"share/opencc/{CONFIG_FILENAME}",
    )
    source_config_record = artifact(
        source_config,
        f"data/config/{CONFIG_FILENAME}",
    )
    require(
        runtime_config_record["sha256"] == source_config_record["sha256"],
        "runtime s2twp.json differs from the pinned source config",
    )

    config_data = json.loads(runtime_config.read_text(encoding="utf-8"))
    runtime_data: dict[str, dict[str, object]] = {}
    for filename in sorted(referenced_runtime_files(config_data)):
        path = (config_dir / filename).resolve()
        require(
            path.is_relative_to(config_dir.resolve()),
            f"runtime config escapes config directory: {filename}",
        )
        runtime_data[filename] = artifact(
            path,
            f"share/opencc/{filename}",
        )
    runtime_source_names = {
        Path(filename).with_suffix(".txt").name
        for filename in runtime_data
    }
    require(
        set(source_hashes) == runtime_source_names,
        "rules/provenance.json must pin every source dictionary used by "
        f"{CONFIG_FILENAME}",
    )

    runtime_libraries: dict[str, dict[str, object]] = {}
    if library_dir:
        candidates = sorted(
            path
            for path in library_dir.glob("libopencc*")
            if path.is_file()
        )
        seen_real_paths: set[Path] = set()
        for candidate in candidates:
            real_path = candidate.resolve()
            if real_path in seen_real_paths:
                continue
            seen_real_paths.add(real_path)
            runtime_libraries[real_path.name] = artifact(
                real_path,
                f"lib/{real_path.name}",
            )
    require(
        runtime_libraries,
        "no libopencc runtime artifact found in --library-dir",
    )

    opencc_record = {
        "repository": opencc_lock["repository"],
        "expected_commit": expected_commit,
        "actual_commit": actual_commit,
        "source_worktree_clean": True,
        "source_describe": source_describe,
        "locked_version": opencc_lock["version"],
        "version": actual_version,
        "executable": artifact(opencc_bin, "bin/opencc"),
        "runtime_libraries": runtime_libraries,
        "config": runtime_config_record,
        "source_config": source_config_record,
        "runtime_data": runtime_data,
        "source_dictionaries": source_hashes,
    }
    return opencc_record, environment


def shape_matches(
    *,
    font_shaper: Shaper,
    base_shaper: Shaper,
    base_cmap: dict[int, str],
    output_cmap: dict[int, str],
    char_rules: dict[str, str],
    source: str,
    expected: str,
) -> tuple[bool, list[str], list[str], list[int]]:
    require(
        all(ord(character) in output_cmap for character in source),
        f"release font cmap is missing a source glyph in {source!r}",
    )
    require(
        all(ord(character) in base_cmap for character in expected),
        f"base font cmap is missing an expected glyph in {expected!r}",
    )
    shaped = font_shaper.shape_infos(source)
    actual_glyphs = normalize_actual(
        [name for name, _ in shaped],
        char_rules=char_rules,
        base_cmap=base_cmap,
    )
    expected_glyphs = base_shaper.shape(expected)
    clusters = [cluster for _, cluster in shaped]
    clusters_preserved = (
        set(clusters) == set(range(len(source)))
        and clusters == sorted(clusters)
    )
    return (
        actual_glyphs == expected_glyphs and clusters_preserved,
        expected_glyphs,
        actual_glyphs,
        clusters,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--opencc-bin", type=Path, required=True)
    parser.add_argument("--config-dir", type=Path, required=True)
    parser.add_argument("--library-dir", type=Path, required=True)
    parser.add_argument("--opencc-source-dir", type=Path, required=True)
    parser.add_argument("--opencc-build-dir", type=Path, required=True)
    parser.add_argument("--cases", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=20260728)
    args = parser.parse_args()
    require(args.cases > 0, "--cases must be positive")

    sources_lock_path = ROOT / "sources.lock.json"
    provenance_path = ROOT / "rules" / "provenance.json"
    build_lock_path = ROOT / "build.lock.json"
    sources_lock = json.loads(sources_lock_path.read_text(encoding="utf-8"))
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    build_lock = json.loads(build_lock_path.read_text(encoding="utf-8"))
    actual_dependencies = {
        "fonttools": fontTools.__version__,
        "uharfbuzz": uharfbuzz.__version__,
    }
    require(
        actual_dependencies == build_lock["dependencies"],
        "audit Python dependencies do not match build.lock.json",
    )

    opencc_record, environment = verify_source_provenance(
        source_dir=args.opencc_source_dir.resolve(),
        build_dir=args.opencc_build_dir.resolve(),
        config_dir=args.config_dir.resolve(),
        opencc_bin=args.opencc_bin.resolve(),
        library_dir=args.library_dir.resolve(),
        sources_lock=sources_lock,
        provenance=provenance,
    )

    font_path = ROOT / "dist" / FONT_FILENAME
    font_record = artifact(font_path, f"dist/{FONT_FILENAME}")
    locked_fonts = build_lock["fonts"]
    require(
        set(locked_fonts) == {FONT_FILENAME},
        "build.lock.json must contain exactly the single public font",
    )
    locked_font = locked_fonts[FONT_FILENAME]
    font_tt = TTFont(font_path, lazy=True)
    glyph_count = len(font_tt.getGlyphOrder())
    font_tt.close()
    font_record["glyph_count"] = glyph_count
    require(
        {
            "sha256": font_record["sha256"],
            "size": font_record["size"],
            "glyph_count": font_record["glyph_count"],
        }
        == locked_font,
        f"{FONT_FILENAME} does not match build.lock.json",
    )

    base_path = ROOT / "sources" / "jf-openhuninn-2.1.ttf"
    base_source_lock = sources_lock["jf_open_huninn"]
    require(
        base_path.relative_to(ROOT).as_posix() == base_source_lock["output"],
        "audit base-font path does not match sources.lock.json",
    )
    base_font_record = artifact(
        base_path,
        base_source_lock["output"],
    )
    require(
        base_font_record["sha256"] == base_source_lock["sha256"],
        "base font does not match sources.lock.json",
    )
    base_ttfont = TTFont(base_path, lazy=True)
    base_cmap = dict(base_ttfont.getBestCmap())
    base_ttfont.close()
    base_shaper = Shaper(base_path)
    font_shaper = Shaper(font_path)
    output_cmap = font_shaper.ttfont.getBestCmap()
    fallback_path = (
        ROOT / "rules" / PROFILE / "fallback-characters.tsv"
    )
    fallback_entries = read_tsv(fallback_path)
    char_rules = dict(fallback_entries)
    override_path = ROOT / "rules" / PROFILE / "overrides.tsv"
    manual_override_entries = read_tsv(override_path)
    overlap_audit = derive_repository_audit()
    stage_overlap_bridges = list(overlap_audit.bridge_entries)
    override_entries = effective_semantic_entries(overlap_audit)
    require(
        override_entries[: len(manual_override_entries)]
        == manual_override_entries,
        "effective semantic policy precedence drift",
    )
    stage_entries = read_tsv(ROOT / "rules" / "ST" / "phrases.tsv")
    stage_character_rules = dict(
        read_tsv(ROOT / "rules" / "ST" / "characters.tsv")
    )
    unsupported_stage_character_rules = dict(
        read_tsv(
            ROOT / "rules" / "ST" / "unsupported-characters.tsv"
        )
    )
    direct_character_entries, _ = partition_semantic_overrides(
        override_entries,
        stage_phrase_entries=stage_entries,
        stage_character_rules=stage_character_rules,
        unsupported_stage_character_rules=(
            unsupported_stage_character_rules
        ),
        base_cmap=base_cmap,
    )
    char_rules.update(dict(direct_character_entries))
    override_sources = [source for source, _ in override_entries]
    regression_path = (
        ROOT / "rules" / PROFILE / "regression-phrases.tsv"
    )
    regression_entries = read_tsv(regression_path)
    phrase_sources = [
        source
        for source, _ in regression_entries
    ]

    randomizer = random.Random(args.seed)
    sources: list[str] = []
    seen_sources: set[str] = set()
    candidate_cases = 0
    duplicate_candidates = 0
    excluded_semantic_overrides = 0
    max_candidates = max(args.cases * 100, args.cases + 1000)
    while len(sources) < args.cases:
        require(
            candidate_cases < max_candidates,
            "could not generate enough distinct non-override contexts",
        )
        pieces = [
            randomizer.choice(phrase_sources)
            for _ in range(randomizer.randint(1, 4))
        ]
        sentence = pieces[0]
        for piece in pieces[1:]:
            sentence += randomizer.choice(SEPARATORS) + piece
        candidate_cases += 1
        if any(override in sentence for override in override_sources):
            excluded_semantic_overrides += 1
            continue
        if sentence in seen_sources:
            duplicate_candidates += 1
            continue
        seen_sources.add(sentence)
        sources.append(sentence)

    expected_values = convert_many(
        sources,
        opencc_bin=args.opencc_bin.resolve(),
        config=args.config_dir.resolve() / CONFIG_FILENAME,
        environment=environment,
    )
    failures = []
    for source, expected in zip(sources, expected_values):
        passed, expected_glyphs, actual_glyphs, clusters = shape_matches(
            font_shaper=font_shaper,
            base_shaper=base_shaper,
            base_cmap=base_cmap,
            output_cmap=output_cmap,
            char_rules=char_rules,
            source=source,
            expected=expected,
        )
        if not passed:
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
    require(
        not failures,
        "contextual OpenCC mismatches: "
        + json.dumps(failures[:3], ensure_ascii=False),
    )

    opencc_override_outputs = convert_many(
        override_sources,
        opencc_bin=args.opencc_bin.resolve(),
        config=args.config_dir.resolve() / CONFIG_FILENAME,
        environment=environment,
    )
    override_failures = []
    opencc_aligned = 0
    intentional_divergences = 0
    for (source, local_expected), opencc_expected in zip(
        override_entries,
        opencc_override_outputs,
    ):
        if local_expected == opencc_expected:
            opencc_aligned += 1
        else:
            intentional_divergences += 1
        passed, expected_glyphs, actual_glyphs, clusters = shape_matches(
            font_shaper=font_shaper,
            base_shaper=base_shaper,
            base_cmap=base_cmap,
            output_cmap=output_cmap,
            char_rules=char_rules,
            source=source,
            expected=local_expected,
        )
        if not passed:
            override_failures.append(
                {
                    "source": source,
                    "local_expected": local_expected,
                    "opencc_expected": opencc_expected,
                    "expected_glyphs": expected_glyphs,
                    "actual_glyphs": actual_glyphs,
                    "clusters": clusters,
                }
            )
    require(
        not override_failures,
        "semantic override mismatches: "
        + json.dumps(override_failures[:3], ensure_ascii=False),
    )

    font_shaper.close()
    base_shaper.close()
    harness_path = Path(__file__).resolve()
    report = {
        "schema_version": 3,
        "status": "passed",
        "profile": PROFILE,
        "seed": args.seed,
        "platform": {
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
                harness_path,
                "scripts/audit_against_opencc.py",
            ),
            "font": font_record,
            "base_font": base_font_record,
            "fallback_characters": {
                **artifact(
                    fallback_path,
                    f"rules/{PROFILE}/fallback-characters.tsv",
                ),
                "rules": len(fallback_entries),
            },
            "regression_phrases": {
                **artifact(
                    regression_path,
                    f"rules/{PROFILE}/regression-phrases.tsv",
                ),
                "rules": len(regression_entries),
            },
            "semantic_overrides": {
                **artifact(
                    override_path,
                    f"rules/{PROFILE}/overrides.tsv",
                ),
                "rules": len(manual_override_entries),
            },
            "production_policy_inputs": {
                relative_path: artifact(
                    ROOT / relative_path,
                    relative_path,
                )
                for relative_path in PRODUCTION_POLICY_INPUTS
            },
            "harness_dependencies": {
                "build_fonts": artifact(
                    ROOT / "scripts" / "build_fonts.py",
                    "scripts/build_fonts.py",
                ),
                "conversion_pipeline": artifact(
                    ROOT / "scripts" / "conversion_pipeline.py",
                    "scripts/conversion_pipeline.py",
                ),
                "test_fonts": artifact(
                    ROOT / "scripts" / "test_fonts.py",
                    "scripts/test_fonts.py",
                )
            },
        },
        "opencc": opencc_record,
        "results": {
            PROFILE: {
                "target_checked_cases": args.cases,
                "candidate_cases": candidate_cases,
                "checked_cases": len(sources),
                "unique_checked_inputs": len(set(sources)),
                "duplicate_candidates": duplicate_candidates,
                "excluded_semantic_override_candidates": (
                    excluded_semantic_overrides
                ),
                "skipped_missing_glyphs": 0,
                "failures": 0,
            }
        },
        "semantic_overrides": {
            "tested_rules": len(override_entries),
            "manual_rules": len(manual_override_entries),
            "stage_overlap_bridge_rules": len(stage_overlap_bridges),
            "font_matches_local_policy": len(override_entries),
            "opencc_baseline_aligned": opencc_aligned,
            "intentional_opencc_divergences": intentional_divergences,
            "failures": 0,
        },
    }
    output = ROOT / "reports" / "opencc-context-audit.json"
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )
    print(
        f"{PROFILE}: PASS ({len(sources)} source-verified OpenCC contexts; "
        f"{len(override_entries)} semantic overrides separately checked)"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
