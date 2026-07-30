#!/usr/bin/env python3
"""Fetch and verify pinned upstream font binaries."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent.parent
LOCK_PATH = ROOT / "sources.lock.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    source = lock["jf_open_huninn"]
    output = ROOT / source["output"]
    output.parent.mkdir(parents=True, exist_ok=True)

    if output.exists() and sha256(output) == source["sha256"]:
        print(f"verified {output.relative_to(ROOT)}")
        return

    temporary = output.with_suffix(output.suffix + ".download")
    with urlopen(source["url"]) as response, temporary.open("wb") as stream:
        while chunk := response.read(1024 * 1024):
            stream.write(chunk)

    actual = sha256(temporary)
    if actual != source["sha256"]:
        temporary.unlink(missing_ok=True)
        raise SystemExit(
            f"checksum mismatch for {source['url']}: "
            f"expected {source['sha256']}, got {actual}"
        )
    temporary.replace(output)
    print(f"downloaded and verified {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
