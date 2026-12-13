"""Structured document model shared by every parser and the chunker.

Parsers (Markdown, text and CSV/TSV here; PDF, Office, HTML and OCR in Phase 3) turn a file into a flat list of
blocks that keeps structure: headings with levels, paragraphs, list items, tables with their header row, page
numbers and sheet names. The chunker only ever sees blocks.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Literal

from . import text as T

BlockKind = Literal["heading", "para", "item", "table"]


@dataclass
class Block:
    kind: BlockKind
    text: str = ""
    level: int = 0                         # headings: 1..6
    header: list[str] = field(default_factory=list)   # tables
    rows: list[list[str]] = field(default_factory=list)
    page: int | None = None
    sheet: str | None = None


@dataclass
class ParsedDocument:
    title: str
    blocks: list[Block]
    source_type: str = "upload"            # upload | web | faq
    url: str | None = None
    is_tabular: bool = False


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_MD_ITEM = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+(.*)$")
_MD_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_MD_PAGE = re.compile(r"^\s*<!--\s*page:\s*(\d+)\s*-->\s*$", re.I)


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [T.clean(c) for c in line.split("|")]


def parse_markdown(source: str, *, title: str | None = None) -> ParsedDocument:
    """Markdown → blocks. Page markers ``<!-- page: N -->`` set the page of following blocks."""
    lines = T.nfc(source).replace("\r\n", "\n").split("\n")
    blocks: list[Block] = []
    page: int | None = None
    para: list[str] = []
    doc_title = title

    def flush() -> None:
        if para:
            blocks.append(Block("para", T.clean(" ".join(para)), page=page))
            para.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        if m := _MD_PAGE.match(line):
            flush()
            page = int(m.group(1))
        elif m := _MD_HEADING.match(line):
            flush()
            level, text = len(m.group(1)), T.clean(m.group(2))
            if level == 1 and doc_title is None:
                doc_title = text
            else:
                blocks.append(Block("heading", text, level=level, page=page))
        elif "|" in line and i + 1 < len(lines) and _MD_TABLE_SEP.match(lines[i + 1]):
            flush()
            header = _cells(line)
            rows: list[list[str]] = []
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            blocks.append(Block("table", header=header, rows=rows, page=page))
            continue
        elif m := _MD_ITEM.match(line):
            flush()
            blocks.append(Block("item", T.clean(m.group(1)), page=page))
        elif not line.strip():
            flush()
        else:
            para.append(line.strip())
        i += 1
    flush()
    return ParsedDocument(title=doc_title or "Untitled", blocks=blocks)


def parse_text(source: str, *, title: str) -> ParsedDocument:
    blocks = [Block("para", T.clean(p)) for p in re.split(r"\n\s*\n", T.nfc(source)) if p.strip()]
    return ParsedDocument(title=title, blocks=blocks)


def parse_delimited(source: str, *, title: str, delimiter: str = ",", sheet: str | None = None) -> ParsedDocument:
    """CSV/TSV → one table block per sheet; the first non-empty row is the header."""
    reader = csv.reader(io.StringIO(T.nfc(source)), delimiter=delimiter)
    rows = [[T.clean(c) for c in r] for r in reader if any(c.strip() for c in r)]
    if not rows:
        return ParsedDocument(title=title, blocks=[], is_tabular=True)
    header, body = rows[0], rows[1:]
    width = len(header)
    body = [(r + [""] * width)[:width] for r in body]
    return ParsedDocument(title=title, blocks=[Block("table", header=header, rows=body, sheet=sheet or title)],
                          is_tabular=True)
