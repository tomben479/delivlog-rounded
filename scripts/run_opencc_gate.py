#!/usr/bin/env python3
"""Build the pinned OpenCC source and run the source-verified audit."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SOURCES_LOCK_PATH = ROOT / "sources.lock.json"
AUDIT_SCRIPT = ROOT / "scripts" / "audit_against_opencc.py"


def run(command: list[str], *, cwd: Path | None = None) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--jobs",
        type=int,
        default=min(2, os.cpu_count() or 1),
        help="maximum parallel OpenCC build jobs",
    )
    args = parser.parse_args()
    if args.jobs < 1:
        raise SystemExit("--jobs must be positive")

    sources_lock = json.loads(
        SOURCES_LOCK_PATH.read_text(encoding="utf-8")
    )
    opencc = sources_lock.get("opencc")
    if not isinstance(opencc, dict):
        raise SystemExit("sources.lock.json has no OpenCC record")
    repository = opencc.get("repository")
    commit = opencc.get("commit")
    locked_version = opencc.get("version")
    if not isinstance(repository, str) or not repository:
        raise SystemExit("OpenCC repository is missing from sources.lock.json")
    if not isinstance(commit, str) or len(commit) != 40:
        raise SystemExit("OpenCC commit is invalid in sources.lock.json")
    version_match = re.fullmatch(
        r"(\d+\.\d+\.\d+)\.dev\d+\+g[0-9a-f]+",
        str(locked_version),
    )
    if version_match is None:
        raise SystemExit("OpenCC version is invalid in sources.lock.json")
    release_tag = f"ver.{version_match.group(1)}"
    cmake = shutil.which("cmake")
    if cmake is None:
        adjacent_cmake = Path(sys.executable).parent / "cmake"
        if adjacent_cmake.is_file():
            cmake = str(adjacent_cmake)
    if cmake is None:
        raise SystemExit("cmake is required for the source-verified OpenCC gate")

    with tempfile.TemporaryDirectory(
        prefix="delivlog-opencc-audit-"
    ) as temporary:
        work = Path(temporary)
        source = work / "source"
        build = work / "build"
        install = work / "install"

        run(["git", "init", str(source)])
        run(["git", "-C", str(source), "remote", "add", "origin", repository])
        run(
            [
                "git",
                "-C",
                str(source),
                "fetch",
                "--depth=128",
                "origin",
                commit,
                f"refs/tags/{release_tag}:refs/tags/{release_tag}",
            ]
        )
        run(
            [
                "git",
                "-C",
                str(source),
                "checkout",
                "--detach",
                commit,
            ]
        )
        run(
            [
                cmake,
                "-S",
                str(source),
                "-B",
                str(build),
                "-DCMAKE_BUILD_TYPE=Release",
                f"-DCMAKE_INSTALL_PREFIX={install}",
                "-DBUILD_DOCUMENTATION=OFF",
                "-DBUILD_OPENCC_JIEBA_PLUGIN=OFF",
                "-DBUILD_PYTHON=OFF",
                "-DENABLE_BENCHMARK=OFF",
                "-DENABLE_GTEST=OFF",
                "-DUSE_SYSTEM_MARISA=OFF",
                "-DUSE_SYSTEM_RAPIDJSON=OFF",
                "-DUSE_SYSTEM_TCLAP=OFF",
            ]
        )
        run(
            [
                cmake,
                "--build",
                str(build),
                "--parallel",
                str(args.jobs),
            ]
        )
        run([cmake, "--install", str(build)])

        library_dir = next(
            (
                candidate
                for candidate in (install / "lib", install / "lib64")
                if any(candidate.glob("libopencc*"))
            ),
            None,
        )
        if library_dir is None:
            raise SystemExit("pinned OpenCC install has no runtime library")

        run(
            [
                sys.executable,
                str(AUDIT_SCRIPT),
                "--opencc-bin",
                str(install / "bin" / "opencc"),
                "--config-dir",
                str(install / "share" / "opencc"),
                "--library-dir",
                str(library_dir),
                "--opencc-source-dir",
                str(source),
                "--opencc-build-dir",
                str(build),
            ],
            cwd=ROOT,
        )


if __name__ == "__main__":
    main()
