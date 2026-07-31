#!/usr/bin/env python3
"""Build Delivlog Rounded S2T fonts from jf open huninn and frozen OpenCC rules.

OpenCC's s2tw/s2twp pipelines are not a flat replacement table. They first
segment Simplified Chinese phrases, convert them to generic Traditional
Chinese, and only then apply Taiwan variants and vocabulary. The GSUB program
built here preserves those stage-one phrase boundaries with temporary glyphs,
so stage-two rules cannot accidentally match across an OpenCC segment.
"""

from __future__ import annotations

import argparse
import calendar
import copy
import difflib
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from fontTools.otlLib.builder import (
    ChainContextSubstBuilder,
    ChainContextualRule,
    MultipleSubstBuilder,
    SingleSubstBuilder,
    buildLookup,
    buildMultipleSubstSubtable,
    buildSingleSubstSubtable,
)
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib.tables.ttProgram import Program

from conversion_pipeline import (
    convert_with_longest_match,
    effective_phrase_entries,
)
from audit_stage_overlaps import (
    PRODUCTION_POLICY_INPUTS,
    derive_repository_audit,
    effective_semantic_entries,
)


ROOT = Path(__file__).resolve().parent.parent
PROJECT = json.loads((ROOT / "project.json").read_text(encoding="utf-8"))
VERSION = PROJECT["version"]
FONT_REVISION = PROJECT["font_revision"]
VERSION_DATE = PROJECT["version_date"]
RELEASE_YEAR, RELEASE_MONTH, RELEASE_DAY = map(
    int,
    PROJECT["release_date"].split("-"),
)
MODIFIED_MAC_EPOCH = calendar.timegm(
    (RELEASE_YEAR, RELEASE_MONTH, RELEASE_DAY, 0, 0, 0)
) + 2082844800
MAX_GLYPHS = 65535
MULTIPLE_SUBTABLE_SIZE = 3000
SINGLE_SUBTABLE_SIZE = 3000
CONTEXT_RULE_CHUNK_SIZE = 500
DIRECT_CHARACTER_CASES = ROOT / "tests" / "direct_character_cases.tsv"
BUILD_RULE_INPUTS = (
    "rules/ST/characters.tsv",
    "rules/ST/phrases.tsv",
    "rules/ST/unsupported-characters.tsv",
    "rules/ST/unsupported-phrases.tsv",
    "rules/TWP/fallback-characters.tsv",
    "rules/TWP/regional-characters.tsv",
    "rules/TWP/regional-phrases.tsv",
    "rules/TWP/regression-phrases.tsv",
    "rules/TWP/overrides.tsv",
)


def artifact_record(path: Path) -> dict[str, object]:
    resolved = path.resolve()
    return {
        "path": resolved.relative_to(ROOT.resolve()).as_posix(),
        "sha256": hashlib.sha256(resolved.read_bytes()).hexdigest(),
        "size": resolved.stat().st_size,
    }


@dataclass(frozen=True)
class Variant:
    code: str
    output: str
    family_zh: str
    family_zh_cn: str
    family_en: str
    postscript_name: str
    description_zh: str
    description_zh_cn: str
    description_en: str


VARIANTS = (
    Variant(
        code="TWP",
        output="DelivlogRoundedS2T-Regular.ttf",
        family_zh="伴旅圓體",
        family_zh_cn="伴旅圆体",
        family_en="Delivlog Rounded",
        postscript_name="DelivlogRoundedS2T-Regular",
        description_zh=(
            "伴旅圓體簡轉繁版；將簡體字幕轉為台灣正體字形與台灣常用詞。"
        ),
        description_zh_cn=(
            "伴旅圆体简转繁版；将简体字幕转换为台湾正体字形与台湾常用词。"
        ),
        description_en=(
            "Delivlog Rounded, a Taiwan-localized Simplified-to-Traditional "
            "rounded sans-serif font for subtitles."
        ),
    ),
)


def read_tsv(path: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 2 or not all(fields):
            raise RuntimeError(
                f"{path.relative_to(ROOT)}:{line_number}: "
                "expected exactly two non-empty TSV columns"
            )
        entries.append((fields[0], fields[1]))
    return entries


def set_cmap(font: TTFont, codepoint: int, glyph_name: str) -> None:
    updated = False
    for table in font["cmap"].tables:
        if not table.isUnicode():
            continue
        if codepoint <= 0xFFFF or table.format in (12, 13):
            table.cmap[codepoint] = glyph_name
            updated = True
    if not updated:
        raise RuntimeError(f"no Unicode cmap can encode U+{codepoint:04X}")


def normalize_upstream_glyph_names(font: TTFont) -> int:
    """Rename inherited POJ glyphs that contain invalid hyphens.

    The change is name-only: glyph order, outlines, metrics, cmap and all
    OpenType references remain identical. It removes an inherited FontBakery
    failure without redesigning the upstream font.
    """
    glyph_order = list(font.getGlyphOrder())
    mapping = {
        name: name.replace("-poj", "_poj")
        for name in glyph_order
        if "-poj" in name
    }
    if not mapping:
        return 0
    if len(set(mapping.values())) != len(mapping):
        raise RuntimeError("normalized upstream glyph names collide")
    existing = set(glyph_order) - set(mapping)
    collisions = existing & set(mapping.values())
    if collisions:
        raise RuntimeError(
            f"normalized upstream glyph names already exist: "
            f"{sorted(collisions)}"
        )

    def renamed(value):
        if isinstance(value, str):
            return mapping.get(value, value)
        if isinstance(value, tuple):
            return tuple(renamed(item) for item in value)
        return value

    font["glyf"].glyphs = {
        mapping.get(name, name): glyph
        for name, glyph in font["glyf"].glyphs.items()
    }
    for glyph in font["glyf"].glyphs.values():
        if glyph.isComposite():
            for component in glyph.components:
                component.glyphName = mapping.get(
                    component.glyphName,
                    component.glyphName,
                )
    for tag in ("hmtx", "vmtx"):
        if tag in font:
            font[tag].metrics = {
                mapping.get(name, name): metric
                for name, metric in font[tag].metrics.items()
            }
    for subtable in font["cmap"].tables:
        subtable.cmap = {
            codepoint: mapping.get(name, name)
            for codepoint, name in subtable.cmap.items()
        }

    visited: set[int] = set()

    def rename_ot_references(value):
        if isinstance(value, (str, bytes, int, float, bool, type(None))):
            return renamed(value)
        identifier = id(value)
        if identifier in visited:
            return value
        visited.add(identifier)
        if isinstance(value, list):
            for index, item in enumerate(value):
                value[index] = rename_ot_references(item)
            return value
        if isinstance(value, tuple):
            return tuple(rename_ot_references(item) for item in value)
        if isinstance(value, dict):
            items = [
                (
                    renamed(key),
                    rename_ot_references(item),
                )
                for key, item in value.items()
            ]
            value.clear()
            value.update(items)
            return value
        if hasattr(value, "__dict__"):
            for attribute, item in vars(value).items():
                if attribute.startswith("_"):
                    continue
                replacement = rename_ot_references(item)
                if replacement is not item:
                    setattr(value, attribute, replacement)
        return value

    for tag in ("BASE", "GDEF", "GPOS", "GSUB"):
        if tag in font:
            rename_ot_references(font[tag].table)

    if "post" in font:
        post = font["post"]
        if hasattr(post, "extraNames"):
            post.extraNames = [
                mapping.get(name, name) for name in post.extraNames
            ]
        if hasattr(post, "glyphOrder"):
            post.glyphOrder = [
                mapping.get(name, name) for name in post.glyphOrder
            ]
        if hasattr(post, "mapping"):
            post.mapping = {
                mapping.get(name, name): mapping.get(target, target)
                for name, target in post.mapping.items()
            }

    normalized_order = [
        mapping.get(name, name) for name in glyph_order
    ]
    invalid = [
        name
        for name in normalized_order
        if (
            name != ".notdef"
            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name) is None
        )
    ]
    if invalid:
        raise RuntimeError(
            f"invalid glyph names remain after normalization: {invalid[:10]}"
        )
    font.setGlyphOrder(normalized_order)
    return len(mapping)


def duplicate_glyph(
    font: TTFont,
    *,
    source_name: str,
    new_name: str,
    glyph_order: list[str],
    x_offset: int = 0,
    advance_width: int | None = None,
) -> None:
    component = GlyphComponent()
    component.glyphName = source_name
    component.x = x_offset
    component.y = 0
    component.flags = 0
    glyph = Glyph()
    glyph.numberOfContours = -1
    glyph.components = [component]
    font["glyf"][new_name] = glyph
    source_advance, source_lsb = font["hmtx"].metrics[source_name]
    font["hmtx"].metrics[new_name] = (
        advance_width if advance_width is not None else source_advance,
        source_lsb + x_offset,
    )
    if "vmtx" in font:
        font["vmtx"].metrics[new_name] = font["vmtx"].metrics[source_name]
    glyph_order.append(new_name)


def add_spacing_accent_glyphs(
    font: TTFont,
    glyph_order: list[str],
) -> int:
    """Give spacing accent codepoints real advances without altering marks.

    The upstream font maps spacing accents to zero-width component glyphs.
    Those glyphs are also used inside composed letters, so changing their
    metrics in place would be unsafe. Dedicated cmap glyphs preserve the
    original components and make standalone accents render correctly.
    """
    codepoints = (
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
    )
    spacing_advance = 500
    cmap = font.getBestCmap()
    added = 0
    for codepoint in codepoints:
        source_name = cmap.get(codepoint)
        if source_name is None:
            continue
        source_glyph = font["glyf"][source_name]
        source_glyph.recalcBounds(font["glyf"])
        width = source_glyph.xMax - source_glyph.xMin
        x_offset = (spacing_advance - width) // 2 - source_glyph.xMin
        new_name = f"spacing_{codepoint:06X}"
        duplicate_glyph(
            font,
            source_name=source_name,
            new_name=new_name,
            glyph_order=glyph_order,
            x_offset=x_offset,
            advance_width=spacing_advance,
        )
        set_cmap(font, codepoint, new_name)
        added += 1
    return added


def add_empty_glyph(font: TTFont, name: str, glyph_order: list[str]) -> None:
    glyph = Glyph()
    glyph.numberOfContours = 0
    font["glyf"][name] = glyph
    font["hmtx"].metrics[name] = (0, 0)
    if "vmtx" in font:
        font["vmtx"].metrics[name] = (font["head"].unitsPerEm, 0)
    glyph_order.append(name)


def chunks(values: list[object], size: int) -> list[list[object]]:
    return [values[start : start + size] for start in range(0, len(values), size)]


def make_multiple_lookup(mapping: list[tuple[str, list[str]]]):
    subtables = []
    for chunk in chunks(mapping, MULTIPLE_SUBTABLE_SIZE):
        subtable = buildMultipleSubstSubtable(dict(chunk))
        if subtable is not None:
            subtables.append(subtable)
    return buildLookup(subtables, table="GSUB", extension=True)


def make_single_lookup(mapping: list[tuple[str, str]]):
    subtables = []
    for chunk in chunks(mapping, SINGLE_SUBTABLE_SIZE):
        subtable = buildSingleSubstSubtable(dict(chunk))
        if subtable is not None:
            subtables.append(subtable)
    return buildLookup(subtables, table="GSUB", extension=True)


def append_single_lookup(
    font: TTFont,
    mapping: list[tuple[str, str]],
) -> int:
    if not mapping:
        raise ValueError("single-substitution lookup must not be empty")
    lookup_list = font["GSUB"].table.LookupList
    index = len(lookup_list.Lookup)
    lookup_list.Lookup.append(make_single_lookup(mapping))
    lookup_list.LookupCount = len(lookup_list.Lookup)
    return index


def partition_semantic_overrides(
    override_entries: list[tuple[str, str]],
    *,
    stage_phrase_entries: list[tuple[str, str]],
    stage_character_rules: dict[str, str],
    unsupported_stage_character_rules: dict[str, str],
    base_cmap: dict[int, str],
) -> tuple[
    list[tuple[str, str]],
    list[tuple[str, str, str]],
]:
    """Separate direct missing-input fixes from normal staged overrides.

    Direct entries are limited to one source and one target character. They
    are used only when OpenCC's intermediate glyph is unavailable in the
    upstream base font but the reviewed Taiwan target glyph is available.
    """
    direct_entries: list[tuple[str, str]] = []
    phrase_entries: list[tuple[str, str, str]] = []
    for source, target in override_entries:
        intermediate = convert_with_longest_match(
            source,
            stage_phrase_entries,
            stage_character_rules,
        )
        frozen_intermediate = unsupported_stage_character_rules.get(
            source,
            intermediate,
        )
        if (
            len(source) == 1
            and len(target) == 1
            and ord(target) in base_cmap
            and (
                len(frozen_intermediate) != 1
                or ord(frozen_intermediate) not in base_cmap
            )
        ):
            direct_entries.append((source, target))
        else:
            phrase_entries.append((source, target, intermediate))
    return direct_entries, phrase_entries


def validate_unique_entries(
    entries: list[tuple[str, str]],
    *,
    label: str,
) -> None:
    seen: dict[str, str] = {}
    for source, target in entries:
        if not source or not target:
            raise RuntimeError(f"{label}: empty source or target")
        previous = seen.get(source)
        if previous is not None:
            raise RuntimeError(
                f"{label}: duplicate source {source!r}: "
                f"{previous!r} and {target!r}"
            )
        seen[source] = target


def align_target_to_source(source: str, target: str) -> list[str]:
    """Assign every target character to a stable source character cluster.

    Equal-length conversions are always one-to-one. For length-changing
    regional terminology, matching characters are anchored first; insertions
    attach to a neighboring source character and deletions become empty slots.
    Empty slots are later represented by a legal zero-width glyph so every
    source character remains addressable by shaping engines.
    """
    if not source:
        raise ValueError("phrase source must not be empty")
    if len(source) == len(target):
        return list(target)

    slots: list[list[str]] = [[] for _ in source]
    matcher = difflib.SequenceMatcher(a=source, b=target, autojunk=False)
    for tag, source_start, source_end, target_start, target_end in matcher.get_opcodes():
        source_count = source_end - source_start
        target_segment = target[target_start:target_end]
        if tag == "equal":
            for offset, character in enumerate(target_segment):
                slots[source_start + offset].append(character)
        elif tag == "replace":
            if source_count == 0:
                anchor = min(source_start, len(slots) - 1)
                slots[anchor].extend(target_segment)
            else:
                target_count = len(target_segment)
                for offset, character in enumerate(target_segment):
                    slot_offset = min(
                        (offset * source_count) // max(target_count, 1),
                        source_count - 1,
                    )
                    slots[source_start + slot_offset].append(character)
        elif tag == "insert":
            anchor = source_start - 1 if source_start else 0
            slots[anchor].extend(target_segment)
        elif tag == "delete":
            continue
        else:
            raise AssertionError(f"unexpected alignment opcode {tag!r}")

    aligned = ["".join(slot) for slot in slots]
    if "".join(aligned) != target:
        raise RuntimeError(
            f"cluster alignment corrupted {source!r} -> {target!r}: {aligned!r}"
        )
    return aligned


def build_action_lookups(
    font: TTFont,
    actions: set[tuple[str, tuple[str, ...]]],
) -> tuple[
    dict[tuple[str, tuple[str, ...]], SingleSubstBuilder | MultipleSubstBuilder],
    list[int],
]:
    """Pack contextual actions into a small set of conflict-free lookups."""
    lookup_list = font["GSUB"].table.LookupList
    action_builders: list[SingleSubstBuilder | MultipleSubstBuilder] = []
    action_to_builder: dict[
        tuple[str, tuple[str, ...]],
        SingleSubstBuilder | MultipleSubstBuilder,
    ] = {}

    for multiple in (False, True):
        compatible_builders: list[SingleSubstBuilder | MultipleSubstBuilder] = []
        category_actions = sorted(
            (
                action
                for action in actions
                if (len(action[1]) > 1) == multiple
            ),
            key=lambda action: (action[0], action[1]),
        )
        for source_glyph, target_glyphs in category_actions:
            builder = next(
                (
                    candidate
                    for candidate in compatible_builders
                    if source_glyph not in candidate.mapping
                ),
                None,
            )
            if builder is None:
                builder = (
                    MultipleSubstBuilder(font, "S2T contextual expansion")
                    if multiple
                    else SingleSubstBuilder(font, "S2T contextual substitution")
                )
                compatible_builders.append(builder)
                action_builders.append(builder)
            builder.mapping[source_glyph] = (
                list(target_glyphs) if multiple else target_glyphs[0]
            )
            action_to_builder[(source_glyph, target_glyphs)] = builder

    action_indices = []
    for builder in action_builders:
        builder.lookup_index = len(lookup_list.Lookup)
        action_indices.append(builder.lookup_index)
        lookup_list.Lookup.append(builder.build())
    lookup_list.LookupCount = len(lookup_list.Lookup)
    return action_to_builder, action_indices


def reverse_contextual_action_order(lookup) -> None:
    """Apply later source positions first when an action can expand glyphs.

    OpenType defines each SequenceIndex relative to the glyph stream as
    modified by preceding records. Descending order keeps the indices of
    earlier source characters stable after a later character expands.
    """
    rule_set_attributes = (
        ("SubRuleSet", "SubRule"),
        ("SubClassSet", "SubClassRule"),
        ("ChainSubRuleSet", "ChainSubRule"),
        ("ChainSubClassSet", "ChainSubClassRule"),
    )
    for extension_subtable in lookup.SubTable:
        subtable = (
            extension_subtable.ExtSubTable
            if hasattr(extension_subtable, "ExtSubTable")
            else extension_subtable
        )
        if hasattr(subtable, "SubstLookupRecord"):
            subtable.SubstLookupRecord.sort(
                key=lambda record: record.SequenceIndex,
                reverse=True,
            )
        for rule_set_attribute, rule_attribute in rule_set_attributes:
            for rule_set in getattr(subtable, rule_set_attribute, []) or []:
                if rule_set is None:
                    continue
                for rule in getattr(rule_set, rule_attribute, []) or []:
                    rule.SubstLookupRecord.sort(
                        key=lambda record: record.SequenceIndex,
                        reverse=True,
                    )


def compile_contextual_phrases(
    font: TTFont,
    *,
    entries: list[tuple[str, str]],
    source_glyphs: Callable[[str], tuple[str, ...]],
    target_glyphs: Callable[[str], tuple[str, ...]],
    boundary_name: str,
    wrap_boundaries: bool = False,
) -> dict[str, object]:
    """Compile longest-match phrase conversion without collapsing clusters."""
    compiled_rules: list[
        tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]
    ] = []
    actions: set[tuple[str, tuple[str, ...]]] = set()
    length_changing_rules = 0
    inserted_glyphs = 0
    deletion_placeholders = 0

    for source, target in entries:
        source_sequence = source_glyphs(source)
        aligned_targets = align_target_to_source(source, target)
        output_sequences = []
        if len(source) != len(target):
            length_changing_rules += 1
        for position, (source_glyph, target_slot) in enumerate(
            zip(source_sequence, aligned_targets)
        ):
            if target_slot:
                output = target_glyphs(target_slot)
                inserted_glyphs += max(0, len(output) - 1)
            else:
                output = (boundary_name,)
                deletion_placeholders += 1
            if wrap_boundaries and position == 0:
                output = (boundary_name, *output)
            if wrap_boundaries and position == len(source_sequence) - 1:
                output = (*output, boundary_name)
            output_sequences.append(output)
            actions.add((source_glyph, output))
        compiled_rules.append((source_sequence, tuple(output_sequences)))

    if not compiled_rules:
        return {
            "action_lookup_indices": [],
            "contextual_lookup_indices": [],
            "contextual_subtables": 0,
            "length_changing_rules": 0,
            "inserted_glyphs": 0,
            "deletion_placeholders": 0,
        }

    action_to_builder, action_indices = build_action_lookups(font, actions)
    lookup_list = font["GSUB"].table.LookupList
    contextual_subtables = []
    for chunk_number, rule_chunk in enumerate(
        chunks(compiled_rules, CONTEXT_RULE_CHUNK_SIZE)
    ):
        builder = ChainContextSubstBuilder(
            font,
            f"S2T contextual phrase chunk {chunk_number}",
        )
        builder.extension = True
        for source_sequence, output_sequences in rule_chunk:
            builder.rules.append(
                ChainContextualRule(
                    [],
                    [(glyph_name,) for glyph_name in source_sequence],
                    [],
                    [
                        action_to_builder[(source_glyph, output)]
                        for source_glyph, output in zip(
                            source_sequence,
                            output_sequences,
                        )
                    ],
                )
            )
        chunk_lookup = builder.build()
        reverse_contextual_action_order(chunk_lookup)
        contextual_subtables.extend(chunk_lookup.SubTable)

    # These extension subtables must live in one lookup. A single lookup scans
    # the glyph stream from left to right and tries its subtables at each
    # position, matching OpenCC's forward maximum segmentation. Splitting the
    # chunks into separate lookups would allow a later-position phrase to fire
    # before an earlier blocker phrase (for example 皇后 + 站 versus 后站).
    contextual_index = len(lookup_list.Lookup)
    lookup_list.Lookup.append(
        buildLookup(contextual_subtables, table="GSUB")
    )
    lookup_list.LookupCount = len(lookup_list.Lookup)

    return {
        "action_lookup_indices": action_indices,
        "contextual_lookup_indices": [contextual_index],
        "contextual_subtables": len(contextual_subtables),
        "length_changing_rules": length_changing_rules,
        "inserted_glyphs": inserted_glyphs,
        "deletion_placeholders": deletion_placeholders,
    }


def iter_lang_systems(font: TTFont):
    for script_record in font["GSUB"].table.ScriptList.ScriptRecord:
        script = script_record.Script
        if script.DefaultLangSys is not None:
            yield script.DefaultLangSys
        for language_record in script.LangSysRecord:
            yield language_record.LangSys


def add_traditional_feature(
    font: TTFont,
    lookup_indices: list[int],
) -> int:
    """Add a standards-named `trad` feature and expose it in every language."""
    gsub = font["GSUB"].table
    feature_list = gsub.FeatureList
    if any(
        record.FeatureTag == "trad"
        for record in feature_list.FeatureRecord
    ):
        raise RuntimeError("base font unexpectedly already has a trad feature")

    insertion_index = next(
        (
            index
            for index, record in enumerate(feature_list.FeatureRecord)
            if record.FeatureTag > "trad"
        ),
        len(feature_list.FeatureRecord),
    )
    for language_system in iter_lang_systems(font):
        language_system.FeatureIndex = [
            index + 1 if index >= insertion_index else index
            for index in language_system.FeatureIndex
        ]
        if (
            language_system.ReqFeatureIndex != 0xFFFF
            and language_system.ReqFeatureIndex >= insertion_index
        ):
            language_system.ReqFeatureIndex += 1

    feature = ot.Feature()
    feature.FeatureParams = None
    feature.LookupListIndex = list(lookup_indices)
    feature.LookupCount = len(lookup_indices)
    record = ot.FeatureRecord()
    record.FeatureTag = "trad"
    record.Feature = feature
    feature_list.FeatureRecord.insert(insertion_index, record)
    feature_list.FeatureCount = len(feature_list.FeatureRecord)

    for language_system in iter_lang_systems(font):
        language_system.FeatureIndex.append(insertion_index)
        language_system.FeatureIndex.sort()
        language_system.FeatureCount = len(language_system.FeatureIndex)
    return insertion_index


def add_required_contextual_feature(
    font: TTFont,
    lookup_indices: list[int],
) -> int:
    """Expose conversion as required contextual alternates.

    `liga` remains for broad legacy compatibility and `trad` remains the
    standards-named explicit path. The same idempotent pipeline is also bound
    to `rclt` and marked required in every language system so applications do
    not silently disable conversion when letter spacing disables optional
    ligatures.
    """
    gsub = font["GSUB"].table
    feature_list = gsub.FeatureList
    if any(
        record.FeatureTag == "rclt"
        for record in feature_list.FeatureRecord
    ):
        raise RuntimeError("base font unexpectedly already has an rclt feature")
    if any(
        language_system.ReqFeatureIndex != 0xFFFF
        for language_system in iter_lang_systems(font)
    ):
        raise RuntimeError(
            "base font unexpectedly already declares a required GSUB feature"
        )

    insertion_index = next(
        (
            index
            for index, record in enumerate(feature_list.FeatureRecord)
            if record.FeatureTag > "rclt"
        ),
        len(feature_list.FeatureRecord),
    )
    for language_system in iter_lang_systems(font):
        language_system.FeatureIndex = [
            index + 1 if index >= insertion_index else index
            for index in language_system.FeatureIndex
        ]

    feature = ot.Feature()
    feature.FeatureParams = None
    feature.LookupListIndex = list(lookup_indices)
    feature.LookupCount = len(lookup_indices)
    record = ot.FeatureRecord()
    record.FeatureTag = "rclt"
    record.Feature = feature
    feature_list.FeatureRecord.insert(insertion_index, record)
    feature_list.FeatureCount = len(feature_list.FeatureRecord)

    for language_system in iter_lang_systems(font):
        # Keep the registered feature visible to engines that consult the
        # optional list, while ReqFeatureIndex makes it non-optional.
        language_system.FeatureIndex.append(insertion_index)
        language_system.FeatureIndex.sort()
        language_system.FeatureCount = len(language_system.FeatureIndex)
        language_system.ReqFeatureIndex = insertion_index
    return insertion_index


def add_han_script_systems(font: TTFont) -> None:
    """Declare Han script and Simplified/Traditional Chinese language systems."""
    script_list = font["GSUB"].table.ScriptList
    if any(record.ScriptTag == "hani" for record in script_list.ScriptRecord):
        return
    default_record = next(
        record
        for record in script_list.ScriptRecord
        if record.ScriptTag == "DFLT"
    )
    script = ot.Script()
    script.DefaultLangSys = copy.deepcopy(default_record.Script.DefaultLangSys)
    script.LangSysRecord = []
    for language_tag in ("ZHS ", "ZHT "):
        language_record = ot.LangSysRecord()
        language_record.LangSysTag = language_tag
        language_record.LangSys = copy.deepcopy(script.DefaultLangSys)
        script.LangSysRecord.append(language_record)
    script.LangSysCount = len(script.LangSysRecord)

    record = ot.ScriptRecord()
    record.ScriptTag = "hani"
    record.Script = script
    script_list.ScriptRecord.append(record)
    script_list.ScriptRecord.sort(key=lambda item: item.ScriptTag)
    script_list.ScriptCount = len(script_list.ScriptRecord)


def append_pipeline_lookups(
    font: TTFont,
    *,
    pipeline_indices: list[int],
) -> dict[str, object]:
    feature_records = font["GSUB"].table.FeatureList.FeatureRecord
    liga_features = [
        record.Feature for record in feature_records if record.FeatureTag == "liga"
    ]
    if not liga_features:
        raise RuntimeError("base font has no liga feature")
    for feature in liga_features:
        feature.LookupListIndex[0:0] = pipeline_indices
        feature.LookupCount = len(feature.LookupListIndex)

    required_feature_index = add_required_contextual_feature(
        font,
        pipeline_indices,
    )
    trad_feature_index = add_traditional_feature(font, pipeline_indices)
    add_han_script_systems(font)
    return {
        "pipeline_lookup_indices": pipeline_indices,
        "required_feature_index": required_feature_index,
        "trad_feature_index": trad_feature_index,
    }


def set_name(
    font: TTFont,
    name_id: int,
    zh_tw: str,
    en: str,
    zh_cn: str | None = None,
) -> None:
    table = font["name"]
    table.removeNames(nameID=name_id)
    table.setName(zh_tw, name_id, 3, 1, 0x0404)
    table.setName(en, name_id, 3, 1, 0x0409)
    if zh_cn is not None:
        table.setName(zh_cn, name_id, 3, 1, 0x0804)


def modify_metadata(font: TTFont, variant: Variant) -> None:
    original_copyright = font["name"].getName(0, 3, 1, 0x0409).toUnicode()
    original_copyright = original_copyright.replace(
        "Copyright (x) 2011-2016 The Varela Round Project Authors",
        "Copyright (c) 2011-2016 The Varela Round Project Authors",
    )
    derivative_copyright = (
        "[Delivlog Rounded / 伴旅圓體 / 伴旅圆体]\n"
        "Simplified-to-Traditional mappings and font engineering copyright "
        "(c) 2026 Delivlog contributors, with Reserved Font Names "
        "'Delivlog Rounded', '伴旅圓體', and '伴旅圆体'."
    )
    copyright_text = f"{original_copyright}\n\n{derivative_copyright}"

    set_name(font, 0, copyright_text, copyright_text)
    set_name(
        font,
        1,
        variant.family_zh,
        variant.family_en,
        variant.family_zh_cn,
    )
    set_name(font, 2, "Regular", "Regular", "Regular")
    unique_id = f"{variant.postscript_name}:Version {VERSION}"
    set_name(font, 3, unique_id, unique_id, unique_id)
    set_name(
        font,
        4,
        variant.family_zh,
        variant.family_en,
        variant.family_zh_cn,
    )
    version_text = f"Version {VERSION};{VERSION_DATE}"
    set_name(font, 5, version_text, version_text, version_text)
    set_name(
        font,
        6,
        variant.postscript_name,
        variant.postscript_name,
        variant.postscript_name,
    )
    # Keep upstream attribution in the copyright/designer records. The
    # manufacturer and vendor URL belong to this derivative, so they must not
    # imply that justfont produced or endorses the modified font.
    contributors = "Delivlog contributors"
    set_name(font, 8, contributors, contributors, contributors)
    font["name"].removeNames(nameID=11)
    set_name(
        font,
        10,
        variant.description_zh,
        variant.description_en,
        variant.description_zh_cn,
    )
    set_name(
        font,
        16,
        variant.family_zh,
        variant.family_en,
        variant.family_zh_cn,
    )
    set_name(font, 17, "Regular", "Regular", "Regular")

    # The upstream metadata contains a duplicate language tag and the
    # non-canonical "en-UK". Keep the derivative declaration deliberately
    # small, valid BCP 47, and explicit about Simplified input support.
    if "meta" in font:
        font["meta"].data["dlng"] = "zh-Hant-TW"
        font["meta"].data["slng"] = "zh-Hans-CN, zh-Hant-TW, en, ja"

    font["head"].fontRevision = FONT_REVISION
    font["head"].modified = MODIFIED_MAC_EPOCH
    font["OS/2"].ulCodePageRange1 |= 1 << 18
    font["OS/2"].ulCodePageRange1 |= 1 << 20
    # The upstream registered vendor tag identifies justfont. This derivative
    # is distributed independently; OpenType permits this optional field to be
    # left blank until Delivlog registers its own vendor ID.
    font["OS/2"].achVendID = "    "
    font["OS/2"].fsType = 0
    # Modern macOS and Windows both consume Unicode platform 3 name records.
    # Removing legacy Macintosh records avoids duplicate or truncated family
    # names and follows current OpenType QA guidance.
    font["name"].names = [
        record for record in font["name"].names if record.platformID != 1
    ]
    cmap = font.getBestCmap()
    space_name = cmap.get(0x0020)
    nonbreaking_space_name = cmap.get(0x00A0)
    if space_name is not None and nonbreaking_space_name is not None:
        space_width = font["hmtx"].metrics[space_name][0]
        _, nonbreaking_lsb = font["hmtx"].metrics[nonbreaking_space_name]
        font["hmtx"].metrics[nonbreaking_space_name] = (
            space_width,
            nonbreaking_lsb,
        )
    positive_widths = [
        advance
        for advance, _ in font["hmtx"].metrics.values()
        if advance > 0
    ]
    font["OS/2"].xAvgCharWidth = round(
        sum(positive_widths) / len(positive_widths)
    )
    if "prep" not in font:
        font["prep"] = newTable("prep")
        font["prep"].program = Program()
    prep_bytecode = font["prep"].program.getBytecode()
    smart_dropout = b"\xb8\x01\xff\x85\xb0\x04\x8d"
    if smart_dropout not in prep_bytecode:
        font["prep"].program.fromBytecode(prep_bytecode + smart_dropout)
    if "DSIG" in font:
        del font["DSIG"]


def build_variant(
    variant: Variant,
    *,
    base_path: Path,
    output_dir: Path,
) -> dict[str, object]:
    stage_character_entries = read_tsv(ROOT / "rules" / "ST" / "characters.tsv")
    stage_phrase_entries = read_tsv(ROOT / "rules" / "ST" / "phrases.tsv")
    unsupported_stage_character_rules = dict(
        read_tsv(ROOT / "rules" / "ST" / "unsupported-characters.tsv")
    )
    unsupported_stage_phrase_sources = {
        source
        for source, _ in read_tsv(
            ROOT / "rules" / "ST" / "unsupported-phrases.tsv"
        )
    }
    fallback_character_entries = read_tsv(
        ROOT / "rules" / variant.code / "fallback-characters.tsv"
    )
    regional_character_entries = read_tsv(
        ROOT / "rules" / variant.code / "regional-characters.tsv"
    )
    regional_phrase_entries = read_tsv(
        ROOT / "rules" / variant.code / "regional-phrases.tsv"
    )
    regression_phrase_entries = read_tsv(
        ROOT / "rules" / variant.code / "regression-phrases.tsv"
    )
    override_path = ROOT / "rules" / variant.code / "overrides.tsv"
    override_entries = read_tsv(override_path) if override_path.exists() else []
    validate_unique_entries(
        override_entries,
        label=f"{variant.code} semantic overrides",
    )
    if variant.code != "TWP":
        raise RuntimeError(
            "stage-overlap policy is defined only for the release profile"
        )
    stage_overlap_audit = derive_repository_audit()
    stage_overlap_bridge_entries = list(
        stage_overlap_audit.bridge_entries
    )
    validate_unique_entries(
        stage_overlap_bridge_entries,
        label=f"{variant.code} derived stage-overlap bridges",
    )
    effective_override_entries = effective_semantic_entries(
        stage_overlap_audit
    )
    if effective_override_entries[: len(override_entries)] != override_entries:
        raise RuntimeError(
            "effective semantic policy does not preserve manual precedence"
        )
    stage_character_rules = dict(stage_character_entries)
    fallback_character_rules = dict(fallback_character_entries)
    base_character_font = TTFont(base_path, lazy=True)
    base_character_cmap = dict(base_character_font.getBestCmap())
    base_character_font.close()
    # A small number of common Simplified inputs are absent from the upstream
    # base font, and OpenCC's intermediate target is absent too, while the
    # reviewed Taiwan target is available (for example 叁 -> 參). Compile those
    # one-character policies directly to a protected final glyph. All other
    # overrides continue through the normal two-stage phrase pipeline.
    (
        semantic_direct_character_entries,
        semantic_phrase_overrides,
    ) = partition_semantic_overrides(
        effective_override_entries,
        stage_phrase_entries=stage_phrase_entries,
        stage_character_rules=stage_character_rules,
        unsupported_stage_character_rules=(
            unsupported_stage_character_rules
        ),
        base_cmap=base_character_cmap,
    )
    semantic_direct_character_rules = dict(
        semantic_direct_character_entries
    )
    reviewed_direct_character_rules = dict(
        read_tsv(DIRECT_CHARACTER_CASES)
    )
    if semantic_direct_character_rules != reviewed_direct_character_rules:
        raise RuntimeError(
            "dynamic direct-character fallbacks differ from "
            "tests/direct_character_cases.tsv"
        )
    semantic_stage_entries = [
        (source, intermediate)
        for source, _, intermediate in semantic_phrase_overrides
    ]
    effective_stage_entries = effective_phrase_entries(
        stage_phrase_entries,
        semantic_stage_entries,
    )
    regional_override_entries = [
        (intermediate, target)
        for _, target, intermediate in semantic_phrase_overrides
    ]
    validate_unique_entries(
        regional_override_entries,
        label=f"{variant.code} derived regional overrides",
    )
    effective_regional_entries = effective_phrase_entries(
        regional_phrase_entries,
        regional_override_entries,
    )
    direct_final_entries = [
        (source, target)
        for source, target in regression_phrase_entries
        if source in unsupported_stage_phrase_sources
    ]

    font = TTFont(base_path, recalcTimestamp=False)
    # Fully decompile glyf before inserting glyphs; TTFont otherwise keeps a
    # lazy glyph count that can conflict with the extended glyph order.
    len(font["glyf"])
    normalized_upstream_glyph_names = normalize_upstream_glyph_names(font)
    base_cmap = dict(font.getBestCmap())
    glyph_order = list(font.getGlyphOrder())

    phrase_source_characters = {
        character
        for source, _ in (*effective_stage_entries, *direct_final_entries)
        for character in source
    }
    input_characters = {
        *fallback_character_rules,
        *phrase_source_characters,
        *semantic_direct_character_rules,
    }
    input_glyphs: dict[str, str] = {}
    protected_glyphs: dict[str, str] = {}
    final_unprotect_singles: list[tuple[str, str]] = []

    def protected_target_glyphs(text: str) -> tuple[str, ...]:
        names = []
        for character in text:
            if ord(character) not in base_cmap:
                raise RuntimeError(
                    f"protected target misses U+{ord(character):04X}"
                )
            protected_name = protected_glyphs.get(character)
            if protected_name is None:
                protected_name = f"s2t_final_{ord(character):06X}"
                duplicate_glyph(
                    font,
                    source_name=base_cmap[ord(character)],
                    new_name=protected_name,
                    glyph_order=glyph_order,
                )
                protected_glyphs[character] = protected_name
                final_unprotect_singles.append(
                    (protected_name, base_cmap[ord(character)])
                )
            names.append(protected_name)
        return tuple(names)

    stage_fallback_singles: list[tuple[str, str]] = []
    direct_final_character_fallbacks = 0
    for character in sorted(input_characters, key=ord):
        stage_target = stage_character_rules.get(character, character)
        direct_target = semantic_direct_character_rules.get(character)
        fallback_target = (
            direct_target
            if direct_target is not None
            else fallback_character_rules.get(character, stage_target)
        )
        if (
            len(fallback_target) != 1
            or ord(fallback_target) not in base_cmap
        ):
            raise RuntimeError(f"unsupported input wrapper U+{ord(character):04X}")
        input_name = f"s2t_in_{ord(character):06X}"
        duplicate_glyph(
            font,
            source_name=base_cmap[ord(fallback_target)],
            new_name=input_name,
            glyph_order=glyph_order,
        )
        set_cmap(font, ord(character), input_name)
        input_glyphs[character] = input_name
        if direct_target is not None:
            stage_output_glyph = protected_target_glyphs(direct_target)[0]
            direct_final_character_fallbacks += 1
        elif len(stage_target) == 1 and ord(stage_target) in base_cmap:
            stage_output_glyph = base_cmap[ord(stage_target)]
        else:
            stage_output_glyph = protected_target_glyphs(fallback_target)[0]
            direct_final_character_fallbacks += 1
        stage_fallback_singles.append((input_name, stage_output_glyph))

    spacing_accent_glyphs = add_spacing_accent_glyphs(font, glyph_order)
    augmented_cmap = dict(font.getBestCmap())
    boundary_name = "s2t_boundary"
    add_empty_glyph(font, boundary_name, glyph_order)
    for _, target in direct_final_entries:
        protected_target_glyphs(target)

    def stage_source_glyphs(text: str) -> tuple[str, ...]:
        try:
            return tuple(
                input_glyphs.get(character, augmented_cmap[ord(character)])
                for character in text
            )
        except KeyError as error:
            raise RuntimeError(
                f"stage phrase source misses U+{int(error.args[0]):04X}"
            ) from error

    def canonical_glyphs(text: str) -> tuple[str, ...]:
        try:
            return tuple(base_cmap[ord(character)] for character in text)
        except KeyError as error:
            raise RuntimeError(
                f"phrase target misses U+{int(error.args[0]):04X}"
            ) from error

    regional_single_sources = {
        source for source, _ in regional_character_entries
    }

    def regional_target_glyphs(text: str) -> tuple[str, ...]:
        names = []
        for character in text:
            if character in regional_single_sources:
                names.extend(protected_target_glyphs(character))
            else:
                names.extend(canonical_glyphs(character))
        return tuple(names)

    for _, target in effective_regional_entries:
        for character in target:
            if character in regional_single_sources:
                protected_target_glyphs(character)

    font.setGlyphOrder(glyph_order)
    direct_final_report = compile_contextual_phrases(
        font,
        entries=direct_final_entries,
        source_glyphs=stage_source_glyphs,
        target_glyphs=protected_target_glyphs,
        boundary_name=boundary_name,
    )
    stage_contextual_report = compile_contextual_phrases(
        font,
        entries=effective_stage_entries,
        source_glyphs=stage_source_glyphs,
        target_glyphs=canonical_glyphs,
        boundary_name=boundary_name,
        wrap_boundaries=True,
    )
    stage_fallback_index = append_single_lookup(font, stage_fallback_singles)
    regional_contextual_report = compile_contextual_phrases(
        font,
        entries=effective_regional_entries,
        source_glyphs=canonical_glyphs,
        target_glyphs=regional_target_glyphs,
        boundary_name=boundary_name,
    )
    regional_singles = [
        (canonical_glyphs(source)[0], canonical_glyphs(target)[0])
        for source, target in regional_character_entries
    ]
    regional_single_index = append_single_lookup(font, regional_singles)
    final_unprotect_index = append_single_lookup(
        font,
        final_unprotect_singles,
    )

    if len(glyph_order) >= MAX_GLYPHS:
        raise RuntimeError(
            f"{variant.code}: {len(glyph_order)} glyphs exceed TrueType limit"
        )
    pipeline_indices = [
        *direct_final_report["contextual_lookup_indices"],
        *stage_contextual_report["contextual_lookup_indices"],
        stage_fallback_index,
        *regional_contextual_report["contextual_lookup_indices"],
        regional_single_index,
        final_unprotect_index,
    ]
    pipeline_report = append_pipeline_lookups(
        font,
        pipeline_indices=pipeline_indices,
    )
    max_context = max(
        max((len(source) for source, _ in effective_stage_entries), default=1),
        max(
            (len(source) for source, _ in effective_regional_entries),
            default=1,
        ),
        max((len(source) for source, _ in direct_final_entries), default=1),
    )
    font["OS/2"].usMaxContext = max(font["OS/2"].usMaxContext, max_context)
    modify_metadata(font, variant)

    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / variant.output
    font.save(output_path, reorderTables=False)
    font.close()

    data = output_path.read_bytes()
    built = TTFont(output_path, lazy=True)
    report = {
        "variant": variant.code,
        "file": variant.output,
        "family_zh": variant.family_zh,
        "family_zh_cn": variant.family_zh_cn,
        "family_en": variant.family_en,
        "postscript_name": variant.postscript_name,
        "version": VERSION,
        "glyph_count": built["maxp"].numGlyphs,
        "glyph_limit_headroom": MAX_GLYPHS - built["maxp"].numGlyphs,
        "cmap_count": len(built.getBestCmap()),
        "input_wrappers": len(input_glyphs),
        "protected_final_glyphs": len(protected_glyphs),
        "spacing_accent_glyphs": spacing_accent_glyphs,
        "normalized_upstream_glyph_names": (
            normalized_upstream_glyph_names
        ),
        "direct_final_character_fallbacks": direct_final_character_fallbacks,
        "stage1_character_rules": len(stage_character_entries),
        "stage1_phrase_rules": len(stage_phrase_entries),
        "regional_character_rules": len(regional_character_entries),
        "regional_phrase_rules": len(regional_phrase_entries),
        "regression_phrase_rules": len(regression_phrase_entries),
        "semantic_override_rules": len(override_entries),
        "stage_overlap_bridge_rules": len(
            stage_overlap_bridge_entries
        ),
        "semantic_direct_character_rules": len(
            semantic_direct_character_entries
        ),
        "effective_stage1_phrase_rules": len(effective_stage_entries),
        "effective_regional_phrase_rules": len(effective_regional_entries),
        "direct_final_phrase_rules": len(direct_final_entries),
        "stage1_contextual_action_lookups": len(
            stage_contextual_report["action_lookup_indices"]
        ),
        "stage1_contextual_subtables": stage_contextual_report[
            "contextual_subtables"
        ],
        "regional_contextual_action_lookups": len(
            regional_contextual_report["action_lookup_indices"]
        ),
        "regional_contextual_subtables": regional_contextual_report[
            "contextual_subtables"
        ],
        "regional_length_changing_phrase_rules": regional_contextual_report[
            "length_changing_rules"
        ],
        "regional_inserted_target_glyphs": regional_contextual_report[
            "inserted_glyphs"
        ],
        "regional_deletion_placeholders": regional_contextual_report[
            "deletion_placeholders"
        ],
        "direct_final_contextual_subtables": direct_final_report[
            "contextual_subtables"
        ],
        "stage1_fallback_lookup_index": stage_fallback_index,
        "regional_single_lookup_index": regional_single_index,
        "final_unprotect_lookup_index": final_unprotect_index,
        "cluster_strategy": (
            "one source cluster per position; insertions share a neighboring "
            "cluster; deletions and stage boundaries retain zero-width "
            "transparent glyphs"
        ),
        **pipeline_report,
        "max_context": built["OS/2"].usMaxContext,
        "file_size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    built.close()
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--base-font",
        type=Path,
        default=ROOT / "sources" / "jf-openhuninn-2.1.ttf",
    )
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument(
        "--variant",
        choices=[variant.code for variant in VARIANTS],
        help="internal isolated-build mode",
    )
    args = parser.parse_args()

    if not args.base_font.exists():
        raise SystemExit("base font missing; run python3 scripts/fetch_sources.py")

    if args.variant:
        variant = next(item for item in VARIANTS if item.code == args.variant)
        report = build_variant(
            variant,
            base_path=args.base_font,
            output_dir=args.output_dir,
        )
        fragment_path = ROOT / "reports" / f"build-report-{variant.code}.json"
        fragment_path.parent.mkdir(parents=True, exist_ok=True)
        fragment_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
        return

    # FontTools holds large compiled GSUB structures during serialization.
    # The subprocess releases compiler state before report assembly.
    reports = []
    for variant in VARIANTS:
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--base-font",
            str(args.base_font.resolve()),
            "--output-dir",
            str(args.output_dir.resolve()),
            "--variant",
            variant.code,
        ]
        subprocess.run(command, check=True)
        fragment_path = ROOT / "reports" / f"build-report-{variant.code}.json"
        reports.append(json.loads(fragment_path.read_text(encoding="utf-8")))
        fragment_path.unlink()
    build_report = {
        "schema_version": 2,
        "project": "Delivlog Rounded / 伴旅圓體",
        "version": VERSION,
        "source_lock": json.loads(
            (ROOT / "sources.lock.json").read_text(encoding="utf-8")
        ),
        "build_inputs": {
            "base_font": artifact_record(args.base_font),
            "build_script": artifact_record(Path(__file__).resolve()),
            "project": artifact_record(ROOT / "project.json"),
            "sources_lock": artifact_record(ROOT / "sources.lock.json"),
            "production_policy": {
                relative_path: artifact_record(ROOT / relative_path)
                for relative_path in PRODUCTION_POLICY_INPUTS
            },
            "rules": {
                relative_path: artifact_record(ROOT / relative_path)
                for relative_path in BUILD_RULE_INPUTS
            },
        },
        "fonts": reports,
    }
    report_path = ROOT / "reports" / "build-report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(build_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(build_report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
