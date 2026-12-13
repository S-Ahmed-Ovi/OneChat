"""File → ParsedDocument (blocks with headings, lists, tables, pages, sheets). Runs only in the worker.

Every parser keeps structure, because the chunker uses it for section paths and table handling:
* PDF (pdfplumber): headings from font size, lists from bullets/numbering, tables from ruling lines, page numbers.
  Repeated headers/footers, page-number lines and table-of-contents lines are removed. A page with no usable text
  layer — a scan, or text in a legacy Bangla font encoding that extracts as Latin-1 garbage — is OCR'd (Bangla +
  English) from a 300 dpi render.
* DOCX (python-docx): heading styles, list paragraphs, tables, in document order.
* XLSX (openpyxl): one table per visible sheet, first non-empty row as header.
* PPTX (python-pptx): one section per slide (title, text, tables, speaker notes); page = slide number.
* HTML (BeautifulSoup + lxml): navigation, scripts and forms removed; headings, paragraphs, lists, tables kept.
* EPUB: chapters in spine order through the HTML parser.  JSON: arrays of records become a table, other values
  "path: value" lines under one heading per top-level key.  CSV/TSV/TXT/MD: as in Phase 2, with encoding detection.
* DOC, XLS, PPT, RTF, ODT: converted with LibreOffice (headless, private profile, time limit), then parsed as above.
* PNG/JPG/TIFF: OCR.
Errors raise ParseError with a message safe to show the uploader.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

from ..rag import text as T
from ..rag.document import Block, ParsedDocument, parse_delimited, parse_markdown, parse_text

log = logging.getLogger("onechat.parsers")

MAX_SHEET_ROWS = 50_000
MAX_SHEET_COLS = 200
MAX_OCR_PAGES = 300
MAX_IMAGE_PIXELS = 60_000_000
OCR_DPI = 300
OCR_TIMEOUT_S = 90
CONVERT_TIMEOUT_S = 180


class ParseError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class ParseResult:
    doc: ParsedDocument
    page_count: int | None = None
    ocr_pages: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------------------------------- helpers
def decode_text(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(data[:2_000_000]).best()
        if best is not None:
            return str(best)
    except Exception:  # detection is best effort
        pass
    return data.decode("cp1252", errors="replace")


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else f"{v:.10g}"
    if hasattr(v, "isoformat"):
        s = v.isoformat()
        return s[:-9] if s.endswith("T00:00:00") else s
    return T.clean(str(v)).replace("\n", " ")


_BULLET = re.compile(r"^\s*(?:\(cid:\d+\)|[•▪◦●○■□➢►\-–*]|\(?[0-9০-৯]{1,3}[.)]|\(?[a-zA-Z][.)]|[ivxIVX]{1,4}[.)])\s+")
_PAGE_NO = re.compile(r"^\s*(?:page|pg\.?|পৃষ্ঠা)?\s*[-–]?\s*[0-9০-৯]{1,4}\s*(?:(?:of|/)\s*[0-9০-৯]{1,4})?\s*[-–]?\s*$", re.I)
_TOC_LINE = re.compile(r"^.{2,120}?(?:\s*\.{3,}\s*|\s{3,}|\s+)[0-9০-৯ivxlc]{1,4}\s*$", re.I)
_TOC_TITLE = re.compile(r"^\s*(table of contents|contents|index|সূচিপত্র|সূচি)\s*$", re.I)


def _norm_repeat(line: str) -> str:
    return re.sub(r"[0-9০-৯]+", "#", T.search_form(line))


def _garbled(text: str) -> bool:
    """Text from legacy (ANSI) Bangla fonts extracts as Latin-1 symbols such as 'Avgvi'… or 'Ò', 'Ô', '©'."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 30:
        return False
    latin1 = sum(1 for c in letters if "À" <= c <= "ɏ")
    odd = sum(1 for c in text if c in "©®¨ÔÕÒÓ¯°±²³´µ¶·¸¹º»¼½¾¿")
    return (latin1 + odd) / len(letters) > 0.15


# ------------------------------------------------------------------------------------------- OCR
def ocr_languages() -> str:
    try:
        import pytesseract
        have = set(pytesseract.get_languages(config=""))
    except Exception:
        return "eng"
    langs = [lang for lang in ("ben", "eng") if lang in have]
    return "+".join(langs) or "eng"


def ocr_image(image) -> str:
    import pytesseract
    img = image.convert("L")
    return pytesseract.image_to_string(img, lang=ocr_languages(), config="--psm 3", timeout=OCR_TIMEOUT_S)


def ocr_blocks(text: str, page: int | None) -> list[Block]:
    blocks = []
    for para in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
        if not lines:
            continue
        if all(_BULLET.match(ln) for ln in lines):
            blocks += [Block("item", _BULLET.sub("", ln), page=page) for ln in lines]
        else:
            blocks.append(Block("para", T.clean(" ".join(lines)), page=page))
    return blocks


def _render_pdf_page(path: Path, page_no: int, workdir: Path):
    from PIL import Image
    out = workdir / f"p{page_no}"
    subprocess.run(["pdftoppm", "-r", str(OCR_DPI), "-f", str(page_no), "-l", str(page_no), "-png", "-singlefile",
                    str(path), str(out)], check=True, timeout=OCR_TIMEOUT_S, capture_output=True)
    return Image.open(f"{out}.png")


# ------------------------------------------------------------------------------------------- PDF
@dataclass
class _Line:
    text: str
    size: float
    bold: bool
    top: float
    bottom: float
    page: int


def parse_pdf(path: Path, title: str) -> ParseResult:
    import pdfplumber
    from pypdf import PdfReader
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                if reader.decrypt("") == 0:
                    raise ParseError("encrypted", "This PDF is password-protected. Remove the password and upload it again.")
            except ParseError:
                raise
            except Exception:
                raise ParseError("encrypted", "This PDF is password-protected. Remove the password and upload it again.") from None
        meta_title = (reader.metadata.title if reader.metadata and reader.metadata.title else "") or ""
    except ParseError:
        raise
    except Exception:
        raise ParseError("corrupt_file", "The PDF is damaged and can't be read.") from None

    pages_lines: list[list[_Line]] = []
    tables: dict[int, list[Block]] = {}
    ocr_needed: list[int] = []
    try:
        with pdfplumber.open(str(path)) as pdf:
            n_pages = len(pdf.pages)
            for i, page in enumerate(pdf.pages, 1):
                found = page.find_tables()
                bboxes = [t.bbox for t in found]
                tables[i] = []
                for t in found:
                    rows = [[_cell(c) for c in r] for r in (t.extract() or []) if any(c for c in r)]
                    if len(rows) >= 2 and len(rows[0]) >= 2:
                        tables[i].append(Block("table", header=rows[0], rows=rows[1:], page=i))

                def outside(obj, bboxes=bboxes):
                    return not any(b[0] <= obj.get("x0", 0) <= b[2] and b[1] <= obj.get("top", 0) <= b[3] for b in bboxes)
                view = page.filter(outside) if bboxes else page
                lines = []
                for ln in view.extract_text_lines(layout=False, strip=True, return_chars=True):
                    chars = ln.get("chars") or []
                    sizes = [c.get("size", 0) for c in chars if c.get("text", "").strip()]
                    bold = sum("bold" in (c.get("fontname") or "").lower() for c in chars) > len(chars) * 0.6 if chars else False
                    raw = ln["text"]
                    # unmapped glyphs come out as "(cid:N)": a leading one is almost always a bullet, others are noise
                    raw = re.sub(r"^\s*\(cid:\d+\)\s*", "• ", raw)
                    raw = re.sub(r"\(cid:\d+\)", "", raw)
                    lines.append(_Line(T.clean(raw), statistics.median(sizes) if sizes else 0.0, bold,
                                       ln["top"], ln["bottom"], i))
                text = " ".join(x.text for x in lines)
                if (len(text) < 25 and page.images) or _garbled(text):
                    ocr_needed.append(i)
                    lines = []
                pages_lines.append(lines)
    except ParseError:
        raise
    except Exception:
        log.exception("pdf parse failed")
        raise ParseError("corrupt_file", "The PDF is damaged and can't be read.") from None

    warnings: list[str] = []
    ocr_text: dict[int, str] = {}
    if ocr_needed:
        if len(ocr_needed) > MAX_OCR_PAGES:
            warnings.append(f"Only the first {MAX_OCR_PAGES} scanned pages were read.")
        with tempfile.TemporaryDirectory(prefix="oc-ocr-") as tmp:
            for i in ocr_needed[:MAX_OCR_PAGES]:
                try:
                    ocr_text[i] = ocr_image(_render_pdf_page(path, i, Path(tmp)))
                except Exception:
                    warnings.append(f"Page {i} could not be read by OCR.")
    blocks = _pdf_blocks(pages_lines, tables, ocr_text, n_pages)
    if not any(b.text.strip() or b.rows for b in blocks):
        raise ParseError("no_text", "No readable text was found in this PDF.")
    doc_title = T.clean(meta_title) if meta_title and len(meta_title) < 200 and not meta_title.lower().startswith("microsoft") else title
    return ParseResult(ParsedDocument(title=doc_title, blocks=blocks), n_pages, sorted(ocr_text), warnings)


def _pdf_blocks(pages: list[list[_Line]], tables: dict[int, list[Block]], ocr: dict[int, str], n_pages: int) -> list[Block]:
    # 1. repeated header/footer lines: first/last two lines of a page that recur on ≥ 50 % of pages (min 3)
    edge = Counter()
    for lines in pages:
        for ln in {_norm_repeat(x.text) for x in lines[:2] + lines[-2:]}:
            edge[ln] += 1
    with_text = sum(1 for p in pages if p)
    repeated = {k for k, v in edge.items() if with_text >= 3 and v >= max(3, with_text * 0.5) and k.strip("# ")}
    # 2. body font size
    sizes = [x.size for p in pages for x in p if x.size > 0]
    body = statistics.median(sizes) if sizes else 0.0
    blocks: list[Block] = []
    for idx, lines in enumerate(pages, 1):
        kept = []
        for j, x in enumerate(lines):
            at_edge = j < 2 or j >= len(lines) - 2
            if at_edge and (_norm_repeat(x.text) in repeated or _PAGE_NO.match(x.text)):
                continue
            kept.append(x)
        # 3. table of contents: a page where most lines look like "Title ..... 12"
        toc_like = [x for x in kept if _TOC_LINE.match(x.text) and not _BULLET.match(x.text)]
        has_toc_title = any(_TOC_TITLE.match(x.text) for x in kept[:3])
        if (len(toc_like) >= 5 and len(toc_like) >= 0.5 * len(kept)) or (has_toc_title and len(toc_like) >= 3):
            kept = [x for x in kept if x not in toc_like and not _TOC_TITLE.match(x.text)]
        blocks += _lines_to_blocks(kept, body, idx)
        blocks += tables.get(idx, [])
        if idx in ocr:
            blocks += ocr_blocks(ocr[idx], idx)
    return blocks


def _lines_to_blocks(lines: list[_Line], body: float, page: int) -> list[Block]:
    out: list[Block] = []
    para: list[str] = []
    prev: _Line | None = None

    def flush():
        if para:
            out.append(Block("para", T.clean(" ".join(para)), page=page))
            para.clear()

    for x in lines:
        if not x.text:
            continue
        is_heading = body > 0 and len(x.text) <= 120 and not x.text.endswith((".", ",", ";", "।")) and (
            x.size >= body * 1.25 or (x.bold and x.size >= body * 0.95 and len(x.text) <= 80))
        if is_heading:
            flush()
            level = 1 if x.size >= body * 1.6 else 2 if x.size >= body * 1.25 else 3
            if out and out[-1].kind == "heading" and out[-1].level == level and prev is not None and x.top - prev.bottom < x.size:
                out[-1].text += " " + x.text            # a heading wrapped onto two lines
            else:
                out.append(Block("heading", x.text, level=level, page=page))
        elif _BULLET.match(x.text):
            flush()
            out.append(Block("item", _BULLET.sub("", x.text), page=page))
        elif out and out[-1].kind == "item" and not para and prev is not None and x.top - prev.bottom < x.size * 0.6:
            out[-1].text += " " + x.text                # continuation of a list item
        else:
            if prev is not None and para and x.top - prev.bottom > max(prev.size, x.size) * 0.9:
                flush()
            para.append(x.text)
        prev = x
    flush()
    return out


# ------------------------------------------------------------------------------------------- DOCX
def parse_docx(path: Path, title: str) -> ParseResult:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    try:
        d = docx.Document(str(path))
    except Exception:
        raise ParseError("corrupt_file", "The Word document is damaged and can't be read.") from None
    blocks: list[Block] = []
    doc_title = T.clean(d.core_properties.title or "") or title
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            text = T.clean(p.text)
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            m = re.match(r"(?i)heading\s*(\d)", style)
            if style.lower() == "title":
                blocks.append(Block("heading", text, level=1))
            elif m:
                blocks.append(Block("heading", text, level=min(6, int(m.group(1)) + 1)))
            elif "list" in style.lower() or child.find(".//{*}numPr") is not None:
                blocks.append(Block("item", text))
            else:
                blocks.append(Block("para", text))
        elif tag == "tbl":
            rows = []
            for r in Table(child, d).rows:
                cells, seen = [], None
                for c in r.cells:
                    if c._tc is seen:       # merged cells repeat the same element
                        continue
                    seen = c._tc
                    cells.append(_cell(c.text))
                if any(cells):
                    rows.append(cells)
            if rows:
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows]
                if len(rows) == 1 or width == 1:
                    blocks += [Block("para", " | ".join(x for x in r if x)) for r in rows]
                else:
                    blocks.append(Block("table", header=rows[0], rows=rows[1:]))
    if not blocks:
        raise ParseError("no_text", "No readable text was found in this document.")
    return ParseResult(ParsedDocument(title=doc_title, blocks=blocks))


# ------------------------------------------------------------------------------------------- XLSX
def parse_xlsx(path: Path, title: str) -> ParseResult:
    import openpyxl
    try:
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    except Exception:
        raise ParseError("corrupt_file", "The spreadsheet is damaged and can't be read.") from None
    blocks, warnings = [], []
    try:
        for ws in wb.worksheets:
            if getattr(ws, "sheet_state", "visible") != "visible":
                continue
            rows: list[list[str]] = []
            for n, row in enumerate(ws.iter_rows(values_only=True)):
                if n >= MAX_SHEET_ROWS:
                    warnings.append(f"Sheet {ws.title}: only the first {MAX_SHEET_ROWS} rows were read.")
                    break
                cells = [_cell(v) for v in row[:MAX_SHEET_COLS]]
                if any(cells):
                    rows.append(cells)
            if len(rows) < 2:
                continue
            width = max(len(r) for r in rows)
            while width > 1 and not any(r[width - 1] if len(r) >= width else "" for r in rows):
                width -= 1
            rows = [(r + [""] * width)[:width] for r in rows]
            header = [h or f"Column {i + 1}" for i, h in enumerate(rows[0])]
            blocks.append(Block("table", header=header, rows=rows[1:], sheet=ws.title))
    finally:
        wb.close()
    if not blocks:
        raise ParseError("no_text", "No data was found in this spreadsheet.")
    return ParseResult(ParsedDocument(title=title, blocks=blocks, is_tabular=True), warnings=warnings)


# ------------------------------------------------------------------------------------------- PPTX
def parse_pptx(path: Path, title: str) -> ParseResult:
    from pptx import Presentation
    try:
        prs = Presentation(str(path))
    except Exception:
        raise ParseError("corrupt_file", "The presentation is damaged and can't be read.") from None
    blocks: list[Block] = []
    doc_title = T.clean(prs.core_properties.title or "") or title
    for n, slide in enumerate(prs.slides, 1):
        title_shape = slide.shapes.title
        slide_title = T.clean(title_shape.text) if title_shape is not None and title_shape.has_text_frame else ""
        blocks.append(Block("heading", f"Slide {n}" + (f": {slide_title}" if slide_title else ""), level=2, page=n))
        for shape in slide.shapes:
            if shape is title_shape:
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[_cell(c.text) for c in r.cells] for r in shape.table.rows]
                rows = [r for r in rows if any(r)]
                if len(rows) >= 2:
                    blocks.append(Block("table", header=rows[0], rows=rows[1:], page=n))
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    text = T.clean("".join(r.text for r in p.runs))
                    if text:
                        blocks.append(Block("item" if p.level > 0 or len(shape.text_frame.paragraphs) > 1 else "para",
                                            text, page=n))
        if slide.has_notes_slide:
            notes = T.clean(slide.notes_slide.notes_text_frame.text if slide.notes_slide.notes_text_frame else "")
            if notes:
                blocks.append(Block("para", f"Notes: {notes}", page=n))
    if not any(b.kind != "heading" for b in blocks):
        raise ParseError("no_text", "No readable text was found in this presentation.")
    return ParseResult(ParsedDocument(title=doc_title, blocks=blocks), page_count=len(prs.slides))


# ------------------------------------------------------------------------------------------- HTML / EPUB
_DROP_TAGS = ["script", "style", "noscript", "svg", "iframe", "nav", "footer", "aside", "form", "button", "select",
              "template", "canvas", "video", "audio", "object", "embed"]
_BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "pre", "dt", "dd", "figcaption",
               "ul", "ol", "div", "section", "article", "main", "header", "tr", "td", "th", "tbody", "thead", "dl"}


def html_to_blocks(html: str, *, page: int | None = None) -> tuple[str, list[Block]]:
    from bs4 import BeautifulSoup, NavigableString, Tag
    soup = BeautifulSoup(html, "lxml")
    title = T.clean(soup.title.get_text(" ")) if soup.title else ""
    for t in soup(_DROP_TAGS):
        t.decompose()
    for t in soup.select('[role="navigation"], [aria-hidden="true"], .cookie, #cookie-banner'):
        t.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    blocks: list[Block] = []

    def text_of(el) -> str:
        return T.clean(el.get_text(" "))

    def walk(el) -> None:
        for child in el.children:
            if isinstance(child, NavigableString):
                s = T.clean(str(child))
                if s and child.parent is not None and child.parent.name in ("div", "section", "article", "main", "body"):
                    blocks.append(Block("para", s, page=page))
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name
            if re.fullmatch(r"h[1-6]", name):
                s = text_of(child)
                if s:
                    blocks.append(Block("heading", s, level=int(name[1]), page=page))
            elif name in ("p", "blockquote", "pre", "dt", "dd", "figcaption"):
                s = text_of(child)
                if s:
                    blocks.append(Block("para", s, page=page))
            elif name == "li":
                nested = child.find(["ul", "ol"])
                if nested:
                    nested.extract()
                s = text_of(child)
                if s:
                    blocks.append(Block("item", s, page=page))
                if nested:
                    walk(nested)
            elif name == "table":
                rows = []
                for tr in child.find_all("tr"):
                    cells = [text_of(c) for c in tr.find_all(["th", "td"])]
                    if any(cells):
                        rows.append(cells)
                if rows:
                    width = max(len(r) for r in rows)
                    rows = [r + [""] * (width - len(r)) for r in rows]
                    if len(rows) >= 2 and width >= 2:
                        blocks.append(Block("table", header=rows[0], rows=rows[1:], page=page))
                    else:
                        blocks.extend(Block("para", " | ".join(x for x in r if x), page=page) for r in rows)
            elif name in _BLOCK_TAGS or any(isinstance(c, Tag) and c.name in _BLOCK_TAGS for c in child.children):
                walk(child)
            else:
                s = text_of(child)
                if s:
                    if blocks and blocks[-1].kind == "para" and blocks[-1].page == page and name in ("span", "a", "strong", "em", "b", "i"):
                        blocks[-1].text += " " + s
                    else:
                        blocks.append(Block("para", s, page=page))

    walk(root)
    if not title:
        h1 = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), "")
        title = h1
    return title, blocks


def parse_html(path: Path, title: str) -> ParseResult:
    html = decode_text(path.read_bytes())
    doc_title, blocks = html_to_blocks(html)
    if not any(b.kind != "heading" for b in blocks):
        raise ParseError("no_text", "No readable text was found on this page.")
    return ParseResult(ParsedDocument(title=doc_title or title, blocks=blocks))


def parse_epub(path: Path, title: str) -> ParseResult:
    try:
        zf = zipfile.ZipFile(path)
        container = ElementTree.fromstring(zf.read("META-INF/container.xml"))
        opf_path = container.find(".//{*}rootfile").attrib["full-path"]  # type: ignore[union-attr]
        opf = ElementTree.fromstring(zf.read(opf_path))
    except Exception:
        raise ParseError("corrupt_file", "The e-book is damaged and can't be read.") from None
    base = opf_path.rsplit("/", 1)[0] + "/" if "/" in opf_path else ""
    manifest = {i.attrib["id"]: i.attrib["href"] for i in opf.iter() if i.tag.endswith("item") and "href" in i.attrib}
    spine = [i.attrib["idref"] for i in opf.iter() if i.tag.endswith("itemref")]
    dc_title = next((T.clean(e.text or "") for e in opf.iter() if e.tag.endswith("}title")), "")
    blocks: list[Block] = []
    for n, idref in enumerate(spine, 1):
        href = manifest.get(idref)
        if not href:
            continue
        try:
            html = decode_text(zf.read(base + href))
        except KeyError:
            continue
        _, part = html_to_blocks(html, page=n)
        blocks += part
    if not any(b.kind != "heading" for b in blocks):
        raise ParseError("no_text", "No readable text was found in this e-book.")
    return ParseResult(ParsedDocument(title=dc_title or title, blocks=blocks), page_count=len(spine))


# ------------------------------------------------------------------------------------------- JSON
def parse_json(path: Path, title: str) -> ParseResult:
    try:
        data = json.loads(decode_text(path.read_bytes()))
    except (ValueError, RecursionError):
        raise ParseError("corrupt_file", "The JSON file isn't valid JSON.") from None
    records = data if isinstance(data, list) else None
    if isinstance(data, dict) and len(data) == 1 and isinstance(next(iter(data.values())), list):
        records = next(iter(data.values()))
    if records and all(isinstance(r, dict) for r in records):
        keys: list[str] = []
        for r in records[:1000]:
            for k in r:
                if k not in keys:
                    keys.append(str(k))
        rows = [[_cell(_flat_value(r.get(k))) for k in keys] for r in records[:MAX_SHEET_ROWS]]
        return ParseResult(ParsedDocument(title=title, blocks=[Block("table", header=keys, rows=rows, sheet=title)], is_tabular=True))
    blocks: list[Block] = []

    def emit(prefix: str, v, depth: int) -> None:
        if depth > 20:
            return
        if isinstance(v, dict):
            for k, x in v.items():
                emit(f"{prefix}.{k}" if prefix else str(k), x, depth + 1)
        elif isinstance(v, list) and v and all(not isinstance(x, dict | list) for x in v):
            blocks.append(Block("para", f"{prefix}: " + ", ".join(_cell(x) for x in v)))
        elif isinstance(v, list):
            for i, x in enumerate(v):
                emit(f"{prefix}[{i}]", x, depth + 1)
        else:
            blocks.append(Block("para", f"{prefix}: {_cell(v)}"))

    if isinstance(data, dict):
        for k, v in data.items():
            blocks.append(Block("heading", str(k), level=2))
            emit(str(k), v, 1)
    else:
        emit("", data, 0)
    if not any(b.kind == "para" for b in blocks):
        raise ParseError("no_text", "The JSON file has no values to read.")
    return ParseResult(ParsedDocument(title=title, blocks=blocks))


def _flat_value(v) -> str:
    if isinstance(v, dict | list):
        return json.dumps(v, ensure_ascii=False)[:500]
    return "" if v is None else str(v)


# ------------------------------------------------------------------------------------------- images
def parse_image(path: Path, title: str) -> ParseResult:
    from PIL import Image, ImageSequence
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        img = Image.open(path)
        img.load()
    except Image.DecompressionBombError:
        raise ParseError("image_too_large", "The image is too large to read. Use a smaller resolution.") from None
    except Exception:
        raise ParseError("corrupt_file", "The image is damaged and can't be read.") from None
    blocks: list[Block] = []
    frames = list(ImageSequence.Iterator(img))[:MAX_OCR_PAGES]
    for n, frame in enumerate(frames, 1):
        blocks += ocr_blocks(ocr_image(frame), n if len(frames) > 1 else None)
    if not blocks:
        raise ParseError("no_text", "No text was found in this image.")
    return ParseResult(ParsedDocument(title=title, blocks=blocks), page_count=len(frames), ocr_pages=list(range(1, len(frames) + 1)))


# ------------------------------------------------------------------------------------------- LibreOffice
def convert_with_libreoffice(path: Path, target: str, workdir: Path) -> Path:
    """DOC/RTF/ODT → docx, XLS → xlsx, PPT → pptx. Private profile dir, no network, time limit."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise ParseError("converter_missing", "This file type can't be processed on this server right now.")
    profile = workdir / "lo-profile"
    env = {**os.environ, "HOME": str(workdir)}
    try:
        subprocess.run([soffice, f"-env:UserInstallation=file://{profile}", "--headless", "--norestore", "--nolockcheck",
                        "--convert-to", target, "--outdir", str(workdir), str(path)],
                       check=True, timeout=CONVERT_TIMEOUT_S, capture_output=True, env=env)
    except subprocess.TimeoutExpired:
        raise ParseError("timeout", "The document took too long to convert.") from None
    except subprocess.CalledProcessError:
        raise ParseError("corrupt_file", "The document is damaged and can't be converted.") from None
    out = workdir / (path.stem + "." + target)
    if not out.exists():
        raise ParseError("corrupt_file", "The document is damaged and can't be converted.")
    return out


# ------------------------------------------------------------------------------------------- dispatch
def parse_file(path: str | Path, kind: str, *, title: str) -> ParseResult:
    path = Path(path)
    if kind == "pdf":
        return parse_pdf(path, title)
    if kind == "docx":
        return parse_docx(path, title)
    if kind == "xlsx":
        return parse_xlsx(path, title)
    if kind == "pptx":
        return parse_pptx(path, title)
    if kind == "html":
        return parse_html(path, title)
    if kind == "epub":
        return parse_epub(path, title)
    if kind == "json":
        return parse_json(path, title)
    if kind in ("png", "jpg", "tiff"):
        return parse_image(path, title)
    if kind in ("csv", "tsv"):
        r = parse_delimited(decode_text(path.read_bytes()), title=title, delimiter="\t" if kind == "tsv" else ",",
                            sheet=Path(title).stem)
        if not r.blocks:
            raise ParseError("no_text", "The file has no rows.")
        return ParseResult(r)
    if kind == "md":
        r = parse_markdown(decode_text(path.read_bytes()))
        if r.title == "Untitled":
            r.title = title
        return ParseResult(r)
    if kind == "txt":
        return ParseResult(parse_text(decode_text(path.read_bytes()), title=title))
    if kind in ("doc", "rtf", "odt", "xls", "ppt"):
        target = {"xls": "xlsx", "ppt": "pptx"}.get(kind, "docx")
        with tempfile.TemporaryDirectory(prefix="oc-lo-") as tmp:
            src = Path(tmp) / f"input.{kind}"
            shutil.copyfile(path, src)
            converted = convert_with_libreoffice(src, target, Path(tmp))
            return parse_file(converted, target, title=title)
    raise ParseError("unsupported_type", "This file type isn't supported.")


def title_from_filename(filename: str) -> str:
    stem = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    return T.clean(re.sub(r"[_]+", " ", stem))[:200] or "Untitled"

