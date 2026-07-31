#!/usr/bin/env python3
"""Fetch and verify every locked upstream source artifact."""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = ROOT / "sources.lock.json"
CHUNK_SIZE = 1024 * 1024


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"source fetch failed: {message}")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def repository_path(relative_path: object, label: str) -> Path:
    require(
        isinstance(relative_path, str) and bool(relative_path),
        f"{label} must be a non-empty repository-relative path",
    )
    relative = Path(relative_path)
    require(not relative.is_absolute(), f"{label} must be relative")
    resolved = (ROOT / relative).resolve()
    try:
        resolved.relative_to(ROOT.resolve())
    except ValueError:
        require(False, f"{label} escapes the repository")
    return resolved


def verified_download(
    *,
    url: object,
    output: Path,
    expected_sha256: object,
    label: str,
) -> None:
    require(
        isinstance(url, str) and url.startswith("https://"),
        f"{label} URL must use HTTPS",
    )
    require(
        is_sha256(expected_sha256),
        f"{label} SHA-256 is invalid",
    )
    output.parent.mkdir(parents=True, exist_ok=True)

    if output.is_file() and sha256(output) == expected_sha256:
        print(f"verified {output.relative_to(ROOT)}")
        return

    temporary = output.with_name(output.name + ".download")
    temporary.unlink(missing_ok=True)
    try:
        with urlopen(url, timeout=60) as response:
            with temporary.open("wb") as stream:
                shutil.copyfileobj(
                    response,
                    stream,
                    length=CHUNK_SIZE,
                )
        actual = sha256(temporary)
        require(
            actual == expected_sha256,
            f"checksum mismatch for {url}: "
            f"expected {expected_sha256}, got {actual}",
        )
        temporary.replace(output)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    print(f"downloaded and verified {output.relative_to(ROOT)}")


def extract_verified_member(
    *,
    archive_path: Path,
    member_name: object,
    output: Path,
    expected_sha256: object,
    expected_size: object,
) -> None:
    require(
        isinstance(member_name, str)
        and bool(member_name)
        and PurePosixPath(member_name).name == member_name,
        "Unihan data_file must name one top-level ZIP member",
    )
    require(
        is_sha256(expected_sha256),
        "Unihan data SHA-256 is invalid",
    )
    require(
        isinstance(expected_size, int)
        and not isinstance(expected_size, bool)
        and expected_size > 0,
        "Unihan data size is invalid",
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    if (
        output.is_file()
        and output.stat().st_size == expected_size
        and sha256(output) == expected_sha256
    ):
        print(f"verified {output.relative_to(ROOT)}")
        return

    temporary = output.with_name(output.name + ".extracting")
    temporary.unlink(missing_ok=True)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = [
                info
                for info in archive.infolist()
                if info.filename == member_name
            ]
            require(
                len(members) == 1,
                f"expected exactly one {member_name!r} ZIP member",
            )
            member = members[0]
            require(not member.is_dir(), f"{member_name!r} is a directory")
            require(
                member.file_size == expected_size,
                f"{member_name!r} size mismatch: "
                f"expected {expected_size}, got {member.file_size}",
            )
            with archive.open(member, "r") as source, temporary.open(
                "wb"
            ) as target:
                shutil.copyfileobj(source, target, length=CHUNK_SIZE)
        actual = sha256(temporary)
        require(
            actual == expected_sha256,
            f"{member_name!r} checksum mismatch: "
            f"expected {expected_sha256}, got {actual}",
        )
        require(
            temporary.stat().st_size == expected_size,
            f"{member_name!r} extracted size changed",
        )
        temporary.replace(output)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    print(f"extracted and verified {output.relative_to(ROOT)}")


def verify_repository_artifact(
    path: Path,
    expected_sha256: object,
    label: str,
) -> None:
    require(path.is_file(), f"missing {label}: {path.relative_to(ROOT)}")
    require(
        is_sha256(expected_sha256) and sha256(path) == expected_sha256,
        f"{label} does not match sources.lock.json",
    )
    print(f"verified {path.relative_to(ROOT)}")


def main() -> None:
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    require(isinstance(lock, dict), "sources.lock.json must be an object")

    base = lock.get("jf_open_huninn")
    require(isinstance(base, dict), "missing jf_open_huninn lock record")
    base_output = repository_path(
        base.get("output"),
        "jf_open_huninn.output",
    )
    verified_download(
        url=base.get("url"),
        output=base_output,
        expected_sha256=base.get("sha256"),
        label="jf open 粉圓",
    )

    unihan = lock.get("unicode_unihan")
    require(isinstance(unihan, dict), "missing unicode_unihan lock record")
    archive_output = repository_path(
        unihan.get("output"),
        "unicode_unihan.output",
    )
    verified_download(
        url=unihan.get("url"),
        output=archive_output,
        expected_sha256=unihan.get("sha256"),
        label="Unicode Unihan ZIP",
    )
    data_output = repository_path(
        unihan.get("data_output"),
        "unicode_unihan.data_output",
    )
    extract_verified_member(
        archive_path=archive_output,
        member_name=unihan.get("data_file"),
        output=data_output,
        expected_sha256=unihan.get("data_sha256"),
        expected_size=unihan.get("data_size"),
    )
    license_path = repository_path(
        unihan.get("license_file"),
        "unicode_unihan.license_file",
    )
    verify_repository_artifact(
        license_path,
        unihan.get("license_sha256"),
        "Unicode license",
    )


if __name__ == "__main__":
    main()
