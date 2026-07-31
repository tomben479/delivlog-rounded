#!/usr/bin/env python3
"""Audit a Git index or committed tree for secrets and unsafe entries."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
ALLOWED_MODES = {"100644", "100755"}
BLOCKED_NAMES = {
    ".DS_Store",
    ".env",
    ".env.local",
    ".npmrc",
    ".pypirc",
    "Thumbs.db",
    "credentials.json",
    "id_dsa",
    "id_ed25519",
    "id_rsa",
    "service-account.json",
}
BLOCKED_SUFFIXES = {
    ".key",
    ".mobileprovision",
    ".p12",
    ".pfx",
    ".pem",
}
CONTENT_PATTERNS = (
    (
        "macOS/Linux home path",
        re.compile(rb"/(?:Users|home)/[^/\s\"']+/"),
    ),
    (
        "Windows home path",
        re.compile(rb"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"']+[\\/]"),
    ),
    (
        "local file URI",
        re.compile(rb"file:///(?:Users|home|[A-Za-z]:/)"),
    ),
    (
        "private key",
        re.compile(
            rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
        ),
    ),
    (
        "GitHub token",
        re.compile(
            rb"(?:github_pat_[A-Za-z0-9_]{20,}|"
            rb"gh[opsu]_[A-Za-z0-9]{30,})"
        ),
    ),
    (
        "AWS access key",
        re.compile(rb"(?:AKIA|ASIA)[A-Z0-9]{16}"),
    ),
    (
        "Google API key",
        re.compile(rb"AIza[0-9A-Za-z_-]{30,}"),
    ),
    (
        "OpenAI-style secret key",
        re.compile(rb"sk-(?:proj-)?[A-Za-z0-9_-]{20,}"),
    ),
    (
        "Slack token",
        re.compile(rb"xox[baprs]-[A-Za-z0-9-]{20,}"),
    ),
)
WINDOWS_RESERVED_COMPONENTS = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{number}" for number in range(1, 10)),
        *(f"lpt{number}" for number in range(1, 10)),
    }
)
WINDOWS_FORBIDDEN_CHARACTERS = frozenset('<>:"\\|?*')


@dataclass(frozen=True)
class AuditResult:
    checked_files: int
    checked_bytes: int
    errors: tuple[str, ...]


def git(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ("git", *arguments),
        cwd=ROOT,
        check=check,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def index_entries() -> list[tuple[str, str, str]]:
    entries = []
    output = git("ls-files", "--stage", "-z").stdout
    for raw_entry in output.split(b"\0"):
        if not raw_entry:
            continue
        metadata, separator, raw_path = raw_entry.partition(b"\t")
        if not separator:
            raise ValueError("git ls-files returned a malformed entry")
        fields = metadata.decode("ascii").split()
        if len(fields) != 3:
            raise ValueError("git ls-files returned malformed metadata")
        mode, object_id, stage = fields
        if stage != "0":
            raise ValueError(
                f"Git index contains an unresolved stage for {raw_path!r}"
            )
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("Git index path is not valid UTF-8") from error
        entries.append((mode, object_id, path))
    return entries


def tree_entries(reference: str) -> list[tuple[str, str, str]]:
    entries = []
    output = git(
        "ls-tree",
        "-r",
        "-z",
        "--full-tree",
        reference,
    ).stdout
    for raw_entry in output.split(b"\0"):
        if not raw_entry:
            continue
        metadata, separator, raw_path = raw_entry.partition(b"\t")
        if not separator:
            raise ValueError("git ls-tree returned a malformed entry")
        fields = metadata.decode("ascii").split()
        if len(fields) != 3:
            raise ValueError("git ls-tree returned malformed metadata")
        mode, object_type, object_id = fields
        if object_type != "blob":
            raise ValueError(
                f"Git tree contains non-blob {object_type!r} at {raw_path!r}"
            )
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("Git tree path is not valid UTF-8") from error
        entries.append((mode, object_id, path))
    return entries


def suspicious_path(path: str) -> str | None:
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts:
        return "path is not a safe repository-relative path"
    if path != unicodedata.normalize("NFC", path):
        return "path is not NFC-normalized"
    for component in relative.parts:
        if component in {"", ".", ".."}:
            return "path contains an unsafe component"
        if component.endswith((" ", ".")):
            return "path contains a Windows-trimmed component"
        if any(
            ord(character) < 32
            or ord(character) == 127
            or unicodedata.category(character) == "Cs"
            for character in component
        ):
            return "path contains a control or surrogate character"
        if any(
            character in WINDOWS_FORBIDDEN_CHARACTERS
            for character in component
        ):
            return "path is not portable to Windows"
        if (
            component.split(".", 1)[0].casefold()
            in WINDOWS_RESERVED_COMPONENTS
        ):
            return "path uses a Windows device name"
    if any(part in {".codex", ".openai"} for part in relative.parts):
        return "private tool-control directory is tracked"
    name = relative.name
    if name in BLOCKED_NAMES or name.startswith(".env."):
        return "credential or operating-system artifact name is tracked"
    if relative.suffix.lower() in BLOCKED_SUFFIXES:
        return "credential-bearing file extension is tracked"
    return None


def audit_named_bytes(
    items: list[tuple[str, bytes]],
) -> tuple[str, ...]:
    errors = []
    for path, data in items:
        path_error = suspicious_path(path)
        if path_error:
            errors.append(f"{path}: {path_error}")
        for label, pattern in CONTENT_PATTERNS:
            match = pattern.search(data)
            if match is not None:
                errors.append(
                    f"{path}: contains {label} near byte {match.start()}"
                )
    return tuple(errors)


def audit_entries(
    entries: list[tuple[str, str, str]],
) -> AuditResult:
    errors: list[str] = []
    checked_bytes = 0

    blob_cache: dict[str, bytes] = {}
    portable_paths: dict[str, str] = {}
    for mode, object_id, path in entries:
        portable_key = unicodedata.normalize("NFC", path).casefold()
        previous = portable_paths.get(portable_key)
        if previous is not None:
            errors.append(
                "case/NFC-colliding Git paths: "
                f"{previous!r} and {path!r}"
            )
        else:
            portable_paths[portable_key] = path
        if mode not in ALLOWED_MODES:
            errors.append(
                f"{path}: unsafe Git mode {mode}; symlinks and "
                "submodules are forbidden"
            )
            continue
        data = blob_cache.get(object_id)
        if data is None:
            try:
                data = git("cat-file", "blob", object_id).stdout
            except (OSError, subprocess.CalledProcessError) as error:
                errors.append(f"{path}: cannot read indexed blob: {error}")
                continue
            blob_cache[object_id] = data
        checked_bytes += len(data)
        errors.extend(audit_named_bytes([(path, data)]))

    return AuditResult(
        checked_files=len(entries),
        checked_bytes=checked_bytes,
        errors=tuple(errors),
    )


def changed_names(*arguments: str) -> list[str]:
    output = git(*arguments).stdout
    return [
        item.decode("utf-8", errors="replace")
        for item in output.split(b"\0")
        if item
    ]


def worktree_errors(
    *,
    include_index: bool,
    allowed_unstaged_paths: frozenset[str] = frozenset(),
) -> list[str]:
    errors = []
    if include_index:
        staged = changed_names(
            "diff",
            "--cached",
            "--name-only",
            "-z",
            "HEAD",
            "--",
        )
        if staged:
            errors.append(
                "Git index differs from HEAD: " + ", ".join(staged[:20])
            )
    unstaged = [
        path
        for path in changed_names("diff", "--name-only", "-z", "--")
        if path not in allowed_unstaged_paths
    ]
    if unstaged:
        errors.append(
            "working tree differs from the Git index: "
            + ", ".join(unstaged[:20])
        )
    untracked = changed_names(
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
    )
    if untracked:
        errors.append(
            "untracked public files are outside Git: "
            + ", ".join(untracked[:20])
        )
    return errors


def audit_index(
    *,
    require_index_match: bool = False,
    require_head_match: bool = False,
) -> AuditResult:
    try:
        entries = index_entries()
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        return AuditResult(0, 0, (f"cannot inspect Git index: {error}",))
    result = audit_entries(entries)
    errors = list(result.errors)
    if require_index_match or require_head_match:
        try:
            errors.extend(
                worktree_errors(include_index=require_head_match)
            )
        except (OSError, subprocess.CalledProcessError, ValueError) as error:
            errors.append(f"cannot compare Git working state: {error}")
    return AuditResult(
        checked_files=result.checked_files,
        checked_bytes=result.checked_bytes,
        errors=tuple(errors),
    )


def audit_tree(
    reference: str = "HEAD",
    *,
    require_worktree_match: bool = False,
    allowed_unstaged_paths: frozenset[str] = frozenset(),
) -> AuditResult:
    try:
        entries = tree_entries(reference)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        return AuditResult(
            0,
            0,
            (f"cannot inspect Git tree {reference!r}: {error}",),
        )
    result = audit_entries(entries)
    errors = list(result.errors)
    if require_worktree_match:
        try:
            errors.extend(
                worktree_errors(
                    include_index=True,
                    allowed_unstaged_paths=allowed_unstaged_paths,
                )
            )
        except (OSError, subprocess.CalledProcessError, ValueError) as error:
            errors.append(f"cannot compare Git working state: {error}")
    return AuditResult(
        checked_files=result.checked_files,
        checked_bytes=result.checked_bytes,
        errors=tuple(errors),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-index-match",
        action="store_true",
        help="also reject unstaged and untracked non-ignored files",
    )
    parser.add_argument(
        "--require-head-match",
        action="store_true",
        help=(
            "audit the index and also require index, working tree and "
            "untracked-file state to match HEAD"
        ),
    )
    parser.add_argument(
        "--tree",
        metavar="GIT_REF",
        help="audit a committed Git tree (for releases, use HEAD)",
    )
    parser.add_argument(
        "--require-worktree-match",
        action="store_true",
        help="with --tree, also require index and working tree to match HEAD",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
    )
    args = parser.parse_args()
    if args.tree is not None:
        if args.require_index_match or args.require_head_match:
            parser.error(
                "--tree cannot be combined with index-match options"
            )
        result = audit_tree(
            args.tree,
            require_worktree_match=args.require_worktree_match,
        )
        source = f"tree:{args.tree}"
    else:
        if args.require_worktree_match:
            parser.error("--require-worktree-match requires --tree")
        result = audit_index(
            require_index_match=args.require_index_match,
            require_head_match=args.require_head_match,
        )
        source = "index"
    payload = {
        "schema_version": 2,
        "status": "failed" if result.errors else "passed",
        "source": source,
        "checked_files": result.checked_files,
        "checked_bytes": result.checked_bytes,
        "errors": list(result.errors),
    }
    if args.format == "json":
        print(
            json.dumps(
                payload,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(
            "public-repository audit: "
            f"source={source} files={result.checked_files} "
            f"bytes={result.checked_bytes}"
        )
        for error in result.errors:
            print(f"ERROR: {error}")
        if not result.errors:
            print("public-repository audit: PASS")
    return 1 if result.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
