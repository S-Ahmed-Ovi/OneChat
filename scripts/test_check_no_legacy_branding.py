"""Tests for the legacy-branding gate. Run: python -m unittest scripts/test_check_no_legacy_branding.py"""
from __future__ import annotations

import base64
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_no_legacy_branding as gate  # noqa: E402


def _term(index: int) -> str:
    """A forbidden term, decoded at runtime so this test file stays clean too."""
    return base64.b64decode(gate._ENCODED_SUBSTRINGS[index]).decode()


class BrandingGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str, content: str | bytes) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")

    def test_clean_tree_passes(self) -> None:
        self._write("README.md", "# OneChat\nAcme Cloud demo tenant. Colour #fd1e2a and #FD-safe.\n")
        self.assertEqual(gate.scan(self.root, use_git=False), [])
        self.assertEqual(gate.main(["--root", str(self.root)]), 0)

    def test_text_hit_reports_line_case_insensitively(self) -> None:
        self._write("docs/a.md", "line one\nWelcome to " + _term(0).upper() + " portal\n")
        hits = gate.scan(self.root, use_git=False)
        self.assertEqual(len(hits), 1)
        self.assertEqual((hits[0].path, hits[0].line), ("docs/a.md", 2))
        self.assertEqual(gate.main(["--root", str(self.root)]), 1)

    def test_file_name_hit(self) -> None:
        self._write(f"app/{_term(2)}.py", "x = 1\n")
        hits = gate.scan(self.root, use_git=False)
        self.assertTrue(any(h.excerpt == "(in file path)" for h in hits))

    def test_binary_hit(self) -> None:
        self._write("img/logo.png", b"\x89PNG\r\n\x1a\n\0\0tEXtAuthor\0" + _term(3).encode() + b"\0")
        hits = gate.scan(self.root, use_git=False)
        self.assertEqual([h.excerpt for h in hits], ["(binary content)"])

    def test_ip_address_and_form_code_regex(self) -> None:
        form_code = "F" + "D" + "-6"  # assembled at runtime so this file stays clean
        self._write("cfg.txt", "origin http://" + _term(4) + ":2011\nuse form " + form_code + " here\n")
        terms = sorted(h.line for h in gate.scan(self.root, use_git=False))
        self.assertEqual(terms, [1, 2])

    def test_hex_colours_do_not_match_form_code_rule(self) -> None:
        self._write("theme.css", ".a{color:#fd3a5c}.b{color:#FD1}\n")
        self.assertEqual(gate.scan(self.root, use_git=False), [])

    def test_skips_vendor_dirs_in_directory_mode(self) -> None:
        self._write("node_modules/pkg/index.js", _term(0))
        self.assertEqual(gate.scan(self.root, use_git=False), [])

    def test_git_mode_scans_tracked_and_untracked_but_not_ignored(self) -> None:
        if subprocess.run(["git", "--version"], capture_output=True).returncode != 0:
            self.skipTest("git not available")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self._write(".gitignore", "ignored/\n")
        self._write("ignored/x.txt", _term(0))
        self._write("ok.txt", "fine\n")
        self.assertEqual(gate.scan(self.root, use_git=True), [])
        self._write("new.txt", _term(1))
        self.assertEqual(len(gate.scan(self.root, use_git=True)), 1)

    def test_gate_file_itself_is_clean(self) -> None:
        here = Path(__file__).resolve().parent
        patterns = gate.compile_patterns()
        for name in ("check_no_legacy_branding.py", "test_check_no_legacy_branding.py"):
            self.assertEqual(gate.scan_file(here / name, name, patterns), [], name)


if __name__ == "__main__":
    unittest.main()
