#!/usr/bin/env python3
"""Dependency-free reference implementation of the staged conversion pipeline.

The font builder, semantic audits and shaping tests must agree on phrase
precedence.  Keeping the pure conversion model here prevents a release gate
from accidentally validating a simplified pipeline that the built font does
not use.
"""

from __future__ import annotations

from collections.abc import Iterable


def effective_phrase_entries(
    frozen_entries: Iterable[tuple[str, str]],
    override_entries: Iterable[tuple[str, str]],
) -> list[tuple[str, str]]:
    """Merge reviewed overrides over frozen entries using build precedence."""
    effective = dict(frozen_entries)
    effective.update(override_entries)
    return sorted(
        effective.items(),
        key=lambda item: (-len(item[0]), item[0]),
    )


class LongestMatchConverter:
    """OpenCC-style forward maximum matcher used by the production build."""

    def __init__(
        self,
        phrase_entries: Iterable[tuple[str, str]],
        character_rules: dict[str, str],
    ) -> None:
        self.by_length: dict[int, dict[str, str]] = {}
        for source, target in phrase_entries:
            previous = self.by_length.setdefault(len(source), {}).get(source)
            if previous is not None and previous != target:
                raise ValueError(
                    f"conflicting phrase targets for {source!r}: "
                    f"{previous!r} and {target!r}"
                )
            self.by_length[len(source)][source] = target
        self.lengths = sorted(self.by_length, reverse=True)
        self.character_rules = character_rules

    def match(self, text: str, position: int) -> tuple[str, int] | None:
        for length in self.lengths:
            candidate = text[position : position + length]
            target = self.by_length[length].get(candidate)
            if target is not None:
                return target, length
        return None

    def convert(self, text: str) -> str:
        converted: list[str] = []
        position = 0
        while position < len(text):
            match = self.match(text, position)
            if match is None:
                converted.append(
                    self.character_rules.get(text[position], text[position])
                )
                position += 1
            else:
                target, length = match
                converted.append(target)
                position += length
        return "".join(converted)


def convert_with_longest_match(
    text: str,
    phrase_entries: Iterable[tuple[str, str]],
    character_rules: dict[str, str],
) -> str:
    """Apply frozen rules with OpenCC-style forward maximum matching."""
    return LongestMatchConverter(
        phrase_entries,
        character_rules,
    ).convert(text)


class StagedReferenceConverter:
    """Reference the exact boundary-aware stage-one → regional precedence."""

    def __init__(
        self,
        *,
        stage_phrase_entries: Iterable[tuple[str, str]],
        stage_character_rules: dict[str, str],
        regional_phrase_entries: Iterable[tuple[str, str]],
        regional_character_rules: dict[str, str],
        direct_final_entries: Iterable[tuple[str, str]] = (),
        direct_final_character_rules: dict[str, str] | None = None,
    ) -> None:
        self.phrase_actions: dict[str, tuple[str, bool]] = {
            source: (target, True)
            for source, target in stage_phrase_entries
        }
        self.phrase_actions.update(
            {
                source: (target, False)
                for source, target in direct_final_entries
            }
        )
        self.phrase_lengths = sorted(
            {len(source) for source in self.phrase_actions},
            reverse=True,
        )
        self.stage_character_rules = stage_character_rules
        self.direct_final_character_rules = (
            direct_final_character_rules or {}
        )
        self.regional = LongestMatchConverter(
            regional_phrase_entries,
            regional_character_rules,
        )

    def convert(self, text: str) -> str:
        output: list[str] = []
        unmatched: list[str] = []

        def flush_unmatched() -> None:
            if unmatched:
                output.append(self.regional.convert("".join(unmatched)))
                unmatched.clear()

        position = 0
        while position < len(text):
            action = None
            matched_length = 0
            for length in self.phrase_lengths:
                candidate = text[position : position + length]
                action = self.phrase_actions.get(candidate)
                if action is not None:
                    matched_length = length
                    break
            if action is None:
                character = text[position]
                direct_character = self.direct_final_character_rules.get(
                    character
                )
                if direct_character is not None:
                    flush_unmatched()
                    output.append(direct_character)
                    position += 1
                    continue
                unmatched.append(
                    self.stage_character_rules.get(
                        character,
                        character,
                    )
                )
                position += 1
                continue

            flush_unmatched()
            target, should_regionalize = action
            output.append(
                self.regional.convert(target)
                if should_regionalize
                else target
            )
            position += matched_length

        flush_unmatched()
        return "".join(output)


def convert_staged_reference(
    text: str,
    *,
    stage_phrase_entries: Iterable[tuple[str, str]],
    stage_character_rules: dict[str, str],
    regional_phrase_entries: Iterable[tuple[str, str]],
    regional_character_rules: dict[str, str],
    direct_final_entries: Iterable[tuple[str, str]] = (),
    direct_final_character_rules: dict[str, str] | None = None,
) -> str:
    """Convert text with the same staged precedence compiled into the font."""
    return StagedReferenceConverter(
        stage_phrase_entries=stage_phrase_entries,
        stage_character_rules=stage_character_rules,
        regional_phrase_entries=regional_phrase_entries,
        regional_character_rules=regional_character_rules,
        direct_final_entries=direct_final_entries,
        direct_final_character_rules=direct_final_character_rules,
    ).convert(text)
