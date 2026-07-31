#!/usr/bin/env python3
"""Audit ST phrases that can shadow conservative TWP overrides.

The font converter gives a complete ST phrase priority over a shorter direct
override.  Its intermediate target is then passed through the TWP dictionary.
That is intentional for phrases such as ``面向对象`` but dangerous for phrases
such as ``托运行李``: the shorter conservative ``运行 -> 運行`` rule never gets
a chance to protect the text.

This gate derives conservative overrides from the live rules, discovers every
longer ST phrase that can shadow them, and requires an exact allow/review entry.
New or changed upstream phrases therefore fail closed instead of silently
inheriting a context-free TWP conversion.
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from conversion_pipeline import (
    LongestMatchConverter,
    StagedReferenceConverter,
    effective_phrase_entries,
)


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CLASSIFICATIONS = ROOT / "tests" / "stage_shadow_classifications.tsv"
DEFAULT_INCIDENTS = ROOT / "tests" / "competitor_incidents.tsv"
DEFAULT_DIRECT_CHARACTERS = ROOT / "tests" / "direct_character_cases.tsv"
INCIDENT_CATEGORIES = {
    "biology",
    "competitor-regression",
    "context",
    "dialect",
    "legal",
    "medicine",
    "online",
    "onomatopoeia",
    "orthography",
    "overconversion",
    "proper-noun",
    "punctuation",
    "science",
    "segmentation",
    "technology",
    "transport",
}
GITHUB_COMMIT = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class Classification:
    stage_source: str
    conservative_sources: tuple[str, ...]
    decision: str
    expected: str
    rationale: str


@dataclass(frozen=True)
class Shadow:
    stage_source: str
    stage_target: str
    conservative_sources: tuple[str, ...]
    effective_output: str
    protected_by_full_override: bool


@dataclass(frozen=True)
class RegionalOverride:
    source: str
    stage_target: str
    direct_target: str


@dataclass(frozen=True)
class AuditResult:
    override_count: int
    regional_rejecting_count: int
    shadow_count: int
    allow_count: int
    reviews: tuple[str, ...]
    full_override_count: int
    incident_count: int
    errors: tuple[str, ...]


def read_pair_tsv(path: Path) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    seen: dict[str, str] = {}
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
        previous = seen.get(source)
        if previous is not None:
            raise ValueError(
                f"{path}:{line_number}: duplicate source {source!r}"
            )
        seen[source] = target
        rows.append((source, target))
    return rows


def read_classifications(path: Path) -> dict[str, Classification]:
    rows: dict[str, Classification] = {}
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
        source, triggers_text, decision, expected, rationale = columns
        if decision not in {"allow", "review"}:
            raise ValueError(
                f"{path}:{line_number}: decision must be allow or review"
            )
        if source in rows:
            raise ValueError(
                f"{path}:{line_number}: duplicate stage source {source!r}"
            )
        triggers = tuple(
            sorted(
                set(triggers_text.split(",")),
                key=lambda item: (-len(item), item),
            )
        )
        if any(not trigger for trigger in triggers):
            raise ValueError(
                f"{path}:{line_number}: empty conservative source"
            )
        rows[source] = Classification(
            stage_source=source,
            conservative_sources=triggers,
            decision=decision,
            expected=expected,
            rationale=rationale,
        )
    return rows


def validate_incident_reference(
    incident_id: str,
    reference: str,
) -> None:
    """Require a canonical primary GitHub issue, PR, or commit URL.

    The allowlist is deliberately narrow. Adding another upstream is a policy
    change that must update this parser, rather than letting an arbitrary or
    local URL enter release evidence unnoticed.
    """
    parsed = urlsplit(reference)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "github.com"
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
    ):
        raise ValueError(
            f"incident {incident_id!r}: reference must be canonical HTTPS GitHub"
        )

    parts = parsed.path.split("/")
    if len(parts) != 5 or parts[0] != "" or any(not part for part in parts[1:]):
        raise ValueError(
            f"incident {incident_id!r}: reference path is not canonical"
        )
    owner, repository, reference_kind, identifier = parts[1:]
    canonical = (
        f"https://github.com/{owner}/{repository}/"
        f"{reference_kind}/{identifier}"
    )
    if reference != canonical:
        raise ValueError(
            f"incident {incident_id!r}: reference URL is not canonical"
        )

    if (owner, repository) == ("BYVoid", "OpenCC"):
        if reference_kind == "issues" and identifier.isdigit():
            expected_prefix = f"opencc-{identifier}-"
        elif reference_kind == "pull" and identifier.isdigit():
            expected_prefix = f"opencc-pr-{identifier}-"
        elif (
            reference_kind == "commit"
            and GITHUB_COMMIT.fullmatch(identifier) is not None
        ):
            expected_prefix = f"opencc-commit-{identifier[:7]}-"
        else:
            raise ValueError(
                f"incident {incident_id!r}: unsupported OpenCC reference"
            )
    elif (owner, repository) == ("max32002", "swei-fan-sans"):
        if reference_kind != "issues" or not identifier.isdigit():
            raise ValueError(
                f"incident {incident_id!r}: unsupported Swei reference"
            )
        expected_prefix = f"swei-{identifier}-"
    else:
        raise ValueError(
            f"incident {incident_id!r}: repository is not allowlisted"
        )

    if not incident_id.startswith(expected_prefix):
        raise ValueError(
            f"incident {incident_id!r}: ID does not match {reference}"
        )


def read_incidents(path: Path) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    seen_ids: set[str] = set()
    seen_sources: set[tuple[str, str]] = set()
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if not line or line.startswith("#"):
            continue
        columns = line.split("\t")
        if len(columns) != 7 or not all(columns):
            raise ValueError(
                f"{path}:{line_number}: expected seven non-empty TSV columns"
            )
        (
            incident_id,
            variant,
            source,
            expected,
            category,
            reference,
            rationale,
        ) = columns
        if incident_id in seen_ids:
            raise ValueError(
                f"{path}:{line_number}: duplicate incident {incident_id!r}"
            )
        if variant != "TWP":
            raise ValueError(
                f"{path}:{line_number}: unsupported variant {variant!r}"
            )
        if category not in INCIDENT_CATEGORIES:
            raise ValueError(
                f"{path}:{line_number}: unsupported category {category!r}"
            )
        source_key = (variant, source)
        if source_key in seen_sources:
            raise ValueError(
                f"{path}:{line_number}: duplicate source case {source!r}"
            )
        if len(rationale) < 4:
            raise ValueError(
                f"{path}:{line_number}: rationale is too short"
            )
        try:
            validate_incident_reference(incident_id, reference)
        except ValueError as error:
            raise ValueError(f"{path}:{line_number}: {error}") from error
        seen_ids.add(incident_id)
        seen_sources.add(source_key)
        rows.append((incident_id, source, expected))
    return rows


def regional_rejecting_overrides(
    overrides: list[tuple[str, str]],
    stage: LongestMatchConverter,
    regional: LongestMatchConverter,
) -> list[RegionalOverride]:
    """Return manual rules that reject the default regionalized result.

    Most conservative rules preserve the plain ST target exactly.  A few
    equally important semantic defaults deliberately choose a third spelling,
    such as ``信息 -> 訊息`` rather than either ``信息`` or ``資訊``.  Tracking all
    rules that reject the regional result audits the full override table
    without losing those non-identity defaults.
    """
    result: list[RegionalOverride] = []
    for source, target in overrides:
        stage_target = stage.convert(source)
        if target != regional.convert(stage_target):
            result.append(
                RegionalOverride(
                    source=source,
                    stage_target=stage_target,
                    direct_target=target,
                )
            )
    return result


def production_reference(
    *,
    stage_entries: list[tuple[str, str]],
    stage_characters: dict[str, str],
    regional_entries: list[tuple[str, str]],
    regional_characters: dict[str, str],
    overrides: list[tuple[str, str]],
    direct_character_sources: set[str] | None = None,
    direct_final_entries: list[tuple[str, str]] = (),
) -> StagedReferenceConverter:
    """Build the same effective phrase precedence as ``build_fonts.py``.

    The explicit direct-character registry is validated against the locked base
    font by the build and input-coverage gates.  Keeping the registry separate
    lets this semantic preflight mirror production without importing FontTools
    or fetching binary sources.
    """
    raw_stage = LongestMatchConverter(stage_entries, stage_characters)
    direct_sources = direct_character_sources or set()
    phrase_triplets = [
        (source, target, raw_stage.convert(source))
        for source, target in overrides
        if source not in direct_sources
    ]
    effective_stage = effective_phrase_entries(
        stage_entries,
        [
            (source, intermediate)
            for source, _, intermediate in phrase_triplets
        ],
    )
    effective_regional = effective_phrase_entries(
        regional_entries,
        [
            (intermediate, target)
            for _, target, intermediate in phrase_triplets
        ],
    )
    return StagedReferenceConverter(
        stage_phrase_entries=effective_stage,
        stage_character_rules=stage_characters,
        regional_phrase_entries=effective_regional,
        regional_character_rules=regional_characters,
        direct_final_entries=direct_final_entries,
        direct_final_character_rules={
            source: target
            for source, target in overrides
            if source in direct_sources
        },
    )


def derive_shadows(
    stage_entries: list[tuple[str, str]],
    semantic_overrides: list[RegionalOverride],
    production: StagedReferenceConverter,
    overrides: dict[str, str],
) -> dict[str, Shadow]:
    candidates: dict[str, tuple[str, set[str]]] = {}
    for stage_source, stage_target in stage_entries:
        for semantic_override in semantic_overrides:
            source = semantic_override.source
            if (
                len(stage_source) > len(source)
                and source in stage_source
            ):
                entry = candidates.setdefault(
                    stage_source,
                    (stage_target, set()),
                )
                entry[1].add(source)

    shadows: dict[str, Shadow] = {}
    for source, (stage_target, triggers) in candidates.items():
        direct_target = overrides.get(source)
        shadows[source] = Shadow(
            stage_source=source,
            stage_target=stage_target,
            conservative_sources=tuple(
                sorted(triggers, key=lambda item: (-len(item), item))
            ),
            effective_output=production.convert(source),
            protected_by_full_override=direct_target is not None,
        )
    return shadows


def evaluate_classifications(
    shadows: dict[str, Shadow],
    classifications: dict[str, Classification],
    *,
    fail_on_review: bool,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    reviews: list[str] = []

    for source, shadow in shadows.items():
        classification = classifications.get(source)
        if classification is None:
            errors.append(
                f"unclassified stage shadow {source!r}: "
                f"{','.join(shadow.conservative_sources)} -> "
                f"{shadow.effective_output!r}"
            )
            continue
        if (
            classification.conservative_sources
            != shadow.conservative_sources
        ):
            errors.append(
                f"{source!r}: conservative sources changed; expected "
                f"{classification.conservative_sources}, got "
                f"{shadow.conservative_sources}"
            )
        if classification.expected != shadow.effective_output:
            errors.append(
                f"{source!r}: output changed; expected "
                f"{classification.expected!r}, got "
                f"{shadow.effective_output!r}"
            )
        if classification.decision == "review":
            reviews.append(source)

    for source in sorted(set(classifications) - set(shadows)):
        errors.append(f"stale stage-shadow classification {source!r}")

    if fail_on_review and reviews:
        errors.append(
            "stage shadows still marked review: " + ", ".join(reviews)
        )
    return errors, reviews


def evaluate_incidents(
    incidents: list[tuple[str, str, str]],
    converter: StagedReferenceConverter,
) -> list[str]:
    errors: list[str] = []
    for incident_id, source, expected in incidents:
        actual = converter.convert(source)
        if actual != expected:
            errors.append(
                f"competitor incident {incident_id!r}: {source!r} "
                f"expected {expected!r}, got {actual!r}"
            )
    return errors


def self_test() -> None:
    validate_incident_reference(
        "opencc-123-example",
        "https://github.com/BYVoid/OpenCC/issues/123",
    )
    validate_incident_reference(
        "opencc-pr-456-example",
        "https://github.com/BYVoid/OpenCC/pull/456",
    )
    validate_incident_reference(
        "opencc-commit-0123456-example",
        "https://github.com/BYVoid/OpenCC/commit/"
        "0123456789abcdef0123456789abcdef01234567",
    )
    validate_incident_reference(
        "swei-2-example",
        "https://github.com/max32002/swei-fan-sans/issues/2",
    )
    try:
        validate_incident_reference(
            "opencc-123-example",
            "http://github.com/BYVoid/OpenCC/issues/123",
        )
    except ValueError:
        pass
    else:
        raise AssertionError("non-HTTPS incident provenance was accepted")

    stage_entries = [
        ("托运行李", "托運行李"),
        ("面向对象", "面向對象"),
    ]
    stage_characters = {"运": "運", "对": "對"}
    stage = LongestMatchConverter(stage_entries, stage_characters)
    regional = LongestMatchConverter(
        [
            ("面向對象", "物件導向"),
            ("運行", "執行"),
            ("對象", "物件"),
        ],
        {},
    )
    overrides = [("运行", "運行"), ("对象", "對象")]
    production = production_reference(
        stage_entries=stage_entries,
        stage_characters=stage_characters,
        regional_entries=[
            ("面向對象", "物件導向"),
            ("運行", "執行"),
            ("對象", "物件"),
        ],
        regional_characters={},
        overrides=overrides,
        direct_character_sources=set(),
    )
    conservative = regional_rejecting_overrides(
        overrides,
        stage,
        regional,
    )
    shadows = derive_shadows(
        stage_entries,
        conservative,
        production,
        dict(overrides),
    )
    assert set(shadows) == {"托运行李", "面向对象"}

    missing_errors, _ = evaluate_classifications(
        shadows,
        {},
        fail_on_review=False,
    )
    assert len(missing_errors) == 2

    classifications = {
        "托运行李": Classification(
            "托运行李",
            ("运行",),
            "review",
            "托運行李",
            "synthetic unresolved example",
        ),
        "面向对象": Classification(
            "面向对象",
            ("对象",),
            "allow",
            "物件導向",
            "synthetic allowed example",
        ),
    }
    errors, reviews = evaluate_classifications(
        shadows,
        classifications,
        fail_on_review=False,
    )
    assert not errors
    assert reviews == ["托运行李"]

    strict_errors, _ = evaluate_classifications(
        shadows,
        classifications,
        fail_on_review=True,
    )
    assert strict_errors
    print("stage-shadow self-test: PASS")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--classifications",
        type=Path,
        default=DEFAULT_CLASSIFICATIONS,
    )
    parser.add_argument(
        "--incidents",
        type=Path,
        default=DEFAULT_INCIDENTS,
    )
    parser.add_argument(
        "--fail-on-review",
        action="store_true",
        help="fail when any classified shadow still needs semantic review",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run dependency-free synthetic unit checks and exit",
    )
    return parser.parse_args()


def audit_repository(
    classifications_path: Path = DEFAULT_CLASSIFICATIONS,
    incidents_path: Path = DEFAULT_INCIDENTS,
    *,
    fail_on_review: bool = False,
) -> AuditResult:
    """Audit the live repository rules without building or shaping a font."""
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
    overrides = read_pair_tsv(
        ROOT / "rules" / "TWP" / "overrides.tsv"
    )
    direct_character_entries = read_pair_tsv(DEFAULT_DIRECT_CHARACTERS)
    direct_character_rules = dict(direct_character_entries)
    override_rules = dict(overrides)
    if any(
        override_rules.get(source) != target
        for source, target in direct_character_entries
    ):
        raise ValueError(
            "direct-character registry disagrees with semantic overrides"
        )
    unsupported_stage_sources = {
        source
        for source, _ in read_pair_tsv(
            ROOT / "rules" / "ST" / "unsupported-phrases.tsv"
        )
    }
    direct_final_entries = [
        (source, target)
        for source, target in read_pair_tsv(
            ROOT / "rules" / "TWP" / "regression-phrases.tsv"
        )
        if source in unsupported_stage_sources
    ]

    stage = LongestMatchConverter(stage_entries, stage_characters)
    regional = LongestMatchConverter(
        regional_entries,
        regional_characters,
    )
    semantic_overrides = regional_rejecting_overrides(
        overrides,
        stage,
        regional,
    )
    production = production_reference(
        stage_entries=stage_entries,
        stage_characters=stage_characters,
        regional_entries=regional_entries,
        regional_characters=regional_characters,
        overrides=overrides,
        direct_character_sources=set(direct_character_rules),
        direct_final_entries=direct_final_entries,
    )
    shadows = derive_shadows(
        stage_entries,
        semantic_overrides,
        production,
        dict(overrides),
    )
    classifications = read_classifications(classifications_path)
    classification_errors, reviews = evaluate_classifications(
        shadows,
        classifications,
        fail_on_review=fail_on_review,
    )

    incidents = read_incidents(incidents_path)
    incident_errors = evaluate_incidents(incidents, production)
    errors = classification_errors + incident_errors

    allow_count = sum(
        row.decision == "allow"
        for row in classifications.values()
    )
    protected_count = sum(
        shadow.protected_by_full_override
        for shadow in shadows.values()
    )
    return AuditResult(
        override_count=len(overrides),
        regional_rejecting_count=len(semantic_overrides),
        shadow_count=len(shadows),
        allow_count=allow_count,
        reviews=tuple(reviews),
        full_override_count=protected_count,
        incident_count=len(incidents),
        errors=tuple(errors),
    )


def main() -> int:
    args = parse_args()
    if args.self_test:
        self_test()
        return 0

    result = audit_repository(
        args.classifications,
        args.incidents,
        fail_on_review=args.fail_on_review,
    )
    print(
        "stage-shadow audit: "
        f"overrides={result.override_count}, "
        f"regional_rejecting={result.regional_rejecting_count}, "
        f"shadows={result.shadow_count}, "
        f"allow={result.allow_count}, "
        f"review={len(result.reviews)}, "
        f"full_override={result.full_override_count}, "
        f"competitor_incidents={result.incident_count}"
    )
    if result.reviews:
        print("review required: " + ", ".join(result.reviews))
    if result.errors:
        for error in result.errors:
            print(f"ERROR: {error}")
        return 1
    print("stage-shadow audit: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
