# Phase 3: Ingestion — decisions

## Upload path (API)

1. Extension checked against the allow-list before any byte is read; plan file-size and document-count limits checked from `Content-Length` when present.
2. The body streams straight to storage (`StorageService.write_async`). The size limit is enforced per chunk, so an oversize upload is stopped at the limit and nothing is kept. The first 8 KB are type-checked (magic bytes vs extension) while streaming, so executables and archives are refused before the rest arrives.
3. On the stored file: ZIP-based formats are opened and their layout checked (DOCX `word/document.xml`, XLSX `xl/workbook.xml`, PPTX `ppt/presentation.xml`, ODT/EPUB `mimetype`), with zip-bomb limits (5,000 entries, 300 MB expanded, ratio 200 for entries over 10 MB) and macro refusal (`vbaProject.bin`). Optional ClamAV scan (clamd INSTREAM).
4. SHA-256 dedupe per workspace (unique index), storage quota re-checked with the real size, document + job rows written, task queued. The API returns 202 at once and never parses anything itself.

## Worker

- Celery queues: `ingest` (documents), `ocr` (images), `crawl`, `reindex`, `default`. Hard time limits: ingest 30 min, crawl 1 h, re-index 4 h; `--max-memory-per-child` recycles workers that grow from parser memory use.
- Stages written to both the document and the job: queued → parsing → chunking → embedding → indexing → ready / failed.
- Permanent problems (damaged, encrypted, no text) fail with a user-facing reason and no retry. Unavailable embedding or search services retry with back-off (30 s, 2 min, 8 min), then fail with "re-index later". A beat task re-queues documents stuck in a non-final state for 30 minutes (lost task, worker restart).

## Parsers

| Format | How |
|---|---|
| PDF | pdfplumber lines with font sizes → headings (≥ 1.25× body size, or bold short lines), bullets/numbering → list items, ruled tables → table blocks, page numbers. Repeated first/last lines on ≥ 50 % of pages, page-number lines and table-of-contents pages are dropped. `(cid:N)` glyphs: a leading one is a bullet. |
| Scanned / legacy-font PDF | A page with almost no text but images, or whose text is mostly Latin-1 symbols (legacy ANSI Bangla fonts such as Bijoy encodings), is rendered at 300 dpi with pdftoppm and OCR'd (`ben+eng`). Up to 300 OCR pages per file. |
| DOCX | Body in order: heading styles, list paragraphs (style or numbering), tables (merged cells once). |
| XLSX | Visible sheets only, first non-empty row as header, up to 50,000 rows × 200 columns per sheet. |
| PPTX | Slide title as heading, text, tables, speaker notes; page = slide. |
| HTML / EPUB | Navigation, scripts, forms, footers removed; headings, paragraphs, lists, tables kept; EPUB chapters in spine order. |
| JSON | Array of records → table; otherwise `path: value` lines under each top-level key. |
| CSV/TSV/TXT/MD | UTF-8, UTF-16 (BOM) or detected legacy encoding. |
| DOC, XLS, PPT, RTF, ODT | LibreOffice headless conversion (private profile, 3-minute limit), then the matching parser. |
| PNG/JPG/TIFF | OCR (multi-page TIFF supported); 60-megapixel cap against decompression bombs. |

## Crawler (SSRF)

- Allowed: http/https, ports 80/443, hostnames only (no IP literals, no `localhost`/`.local`/`.internal`), no credentials in URLs.
- Every hostname is resolved; if any address is not globally routable (`ipaddress.is_global`, which covers private, loopback, link-local and metadata 169.254.169.254, CGNAT 100.64/10, documentation and reserved ranges; IPv4-mapped IPv6 unwrapped) the host is refused. The request goes to the vetted IP with `Host` and TLS SNI set to the hostname, so DNS cannot change between the check and the connection, and certificates are still verified.
- Redirects followed manually (max 5), each re-validated and required to stay on the source's registered domain.
- robots.txt obeyed, including crawl-delay (≤ 10 s) and a 0.5 s minimum gap; a robots.txt server error postpones the crawl. `noindex`/`nofollow` meta respected.
- Limits: depth ≤ 10, pages ≤ the plan's per-crawl cap, 5 MB per HTML page, 20 MB per PDF, 15 s read timeout. Only HTML, plain text and PDF are kept.
- Change detection: ETag/Last-Modified conditional requests and a hash of the extracted text. On 304 the stored copy supplies the links, so re-crawls still reach deeper pages. Pages returning 404/410 are removed. Each page is one document with a stable id per (source, URL).

## Blue/green re-index

- `tenants.index_embedding_profile_id` (migration 0004) records which profile the live index was built with. Queries and new uploads use it, so changing a workspace's profile never mixes vectors from two models. (Phase 1 updated the profile immediately; that would have broken answers until a rebuild.)
- Rebuild: create generation N+1 with the target profile → re-parse and re-embed every ready document from its stored original → catch up changes and deletions made meanwhile → atomic alias swap → record the new generation and profile → bump kb_version → delete N. Uploads finishing during the rebuild are written to both generations. A failure before the swap deletes N+1 and leaves N live. One rebuild per workspace at a time (Redis lock). The reserved spare shard is used for N+1.

## Verified in the sandbox vs. on your server

Verified here: file-type checks, every parser (including real OCR in English and real LibreOffice conversions of DOC, ODT and RTF), crawl logic (robots, patterns, depth, page limits, change detection, 304 link following, removal), URL and address rules, and all SQL statements and migrations against Postgres.

Needs your server: the API upload path, the worker end to end, the fetcher's network behaviour (pinning, redirects, streaming limits; its tests need `httpx`), blue/green against real OpenSearch, Bangla OCR (`ben` data is in the worker image, not in this sandbox), ClamAV.
