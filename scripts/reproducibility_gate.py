#!/usr/bin/env python3
"""Rebuild with fixed hash seeds and enforce the locked release bytes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import fontTools
import uharfbuzz
from fontTools.ttLib import TTFont


ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = ROOT / "build.lock.json"
REPORT_PATH = ROOT / "reports" / "reproducibility-report.json"
BUILD_SCRIPT = ROOT / "scripts" / "build_fonts.py"
DIST_DIR = ROOT / "dist"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"reproducibility gate failed: {message}")


def locked_fonts(lock: dict[str, object]) -> dict[str, dict[str, object]]:
    fonts = lock.get("fonts")
    require(isinstance(fonts, dict) and bool(fonts), "lock has no fonts")
    for filename, expected in fonts.items():
        require(
            isinstance(filename, str)
            and Path(filename).name == filename
            and filename.endswith(".ttf"),
            f"invalid locked font filename: {filename!r}",
        )
        require(
            isinstance(expected, dict)
            and set(expected) == {"sha256", "size", "glyph_count"},
            f"invalid lock record for {filename}",
        )
    return fonts


def require_exact_dist_fonts(fonts: dict[str, dict[str, object]]) -> None:
    actual = {
        path.relative_to(DIST_DIR).as_posix()
        for path in DIST_DIR.rglob("*")
        if path.is_file() and path.suffix.lower() == ".ttf"
    }
    expected = set(fonts)
    require(
        actual == expected,
        "dist TTF set differs from build.lock.json "
        f"(missing={sorted(expected - actual)}, "
        f"unexpected={sorted(actual - expected)})",
    )


def inspect_outputs(lock: dict[str, object]) -> dict[str, dict[str, object]]:
    fonts = locked_fonts(lock)
    require_exact_dist_fonts(fonts)
    outputs = {}
    for filename in sorted(fonts):
        path = DIST_DIR / filename
        require(path.is_file(), f"missing build output: {filename}")
        with TTFont(path, lazy=True) as font:
            glyph_count = len(font.getGlyphOrder())
        outputs[filename] = {
            "sha256": sha256(path),
            "size": path.stat().st_size,
            "glyph_count": glyph_count,
        }
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--single",
        action="store_true",
        help="perform one locked rebuild; CI release jobs use two seeds",
    )
    args = parser.parse_args()

    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    require(lock.get("schema_version") == 1, "unsupported lock schema")
    fonts = locked_fonts(lock)
    python_release = f"{sys.version_info.major}.{sys.version_info.minor}"
    require(
        python_release == lock["release_python"],
        f"Python {lock['release_python']} required, got {python_release}",
    )
    require(
        fontTools.version == lock["dependencies"]["fonttools"],
        f"fonttools {lock['dependencies']['fonttools']} required, "
        f"got {fontTools.version}",
    )
    require(
        uharfbuzz.__version__ == lock["dependencies"]["uharfbuzz"],
        f"uharfbuzz {lock['dependencies']['uharfbuzz']} required, "
        f"got {uharfbuzz.__version__}",
    )

    seeds = ["1"] if args.single else ["1", "2"]
    builds = []
    for seed in seeds:
        environment = os.environ.copy()
        environment["PYTHONHASHSEED"] = seed
        subprocess.run(
            [sys.executable, str(BUILD_SCRIPT)],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        outputs = inspect_outputs(lock)
        builds.append({"python_hash_seed": seed, "fonts": outputs})
        for filename, expected in fonts.items():
            actual = outputs[filename]
            require(
                actual == expected,
                f"{filename} seed={seed}: {actual} != {expected}",
            )

    first = builds[0]["fonts"]
    for build in builds[1:]:
        require(
            build["fonts"] == first,
            f"hash seed {build['python_hash_seed']} changed output bytes",
        )

    report = {
        "schema_version": 1,
        "status": "passed",
        "build_lock_sha256": sha256(LOCK_PATH),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "fonttools": fontTools.version,
        "uharfbuzz": uharfbuzz.__version__,
        "builds": builds,
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
