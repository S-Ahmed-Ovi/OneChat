"""File-type allow-list: the extension AND the content must agree. MIME types sent by browsers are ignored.

Two steps:
* ``sniff(head, filename)`` runs on the first bytes while the upload streams. It refuses executables, archives and
  unknown extensions early, and returns a provisional kind.
* ``confirm(path, kind)`` runs on the stored file: ZIP-based formats (DOCX, XLSX, PPTX, ODT, EPUB) are opened and their
  internal layout checked, with zip-bomb limits; macro-enabled Office files are refused; text formats must decode.
"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 50 * 1024 * 1024
ZIP_MAX_ENTRIES = 5000
ZIP_MAX_TOTAL = 300 * 1024 * 1024
ZIP_MAX_RATIO = 200

EXTENSIONS = {
    "pdf": "pdf", "doc": "doc", "docx": "docx", "xls": "xls", "xlsx": "xlsx", "ppt": "ppt", "pptx": "pptx",
    "csv": "csv", "tsv": "tsv", "txt": "txt", "md": "md", "markdown": "md", "html": "html", "htm": "html",
    "rtf": "rtf", "odt": "odt", "json": "json", "epub": "epub", "png": "png", "jpg": "jpg", "jpeg": "jpg",
    "tif": "tiff", "tiff": "tiff",
}
TEXT_KINDS = {"csv", "tsv", "txt", "md", "html", "json"}
OLE_KINDS = {"doc", "xls", "ppt"}
ZIP_KINDS = {"docx", "xlsx", "pptx", "odt", "epub"}
IMAGE_KINDS = {"png", "jpg", "tiff"}
SUPPORTED_LABEL = "PDF, Word (DOC, DOCX), Excel (XLS, XLSX), PowerPoint (PPT, PPTX), CSV, TSV, TXT, Markdown, HTML, RTF, ODT, " \
                  "JSON, EPUB and images (PNG, JPG, TIFF)"

_EXECUTABLE = [b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe",
               b"\xca\xfe\xba\xbe", b"#!", b"\x00asm", b"dex\n"]
_ARCHIVE = [b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00", b"\x28\xb5\x2f\xfd", b"MSCF",
            b"\x60\xea", b"LZIP", b"xar!"]
_ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class Rejected(Exception):
    """A refused upload. ``message`` is written for the person uploading."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class Detected:
    kind: str
    extension: str

    @property
    def needs_ocr(self) -> bool:
        return self.kind in IMAGE_KINDS

    @property
    def needs_conversion(self) -> bool:
        return self.kind in OLE_KINDS or self.kind in ("rtf", "odt")


def extension_of(filename: str) -> str:
    name = filename.strip().lower().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return name.rsplit(".", 1)[-1] if "." in name else ""


def sniff(head: bytes, filename: str) -> Detected:
    ext = extension_of(filename)
    if any(head.startswith(m) for m in _EXECUTABLE):
        raise Rejected("executable", "Programs and scripts can't be uploaded.")
    if any(head.startswith(m) for m in _ARCHIVE) or (len(head) > 262 and head[257:262] == b"ustar"):
        raise Rejected("archive", "Archives (ZIP, RAR, 7z and similar) can't be uploaded. Upload the files inside them one by one.")
    kind = EXTENSIONS.get(ext)
    if head.startswith(_ZIP_MAGIC) and kind not in ZIP_KINDS:
        raise Rejected("archive", "Archives (ZIP, RAR, 7z and similar) can't be uploaded. Upload the files inside them one by one.")
    if kind is None:
        raise Rejected("unsupported_type", f"This file type isn't supported. You can upload {SUPPORTED_LABEL}.")
    if not head:
        raise Rejected("empty_file", "The file is empty.")
    is_zip = head.startswith(_ZIP_MAGIC)
    if is_zip and kind not in ZIP_KINDS:
        raise Rejected("archive", "Archives (ZIP, RAR, 7z and similar) can't be uploaded. Upload the files inside them one by one.")
    expected = {
        "pdf": lambda h: h.lstrip(b"\x00\r\n\t ")[:5] == b"%PDF-",
        "rtf": lambda h: h.lstrip(b"\xef\xbb\xbf\r\n\t ").startswith(b"{\\rtf"),
        "png": lambda h: h.startswith(b"\x89PNG\r\n\x1a\n"),
        "jpg": lambda h: h.startswith(b"\xff\xd8\xff"),
        "tiff": lambda h: h.startswith((b"II*\x00", b"MM\x00*")),
    }
    if kind in ZIP_KINDS:
        ok = is_zip
    elif kind in OLE_KINDS:
        ok = head.startswith(_OLE_MAGIC)
    elif kind in TEXT_KINDS:
        ok = _looks_like_text(head)
    else:
        ok = expected[kind](head)
    if not ok:
        raise Rejected("type_mismatch", f"The file's contents don't match its .{ext} extension.")
    return Detected(kind, ext)


def _looks_like_text(head: bytes) -> bool:
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    # Binary formats almost always contain NUL bytes in the first 64 KB; text in any 8-bit encoding does not.
    # Decoding (UTF-8, UTF-16, or a detected legacy encoding) happens in the parser.
    return b"\x00" not in head[:65536]


def _check_zip(path: Path) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise Rejected("corrupt_file", "The file is damaged or not a valid document.") from None
    infos = zf.infolist()
    if len(infos) > ZIP_MAX_ENTRIES:
        raise Rejected("suspicious_file", "The document has too many internal parts to process safely.")
    total = 0
    for i in infos:
        total += i.file_size
        if i.compress_size and i.file_size / i.compress_size > ZIP_MAX_RATIO and i.file_size > 10 * 1024 * 1024:
            raise Rejected("suspicious_file", "The document expands to an unsafe size and can't be processed.")
    if total > ZIP_MAX_TOTAL:
        raise Rejected("suspicious_file", "The document expands to an unsafe size and can't be processed.")
    return zf


def confirm(path: str | Path, detected: Detected) -> Detected:
    """Deeper checks on the stored file. Raises Rejected."""
    path = Path(path)
    kind = detected.kind
    if kind in ZIP_KINDS:
        with _check_zip(path) as zf:
            names = set(zf.namelist())
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                raise Rejected("macros", "Files with macros can't be uploaded. Save the document without macros and try again.")
            if kind == "docx":
                ok = "word/document.xml" in names
            elif kind == "xlsx":
                ok = "xl/workbook.xml" in names
            elif kind == "pptx":
                ok = "ppt/presentation.xml" in names
            else:
                want = b"application/vnd.oasis.opendocument.text" if kind == "odt" else b"application/epub+zip"
                ok = "mimetype" in names and zf.read("mimetype").strip() == want
        if not ok:
            raise Rejected("type_mismatch", f"The file's contents don't match its .{detected.extension} extension.")
    elif kind in TEXT_KINDS:
        with open(path, "rb") as fh:
            data = fh.read(1_000_000)
        if not data.strip():
            raise Rejected("empty_file", "The file is empty.")
        if not _looks_like_text(data):
            raise Rejected("type_mismatch", f"The file's contents don't match its .{detected.extension} extension.")
    return detected
