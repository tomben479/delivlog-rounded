#!/usr/bin/env python3
"""Freeze staged OpenCC rules for the font build.

Normal builds consume the committed TSV files and do not require OpenCC.
Maintainers run this script only when intentionally updating the pinned data.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from collections.abc import Iterable
from pathlib import Path

from fontTools.ttLib import TTFont


ROOT = Path(__file__).resolve().parent.parent


def parse_dictionary(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        source, targets = line.split("\t", 1)
        entries.setdefault(source, targets.split(" ", 1)[0])
    return entries


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def chunks(values: list[str], size: int = 5000) -> Iterable[list[str]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def convert_many(
    values: list[str],
    *,
    opencc_bin: Path,
    config: Path,
    library_dir: Path | None,
) -> list[str]:
    results: list[str] = []
    environment = os.environ.copy()
    if library_dir:
        for variable in ("DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH"):
            existing = environment.get(variable)
            environment[variable] = (
                f"{library_dir}{os.pathsep}{existing}"
                if existing
                else str(library_dir)
            )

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
        if len(converted) != len(batch):
            raise RuntimeError(
                f"OpenCC returned {len(converted)} lines for {len(batch)} inputs"
            )
        results.extend(converted)
    return results


def write_tsv(path: Path, entries: Iterable[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for source, target in entries:
            stream.write(f"{source}\t{target}\n")


def supported_character_rules(
    sources: list[str],
    outputs: list[str],
    base_cmap: dict[int, str],
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    rules = []
    unsupported = []
    for source, target in zip(sources, outputs):
        if len(source) != 1:
            raise ValueError(f"expected one character, got {source!r}")
        if len(target) == 1 and ord(target) in base_cmap:
            if source != target:
                rules.append((source, target))
        elif source != target or ord(source) not in base_cmap:
            unsupported.append((source, target))
    rules.sort(key=lambda item: ord(item[0]))
    unsupported.sort(key=lambda item: ord(item[0]))
    return rules, unsupported


def supported_phrase_rules(
    sources: list[str],
    outputs: list[str],
    *,
    source_character_targets: dict[str, str],
    base_cmap: dict[int, str],
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    rules = []
    unsupported = []
    for source, target in zip(sources, outputs):
        source_supported = all(
            ord(character) in base_cmap
            or (
                character in source_character_targets
                and ord(source_character_targets[character]) in base_cmap
            )
            for character in source
        )
        target_supported = all(ord(character) in base_cmap for character in target)
        if source_supported and target_supported:
            rules.append((source, target))
        else:
            unsupported.append((source, target))
    rules.sort(key=lambda item: (-len(item[0]), item[0]))
    unsupported.sort(key=lambda item: (-len(item[0]), item[0]))
    return rules, unsupported


def filter_regional_rules(
    entries: dict[str, str],
    base_cmap: dict[int, str],
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    supported = []
    unsupported = []
    for source, target in entries.items():
        target_list = supported if (
            all(ord(character) in base_cmap for character in source)
            and all(ord(character) in base_cmap for character in target)
        ) else unsupported
        target_list.append((source, target))
    supported.sort(key=lambda item: (-len(item[0]), item[0]))
    unsupported.sort(key=lambda item: (-len(item[0]), item[0]))
    return supported, unsupported


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--opencc-bin", type=Path, required=True)
    parser.add_argument("--config-dir", type=Path, required=True)
    parser.add_argument("--dictionary-dir", type=Path, required=True)
    parser.add_argument("--generated-phrases", type=Path, required=True)
    parser.add_argument("--base-font", type=Path, required=True)
    parser.add_argument("--library-dir", type=Path)
    args = parser.parse_args()

    dictionary_paths = {
        "CJK_Compatibility_Ideographs.txt": (
            args.dictionary_dir / "CJK_Compatibility_Ideographs.txt"
        ),
        "STCharacters.txt": args.dictionary_dir / "STCharacters.txt",
        "STPhrases.txt": args.dictionary_dir / "STPhrases.txt",
        "TWPhrases.txt": args.dictionary_dir / "TWPhrases.txt",
        "TWVariants.txt": args.dictionary_dir / "TWVariants.txt",
        "TWVariantsPhrases.txt": args.dictionary_dir / "TWVariantsPhrases.txt",
        "STPhrases_GeneratedFromRegionalPhrases.txt": args.generated_phrases,
    }
    st_characters = parse_dictionary(dictionary_paths["STCharacters.txt"])
    st_phrases = parse_dictionary(dictionary_paths["STPhrases.txt"])
    generated_phrases = parse_dictionary(
        dictionary_paths["STPhrases_GeneratedFromRegionalPhrases.txt"]
    )
    tw_variants = parse_dictionary(dictionary_paths["TWVariants.txt"])
    tw_variant_phrases = parse_dictionary(
        dictionary_paths["TWVariantsPhrases.txt"]
    )
    twp_phrases = parse_dictionary(dictionary_paths["TWPhrases.txt"])

    base_font = TTFont(args.base_font, lazy=True)
    base_cmap = dict(base_font.getBestCmap())
    base_font.close()

    common_phrase_sources = sorted(
        {
            source
            for source in (*st_phrases, *generated_phrases)
            if len(source) > 1
        },
        key=lambda item: (-len(item), item),
    )
    regional_traditional_keys = list(tw_variant_phrases) + list(twp_phrases)
    regional_preimages = convert_many(
        regional_traditional_keys,
        opencc_bin=args.opencc_bin,
        config=args.config_dir / "t2s.json",
        library_dir=args.library_dir,
    )
    tw_preimages = set(regional_preimages[: len(tw_variant_phrases)])
    twp_preimages = set(regional_preimages[len(tw_variant_phrases) :])
    regression_sources = {
        "TW": sorted(
            set(common_phrase_sources) | tw_preimages,
            key=lambda item: (-len(item), item),
        ),
        "TWP": sorted(
            set(common_phrase_sources) | tw_preimages | twp_preimages,
            key=lambda item: (-len(item), item),
        ),
    }

    all_phrase_characters = {
        character
        for phrases in regression_sources.values()
        for phrase in phrases
        for character in phrase
    }
    character_sources = sorted(
        {
            *(chr(codepoint) for codepoint in base_cmap),
            *st_characters,
            *all_phrase_characters,
        },
        key=ord,
    )

    # Stage 1: Simplified Chinese to OpenCC Traditional.
    stage_character_outputs = convert_many(
        character_sources,
        opencc_bin=args.opencc_bin,
        config=args.config_dir / "s2t.json",
        library_dir=args.library_dir,
    )
    stage_phrase_outputs = convert_many(
        common_phrase_sources,
        opencc_bin=args.opencc_bin,
        config=args.config_dir / "s2t.json",
        library_dir=args.library_dir,
    )
    stage_character_rules, stage_unsupported_characters = (
        supported_character_rules(
            character_sources, stage_character_outputs, base_cmap
        )
    )
    stage_character_targets = dict(
        zip(character_sources, stage_character_outputs)
    )
    stage_phrase_rules, stage_unsupported_phrases = supported_phrase_rules(
        common_phrase_sources,
        stage_phrase_outputs,
        source_character_targets=stage_character_targets,
        base_cmap=base_cmap,
    )
    write_tsv(ROOT / "rules" / "ST" / "characters.tsv", stage_character_rules)
    write_tsv(ROOT / "rules" / "ST" / "phrases.tsv", stage_phrase_rules)
    write_tsv(
        ROOT / "rules" / "ST" / "unsupported-characters.tsv",
        stage_unsupported_characters,
    )
    write_tsv(
        ROOT / "rules" / "ST" / "unsupported-phrases.tsv",
        stage_unsupported_phrases,
    )

    # Stage 2: Taiwan glyph variants and, for TWP, Taiwan vocabulary.
    regional_characters, unsupported_regional_characters = filter_regional_rules(
        tw_variants, base_cmap
    )
    regional_phrase_maps = {
        "TW": dict(tw_variant_phrases),
        "TWP": {**tw_variant_phrases, **twp_phrases},
    }

    summaries = []
    for code, config_name in (("TW", "s2tw.json"), ("TWP", "s2twp.json")):
        final_character_outputs = convert_many(
            character_sources,
            opencc_bin=args.opencc_bin,
            config=args.config_dir / config_name,
            library_dir=args.library_dir,
        )
        fallback_rules, unsupported_final_characters = supported_character_rules(
            character_sources, final_character_outputs, base_cmap
        )
        final_phrase_outputs = convert_many(
            regression_sources[code],
            opencc_bin=args.opencc_bin,
            config=args.config_dir / config_name,
            library_dir=args.library_dir,
        )
        regression_rules, unsupported_final_phrases = supported_phrase_rules(
            regression_sources[code],
            final_phrase_outputs,
            source_character_targets=dict(
                zip(character_sources, final_character_outputs)
            ),
            base_cmap=base_cmap,
        )
        regional_phrases, unsupported_regional_phrases = filter_regional_rules(
            regional_phrase_maps[code], base_cmap
        )

        output_dir = ROOT / "rules" / code
        write_tsv(output_dir / "fallback-characters.tsv", fallback_rules)
        write_tsv(output_dir / "regional-characters.tsv", regional_characters)
        write_tsv(output_dir / "regional-phrases.tsv", regional_phrases)
        write_tsv(output_dir / "regression-phrases.tsv", regression_rules)
        write_tsv(
            output_dir / "unsupported-final-characters.tsv",
            unsupported_final_characters,
        )
        write_tsv(
            output_dir / "unsupported-final-phrases.tsv",
            unsupported_final_phrases,
        )
        write_tsv(
            output_dir / "unsupported-regional-characters.tsv",
            unsupported_regional_characters,
        )
        write_tsv(
            output_dir / "unsupported-regional-phrases.tsv",
            unsupported_regional_phrases,
        )
        summaries.append(
            {
                "variant": code,
                "config": config_name,
                "fallback_character_rules": len(fallback_rules),
                "stage1_phrase_rules": len(stage_phrase_rules),
                "regional_character_rules": len(regional_characters),
                "regional_phrase_rules": len(regional_phrases),
                "regression_phrases": len(regression_rules),
                "unsupported_final_characters": len(
                    unsupported_final_characters
                ),
                "unsupported_final_phrases": len(unsupported_final_phrases),
                "max_stage1_phrase_length": max(
                    map(lambda item: len(item[0]), stage_phrase_rules),
                    default=1,
                ),
                "max_regional_phrase_length": max(
                    map(lambda item: len(item[0]), regional_phrases),
                    default=1,
                ),
            }
        )

    provenance = {
        "opencc_commit": json.loads(
            (ROOT / "sources.lock.json").read_text(encoding="utf-8")
        )["opencc"]["commit"],
        "source_sha256": {
            name: file_sha256(path) for name, path in dictionary_paths.items()
        },
        "config_sha256": {
            name: file_sha256(args.config_dir / name)
            for name in ("s2t.json", "s2tw.json", "s2twp.json")
        },
        "stage1": {
            "character_rules": len(stage_character_rules),
            "phrase_rules": len(stage_phrase_rules),
            "unsupported_characters": len(stage_unsupported_characters),
            "unsupported_phrases": len(stage_unsupported_phrases),
        },
        "summaries": summaries,
    }
    (ROOT / "rules" / "provenance.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(provenance, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
