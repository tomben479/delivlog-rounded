#!/usr/bin/env python3
"""Audit partial overlaps across the ST -> regional stage boundary.

ST phrases are wrapped in zero-width boundary glyphs before regional phrases
run.  The boundary preserves OpenCC segmentation, but it can also prevent a
reviewed semantic phrase from matching when its prefix is the suffix of an
earlier, longer ST phrase.  This audit derives only overlaps that:

1. share at least one source character, while remaining a strict partial
   overlap on both phrases;
2. still form the semantic phrase after ST conversion; and
3. produce different regional output with and without the stage boundary.

The committed counts and SHA-256 values lock structural drift separately for
one-character and longer overlaps.  They do not declare every synthetic
candidate linguistically correct.  Natural-language decisions remain explicit
in ``tests/stage_overlap_cases.tsv``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from conversion_pipeline import (
    LongestMatchConverter,
    StagedReferenceConverter,
    effective_phrase_entries,
)


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASELINE = ROOT / "tests" / "stage_overlap_baseline.json"
DEFAULT_CASES = ROOT / "tests" / "stage_overlap_cases.tsv"
DEFAULT_FAMILY_POLICIES = (
    ROOT / "tests" / "stage_overlap_family_policies.tsv"
)
DEFAULT_SEMANTIC_CASES = ROOT / "tests" / "semantic_cases.tsv"
ALGORITHM = "strict-partial-stage-regional-overlap-v4"
MINIMUM_OVERLAP = 1
BASELINE_INPUTS = (
    "scripts/conversion_pipeline.py",
    "rules/ST/characters.tsv",
    "rules/ST/phrases.tsv",
    "rules/ST/unsupported-phrases.tsv",
    "rules/TWP/regional-characters.tsv",
    "rules/TWP/regional-phrases.tsv",
    "rules/TWP/regression-phrases.tsv",
    "rules/TWP/overrides.tsv",
    "tests/direct_character_cases.tsv",
    "tests/stage_overlap_cases.tsv",
    "tests/stage_overlap_family_policies.tsv",
)
PRODUCTION_POLICY_INPUTS = (
    "scripts/audit_stage_overlaps.py",
    "scripts/conversion_pipeline.py",
    "tests/direct_character_cases.tsv",
    "tests/stage_overlap_cases.tsv",
    "tests/stage_overlap_family_policies.tsv",
)


@dataclass(frozen=True)
class SemanticOverride:
    source: str
    target: str
    intermediate: str
    origin: str = "manual"


@dataclass(frozen=True)
class Candidate:
    context: str
    stage_source: str
    stage_intermediate: str
    semantic_source: str
    semantic_intermediate: str
    overlap_length: int
    tail_intermediate: str
    boundary_output: str
    composed_output: str
    actual_boundary_output: str = ""
    actual_composed_output: str = ""

    @property
    def key(self) -> tuple[str, str, str, int]:
        return (
            self.context,
            self.stage_source,
            self.semantic_source,
            self.overlap_length,
        )


@dataclass(frozen=True)
class CuratedCase:
    variant: str
    context: str
    stage_source: str
    semantic_source: str
    overlap_length: int
    decision: str
    expected: str
    rationale: str

    @property
    def key(self) -> tuple[str, str, str, int]:
        return (
            self.context,
            self.stage_source,
            self.semantic_source,
            self.overlap_length,
        )


@dataclass(frozen=True)
class FamilyPolicy:
    variant: str
    semantic_source: str
    minimum_overlap: int
    decision: str
    rationale: str


@dataclass(frozen=True)
class DirectFinalOverlap:
    context: str
    direct_source: str
    direct_target: str
    semantic_source: str
    overlap_length: int


@dataclass(frozen=True)
class DerivedAudit:
    manual_semantic_override_count: int
    regional_pattern_count: int
    frozen_regional_pattern_count: int
    regional_patterns: tuple[SemanticOverride, ...]
    unreachable_regional_entries: tuple[tuple[str, str], ...]
    raw_overlap_counts: dict[int, int]
    intermediate_compatible_counts: dict[int, int]
    candidates: tuple[Candidate, ...]
    base_production: StagedReferenceConverter
    production: StagedReferenceConverter
    family_policies: tuple[FamilyPolicy, ...]
    decisions: dict[tuple[str, str, str, int], str]
    bridge_entries: tuple[tuple[str, str], ...]
    bridge_iteration_counts: tuple[int, ...]
    direct_final_overlaps: tuple[DirectFinalOverlap, ...]

    @property
    def raw_overlap_count(self) -> int:
        return sum(self.raw_overlap_counts.values())

    @property
    def intermediate_compatible_count(self) -> int:
        return sum(self.intermediate_compatible_counts.values())


@dataclass(frozen=True)
class AuditResult:
    candidate_count: int
    context_count: int
    curated_count: int
    protected_count: int
    accepted_boundary_count: int
    unclassified_count: int
    unclassified_multichar_count: int
    baseline: dict[str, object]
    errors: tuple[str, ...]


def read_pair_tsv(path: Path) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        columns = line.split("\t")
        if len(columns) != 2 or not all(columns):
            raise ValueError(
                f"{path}:{line_number}: expected two non-empty TSV columns"
            )
        source, target = columns
        if source in seen:
            raise ValueError(
                f"{path}:{line_number}: duplicate source {source!r}"
            )
        seen.add(source)
        rows.append((source, target))
    return rows


def read_curated_cases(path: Path) -> dict[
    tuple[str, str, str, int],
    CuratedCase,
]:
    rows: dict[tuple[str, str, str, int], CuratedCase] = {}
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        columns = line.split("\t")
        if len(columns) != 8 or not all(columns):
            raise ValueError(
                f"{path}:{line_number}: expected eight non-empty TSV columns"
            )
        (
            variant,
            context,
            stage_source,
            semantic_source,
            overlap_text,
            decision,
            expected,
            rationale,
        ) = columns
        if variant != "TWP":
            raise ValueError(
                f"{path}:{line_number}: unsupported variant {variant!r}"
            )
        try:
            overlap_length = int(overlap_text)
        except ValueError as error:
            raise ValueError(
                f"{path}:{line_number}: overlap must be an integer"
            ) from error
        if overlap_length < MINIMUM_OVERLAP:
            raise ValueError(
                f"{path}:{line_number}: overlap must be at least "
                f"{MINIMUM_OVERLAP}"
            )
        if decision not in {"protect", "accept-boundary"}:
            raise ValueError(
                f"{path}:{line_number}: decision must be protect or "
                "accept-boundary"
            )
        if len(rationale) < 4:
            raise ValueError(
                f"{path}:{line_number}: rationale is too short"
            )
        row = CuratedCase(
            variant=variant,
            context=context,
            stage_source=stage_source,
            semantic_source=semantic_source,
            overlap_length=overlap_length,
            decision=decision,
            expected=expected,
            rationale=rationale,
        )
        if row.key in rows:
            raise ValueError(
                f"{path}:{line_number}: duplicate case {row.key!r}"
            )
        rows[row.key] = row
    return rows


def read_family_policies(path: Path) -> tuple[FamilyPolicy, ...]:
    rows = []
    seen = set()
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        columns = line.split("\t")
        if len(columns) != 5 or not all(columns):
            raise ValueError(
                f"{path}:{line_number}: expected five non-empty columns"
            )
        (
            variant,
            semantic_source,
            minimum_text,
            decision,
            rationale,
        ) = columns
        if variant != "TWP":
            raise ValueError(
                f"{path}:{line_number}: unsupported variant {variant!r}"
            )
        try:
            minimum_overlap = int(minimum_text)
        except ValueError as error:
            raise ValueError(
                f"{path}:{line_number}: minimum overlap must be an integer"
            ) from error
        if minimum_overlap < MINIMUM_OVERLAP:
            raise ValueError(
                f"{path}:{line_number}: minimum overlap is too small"
            )
        if decision not in {"protect", "accept-boundary"}:
            raise ValueError(
                f"{path}:{line_number}: invalid decision {decision!r}"
            )
        if len(rationale) < 8:
            raise ValueError(
                f"{path}:{line_number}: rationale is too short"
            )
        key = (variant, semantic_source, minimum_overlap)
        if key in seen:
            raise ValueError(
                f"{path}:{line_number}: duplicate family policy {key!r}"
            )
        seen.add(key)
        rows.append(
            FamilyPolicy(
                variant=variant,
                semantic_source=semantic_source,
                minimum_overlap=minimum_overlap,
                decision=decision,
                rationale=rationale,
            )
        )
    return tuple(
        sorted(
            rows,
            key=lambda row: (
                row.semantic_source,
                row.minimum_overlap,
                row.decision,
            ),
        )
    )


def read_stage_overlap_semantic_cases(
    path: Path,
) -> dict[str, tuple[str, str]]:
    rows: dict[str, tuple[str, str]] = {}
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        columns = line.split("\t")
        if len(columns) != 5 or not all(columns):
            raise ValueError(
                f"{path}:{line_number}: expected five non-empty TSV columns"
            )
        variant, source, expected, category, rationale = columns
        if variant == "TWP" and category == "stage-overlap":
            if source in rows:
                raise ValueError(
                    f"{path}:{line_number}: duplicate stage-overlap "
                    f"source {source!r}"
                )
            rows[source] = (expected, rationale)
    return rows


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_unique_intermediates(
    entries: list[tuple[str, str]],
) -> None:
    seen: dict[str, str] = {}
    for intermediate, target in entries:
        previous = seen.get(intermediate)
        if previous is not None:
            raise ValueError(
                "semantic overrides produce duplicate intermediate "
                f"{intermediate!r}: {previous!r} and {target!r}"
            )
        seen[intermediate] = target


def derive_candidates(
    *,
    stage_entries: list[tuple[str, str]],
    raw_stage: LongestMatchConverter,
    effective_regional: LongestMatchConverter,
    semantic_overrides: list[SemanticOverride],
) -> tuple[dict[int, int], dict[int, int], tuple[Candidate, ...]]:
    prefixes: dict[str, list[tuple[SemanticOverride, int]]] = defaultdict(
        list
    )
    for semantic in semantic_overrides:
        for overlap_length in range(
            MINIMUM_OVERLAP,
            len(semantic.source),
        ):
            prefixes[semantic.source[:overlap_length]].append(
                (semantic, overlap_length)
            )

    raw_overlap_counts: Counter[int] = Counter()
    intermediate_compatible_counts: Counter[int] = Counter()
    candidates: list[Candidate] = []
    for stage_source, stage_intermediate in stage_entries:
        # Stop before len(stage_source): the ST phrase must have material
        # before the overlap or the longer semantic rule starts at the same
        # position and wins normal longest-match precedence.
        for overlap_length in range(
            MINIMUM_OVERLAP,
            len(stage_source),
        ):
            shared_source = stage_source[-overlap_length:]
            for semantic, indexed_length in prefixes.get(
                shared_source,
                (),
            ):
                if indexed_length != overlap_length:
                    raise AssertionError("prefix index length drift")
                raw_overlap_counts[overlap_length] += 1
                tail_intermediate = raw_stage.convert(
                    semantic.source[overlap_length:]
                )
                joined_intermediate = (
                    stage_intermediate + tail_intermediate
                )
                if not joined_intermediate.endswith(
                    semantic.intermediate
                ):
                    continue
                intermediate_compatible_counts[overlap_length] += 1

                boundary_output = (
                    effective_regional.convert(stage_intermediate)
                    + effective_regional.convert(tail_intermediate)
                )
                composed_output = effective_regional.convert(
                    joined_intermediate
                )
                candidates.append(
                    Candidate(
                        context=(
                            stage_source
                            + semantic.source[overlap_length:]
                        ),
                        stage_source=stage_source,
                        stage_intermediate=stage_intermediate,
                        semantic_source=semantic.source,
                        semantic_intermediate=semantic.intermediate,
                        overlap_length=overlap_length,
                        tail_intermediate=tail_intermediate,
                        boundary_output=boundary_output,
                        composed_output=composed_output,
                    )
                )

    candidates.sort(
        key=lambda row: (
            row.context,
            row.stage_source,
            row.semantic_source,
            row.overlap_length,
            row.boundary_output,
            row.composed_output,
        )
    )
    keys = [candidate.key for candidate in candidates]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate structural stage-overlap candidate")
    return (
        dict(sorted(raw_overlap_counts.items())),
        dict(sorted(intermediate_compatible_counts.items())),
        tuple(candidates),
    )


def bind_actual_outputs(
    candidates: tuple[Candidate, ...],
    *,
    production: StagedReferenceConverter,
    raw_stage: LongestMatchConverter,
    effective_regional: LongestMatchConverter,
) -> tuple[Candidate, ...]:
    outputs: dict[str, tuple[str, str]] = {}
    bound = []
    for candidate in candidates:
        actual = outputs.get(candidate.context)
        if actual is None:
            actual = (
                production.convert(candidate.context),
                effective_regional.convert(
                    raw_stage.convert(candidate.context)
                ),
            )
            outputs[candidate.context] = actual
        bound.append(
            replace(
                candidate,
                actual_boundary_output=actual[0],
                actual_composed_output=actual[1],
            )
        )
    return tuple(bound)


def classify_candidates(
    candidates: tuple[Candidate, ...],
    *,
    curated_cases: dict[tuple[str, str, str, int], CuratedCase],
    family_policies: tuple[FamilyPolicy, ...],
) -> dict[tuple[str, str, str, int], str]:
    decisions: dict[tuple[str, str, str, int], str] = {}
    for candidate in candidates:
        matching = [
            policy
            for policy in family_policies
            if (
                policy.semantic_source == candidate.semantic_source
                and candidate.overlap_length >= policy.minimum_overlap
            )
        ]
        family_decisions = {policy.decision for policy in matching}
        if len(family_decisions) > 1:
            raise ValueError(
                f"{candidate.key!r}: conflicting family policies"
            )
        family_decision = (
            next(iter(family_decisions))
            if family_decisions
            else None
        )
        explicit = curated_cases.get(candidate.key)
        # A family policy is a conservative default for unreviewed synthetic
        # joins. A reviewed natural-language case is more specific evidence
        # and therefore intentionally takes precedence.
        decision = (
            explicit.decision
            if explicit is not None
            else family_decision
        )
        if decision is not None:
            decisions[candidate.key] = decision
    return decisions


def family_policy_exceptions(
    candidates: tuple[Candidate, ...],
    *,
    curated_cases: dict[tuple[str, str, str, int], CuratedCase],
    family_policies: tuple[FamilyPolicy, ...],
) -> tuple[dict[str, object], ...]:
    rows = []
    for candidate in candidates:
        explicit = curated_cases.get(candidate.key)
        if explicit is None:
            continue
        matching = [
            policy
            for policy in family_policies
            if (
                policy.semantic_source == candidate.semantic_source
                and candidate.overlap_length >= policy.minimum_overlap
            )
        ]
        family_decisions = {policy.decision for policy in matching}
        if len(family_decisions) > 1:
            raise ValueError(
                f"{candidate.key!r}: conflicting family policies"
            )
        if not family_decisions:
            continue
        family_decision = next(iter(family_decisions))
        if explicit.decision == family_decision:
            continue
        rows.append(
            {
                "context": candidate.context,
                "stage_source": candidate.stage_source,
                "semantic_source": candidate.semantic_source,
                "overlap_length": candidate.overlap_length,
                "family_decision": family_decision,
                "explicit_decision": explicit.decision,
            }
        )
    return tuple(
        sorted(
            rows,
            key=lambda row: (
                str(row["context"]),
                str(row["stage_source"]),
                str(row["semantic_source"]),
                int(row["overlap_length"]),
            ),
        )
    )


def protected_bridge_entries(
    candidates: tuple[Candidate, ...],
    decisions: dict[tuple[str, str, str, int], str],
    *,
    existing_sources: set[str],
) -> tuple[tuple[str, str], ...]:
    bridges: dict[str, str] = {}
    for candidate in candidates:
        if decisions.get(candidate.key) != "protect":
            continue
        target = (
            candidate.actual_composed_output
            or candidate.composed_output
        )
        boundary = (
            candidate.actual_boundary_output
            or candidate.boundary_output
        )
        if boundary == target:
            continue
        previous = bridges.get(candidate.context)
        if previous is not None and previous != target:
            raise ValueError(
                f"{candidate.context!r}: protected overlap targets conflict"
            )
        if candidate.context not in existing_sources:
            bridges[candidate.context] = target
    return tuple(
        sorted(
            bridges.items(),
            key=lambda item: (-len(item[0]), item[0]),
        )
    )


def derive_direct_final_overlaps(
    direct_final_entries: list[tuple[str, str]],
    semantic_overrides: list[SemanticOverride],
) -> tuple[DirectFinalOverlap, ...]:
    rows = []
    for direct_source, direct_target in direct_final_entries:
        for semantic in semantic_overrides:
            for overlap_length in range(
                MINIMUM_OVERLAP,
                min(len(direct_source), len(semantic.source)),
            ):
                if (
                    direct_source[-overlap_length:]
                    != semantic.source[:overlap_length]
                ):
                    continue
                rows.append(
                    DirectFinalOverlap(
                        context=(
                            direct_source
                            + semantic.source[overlap_length:]
                        ),
                        direct_source=direct_source,
                        direct_target=direct_target,
                        semantic_source=semantic.source,
                        overlap_length=overlap_length,
                    )
                )
    return tuple(
        sorted(
            rows,
            key=lambda row: (
                row.context,
                row.direct_source,
                row.semantic_source,
                row.overlap_length,
            ),
        )
    )


def derive_reachable_regional_patterns(
    *,
    raw_stage: LongestMatchConverter,
    regional_entries: list[tuple[str, str]],
    phrase_overrides: list[SemanticOverride],
    regression_entries: list[tuple[str, str]],
    effective_regional: LongestMatchConverter,
) -> tuple[
    tuple[SemanticOverride, ...],
    int,
    tuple[tuple[str, str], ...],
]:
    """Map every live regional phrase back to reviewed Simplified sources.

    Frozen regional rules use the complete frozen regression table as their
    source-domain preimage. Manual rules use their authoritative Simplified
    source directly. A frozen regional entry with no frozen source preimage is
    recorded as unreachable instead of inventing a Simplified spelling.
    """
    manual_by_intermediate = {
        row.intermediate: row
        for row in phrase_overrides
    }
    preimages: dict[str, dict[str, str]] = defaultdict(dict)
    for source, target in regression_entries:
        intermediate = raw_stage.convert(source)
        previous = preimages[intermediate].get(source)
        if previous is not None and previous != target:
            raise ValueError(
                f"{source!r}: conflicting frozen regression targets"
            )
        preimages[intermediate][source] = target

    patterns: dict[str, SemanticOverride] = {}
    frozen_pattern_count = 0
    unreachable: list[tuple[str, str]] = []
    effective_targets = dict(regional_entries)
    effective_targets.update(
        {
            row.intermediate: row.target
            for row in phrase_overrides
        }
    )
    for intermediate, target in sorted(effective_targets.items()):
        sources = preimages.get(intermediate, {})
        manual = manual_by_intermediate.get(intermediate)
        if not sources and manual is None:
            unreachable.append((intermediate, target))
            continue
        expected = effective_regional.convert(intermediate)
        if expected != target:
            raise ValueError(
                f"regional rule {intermediate!r} is not effective"
            )
        for source, regression_target in sorted(sources.items()):
            if manual is None and regression_target != expected:
                raise ValueError(
                    f"{source!r}: frozen regression target "
                    f"{regression_target!r} disagrees with live regional "
                    f"target {expected!r}"
                )
            row = SemanticOverride(
                source=source,
                target=target,
                intermediate=intermediate,
                origin=(
                    "manual-regional-alias"
                    if manual is not None
                    else "frozen-regional"
                ),
            )
            previous = patterns.get(source)
            if previous is not None and previous != row:
                raise ValueError(
                    f"{source!r}: conflicting regional source patterns"
                )
            patterns[source] = row
            if manual is None:
                frozen_pattern_count += 1

    for row in phrase_overrides:
        manual = SemanticOverride(
            source=row.source,
            target=row.target,
            intermediate=row.intermediate,
            origin="manual",
        )
        previous = patterns.get(row.source)
        if (
            previous is not None
            and (
                previous.target != manual.target
                or previous.intermediate != manual.intermediate
            )
        ):
            raise ValueError(
                f"{row.source!r}: manual rule conflicts with frozen "
                "regional source pattern"
            )
        patterns[row.source] = manual

    ordered = tuple(
        sorted(
            patterns.values(),
            key=lambda row: (
                -len(row.source),
                row.source,
                row.origin,
                row.target,
            ),
        )
    )
    return (
        ordered,
        frozen_pattern_count,
        tuple(sorted(unreachable)),
    )


def derive_repository_audit(
    *,
    cases_path: Path = DEFAULT_CASES,
    family_policies_path: Path = DEFAULT_FAMILY_POLICIES,
) -> DerivedAudit:
    stage_entries = read_pair_tsv(ROOT / "rules" / "ST" / "phrases.tsv")
    stage_characters = dict(
        read_pair_tsv(ROOT / "rules" / "ST" / "characters.tsv")
    )
    regional_entries = read_pair_tsv(
        ROOT / "rules" / "TWP" / "regional-phrases.tsv"
    )
    regional_characters = dict(
        read_pair_tsv(
            ROOT / "rules" / "TWP" / "regional-characters.tsv"
        )
    )
    overrides = read_pair_tsv(ROOT / "rules" / "TWP" / "overrides.tsv")
    direct_character_entries = read_pair_tsv(
        ROOT / "tests" / "direct_character_cases.tsv"
    )
    direct_character_rules = dict(direct_character_entries)
    override_rules = dict(overrides)
    if any(
        override_rules.get(source) != target
        for source, target in direct_character_entries
    ):
        raise ValueError(
            "direct-character registry disagrees with semantic overrides"
        )

    raw_stage = LongestMatchConverter(stage_entries, stage_characters)
    phrase_triplets = [
        SemanticOverride(
            source=source,
            target=target,
            intermediate=raw_stage.convert(source),
            origin="manual",
        )
        for source, target in overrides
        if source not in direct_character_rules
    ]
    regional_override_entries = [
        (row.intermediate, row.target)
        for row in phrase_triplets
    ]
    validate_unique_intermediates(regional_override_entries)
    effective_regional_entries = effective_phrase_entries(
        regional_entries,
        regional_override_entries,
    )
    effective_regional = LongestMatchConverter(
        effective_regional_entries,
        regional_characters,
    )
    regression_entries = read_pair_tsv(
        ROOT / "rules" / "TWP" / "regression-phrases.tsv"
    )
    (
        regional_patterns,
        frozen_regional_pattern_count,
        unreachable_regional_entries,
    ) = derive_reachable_regional_patterns(
        raw_stage=raw_stage,
        regional_entries=regional_entries,
        phrase_overrides=phrase_triplets,
        regression_entries=regression_entries,
        effective_regional=effective_regional,
    )
    curated_cases = read_curated_cases(cases_path)
    family_policies = read_family_policies(family_policies_path)

    unsupported_stage_sources = {
        source
        for source, _ in read_pair_tsv(
            ROOT / "rules" / "ST" / "unsupported-phrases.tsv"
        )
    }
    direct_final_entries = [
        (source, target)
        for source, target in regression_entries
        if source in unsupported_stage_sources
    ]
    direct_final_overlaps = derive_direct_final_overlaps(
        direct_final_entries,
        list(regional_patterns),
    )

    def production_for(
        bridges: tuple[tuple[str, str], ...],
    ) -> tuple[
        StagedReferenceConverter,
        list[tuple[str, str]],
        LongestMatchConverter,
    ]:
        bridge_triplets = [
            SemanticOverride(
                source=source,
                target=target,
                intermediate=raw_stage.convert(source),
                origin="stage-overlap-bridge",
            )
            for source, target in bridges
        ]
        all_phrase_triplets = [*phrase_triplets, *bridge_triplets]
        stage = effective_phrase_entries(
            stage_entries,
            [
                (row.source, row.intermediate)
                for row in all_phrase_triplets
            ],
        )
        regional_overrides = [
            (row.intermediate, row.target)
            for row in all_phrase_triplets
        ]
        validate_unique_intermediates(regional_overrides)
        regional = effective_phrase_entries(
            regional_entries,
            regional_overrides,
        )
        regional_converter = LongestMatchConverter(
            regional,
            regional_characters,
        )
        return (
            StagedReferenceConverter(
                stage_phrase_entries=stage,
                stage_character_rules=stage_characters,
                regional_phrase_entries=regional,
                regional_character_rules=regional_characters,
                direct_final_entries=direct_final_entries,
                direct_final_character_rules=direct_character_rules,
            ),
            stage,
            regional_converter,
        )

    base_production, _, _ = production_for(())
    bridge_entries: tuple[tuple[str, str], ...] = ()
    bridge_iteration_counts: list[int] = []
    for _ in range(16):
        production, effective_stage, production_regional = (
            production_for(bridge_entries)
        )
        (
            raw_overlap_count,
            intermediate_compatible_count,
            candidates,
        ) = derive_candidates(
            stage_entries=effective_stage,
            raw_stage=raw_stage,
            effective_regional=production_regional,
            semantic_overrides=list(regional_patterns),
        )
        candidates = bind_actual_outputs(
            candidates,
            production=production,
            raw_stage=raw_stage,
            effective_regional=production_regional,
        )
        all_decisions = classify_candidates(
            candidates,
            curated_cases=curated_cases,
            family_policies=family_policies,
        )
        curated_keys = set(curated_cases)
        candidates = tuple(
            candidate
            for candidate in candidates
            if (
                candidate.actual_boundary_output
                != candidate.actual_composed_output
                or candidate.key in curated_keys
                or all_decisions.get(candidate.key) == "protect"
            )
        )
        candidate_keys = {candidate.key for candidate in candidates}
        decisions = {
            key: decision
            for key, decision in all_decisions.items()
            if key in candidate_keys
        }
        desired_bridges = protected_bridge_entries(
            candidates,
            decisions,
            existing_sources=set(override_rules),
        )
        current = dict(bridge_entries)
        additions = 0
        for source, target in desired_bridges:
            previous = current.get(source)
            if previous is not None and previous != target:
                raise ValueError(
                    f"{source!r}: stage-overlap bridge target changed "
                    "during closure"
                )
            if previous is None:
                current[source] = target
                additions += 1
        bridge_iteration_counts.append(additions)
        if additions == 0:
            break
        bridge_entries = tuple(
            sorted(
                current.items(),
                key=lambda item: (-len(item[0]), item[0]),
            )
        )
    else:
        raise ValueError("stage-overlap bridge closure did not converge")

    return DerivedAudit(
        manual_semantic_override_count=len(phrase_triplets),
        regional_pattern_count=len(regional_patterns),
        frozen_regional_pattern_count=frozen_regional_pattern_count,
        regional_patterns=regional_patterns,
        unreachable_regional_entries=unreachable_regional_entries,
        raw_overlap_counts=raw_overlap_count,
        intermediate_compatible_counts=intermediate_compatible_count,
        candidates=candidates,
        base_production=base_production,
        production=production,
        family_policies=family_policies,
        decisions=decisions,
        bridge_entries=bridge_entries,
        bridge_iteration_counts=tuple(bridge_iteration_counts),
        direct_final_overlaps=direct_final_overlaps,
    )


def effective_semantic_entries(
    audit: DerivedAudit | None = None,
) -> list[tuple[str, str]]:
    """Return the single reviewed override set used by every producer."""
    derived = audit or derive_repository_audit()
    manual = read_pair_tsv(ROOT / "rules" / "TWP" / "overrides.tsv")
    manual_sources = set(dict(manual))
    duplicate_sources = manual_sources & set(dict(derived.bridge_entries))
    if duplicate_sources:
        raise ValueError(
            "generated stage-overlap bridges duplicate manual sources: "
            + ", ".join(sorted(duplicate_sources))
        )
    combined = [*manual, *derived.bridge_entries]
    if len(dict(combined)) != len(combined):
        raise ValueError("effective semantic entries contain duplicates")
    return combined


def inventory_bytes(candidates: tuple[Candidate, ...]) -> bytes:
    return (
        json.dumps(
            [asdict(candidate) for candidate in candidates],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def curated_inventory_bytes(
    cases: dict[tuple[str, str, str, int], CuratedCase],
) -> bytes:
    return (
        json.dumps(
            [
                asdict(cases[key])
                for key in sorted(cases)
            ],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def family_policy_inventory_bytes(
    policies: tuple[FamilyPolicy, ...],
) -> bytes:
    return (
        json.dumps(
            [asdict(policy) for policy in policies],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def bridge_inventory_bytes(
    bridges: tuple[tuple[str, str], ...],
) -> bytes:
    return (
        json.dumps(
            list(bridges),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def dataclass_inventory_bytes(rows: tuple[object, ...]) -> bytes:
    return (
        json.dumps(
            [asdict(row) for row in rows],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def pair_inventory_bytes(rows: tuple[tuple[str, str], ...]) -> bytes:
    return (
        json.dumps(
            list(rows),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def current_input_hashes(
    *,
    cases_path: Path = DEFAULT_CASES,
    family_policies_path: Path = DEFAULT_FAMILY_POLICIES,
) -> dict[str, str]:
    selected_paths = {
        "tests/stage_overlap_cases.tsv": cases_path,
        "tests/stage_overlap_family_policies.tsv": family_policies_path,
    }
    return {
        path: sha256_file(selected_paths.get(path, ROOT / path))
        for path in BASELINE_INPUTS
    }


def expected_baseline(
    audit: DerivedAudit,
    cases_path: Path = DEFAULT_CASES,
    family_policies_path: Path = DEFAULT_FAMILY_POLICIES,
) -> dict[str, object]:
    contexts = {candidate.context for candidate in audit.candidates}
    curated_cases = read_curated_cases(cases_path)
    candidate_keys = {candidate.key for candidate in audit.candidates}
    protected_count = sum(
        case.decision == "protect"
        for case in curated_cases.values()
    )
    policy_exceptions = family_policy_exceptions(
        audit.candidates,
        curated_cases=curated_cases,
        family_policies=audit.family_policies,
    )
    buckets = {}
    for name, predicate in (
        ("overlap-1", lambda length: length == 1),
        ("overlap-2-plus", lambda length: length >= 2),
    ):
        candidates = tuple(
            candidate
            for candidate in audit.candidates
            if predicate(candidate.overlap_length)
        )
        buckets[name] = {
            "raw_overlap_count": sum(
                count
                for length, count in audit.raw_overlap_counts.items()
                if predicate(length)
            ),
            "intermediate_compatible_count": sum(
                count
                for length, count
                in audit.intermediate_compatible_counts.items()
                if predicate(length)
            ),
            "candidate_count": len(candidates),
            "output_difference_count": sum(
                candidate.actual_boundary_output
                != candidate.actual_composed_output
                for candidate in candidates
            ),
            "already_composed_count": sum(
                candidate.actual_boundary_output
                == candidate.actual_composed_output
                for candidate in candidates
            ),
            "context_count": len(
                {candidate.context for candidate in candidates}
            ),
            "inventory_sha256": hashlib.sha256(
                inventory_bytes(candidates)
            ).hexdigest(),
            "classified_count": sum(
                candidate.key in audit.decisions
                for candidate in candidates
            ),
            "protected_count": sum(
                audit.decisions.get(candidate.key) == "protect"
                for candidate in candidates
            ),
            "accepted_boundary_count": sum(
                audit.decisions.get(candidate.key) == "accept-boundary"
                for candidate in candidates
            ),
            "unclassified_count": sum(
                candidate.key not in audit.decisions
                for candidate in candidates
            ),
            "unclassified_output_difference_count": sum(
                candidate.key not in audit.decisions
                and candidate.actual_boundary_output
                != candidate.actual_composed_output
                for candidate in candidates
            ),
        }
    return {
        "schema_version": 4,
        "algorithm": ALGORITHM,
        "minimum_overlap": MINIMUM_OVERLAP,
        "manual_phrase_override_count": (
            audit.manual_semantic_override_count
        ),
        "regional_pattern_count": audit.regional_pattern_count,
        "frozen_regional_pattern_count": (
            audit.frozen_regional_pattern_count
        ),
        "regional_pattern_inventory_sha256": hashlib.sha256(
            dataclass_inventory_bytes(audit.regional_patterns)
        ).hexdigest(),
        "unreachable_regional_entry_count": len(
            audit.unreachable_regional_entries
        ),
        "unreachable_regional_inventory_sha256": hashlib.sha256(
            pair_inventory_bytes(audit.unreachable_regional_entries)
        ).hexdigest(),
        "raw_overlap_count": audit.raw_overlap_count,
        "intermediate_compatible_count": (
            audit.intermediate_compatible_count
        ),
        "candidate_count": len(audit.candidates),
        "output_difference_candidate_count": sum(
            candidate.actual_boundary_output
            != candidate.actual_composed_output
            for candidate in audit.candidates
        ),
        "already_composed_candidate_count": sum(
            candidate.actual_boundary_output
            == candidate.actual_composed_output
            for candidate in audit.candidates
        ),
        "context_count": len(contexts),
        "inventory_sha256": hashlib.sha256(
            inventory_bytes(audit.candidates)
        ).hexdigest(),
        "curated_case_count": len(curated_cases),
        "curated_protected_count": protected_count,
        "curated_inventory_sha256": hashlib.sha256(
            curated_inventory_bytes(curated_cases)
        ).hexdigest(),
        "family_policy_count": len(audit.family_policies),
        "family_policy_inventory_sha256": hashlib.sha256(
            family_policy_inventory_bytes(audit.family_policies)
        ).hexdigest(),
        "family_policy_exception_count": len(policy_exceptions),
        "family_policy_exception_inventory_sha256": hashlib.sha256(
            (
                json.dumps(
                    policy_exceptions,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                + "\n"
            ).encode("utf-8")
        ).hexdigest(),
        "classified_candidate_count": len(audit.decisions),
        "protected_candidate_count": sum(
            decision == "protect"
            for decision in audit.decisions.values()
        ),
        "accepted_boundary_candidate_count": sum(
            decision == "accept-boundary"
            for decision in audit.decisions.values()
        ),
        "unclassified_candidate_count": len(
            candidate_keys - set(audit.decisions)
        ),
        "unclassified_output_difference_candidate_count": sum(
            candidate.key not in audit.decisions
            and candidate.actual_boundary_output
            != candidate.actual_composed_output
            for candidate in audit.candidates
        ),
        "generated_bridge_count": len(audit.bridge_entries),
        "generated_bridge_sha256": hashlib.sha256(
            bridge_inventory_bytes(audit.bridge_entries)
        ).hexdigest(),
        "bridge_iteration_additions": list(
            audit.bridge_iteration_counts
        ),
        "direct_final_overlap_count": len(
            audit.direct_final_overlaps
        ),
        "direct_final_multichar_overlap_count": sum(
            row.overlap_length >= 2
            for row in audit.direct_final_overlaps
        ),
        "direct_final_overlap_inventory_sha256": hashlib.sha256(
            dataclass_inventory_bytes(audit.direct_final_overlaps)
        ).hexdigest(),
        "overlap_buckets": buckets,
        "input_sha256": current_input_hashes(
            cases_path=cases_path,
            family_policies_path=family_policies_path,
        ),
    }


def validate_baseline(
    path: Path,
    expected: dict[str, object],
) -> list[str]:
    try:
        actual = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return [f"cannot read stage-overlap baseline: {error}"]
    if actual != expected:
        return [
            "stage-overlap inventory changed; review the derived candidates "
            "and update count/SHA baseline intentionally",
            "expected current snapshot: "
            + json.dumps(
                expected,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        ]
    return []


def validate_curated_cases(
    *,
    path: Path,
    semantic_cases_path: Path,
    audit: DerivedAudit,
) -> tuple[list[str], int, int]:
    errors: list[str] = []
    cases = read_curated_cases(path)
    candidates = {
        candidate.key: candidate
        for candidate in audit.candidates
    }
    semantic_cases = read_stage_overlap_semantic_cases(
        semantic_cases_path
    )
    protected_count = 0

    for key, case in cases.items():
        candidate = candidates.get(key)
        if candidate is None:
            errors.append(f"stale curated stage-overlap case {key!r}")
            continue
        expected = (
            candidate.actual_composed_output
            if case.decision == "protect"
            else candidate.actual_boundary_output
        )
        if case.expected != expected:
            errors.append(
                f"{case.context!r}: {case.decision} expected "
                f"{expected!r}, case records {case.expected!r}"
            )
        actual = audit.production.convert(case.context)
        if actual != case.expected:
            errors.append(
                f"{case.context!r}: production expected "
                f"{case.expected!r}, got {actual!r}"
            )
        semantic_case = semantic_cases.get(case.context)
        if semantic_case is None:
            errors.append(
                f"{case.context!r}: missing semantic_cases.tsv "
                "stage-overlap regression"
            )
        elif semantic_case != (case.expected, case.rationale):
            errors.append(
                f"{case.context!r}: semantic_cases.tsv expected/rationale "
                "disagrees with curated overlap case"
            )
        if case.decision == "protect":
            protected_count += 1

    curated_contexts = {case.context for case in cases.values()}
    for context in sorted(set(semantic_cases) - curated_contexts):
        errors.append(
            f"{context!r}: semantic stage-overlap case has no structural "
            "case record"
        )
    return errors, protected_count, len(cases)


def self_test() -> None:
    stage_entries = [("智慧系统", "智慧系統")]
    stage_characters = {"统": "統", "进": "進"}
    raw_stage = LongestMatchConverter(
        stage_entries,
        stage_characters,
    )
    semantic = SemanticOverride(
        source="系统进程",
        target="系統處理程序",
        intermediate="系統進程",
    )
    regional_entries = [
        (semantic.intermediate, semantic.target),
    ]
    regional = LongestMatchConverter(regional_entries, {})
    raw_counts, compatible_counts, candidates = derive_candidates(
        stage_entries=stage_entries,
        raw_stage=raw_stage,
        effective_regional=regional,
        semantic_overrides=[semantic],
    )
    assert raw_counts == {2: 1}
    assert compatible_counts == {2: 1}
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.context == "智慧系统进程"
    assert candidate.overlap_length == 2
    assert candidate.boundary_output == "智慧系統進程"
    assert candidate.composed_output == "智慧系統處理程序"
    curated = CuratedCase(
        variant="TWP",
        context=candidate.context,
        stage_source=candidate.stage_source,
        semantic_source=candidate.semantic_source,
        overlap_length=candidate.overlap_length,
        decision="protect",
        expected=candidate.composed_output,
        rationale="reviewed natural technology context",
    )
    conservative_family = FamilyPolicy(
        variant="TWP",
        semantic_source=candidate.semantic_source,
        minimum_overlap=2,
        decision="accept-boundary",
        rationale="unreviewed synthetic joins stay conservative",
    )
    decisions = classify_candidates(
        candidates,
        curated_cases={curated.key: curated},
        family_policies=(conservative_family,),
    )
    assert decisions[candidate.key] == "protect"
    assert len(
        family_policy_exceptions(
            candidates,
            curated_cases={curated.key: curated},
            family_policies=(conservative_family,),
        )
    ) == 1

    production_without_fix = StagedReferenceConverter(
        stage_phrase_entries=effective_phrase_entries(
            stage_entries,
            [(semantic.source, semantic.intermediate)],
        ),
        stage_character_rules=stage_characters,
        regional_phrase_entries=regional_entries,
        regional_character_rules={},
    )
    assert (
        production_without_fix.convert(candidate.context)
        == candidate.boundary_output
    )
    production_with_fix = StagedReferenceConverter(
        stage_phrase_entries=effective_phrase_entries(
            stage_entries,
            [
                (semantic.source, semantic.intermediate),
                (candidate.context, "智慧系統進程"),
            ],
        ),
        stage_character_rules=stage_characters,
        regional_phrase_entries=effective_phrase_entries(
            regional_entries,
            [("智慧系統進程", candidate.composed_output)],
        ),
        regional_character_rules={},
    )
    assert (
        production_with_fix.convert(candidate.context)
        == candidate.composed_output
    )

    reordered = derive_candidates(
        stage_entries=list(reversed(stage_entries)),
        raw_stage=raw_stage,
        effective_regional=regional,
        semantic_overrides=[semantic],
    )[2]
    assert inventory_bytes(candidates) == inventory_bytes(reordered)

    single_stage_entries = [("关系", "關係")]
    single_semantic = SemanticOverride(
        source="系统进程",
        target="系統處理程序",
        intermediate="系統進程",
    )
    single_raw = LongestMatchConverter(
        single_stage_entries,
        {"统": "統", "进": "進"},
    )
    single_regional = LongestMatchConverter(
        [(single_semantic.intermediate, single_semantic.target)],
        {},
    )
    single_raw_counts, single_compatible, single_candidates = (
        derive_candidates(
            stage_entries=single_stage_entries,
            raw_stage=single_raw,
            effective_regional=single_regional,
            semantic_overrides=[single_semantic],
        )
    )
    assert single_raw_counts == {1: 1}
    assert single_compatible == {1: 1}
    assert len(single_candidates) == 1
    assert single_candidates[0].context == "关系统进程"
    print("stage-overlap self-test: PASS")


def audit_repository(
    *,
    baseline_path: Path = DEFAULT_BASELINE,
    cases_path: Path = DEFAULT_CASES,
    family_policies_path: Path = DEFAULT_FAMILY_POLICIES,
    semantic_cases_path: Path = DEFAULT_SEMANTIC_CASES,
    fail_on_unclassified: bool = False,
    fail_on_unclassified_multichar: bool = False,
    derived_audit: DerivedAudit | None = None,
) -> AuditResult:
    audit = derived_audit or derive_repository_audit(
        cases_path=cases_path,
        family_policies_path=family_policies_path,
    )
    baseline = expected_baseline(
        audit,
        cases_path,
        family_policies_path,
    )
    errors = validate_baseline(baseline_path, baseline)
    case_errors, _, curated_count = validate_curated_cases(
        path=cases_path,
        semantic_cases_path=semantic_cases_path,
        audit=audit,
    )
    errors.extend(case_errors)

    candidate_by_key = {
        candidate.key: candidate
        for candidate in audit.candidates
    }
    context_decisions: dict[str, str] = {}
    for key, decision in audit.decisions.items():
        candidate = candidate_by_key[key]
        previous = context_decisions.get(candidate.context)
        if previous is not None and previous != decision:
            errors.append(
                f"{candidate.context!r}: conflicting overlap decisions"
            )
            continue
        context_decisions[candidate.context] = decision
        expected = (
            candidate.actual_composed_output
            if decision == "protect"
            else candidate.actual_boundary_output
        )
        actual = audit.production.convert(candidate.context)
        if actual != expected:
            errors.append(
                f"{candidate.context!r}: {decision} decision expected "
                f"{expected!r}, production returned {actual!r}"
            )

    protected_targets: dict[str, str] = {}
    for key, decision in audit.decisions.items():
        if decision != "protect":
            continue
        candidate = candidate_by_key[key]
        previous = protected_targets.get(candidate.context)
        target = candidate.actual_composed_output
        if previous is not None and previous != target:
            errors.append(
                f"{candidate.context!r}: protected candidates disagree on "
                "the composed target"
            )
        else:
            protected_targets[candidate.context] = target
    for source, target in audit.bridge_entries:
        protected_target = protected_targets.get(source)
        if protected_target != target:
            errors.append(
                f"{source!r}: generated bridge {target!r} is not backed by "
                f"a live protected candidate ({protected_target!r})"
            )
        base_output = audit.base_production.convert(source)
        if base_output == target:
            errors.append(
                f"{source!r}: generated bridge is redundant against the "
                "bridge-free production reference"
            )
        final_output = audit.production.convert(source)
        if final_output != target:
            errors.append(
                f"{source!r}: generated bridge expected {target!r}, "
                f"production returned {final_output!r}"
            )

    if any(
        row.overlap_length >= 2
        for row in audit.direct_final_overlaps
    ):
        errors.append(
            "direct-final rules have multi-character overlaps with live "
            "regional source patterns"
        )

    candidate_keys = {
        candidate.key
        for candidate in audit.candidates
    }
    unclassified_keys = {
        candidate.key
        for candidate in audit.candidates
        if (
            candidate.key not in audit.decisions
            and candidate.actual_boundary_output
            != candidate.actual_composed_output
        )
    }
    unclassified_count = len(unclassified_keys)
    unclassified_multichar_count = sum(
        candidate.overlap_length >= 2
        and candidate.key in unclassified_keys
        for candidate in audit.candidates
    )
    for policy in audit.family_policies:
        if not any(
            candidate.semantic_source == policy.semantic_source
            and candidate.overlap_length >= policy.minimum_overlap
            for candidate in audit.candidates
        ):
            errors.append(
                "family policy matches no live structural candidate: "
                f"{policy.semantic_source!r}"
            )
    if fail_on_unclassified and unclassified_count:
        errors.append(
            f"{unclassified_count} structural candidates still have no "
            "curated protect/accept-boundary decision"
        )
    if (
        fail_on_unclassified_multichar
        and unclassified_multichar_count
    ):
        errors.append(
            f"{unclassified_multichar_count} multi-character structural "
            "candidates still have no family or curated decision"
        )
    return AuditResult(
        candidate_count=len(audit.candidates),
        context_count=len(
            {candidate.context for candidate in audit.candidates}
        ),
        curated_count=curated_count,
        protected_count=sum(
            decision == "protect"
            for decision in audit.decisions.values()
        ),
        accepted_boundary_count=sum(
            decision == "accept-boundary"
            for decision in audit.decisions.values()
        ),
        unclassified_count=unclassified_count,
        unclassified_multichar_count=unclassified_multichar_count,
        baseline=baseline,
        errors=tuple(errors),
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline",
        type=Path,
        default=DEFAULT_BASELINE,
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=DEFAULT_CASES,
    )
    parser.add_argument(
        "--family-policies",
        type=Path,
        default=DEFAULT_FAMILY_POLICIES,
    )
    parser.add_argument(
        "--semantic-cases",
        type=Path,
        default=DEFAULT_SEMANTIC_CASES,
    )
    parser.add_argument(
        "--print-baseline",
        action="store_true",
        help="print the current reviewed-baseline payload without writing it",
    )
    parser.add_argument(
        "--fail-on-unclassified",
        action="store_true",
        help="fail until every structural candidate has a curated decision",
    )
    parser.add_argument(
        "--fail-on-unclassified-multichar",
        action="store_true",
        help=(
            "fail when any overlap of two or more characters lacks a "
            "family or curated decision"
        ),
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run dependency-free synthetic checks and exit",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.self_test:
        self_test()
        return 0

    audit = derive_repository_audit(
        cases_path=args.cases,
        family_policies_path=args.family_policies,
    )
    baseline = expected_baseline(
        audit,
        args.cases,
        args.family_policies,
    )
    if args.print_baseline:
        print(
            json.dumps(
                baseline,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    result = audit_repository(
        baseline_path=args.baseline,
        cases_path=args.cases,
        family_policies_path=args.family_policies,
        semantic_cases_path=args.semantic_cases,
        fail_on_unclassified=args.fail_on_unclassified,
        fail_on_unclassified_multichar=(
            args.fail_on_unclassified_multichar
        ),
        derived_audit=audit,
    )

    family_counts = Counter(
        candidate.semantic_source
        for candidate in audit.candidates
    )
    family_summary = ", ".join(
        f"{source}={count}"
        for source, count in family_counts.most_common(5)
    )
    print(
        "stage-overlap audit: "
        f"manual_phrases={audit.manual_semantic_override_count}, "
        f"regional_patterns={audit.regional_pattern_count}, "
        f"raw={audit.raw_overlap_count}, "
        f"compatible={audit.intermediate_compatible_count}, "
        f"candidates={result.candidate_count}, "
        f"contexts={result.context_count}, "
        f"curated={result.curated_count}, "
        f"protected={result.protected_count}, "
        f"accepted={result.accepted_boundary_count}, "
        f"unclassified={result.unclassified_count}, "
        f"bridges={len(audit.bridge_entries)}, "
        f"direct_final_overlaps={len(audit.direct_final_overlaps)}"
    )
    for bucket, record in baseline["overlap_buckets"].items():
        print(
            f"{bucket}: raw={record['raw_overlap_count']}, "
            f"compatible={record['intermediate_compatible_count']}, "
            f"candidates={record['candidate_count']}, "
            f"contexts={record['context_count']}"
        )
    print("largest structural families: " + family_summary)
    if result.errors:
        for error in result.errors:
            print(f"ERROR: {error}")
        return 1
    print("stage-overlap audit: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
