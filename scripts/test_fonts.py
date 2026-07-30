#!/usr/bin/env python3
"""Validate font structure, metadata, shaping and frozen OpenCC regressions."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import uharfbuzz as hb
from fontTools.ttLib import TTFont

from build_fonts import (
    convert_staged_reference,
    convert_with_longest_match,
    effective_phrase_entries,
)


ROOT = Path(__file__).resolve().parent.parent
BASE_FONT_PATH = ROOT / "sources" / "jf-openhuninn-2.1.ttf"
BUILD_LOCK_PATH = ROOT / "build.lock.json"
PROJECT = json.loads((ROOT / "project.json").read_text(encoding="utf-8"))

RELEASE_PROFILES = {
    "release": {
        "rules_code": "TWP",
        "file": "DelivlogRoundedS2T-Regular.ttf",
        "family_zh": "伴旅圓體",
        "family_zh_cn": "伴旅圆体",
        "family_en": "Delivlog Rounded",
        "postscript": "DelivlogRoundedS2T-Regular",
        "samples": {
            "太后的头发很干燥": "太后的頭髮很乾燥",
            "皇后站在后面": "皇后站在後面",
            "理发师发现头发干了": "理髮師發現頭髮幹了",
            "倒霉 恒生 虱目鱼 苎麻": "倒霉 恒生 虱目魚 苧麻",
            "傅里叶 方便面 基里巴斯": "傅立葉 泡麵 吉里巴斯",
            "软件和视频": "軟體和影片",
            "鼠标内存硬盘": "滑鼠記憶體硬碟",
            "物理内存和移动硬盘": "實體記憶體和行動硬碟",
            "窗口杯盏 仅作参考": "窗口杯盞 僅作參考",
            "全国不分区代表": "全國不分區代表",
            "程序修宪": "程序修憲",
            "这是行政程序": "這是行政程序",
            "磁盘分区": "磁碟分割區",
            "浏览器扩展": "瀏覽器擴充功能",
            "死机": "當機",
        },
    },
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_tsv(path: Path) -> list[tuple[str, str]]:
    return [
        tuple(line.split("\t", 1))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line
    ]


def read_semantic_cases(
    path: Path,
) -> list[tuple[str, str, str, str, str]]:
    cases = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        columns = line.split("\t")
        if len(columns) != 5:
            raise AssertionError(
                f"{path}:{line_number}: expected 5 tab-separated columns"
            )
        variant, source, target, category, rationale = columns
        if not all(columns):
            raise AssertionError(
                f"{path}:{line_number}: semantic case has an empty column"
            )
        cases.append((variant, source, target, category, rationale))
    return cases


class Shaper:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        self.face = hb.Face(self.data)
        self.font = hb.Font(self.face)
        self.ttfont = TTFont(path, lazy=True)
        self.glyph_order = self.ttfont.getGlyphOrder()

    def shape_infos(
        self,
        text: str,
        features: dict[str, bool] | None = None,
    ) -> list[tuple[str, int]]:
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        hb.shape(
            self.font,
            buffer,
            features if features is not None else {"liga": True},
        )
        return [
            (self.glyph_order[item.codepoint], item.cluster)
            for item in buffer.glyph_infos
        ]

    def shape(
        self,
        text: str,
        features: dict[str, bool] | None = None,
    ) -> list[str]:
        return [name for name, _ in self.shape_infos(text, features)]

    def close(self) -> None:
        self.ttfont.close()


def normalize_actual(
    glyph_names: list[str],
    *,
    char_rules: dict[str, str],
    base_cmap: dict[int, str],
) -> list[str]:
    normalized: list[str] = []
    for glyph_name in glyph_names:
        if glyph_name == "s2t_boundary":
            continue
        if glyph_name.startswith("s2t_in_"):
            source = chr(int(glyph_name.rsplit("_", 1)[1], 16))
            visual_target = char_rules.get(source, source)
            normalized.append(base_cmap[ord(visual_target)])
        else:
            normalized.append(glyph_name)
    return normalized


def assert_shaping(
    font_shaper: Shaper,
    base_shaper: Shaper,
    source: str,
    expected: str,
    *,
    char_rules: dict[str, str],
    base_cmap: dict[int, str],
    context: str,
    features: dict[str, bool] | None = None,
) -> None:
    raw_infos = font_shaper.shape_infos(source, features)
    actual_glyphs = normalize_actual(
        [name for name, _ in raw_infos],
        char_rules=char_rules,
        base_cmap=base_cmap,
    )
    expected_glyphs = base_shaper.shape(expected)
    if actual_glyphs != expected_glyphs:
        raise AssertionError(
            f"{context}: {source!r} expected {expected!r}\n"
            f"expected glyphs={expected_glyphs}\nactual glyphs={actual_glyphs}"
        )
    leaked = [
        name
        for name in actual_glyphs
        if name.startswith(("s2t_stage1_", "s2t_region_", "s2t_final_"))
    ]
    if leaked:
        raise AssertionError(
            f"{context}: temporary glyphs leaked for {source!r}: {leaked}"
        )
    clusters = [cluster for _, cluster in raw_infos]
    expected_clusters = set(range(len(source)))
    if set(clusters) != expected_clusters:
        raise AssertionError(
            f"{context}: {source!r} lost source clusters; "
            f"expected {sorted(expected_clusters)}, got {clusters}"
        )
    if clusters != sorted(clusters):
        raise AssertionError(
            f"{context}: {source!r} produced non-monotonic clusters {clusters}"
        )


def validate_metadata(path: Path, expected: dict[str, object]) -> dict[str, object]:
    font = TTFont(path)
    glyph_order = font.getGlyphOrder()
    if len(glyph_order) != len(set(glyph_order)):
        raise AssertionError(f"{path.name}: duplicate glyph names")
    if font["maxp"].numGlyphs >= 65535:
        raise AssertionError(f"{path.name}: TrueType glyph limit exceeded")
    if 65535 - font["maxp"].numGlyphs < 30000:
        raise AssertionError(f"{path.name}: insufficient glyph growth headroom")
    if font["OS/2"].usMaxContext != 12:
        raise AssertionError(f"{path.name}: usMaxContext is not 12")
    if font["OS/2"].fsType != 0:
        raise AssertionError(f"{path.name}: embedding restrictions enabled")
    if font["OS/2"].achVendID != "    ":
        raise AssertionError(
            f"{path.name}: derivative vendor ID is "
            f"{font['OS/2'].achVendID!r}, expected a blank optional tag"
        )
    if abs(
        font["head"].fontRevision - PROJECT["font_revision"]
    ) > 1 / 65536:
        raise AssertionError(
            f"{path.name}: fontRevision {font['head'].fontRevision} "
            f"!= {PROJECT['font_revision']}"
        )
    expected_version = (
        f"Version {PROJECT['version']};{PROJECT['version_date']}"
    )
    version_names = {
        record.toUnicode()
        for record in font["name"].names
        if record.nameID == 5
    }
    if version_names != {expected_version}:
        raise AssertionError(
            f"{path.name}: version names are {sorted(version_names)}"
        )
    if not font["OS/2"].ulCodePageRange1 & (1 << 18):
        raise AssertionError(f"{path.name}: missing Simplified Chinese code page")
    if not font["OS/2"].ulCodePageRange1 & (1 << 20):
        raise AssertionError(f"{path.name}: missing Traditional Chinese code page")
    if "DSIG" in font:
        raise AssertionError(f"{path.name}: stale DSIG table retained")
    if any(record.platformID == 1 for record in font["name"].names):
        raise AssertionError(f"{path.name}: legacy Macintosh name records remain")
    smart_dropout = b"\xb8\x01\xff\x85\xb0\x04\x8d"
    if (
        "prep" not in font
        or smart_dropout not in font["prep"].program.getBytecode()
    ):
        raise AssertionError(f"{path.name}: smart dropout control is missing")
    if font["hmtx"].metrics["s2t_boundary"] != (0, 0):
        raise AssertionError(f"{path.name}: boundary glyph is not zero-width")
    if font["glyf"]["s2t_boundary"].numberOfContours != 0:
        raise AssertionError(f"{path.name}: boundary glyph is not empty")
    cmap = font.getBestCmap()
    if font["hmtx"].metrics[cmap[0x0020]][0] != font["hmtx"].metrics[
        cmap[0x00A0]
    ][0]:
        raise AssertionError(f"{path.name}: space and NBSP widths differ")
    for codepoint in (
        0x0060,
        0x00A8,
        0x00AF,
        0x00B4,
        0x00B8,
        0x02BB,
        0x02BC,
        0x02BE,
        0x02BF,
        0x02C6,
        0x02C8,
        0x02CC,
        0x02D8,
        0x02D9,
        0x02DA,
        0x02DB,
        0x02DC,
        0x02DD,
    ):
        if font["hmtx"].metrics[cmap[codepoint]][0] <= 0:
            raise AssertionError(
                f"{path.name}: spacing accent U+{codepoint:04X} has no width"
            )
    positive_widths = [
        advance
        for advance, _ in font["hmtx"].metrics.values()
        if advance > 0
    ]
    expected_average = round(sum(positive_widths) / len(positive_widths))
    if font["OS/2"].xAvgCharWidth != expected_average:
        raise AssertionError(
            f"{path.name}: xAvgCharWidth is "
            f"{font['OS/2'].xAvgCharWidth}, expected {expected_average}"
        )

    names = font["name"]
    checks = {
        "family_zh": names.getName(1, 3, 1, 0x0404).toUnicode(),
        "family_zh_cn": names.getName(1, 3, 1, 0x0804).toUnicode(),
        "family_en": names.getName(1, 3, 1, 0x0409).toUnicode(),
        "postscript": names.getName(6, 3, 1, 0x0409).toUnicode(),
    }
    for key, actual in checks.items():
        if actual != expected[key]:
            raise AssertionError(
                f"{path.name}: {key} expected {expected[key]!r}, got {actual!r}"
            )
    for record in names.names:
        if record.nameID not in (1, 3, 4, 6, 16):
            continue
        value = record.toUnicode()
        for reserved_name in (
            "open huninn",
            "huninn",
            "Varela",
            "Varela Round",
        ):
            if reserved_name.casefold() in value.casefold():
                raise AssertionError(
                    f"{path.name}: Reserved Font Name {reserved_name!r} "
                    f"remains in primary name ID {record.nameID}: {value!r}"
                )
    copyright_text = names.getName(0, 3, 1, 0x0409).toUnicode()
    for required in (
        "open huninn",
        "Delivlog contributors",
        "[Delivlog Rounded / 伴旅圓體 / 伴旅圆体]",
        "Copyright (c) 2011-2016 The Varela Round Project Authors",
        (
            "Reserved Font Names 'Delivlog Rounded', '伴旅圓體', "
            "and '伴旅圆体'"
        ),
    ):
        if required not in copyright_text:
            raise AssertionError(f"{path.name}: copyright missing {required!r}")
    if "Copyright (x)" in copyright_text:
        raise AssertionError(
            f"{path.name}: inherited Varela copyright typo was not normalized"
        )
    manufacturers = {
        record.toUnicode()
        for record in names.names
        if record.nameID == 8
    }
    if manufacturers != {"Delivlog contributors"}:
        raise AssertionError(
            f"{path.name}: manufacturer records are "
            f"{sorted(manufacturers)!r}"
        )
    if any(record.nameID == 11 for record in names.names):
        raise AssertionError(
            f"{path.name}: inherited vendor URL remains in derivative metadata"
        )
    license_text = names.getName(13, 3, 1, 0x0409)
    if license_text is None or "SIL Open Font License" not in license_text.toUnicode():
        raise AssertionError(f"{path.name}: OFL metadata is missing")
    if "meta" not in font:
        raise AssertionError(f"{path.name}: OpenType meta table is missing")
    expected_language_metadata = {
        "dlng": "zh-Hant-TW",
        "slng": "zh-Hans-CN, zh-Hant-TW, en, ja",
    }
    for tag, expected_value in expected_language_metadata.items():
        actual_value = font["meta"].data.get(tag)
        if actual_value != expected_value:
            raise AssertionError(
                f"{path.name}: meta {tag} expected {expected_value!r}, "
                f"got {actual_value!r}"
            )

    gsub = font["GSUB"].table

    def effective_lookup_types(indices: list[int]) -> list[int]:
        lookup_types = []
        for index in indices:
            lookup = gsub.LookupList.Lookup[index]
            lookup_type = lookup.LookupType
            if lookup_type == 7:
                lookup_type = lookup.SubTable[0].ExtensionLookupType
            lookup_types.append(lookup_type)
        return lookup_types

    liga_records = [
        record
        for record in gsub.FeatureList.FeatureRecord
        if record.FeatureTag == "liga"
    ]
    if not liga_records:
        raise AssertionError(f"{path.name}: liga compatibility feature is missing")
    for record in liga_records:
        original_ligature_index = record.Feature.LookupListIndex.index(24)
        pipeline = record.Feature.LookupListIndex[:original_ligature_index]
        if effective_lookup_types(pipeline) != [5, 5, 1, 5, 1, 1]:
            raise AssertionError(
                f"{path.name}: liga S2T pipeline is "
                f"{effective_lookup_types(pipeline)}, "
                "expected [5, 5, 1, 5, 1, 1]"
            )

    trad_records = [
        record
        for record in gsub.FeatureList.FeatureRecord
        if record.FeatureTag == "trad"
    ]
    if len(trad_records) != 1:
        raise AssertionError(
            f"{path.name}: expected exactly one trad feature, "
            f"found {len(trad_records)}"
        )
    if effective_lookup_types(
        trad_records[0].Feature.LookupListIndex
    ) != [5, 5, 1, 5, 1, 1]:
        raise AssertionError(f"{path.name}: trad feature has the wrong pipeline")

    scripts = {
        record.ScriptTag: record.Script
        for record in gsub.ScriptList.ScriptRecord
    }
    if "hani" not in scripts:
        raise AssertionError(f"{path.name}: hani script system is missing")
    han_languages = {
        record.LangSysTag
        for record in scripts["hani"].LangSysRecord
    }
    if not {"ZHS ", "ZHT "}.issubset(han_languages):
        raise AssertionError(
            f"{path.name}: hani language systems are {sorted(han_languages)}"
        )

    report = {
        "glyph_count": font["maxp"].numGlyphs,
        "cmap_count": len(font.getBestCmap()),
        "tables": list(font.keys()),
    }
    font.close()
    return report


def validate_variant(
    profile_name: str,
    expected: dict[str, object],
    *,
    font_dir: Path,
    base_shaper: Shaper,
    base_cmap: dict[int, str],
    quick: bool,
) -> dict[str, object]:
    rules_code = str(expected["rules_code"])
    path = font_dir / str(expected["file"])
    metadata = validate_metadata(path, expected)
    shaper = Shaper(path)
    char_rules = dict(
        read_tsv(ROOT / "rules" / rules_code / "fallback-characters.tsv")
    )

    checked = 0
    cluster_checked = 0

    def assert_all_feature_paths(
        source: str,
        target: str,
        *,
        context: str,
    ) -> None:
        nonlocal checked, cluster_checked
        for feature_name, features in (
            ("liga", {"liga": True, "trad": False}),
            ("trad", {"liga": False, "trad": True}),
        ):
            assert_shaping(
                shaper,
                base_shaper,
                source,
                target,
                char_rules=char_rules,
                base_cmap=base_cmap,
                context=f"{context} {feature_name}",
                features=features,
            )
            checked += 1
            cluster_checked += 1

    for source, target in expected["samples"].items():
        assert_all_feature_paths(
            source,
            target,
            context=f"{profile_name} curated",
        )

    semantic_cases = [
        (source, target, category, rationale)
        for (
            variant,
            source,
            target,
            category,
            rationale,
        ) in read_semantic_cases(ROOT / "tests" / "semantic_cases.tsv")
        if variant == rules_code
    ]
    for source, target, category, rationale in semantic_cases:
        assert_all_feature_paths(
            source,
            target,
            context=f"{profile_name} semantic {category}: {rationale}",
        )

    if not quick:
        override_entries = read_tsv(
            ROOT / "rules" / rules_code / "overrides.tsv"
        ) if (
            ROOT / "rules" / rules_code / "overrides.tsv"
        ).exists() else []
        override_sources = [source for source, _ in override_entries]
        stage_entries = read_tsv(ROOT / "rules" / "ST" / "phrases.tsv")
        stage_character_rules = dict(
            read_tsv(ROOT / "rules" / "ST" / "characters.tsv")
        )
        semantic_stage_entries = [
            (
                source,
                convert_with_longest_match(
                    source,
                    stage_entries,
                    stage_character_rules,
                ),
            )
            for source, _ in override_entries
        ]
        effective_stage_entries = effective_phrase_entries(
            stage_entries,
            semantic_stage_entries,
        )
        regional_entries = read_tsv(
            ROOT / "rules" / rules_code / "regional-phrases.tsv"
        )
        regional_override_entries = [
            (intermediate, target)
            for (_, target), (_, intermediate) in zip(
                override_entries,
                semantic_stage_entries,
            )
        ]
        effective_regional_entries = effective_phrase_entries(
            regional_entries,
            regional_override_entries,
        )
        regional_character_rules = dict(
            read_tsv(
                ROOT / "rules" / rules_code / "regional-characters.tsv"
            )
        )
        regression_entries = read_tsv(
            ROOT / "rules" / rules_code / "regression-phrases.tsv"
        )
        unsupported_stage_sources = {
            source
            for source, _ in read_tsv(
                ROOT / "rules" / "ST" / "unsupported-phrases.tsv"
            )
        }
        direct_final_entries = [
            (source, target)
            for source, target in regression_entries
            if source in unsupported_stage_sources
        ]
        direct_final_character_rules = {
            source: target
            for source, target in char_rules.items()
            if (
                len(stage_character_rules.get(source, source)) != 1
                or ord(stage_character_rules.get(source, source))
                not in base_cmap
            )
        }

        def reference(source: str) -> str:
            return convert_staged_reference(
                source,
                stage_phrase_entries=effective_stage_entries,
                stage_character_rules=stage_character_rules,
                regional_phrase_entries=effective_regional_entries,
                regional_character_rules=regional_character_rules,
                direct_final_entries=direct_final_entries,
                direct_final_character_rules=direct_final_character_rules,
            )

        regression_sources = set()
        for source, official_target in regression_entries:
            regression_sources.add(source)
            expected_target = (
                reference(source)
                if any(override in source for override in override_sources)
                else official_target
            )
            assert_all_feature_paths(
                source,
                expected_target,
                context=f"{profile_name} effective phrase regression",
            )
        for source, target in override_entries:
            if source in regression_sources:
                continue
            assert_all_feature_paths(
                source,
                reference(source),
                context=f"{profile_name} semantic override",
            )
        for source, target in read_tsv(
            ROOT / "rules" / rules_code / "fallback-characters.tsv"
        ):
            assert_all_feature_paths(
                source,
                target,
                context=f"{profile_name} character rule",
            )

    shaper.close()
    return {
        "font": path.name,
        "font_sha256": sha256_file(path),
        "family_zh_tw": expected["family_zh"],
        "family_zh_cn": expected["family_zh_cn"],
        "family_en": expected["family_en"],
        "rule_profile": rules_code,
        **metadata,
        "shaping_cases": checked,
        "cluster_cases": cluster_checked,
        "semantic_cases": len(semantic_cases) * 2,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--font-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()

    base_font = TTFont(BASE_FONT_PATH, lazy=True)
    base_cmap = dict(base_font.getBestCmap())
    base_font.close()
    base_shaper = Shaper(BASE_FONT_PATH)

    results = {}
    for profile_name, expected in RELEASE_PROFILES.items():
        results[profile_name] = validate_variant(
            profile_name,
            expected,
            font_dir=args.font_dir,
            base_shaper=base_shaper,
            base_cmap=base_cmap,
            quick=args.quick,
        )
        print(
            f"{profile_name}: PASS "
            f"({results[profile_name]['shaping_cases']} shaping cases)"
        )
    base_shaper.close()

    report = {
        "schema_version": 1,
        "status": "passed",
        "quick": args.quick,
        "build_lock_sha256": sha256_file(BUILD_LOCK_PATH),
        "results": results,
    }
    report_path = ROOT / "reports" / "test-report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
