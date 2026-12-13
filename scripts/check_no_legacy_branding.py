#!/usr/bin/env python3
"""Fail the build if any tracked file or file name contains legacy branding.

OneChat is a generic product. This gate scans every git-tracked file (source,
docs, lockfiles, configs, images and other binaries) and every tracked path for
a fixed list of forbidden terms, case-insensitively.

The forbidden terms are stored base64-encoded so that this script does not
trip its own check. Decode them with --show-patterns.

Usage:
    python scripts/check_no_legacy_branding.py            # scan git-tracked files in the repo root
    python scripts/check_no_legacy_branding.py --root DIR # scan a directory tree (no git needed)
    python scripts/check_no_legacy_branding.py --show-patterns

Exit codes: 0 = clean, 1 = violations found, 2 = usage / environment error.
Standard library only; Python 3.10+.
"""
from __future__ import annotations

import argparse
import base64
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Substring patterns (matched case-insensitively against text and paths).
_ENCODED_SUBSTRINGS: tuple[str, ...] = (
    "bmdvYWI=",                  # required by the brief
    "bmdvIGFmZmFpcnM=",          # required by the brief
    "YmlkaGltYWxh",              # required by the brief
    "b3JhbmdlYmQ=",              # required by the brief
    "MTQ4LjExMy4xNjcuOTU=",      # required by the brief (hard-coded server address)
    "Z25jYw==",                  # required by the brief (written there with a stray space)
    "Z25jIGM=",                  # the brief's literal spelling, kept so nothing slips through
    "Zm9yZWlnbiBkb25hdGlvbg==",  # required by the brief
    "Z2F6ZXR0ZQ==",              # required by the brief
    "L3Jvb3Qvd3d3L3Zhcg==",      # legacy deployment path
)

# Regex patterns (case-insensitive). Legacy form codes in Latin and Bangla script.
# The Latin pattern requires a separator so CSS hex colours never match.
_ENCODED_REGEXES: tuple[str, ...] = (
    "XGJmZFst4oCQIF9dXGQ=",
    "4KaP4Kar4Kah4Ka/",
)

_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".pytest_cache", ".mypy_cache"}
_MAX_BYTES = 25 * 1024 * 1024  # larger tracked files are scanned in their first 25 MiB only


def _decode(items: tuple[str, ...]) -> list[str]:
    return [base64.b64decode(item).decode("utf-8") for item in items]


def compile_patterns() -> list[tuple[str, re.Pattern[str]]]:
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for text in _decode(_ENCODED_SUBSTRINGS):
        patterns.append((text, re.compile(re.escape(text), re.IGNORECASE)))
    for rx in _decode(_ENCODED_REGEXES):
        patterns.append((rx, re.compile(rx, re.IGNORECASE)))
    return patterns


@dataclass(frozen=True)
class Violation:
    path: str
    line: int  # 0 = file name / binary content without line info
    term: str
    excerpt: str

    def render(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: forbidden term '{self.term}' -> {self.excerpt}"


def tracked_files(root: Path) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            check=True,
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"not a git repository or git unavailable: {exc}") from exc
    return [root / p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def walk_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        files.extend(Path(dirpath) / name for name in filenames)
    return files


def _is_binary(blob: bytes) -> bool:
    return b"\0" in blob[:8192]


def scan_file(path: Path, rel: str, patterns: list[tuple[str, re.Pattern[str]]]) -> list[Violation]:
    found: list[Violation] = []
    for term, rx in patterns:
        if rx.search(rel):
            found.append(Violation(rel, 0, term, "(in file path)"))
    try:
        with path.open("rb") as handle:
            blob = handle.read(_MAX_BYTES)
    except OSError as exc:
        return found + [Violation(rel, 0, "<unreadable>", str(exc))]

    if _is_binary(blob):
        text = blob.decode("latin-1")  # byte-preserving; still finds ASCII terms in metadata
        for term, rx in patterns:
            if rx.search(text):
                found.append(Violation(rel, 0, term, "(binary content)"))
        return found

    text = blob.decode("utf-8", errors="replace")
    for number, line in enumerate(text.splitlines(), start=1):
        for term, rx in patterns:
            match = rx.search(line)
            if match:
                start = max(0, match.start() - 30)
                excerpt = line[start : match.end() + 30].strip()
                found.append(Violation(rel, number, term, excerpt[:120]))
    return found


def scan(root: Path, use_git: bool) -> list[Violation]:
    patterns = compile_patterns()
    files = tracked_files(root) if use_git else walk_files(root)
    violations: list[Violation] = []
    for path in sorted(files):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        violations.extend(scan_file(path, rel, patterns))
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, help="scan this directory tree instead of git-tracked files")
    parser.add_argument("--show-patterns", action="store_true", help="print the decoded patterns and exit")
    parser.add_argument("--max-report", type=int, default=200, help="maximum violations to print")
    args = parser.parse_args(argv)

    if args.show_patterns:
        for term, _ in compile_patterns():
            print(term)
        return 0

    if args.root is not None:
        root, use_git = args.root.resolve(), False
    else:
        root, use_git = Path(__file__).resolve().parents[1], True
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return 2

    try:
        violations = scan(root, use_git)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not violations:
        print(f"legacy-branding check: PASS ({'git-tracked files' if use_git else 'directory scan'} under {root})")
        return 0

    files = sorted({v.path for v in violations})
    for violation in violations[: args.max_report]:
        print(violation.render())
    if len(violations) > args.max_report:
        print(f"... {len(violations) - args.max_report} more")
    print(f"legacy-branding check: FAIL ({len(violations)} hits in {len(files)} files)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
