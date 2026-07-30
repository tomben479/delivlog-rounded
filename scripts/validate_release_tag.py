#!/usr/bin/env python3
"""Validate project, tag, and localized public font-name evidence."""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PROJECT_PATH = ROOT / "project.json"
NAMECHECK_PATH = ROOT / "reports" / "namecheck-report.json"
NAMECHECK_SERVICE = "https://namecheck.fontdata.com/api/"
NAMECHECK_QUERIES = {
    "english_family": "Delivlog Rounded",
    "chinese_traditional_family": "伴旅圓體",
    "chinese_simplified_family": "伴旅圆体",
}
NAMECHECK_MATCH_KEYS = {
    "confidence_1.0",
    "confidence_0.9",
    "confidence_0.8",
    "confidence_0.5",
    "confidence_0.4",
    "confidence_0.3",
}
ENGLISH_MONTHS = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"release metadata gate failed: {message}")


def is_release_candidate_tag(tag: str) -> bool:
    return re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-rc\.[1-9][0-9]*", tag) is not None


def validate_namecheck(
    namecheck: dict[str, object],
    release_date: str,
) -> None:
    require(namecheck.get("schema_version") == 2, "invalid namecheck schema")
    require(namecheck.get("status") == "passed", "font namecheck did not pass")
    require(
        namecheck.get("checked_at") == release_date,
        "font namecheck must be refreshed on the release date",
    )
    require(
        namecheck.get("service") == NAMECHECK_SERVICE,
        "unexpected font namecheck service",
    )
    note = namecheck.get("note")
    require(
        isinstance(note, str)
        and "not trademark clearance" in note.lower(),
        "namecheck legal-scope note is missing",
    )

    queries = namecheck.get("queries")
    require(
        isinstance(queries, dict)
        and set(queries) == set(NAMECHECK_QUERIES),
        "namecheck must contain exactly the English, Traditional Chinese, "
        "and Simplified Chinese family queries",
    )
    for key, expected_query in NAMECHECK_QUERIES.items():
        result = queries[key]
        require(isinstance(result, dict), f"namecheck {key} result is invalid")
        require(
            set(result) == {
                "query",
                "matches",
                "service_trademark_flag",
            },
            f"namecheck {key} has unexpected or missing fields",
        )
        require(
            result.get("query") == expected_query,
            f"namecheck {key} query does not match the release family",
        )
        matches = result.get("matches")
        require(
            isinstance(matches, dict)
            and set(matches) == NAMECHECK_MATCH_KEYS,
            f"namecheck {key} confidence keys are incomplete",
        )
        for confidence, value in matches.items():
            require(
                isinstance(value, int)
                and not isinstance(value, bool)
                and value == 0,
                f"namecheck {key}/{confidence} contains matches",
            )
        require(
            result.get("service_trademark_flag") is False,
            f"namecheck {key} service trademark flag is not clear",
        )


def validate(
    tag: str | None = None,
    *,
    announce: bool = True,
) -> dict[str, object]:
    project = json.loads(PROJECT_PATH.read_text(encoding="utf-8"))
    require(project.get("schema_version") == 1, "unsupported project schema")
    version = project.get("version")
    require(
        isinstance(version, str)
        and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) is not None,
        f"invalid project version: {version!r}",
    )
    release_date = project.get("release_date")
    try:
        parsed_date = date.fromisoformat(str(release_date))
    except (TypeError, ValueError) as error:
        raise SystemExit(
            f"release metadata gate failed: invalid release date: {error}"
        ) from error
    expected_version_date = (
        f"{ENGLISH_MONTHS[parsed_date.month]} "
        f"{parsed_date.day}, {parsed_date.year}"
    )
    require(
        project.get("version_date") == expected_version_date,
        "version_date does not match release_date",
    )
    require(
        f"Version {version} - {release_date}"
        in (ROOT / "FONTLOG.txt").read_text(encoding="utf-8"),
        "FONTLOG has no matching version/date heading",
    )

    namecheck = json.loads(NAMECHECK_PATH.read_text(encoding="utf-8"))
    require(isinstance(namecheck, dict), "namecheck report must be an object")
    validate_namecheck(namecheck, str(release_date))

    if tag:
        allowed = re.fullmatch(
            rf"v{re.escape(version)}(?:-rc\.[1-9][0-9]*)?",
            tag,
        )
        require(
            allowed is not None,
            f"tag {tag!r} does not match v{version} or v{version}-rc.N",
        )
    if announce:
        print(
            f"RELEASE METADATA PASS version={version} "
            f"date={release_date} tag={tag or 'not-checked'}"
        )
    return project


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tag")
    args = parser.parse_args()
    validate(args.tag)


if __name__ == "__main__":
    main()
