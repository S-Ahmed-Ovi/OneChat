"""Chunking v2: token-sized, structure-aware, parent-child (small-to-big).

* Children (target ``target_tokens``, never above ``hard_max``) are what we embed and match. Parents (a section, or
  a window of consecutive children when the section is long) are what the model reads.
* Every child and parent starts with a context header ``Document > Section path > Page N``. The header is part of
  the embedded and BM25-indexed text, and is also stored on its own for display.
* Prose splits on sentence ends, including the Bangla danda (।), never inside a number ("1.5") or common
  abbreviations. A sentence longer than the hard limit is split by words; nothing is ever silently over the limit.
* Tables split by row groups with the header row repeated in every chunk. CSV/TSV sheets become row-group chunks
  in "column: value" form plus one summary chunk per sheet (columns, row count, repeated values).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from . import text as T
from .document import Block, ParsedDocument
from .tokens import PessimisticCounter, TokenCounter

_SENT_END = re.compile(
    r"(?<=[।?!])\s+|(?<=[.])\s+(?=[\"'“(\[]?[A-Zঀ-৿0-9])|\n+")
_ABBREV = re.compile(r"(?:\b(?:e\.g|i\.e|etc|vs|mr|mrs|ms|dr|no|approx|inc|ltd|st)\.)$", re.I)


@dataclass(frozen=True)
class ChunkConfig:
    target_tokens: int = 380            # brief: ~300–450
    hard_max: int = 480                 # must stay below the embedding model's limit (checked in validate())
    min_tokens: int = 60                # sections smaller than this merge forward
    overlap_sentences: int = 1          # prose only
    parent_max: int = 1200
    table_rows_max: int = 40
    model_limit: int = 8192

    def validate(self) -> None:
        if not (0 < self.target_tokens <= self.hard_max):
            raise ValueError("target_tokens must be between 1 and hard_max")
        if self.hard_max > int(self.model_limit * 0.95):
            raise ValueError(f"hard_max {self.hard_max} leaves no margin below the model limit {self.model_limit}")


@dataclass
class Chunk:
    chunk_id: str
    kind: str                           # child | parent
    seq: int
    text: str                           # header + body; embedded and indexed
    body: str
    context_header: str
    section_path: list[str]
    page: int | None
    page_end: int | None
    sheet: str | None
    token_count: int
    language: str
    parent_id: str | None = None
    numbers: list[str] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)
    overlap: str = ""                   # leading text repeated from the previous child (prose overlap)


@dataclass
class _Unit:
    text: str
    page: int | None
    kind: str                           # sent | item | table | break
    tokens: int = 0


def split_sentences(paragraph: str) -> list[str]:
    parts: list[str] = []
    buf = ""
    for piece in _SENT_END.split(paragraph):
        if not piece or not piece.strip():
            continue
        buf = f"{buf} {piece.strip()}".strip() if buf else piece.strip()
        if _ABBREV.search(buf):
            continue
        parts.append(buf)
        buf = ""
    if buf:
        parts.append(buf)
    return parts


def chunk_language(text: str) -> str:
    bn, lat = T.count_scripts(text)
    if bn and lat:
        return "bn" if bn >= lat * 0.5 else "mixed" if bn >= lat * 0.15 else "en"
    return "bn" if bn else "en" if lat else "none"


def context_header(doc_title: str, path: list[str], page: int | None, lang: str) -> str:
    parts = [doc_title, *path]
    if page is not None:
        parts.append(f"পৃষ্ঠা {T.to_bn_digits(str(page))}" if lang == "bn" else f"Page {page}")
    return " > ".join(p for p in parts if p)


def _table_units(block: Block, cfg: ChunkConfig, counter: TokenCounter, budget: int) -> list[_Unit]:
    """Row groups as Markdown tables, header repeated in each group."""
    head = "| " + " | ".join(block.header) + " |\n|" + "---|" * len(block.header)
    head_tokens = counter.count(head)
    units: list[_Unit] = []
    group: list[str] = []
    tokens = head_tokens
    for row in block.rows:
        line = "| " + " | ".join(row) + " |"
        t = counter.count(line)
        if group and (tokens + t > budget or len(group) >= cfg.table_rows_max):
            units.append(_Unit(head + "\n" + "\n".join(group), block.page, "table", tokens))
            group, tokens = [], head_tokens
        group.append(line)
        tokens += t
    if group:
        units.append(_Unit(head + "\n" + "\n".join(group), block.page, "table", tokens))
    return units


def _split_long(text: str, counter: TokenCounter, limit: int) -> list[str]:
    out, buf = [], []
    for w in text.split():
        if buf and counter.count(" ".join([*buf, w])) > limit:
            out.append(" ".join(buf))
            buf = []
        buf.append(w)
    if buf:
        out.append(" ".join(buf))
    return out


@dataclass
class _Section:
    path: list[str]
    blocks: list[Block]


def _sections(doc: ParsedDocument) -> list[_Section]:
    stack: list[tuple[int, str]] = []
    sections: list[_Section] = [_Section([], [])]
    for b in doc.blocks:
        if b.kind == "heading":
            while stack and stack[-1][0] >= b.level:
                stack.pop()
            stack.append((b.level, b.text))
            sections.append(_Section([t for _, t in stack], []))
        else:
            sections[-1].blocks.append(b)
    return [s for s in sections if s.blocks]


class Chunker:
    def __init__(self, cfg: ChunkConfig | None = None, counter: TokenCounter | None = None):
        self.cfg = cfg or ChunkConfig()
        self.cfg.validate()
        self.counter = counter or PessimisticCounter()

    # ------------------------------------------------------------------------------------------- public
    def chunk(self, doc: ParsedDocument, *, doc_id: str) -> list[Chunk]:
        if doc.is_tabular:
            return self._chunk_tabular(doc, doc_id)
        sections = self._merge_small(_sections(doc))
        out: list[Chunk] = []
        seq = 0
        parent_no = 0
        for sec in sections:
            children = self._children(doc, sec, doc_id, seq)
            if not children:
                continue
            seq += len(children)
            for window in self._parent_windows(children):
                parent_no += 1
                pid = f"{doc_id}:p{parent_no}"
                for c in window:
                    c.parent_id = pid
                out.append(self._parent(doc, sec, pid, parent_no, window))
            out.extend(children)
        return out

    # ------------------------------------------------------------------------------------------- prose
    def _merge_small(self, sections: list[_Section]) -> list[_Section]:
        merged: list[_Section] = []
        carry: list[Block] = []
        for i, sec in enumerate(sections):
            blocks = carry + sec.blocks
            carry = []
            size = sum(self.counter.count(b.text or " ".join(" ".join(r) for r in b.rows)) for b in blocks)
            if size < self.cfg.min_tokens and i + 1 < len(sections) and sections[i + 1].path[:1] == sec.path[:1]:
                title = sec.path[-1] if sec.path else ""
                carry = ([Block("para", title + ":", page=blocks[0].page)] if title else []) + blocks
                continue
            merged.append(_Section(sec.path, blocks))
        if carry:
            if merged:
                merged[-1].blocks.extend(carry)
            else:
                merged.append(_Section([], carry))
        return merged

    def _units(self, sec: _Section, budget: int) -> list[_Unit]:
        units: list[_Unit] = []
        for b in sec.blocks:
            if b.kind == "table":
                units.extend(_table_units(b, self.cfg, self.counter, budget))
                continue
            pieces = [b.text] if b.kind == "item" else split_sentences(b.text)
            for p in pieces:
                p = ("• " + p) if b.kind == "item" else p
                t = self.counter.count(p)
                if t > budget:
                    for part in _split_long(p, self.counter, budget):
                        units.append(_Unit(part, b.page, "sent", self.counter.count(part)))
                else:
                    units.append(_Unit(p, b.page, "item" if b.kind == "item" else "sent", t))
            units.append(_Unit("", b.page, "break"))
        return units

    def _children(self, doc: ParsedDocument, sec: _Section, doc_id: str, start_seq: int) -> list[Chunk]:
        first_page = next((b.page for b in sec.blocks if b.page is not None), None)
        lang = chunk_language(" ".join(b.text for b in sec.blocks[:5]))
        header = context_header(doc.title, sec.path, first_page, lang)
        header_tokens = self.counter.count(header) + 1
        budget = self.cfg.hard_max - header_tokens
        if budget < 32:
            raise ValueError("Section path too long for the chunk size; shorten the headings or raise hard_max.")
        target = max(32, self.cfg.target_tokens - header_tokens)
        units = self._units(sec, budget)
        groups: list[tuple[list[_Unit], int]] = []
        cur: list[_Unit] = []
        n_overlap = 0
        size = 0
        for u in units:
            if u.kind == "break":
                if cur and cur[-1].kind != "break":
                    cur.append(u)
                continue
            if cur and size + u.tokens > target:
                groups.append((cur, n_overlap))
                overlap = [x for x in cur if x.kind == "sent"][-self.cfg.overlap_sentences:] \
                    if self.cfg.overlap_sentences and u.kind == "sent" and cur[-1].kind == "sent" else []
                cur = list(overlap)
                size = sum(x.tokens for x in cur)
                if size + u.tokens > budget:
                    cur, size = [], 0
                n_overlap = len(cur)
            cur.append(u)
            size += u.tokens
        if any(x.kind != "break" for x in cur):
            groups.append((cur, n_overlap))
        chunks: list[Chunk] = []
        for n, (g, n_ov) in enumerate(groups):
            body = self._join(g)
            if not body:
                continue
            pages = [x.page for x in g if x.page is not None]
            page = pages[0] if pages else first_page
            hdr = context_header(doc.title, sec.path, page, lang)
            text = f"{hdr}\n{body}"
            tokens = self.counter.count(text)
            if tokens > self.cfg.hard_max:  # defensive: the packing above makes this unreachable
                raise AssertionError(f"chunk over hard_max ({tokens} > {self.cfg.hard_max})")
            seq = start_seq + n
            chunks.append(Chunk(
                chunk_id=f"{doc_id}:c{seq}", kind="child", seq=seq, text=text, body=body, context_header=hdr,
                section_path=list(sec.path), page=page, page_end=pages[-1] if pages else page, sheet=None,
                token_count=tokens, language=chunk_language(body), numbers=T.numbers(body), codes=T.codes(body),
                overlap=" ".join(x.text for x in g[:n_ov])))
        return chunks

    @staticmethod
    def _join(units: list[_Unit]) -> str:
        out: list[str] = []
        line: list[str] = []
        for u in units:
            if u.kind == "break":
                if line:
                    out.append(" ".join(line))
                    line = []
            elif u.kind in ("item", "table"):
                if line:
                    out.append(" ".join(line))
                    line = []
                out.append(u.text)
            else:
                line.append(u.text)
        if line:
            out.append(" ".join(line))
        return "\n".join(x for x in out if x).strip()

    def _parent_windows(self, children: list[Chunk]) -> list[list[Chunk]]:
        windows: list[list[Chunk]] = []
        cur: list[Chunk] = []
        size = 0
        for c in children:
            if cur and size + c.token_count > self.cfg.parent_max:
                windows.append(cur)
                cur, size = [], 0
            cur.append(c)
            size += c.token_count
        if cur:
            windows.append(cur)
        return windows

    def _parent(self, doc: ParsedDocument, sec: _Section, pid: str, n: int, window: list[Chunk]) -> Chunk:
        body = "\n".join(c.body[len(c.overlap):].lstrip() if c.overlap and c.body.startswith(c.overlap) else c.body
                         for c in window)
        hdr = window[0].context_header
        pages = [c.page for c in window if c.page is not None]
        text = f"{hdr}\n{body}"
        return Chunk(chunk_id=pid, kind="parent", seq=n, text=text, body=body, context_header=hdr,
                     section_path=list(sec.path), page=pages[0] if pages else None,
                     page_end=window[-1].page_end, sheet=None, token_count=self.counter.count(text),
                     language=chunk_language(body), numbers=T.numbers(body), codes=T.codes(body))

    # ------------------------------------------------------------------------------------------- tabular
    def _chunk_tabular(self, doc: ParsedDocument, doc_id: str) -> list[Chunk]:
        out: list[Chunk] = []
        seq = 0
        for b in doc.blocks:
            if b.kind != "table" or not b.header:
                continue
            sheet = b.sheet or doc.title
            hdr = context_header(doc.title, [sheet] if sheet != doc.title else [], None, "en")
            budget = self.cfg.hard_max - self.counter.count(hdr) - 1
            pid = f"{doc_id}:p{len([c for c in out if c.kind == 'parent']) + 1}"
            rows_text = [self._row_text(b.header, r) for r in b.rows]
            group: list[str] = []
            size = 0
            groups: list[list[str]] = []
            for line in rows_text:
                t = self.counter.count(line)
                if t > budget:
                    line = _split_long(line, self.counter, budget)[0]
                    t = self.counter.count(line)
                if group and (size + t > min(budget, self.cfg.target_tokens) or len(group) >= self.cfg.table_rows_max):
                    groups.append(group)
                    group, size = [], 0
                group.append(line)
                size += t
            if group:
                groups.append(group)
            summary = self._sheet_summary(sheet, b)
            children: list[Chunk] = []
            for g in [[summary], *groups]:
                body = "\n".join(g)
                text = f"{hdr}\n{body}"
                children.append(Chunk(
                    chunk_id=f"{doc_id}:c{seq}", kind="child", seq=seq, text=text, body=body, context_header=hdr,
                    section_path=[sheet], page=None, page_end=None, sheet=sheet, token_count=self.counter.count(text),
                    language=chunk_language(body), parent_id=pid, numbers=T.numbers(body), codes=T.codes(body)))
                seq += 1
            # Parent: the summary plus as many rows as fit; the full sheet is too large to send in general.
            pbody, ptok = [], 0
            for c in children:
                if ptok + c.token_count > self.cfg.parent_max:
                    break
                pbody.append(c.body)
                ptok += c.token_count
            ptext = f"{hdr}\n" + "\n".join(pbody)
            out.append(Chunk(chunk_id=pid, kind="parent", seq=len(out), text=ptext, body="\n".join(pbody),
                             context_header=hdr, section_path=[sheet], page=None, page_end=None, sheet=sheet,
                             token_count=self.counter.count(ptext), language=chunk_language(ptext)))
            out.extend(children)
        return out

    @staticmethod
    def _row_text(header: list[str], row: list[str]) -> str:
        return "; ".join(f"{h}: {v}" for h, v in zip(header, row, strict=False) if v)

    def _sheet_summary(self, sheet: str, b: Block) -> str:
        lines = [f"Sheet {sheet}: {len(b.rows)} rows. Columns: {', '.join(b.header)}."]
        for i, h in enumerate(b.header):
            values = Counter(r[i] for r in b.rows if i < len(r) and r[i])
            if values and len(values) <= 12 and len(values) < max(2, len(b.rows)):
                lines.append(f"{h} values: {', '.join(v for v, _ in values.most_common(12))}.")
        summary = "\n".join(lines)
        if self.counter.count(summary) > self.cfg.target_tokens:
            summary = _split_long(summary, self.counter, self.cfg.target_tokens)[0]
        return summary

