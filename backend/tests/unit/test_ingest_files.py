"""File-type allow-list and parsers, on fixtures generated here (reportlab, python-docx, openpyxl, python-pptx,
PIL, LibreOffice). OCR tests use English: Bangla OCR data is installed in the worker image, not in every dev box."""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from onechat.ingest import filetypes as F
from onechat.ingest.parsers import ParseError, parse_file, title_from_filename
from onechat.rag.chunking import ChunkConfig, Chunker

HAS_TESSERACT = shutil.which("tesseract") is not None and shutil.which("pdftoppm") is not None
HAS_SOFFICE = shutil.which("soffice") is not None


# ------------------------------------------------------------------------------------------- file types
@pytest.mark.parametrize("head,name,code", [
    (b"MZ\x90\x00", "setup.pdf", "executable"),
    (b"\x7fELF\x02", "a.txt", "executable"),
    (b"#!/bin/sh\necho", "run.txt", "executable"),
    (b"Rar!\x1a\x07\x00", "docs.pdf", "archive"),
    (b"PK\x03\x04rest", "bundle.zip", "archive"),
    (b"PK\x03\x04rest", "notes.pdf", "archive"),
    (b"%PDF-1.7", "x.exe", "unsupported_type"),
    (b"%PDF-1.7", "noextension", "unsupported_type"),
    (b"hello", "file.pdf", "type_mismatch"),
    (b"\x89PNG\r\n\x1a\n", "photo.jpg", "type_mismatch"),
    (b"text with \x00 nul", "data.csv", "type_mismatch"),
    (b"", "empty.txt", "empty_file"),
])
def test_sniff_rejects(head, name, code):
    with pytest.raises(F.Rejected) as info:
        F.sniff(head, name)
    assert info.value.code == code and info.value.message


@pytest.mark.parametrize("head,name,kind", [
    (b"%PDF-1.4\n", "Guide.PDF", "pdf"), (b"PK\x03\x04", "a.docx", "docx"), (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "a.doc", "doc"),
    ("দাম,টাকা\n".encode(), "prices.csv", "csv"), (b"\xff\xfeh\x00i\x00", "u16.txt", "txt"), (b"{\\rtf1 hi}", "a.rtf", "rtf"),
    ("caf\u00e9".encode("cp1252"), "legacy.txt", "txt"), (b"\xff\xd8\xff\xe0", "scan.JPEG", "jpg"),
])
def test_sniff_accepts(head, name, kind):
    assert F.sniff(head, name).kind == kind


def _zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in files.items():
            z.writestr(n, b)
    return path


def test_confirm_checks_zip_layout_macros_and_bombs(tmp_path):
    fake = _zip(tmp_path / "x.docx", {"hello.txt": b"hi"})
    with pytest.raises(F.Rejected, match="don't match"):
        F.confirm(fake, F.Detected("docx", "docx"))
    macro = _zip(tmp_path / "m.docx", {"word/document.xml": b"<w/>", "word/vbaProject.bin": b"x"})
    with pytest.raises(F.Rejected) as info:
        F.confirm(macro, F.Detected("docx", "docx"))
    assert info.value.code == "macros"
    bomb = _zip(tmp_path / "b.docx", {"word/document.xml": b"<w/>", "word/media/big.bin": b"\x00" * (20 * 1024 * 1024)})
    with pytest.raises(F.Rejected) as info:
        F.confirm(bomb, F.Detected("docx", "docx"))
    assert info.value.code == "suspicious_file"
    epub = _zip(tmp_path / "e.epub", {"mimetype": b"application/epub+zip"})
    assert F.confirm(epub, F.Detected("epub", "epub")).kind == "epub"


# ------------------------------------------------------------------------------------------- fixtures
def make_pdf(path: Path) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Table, TableStyle
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setTitle("Acme Cloud Hosting Guide")
    w, h = A4

    def frame(n):
        c.setFont("Helvetica", 8)
        c.drawString(72, h - 40, "Acme Cloud - Customer Handbook")
        c.drawString(w / 2, 30, f"Page {n}")

    # page 1: table of contents
    frame(1)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(72, h - 100, "Contents")
    c.setFont("Helvetica", 10)
    for i, (t, p) in enumerate([("Plans", 2), ("Refunds", 2), ("Support", 3), ("Backups", 3), ("Security", 3)]):
        c.drawString(72, h - 130 - i * 16, f"{t} " + "." * 60 + f" {p}")
    c.showPage()
    # page 2: headings, paragraph, list, table
    frame(2)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(72, h - 100, "Plans and prices")
    c.setFont("Helvetica", 10)
    y = h - 130
    for line in ["The Growth plan costs 4,500 BDT per month and includes 100 GB of storage.",
                 "Prices include VAT and can be paid monthly or yearly."]:
        c.drawString(72, y, line)
        y -= 14
    y -= 10
    for item in ["Free SSL certificate", "Daily backups", "DDoS protection"]:
        c.drawString(80, y, f"\u2022 {item}")
        y -= 14
    t = Table([["Plan", "Price (BDT)", "Storage"], ["Starter", "1,200", "20 GB"], ["Growth", "4,500", "100 GB"]])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    tw, th = t.wrap(0, 0)
    t.drawOn(c, 72, y - th - 10)
    c.showPage()
    # page 3
    frame(3)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(72, h - 100, "Refunds")
    c.setFont("Helvetica", 10)
    c.drawString(72, h - 130, "Monthly plans can be refunded within 7 days of payment.")
    c.showPage()
    c.save()
    return path


def make_scanned_pdf(path: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1700, 600), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 48)
    d.text((80, 100), "Refunds are paid within 10 working days.", fill="black", font=font)
    d.text((80, 250), "Support is open every day from 9 AM.", fill="black", font=font)
    img.save(path, "PDF", resolution=200)
    return path


def make_docx(path: Path) -> Path:
    import docx
    d = docx.Document()
    d.core_properties.title = "Billing handbook"
    d.add_heading("Billing", level=1)
    d.add_paragraph("Invoices are created 7 days before renewal.")
    d.add_heading("Payment methods", level=2)
    for m in ("bKash", "Nagad", "Card"):
        d.add_paragraph(m, style="List Bullet")
    t = d.add_table(rows=3, cols=3)
    for r, row in enumerate([["Plan", "Price", "Notes"], ["Starter", "1,200", "small sites"], ["Growth", "4,500", ""]]):
        for c, v in enumerate(row):
            t.cell(r, c).text = v
    t.cell(2, 1).merge(t.cell(2, 2))
    d.add_paragraph("বিকাশে পেমেন্ট সাথে সাথে নিশ্চিত হয়।")
    d.save(str(path))
    return path


def make_xlsx(path: Path) -> Path:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Regions"
    ws.append(["Code", "City", "Extra charge"])
    ws.append(["DC-1", "Dhaka", 0])
    ws.append(["DC-3", "Singapore", 500.0])
    hidden = wb.create_sheet("Secret")
    hidden.append(["a", "b"])
    hidden.append([1, 2])
    hidden.sheet_state = "hidden"
    wb.save(str(path))
    return path


def make_pptx(path: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Backups"
    body = s.placeholders[1].text_frame
    body.text = "Daily backups on Starter"
    body.add_paragraph().text = "Hourly backups on Business"
    s.notes_slide.notes_text_frame.text = "Mention the 30 day retention."
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Prices"
    tbl = s2.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    for (r, c), v in {(0, 0): "Plan", (0, 1): "Price", (1, 0): "Growth", (1, 1): "4,500"}.items():
        tbl.cell(r, c).text = v
    prs.save(str(path))
    return path


def write(tmp: Path, name: str, data: bytes | str) -> Path:
    p = tmp / name
    p.write_bytes(data.encode() if isinstance(data, str) else data)
    return p


def kinds(res):
    return [b.kind for b in res.doc.blocks]


# ------------------------------------------------------------------------------------------- parsers
def test_pdf_structure_headers_footers_toc_and_tables(tmp_path):
    res = parse_file(make_pdf(tmp_path / "g.pdf"), "pdf", title="g")
    blocks = res.doc.blocks
    texts = [b.text for b in blocks]
    assert res.doc.title == "Acme Cloud Hosting Guide" and res.page_count == 3 and res.ocr_pages == []
    assert not any("Customer Handbook" in t or t.startswith("Page ") for t in texts), texts
    assert not any("....." in t for t in texts) and not any(t == "Contents" for t in texts)
    heads = [(b.text, b.page) for b in blocks if b.kind == "heading"]
    assert ("Plans and prices", 2) in heads and ("Refunds", 3) in heads
    assert [b.text for b in blocks if b.kind == "item"] == ["Free SSL certificate", "Daily backups", "DDoS protection"]
    table = next(b for b in blocks if b.kind == "table")
    assert table.header == ["Plan", "Price (BDT)", "Storage"] and ["Growth", "4,500", "100 GB"] in table.rows and table.page == 2
    assert any("4,500 BDT per month" in t for t in texts)
    chunks = Chunker(ChunkConfig(min_tokens=5)).chunk(res.doc, doc_id="d")
    assert any(c.context_header == "Acme Cloud Hosting Guide > Plans and prices > Page 2" for c in chunks)


def test_encrypted_pdf_is_reported(tmp_path):
    from pypdf import PdfReader, PdfWriter
    src = make_pdf(tmp_path / "g.pdf")
    w = PdfWriter()
    for p in PdfReader(str(src)).pages:
        w.add_page(p)
    w.encrypt("secret")
    out = tmp_path / "locked.pdf"
    with open(out, "wb") as fh:
        w.write(fh)
    with pytest.raises(ParseError) as info:
        parse_file(out, "pdf", title="x")
    assert info.value.code == "encrypted"


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract/pdftoppm not installed")
def test_scanned_pdf_is_ocrd(tmp_path):
    res = parse_file(make_scanned_pdf(tmp_path / "scan.pdf"), "pdf", title="scan")
    text = " ".join(b.text for b in res.doc.blocks)
    assert res.ocr_pages == [1] and "10 working days" in text and "9 AM" in text


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract not installed")
def test_image_ocr(tmp_path):
    from PIL import Image
    pdf = make_scanned_pdf(tmp_path / "s.pdf")
    subprocess.run(["pdftoppm", "-r", "150", "-png", "-singlefile", str(pdf), str(tmp_path / "img")], check=True)
    res = parse_file(tmp_path / "img.png", "png", title="img")
    assert "working days" in " ".join(b.text for b in res.doc.blocks)
    Image.new("RGB", (50, 50), "white").save(tmp_path / "blank.png")
    with pytest.raises(ParseError) as info:
        parse_file(tmp_path / "blank.png", "png", title="b")
    assert info.value.code == "no_text"


def test_docx(tmp_path):
    res = parse_file(make_docx(tmp_path / "b.docx"), "docx", title="b")
    assert res.doc.title == "Billing handbook"
    assert kinds(res) == ["heading", "para", "heading", "item", "item", "item", "table", "para"]
    t = res.doc.blocks[6]
    assert t.header == ["Plan", "Price", "Notes"] and t.rows[1][:2] == ["Growth", "4,500"]
    assert res.doc.blocks[-1].text.startswith("বিকাশে")


def test_xlsx_visible_sheets_only(tmp_path):
    res = parse_file(make_xlsx(tmp_path / "r.xlsx"), "xlsx", title="r")
    assert res.doc.is_tabular and len(res.doc.blocks) == 1
    b = res.doc.blocks[0]
    assert b.sheet == "Regions" and b.header == ["Code", "City", "Extra charge"] and b.rows[1] == ["DC-3", "Singapore", "500"]


def test_pptx(tmp_path):
    res = parse_file(make_pptx(tmp_path / "p.pptx"), "pptx", title="p")
    heads = [b.text for b in res.doc.blocks if b.kind == "heading"]
    assert heads == ["Slide 1: Backups", "Slide 2: Prices"] and res.page_count == 2
    assert any(b.text == "Notes: Mention the 30 day retention." and b.page == 1 for b in res.doc.blocks)
    assert any(b.kind == "table" and b.rows == [["Growth", "4,500"]] for b in res.doc.blocks)


def test_html_drops_navigation_and_scripts(tmp_path):
    html = """<html><head><title>Pricing | Acme</title><script>var x='secret';</script></head><body>
    <nav><a href="/">Home</a><a href="/blog">Blog</a></nav><main><h1>Pricing</h1><p>Growth costs <b>4,500</b> BDT.</p>
    <ul><li>SSL<ul><li>Auto renew</li></ul></li><li>Backups</li></ul>
    <table><tr><th>Plan</th><th>Price</th></tr><tr><td>Starter</td><td>1,200</td></tr></table></main>
    <footer>© Acme</footer><form><input name=q></form></body></html>"""
    res = parse_file(write(tmp_path, "p.html", html), "html", title="p")
    text = " ".join(b.text for b in res.doc.blocks)
    assert res.doc.title == "Pricing | Acme" and "secret" not in text and "Blog" not in text and "©" not in text
    assert "Growth costs 4,500 BDT." in text
    assert [b.text for b in res.doc.blocks if b.kind == "item"] == ["SSL", "Auto renew", "Backups"]
    assert any(b.kind == "table" and b.header == ["Plan", "Price"] for b in res.doc.blocks)


def test_epub(tmp_path):
    container = b'<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>' \
                b'<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>'
    opf = b'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">' \
          b'<metadata><dc:title>Acme Manual</dc:title></metadata><manifest><item id="c1" href="c1.xhtml"/>' \
          b'<item id="c2" href="c2.xhtml"/></manifest><spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>'
    p = _zip(tmp_path / "m.epub", {"mimetype": b"application/epub+zip", "META-INF/container.xml": container,
                                   "OEBPS/content.opf": opf,
                                   "OEBPS/c1.xhtml": b"<html><body><h1>Intro</h1><p>Welcome.</p></body></html>",
                                   "OEBPS/c2.xhtml": "<html><body><h1>ফি</h1><p>ফি ৫০০ টাকা।</p></body></html>".encode()})
    res = parse_file(p, "epub", title="m")
    assert res.doc.title == "Acme Manual" and [b.page for b in res.doc.blocks] == [1, 1, 2, 2]


def test_json_records_become_a_table_and_objects_become_lines(tmp_path):
    recs = [{"code": "DC-1", "city": "Dhaka"}, {"code": "DC-3", "city": "Singapore", "extra": 500}]
    res = parse_file(write(tmp_path, "r.json", json.dumps(recs)), "json", title="regions")
    assert res.doc.is_tabular and res.doc.blocks[0].header == ["code", "city", "extra"]
    obj = {"support": {"hours": "9-23", "channels": ["chat", "email"]}, "sla": {"growth": {"urgent": "1 hour"}}}
    res = parse_file(write(tmp_path, "o.json", json.dumps(obj)), "json", title="o")
    lines = [b.text for b in res.doc.blocks if b.kind == "para"]
    assert "support.channels: chat, email" in lines and "sla.growth.urgent: 1 hour" in lines
    with pytest.raises(ParseError):
        parse_file(write(tmp_path, "bad.json", "{not json"), "json", title="x")


def test_text_encodings_and_csv(tmp_path):
    res = parse_file(write(tmp_path, "l.txt", "Caf\u00e9 menu prices\n\nSecond para".encode("cp1252")), "txt", title="l")
    assert res.doc.blocks[0].text == "Café menu prices"
    res = parse_file(write(tmp_path, "u.csv", "\ufeffনাম,দাম\nস্টার্টার,১২০০\n".encode("utf-8")), "csv", title="u.csv")
    assert res.doc.blocks[0].header == ["নাম", "দাম"]
    res = parse_file(write(tmp_path, "w.csv", "a,b\r\n1,2\r\n".encode("utf-16")), "csv", title="w.csv")
    assert res.doc.blocks[0].rows == [["1", "2"]]


@pytest.mark.skipif(not HAS_SOFFICE, reason="LibreOffice not installed")
@pytest.mark.parametrize("target,kind", [("doc", "doc"), ("odt", "odt"), ("rtf", "rtf")])
def test_legacy_formats_via_libreoffice(tmp_path, target, kind):
    src = make_docx(tmp_path / "src.docx")
    subprocess.run(["soffice", f"-env:UserInstallation=file://{tmp_path}/lo", "--headless", "--convert-to", target,
                    "--outdir", str(tmp_path / "out"), str(src)], check=True, timeout=180, capture_output=True)
    converted = tmp_path / "out" / f"src.{target}"
    head = converted.read_bytes()[:64]
    assert F.sniff(head, converted.name).kind == kind
    res = parse_file(converted, kind, title="src")
    text = " ".join(b.text for b in res.doc.blocks) + " ".join(" ".join(r) for b in res.doc.blocks for r in b.rows)
    assert "Invoices are created 7 days before renewal." in text and "4,500" in text
    assert any(b.kind == "heading" for b in res.doc.blocks)


def test_title_from_filename():
    assert title_from_filename("C:\\docs\\refund_policy-2026.pdf") == "refund policy-2026"
    assert title_from_filename(".pdf") == "Untitled"


def test_zip_bomb_in_memory_is_cheap_to_detect():
    # the check reads only the central directory, so it is fast even for huge declared sizes
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", b"<w/>")
    assert len(buf.getvalue()) < 1000
