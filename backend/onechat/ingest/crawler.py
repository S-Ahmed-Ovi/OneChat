"""SSRF-safe website crawler. Runs only in the worker; the chat runtime never fetches URLs.

Safety rules, all enforced here:
* http/https only, ports 80/443 only, no user:password in URLs, no IP-literal hosts.
* Every hostname is resolved before connecting; ALL its addresses must be globally routable (no private, loopback,
  link-local incl. cloud metadata 169.254.169.254, carrier-grade NAT, multicast, reserved or documentation ranges,
  IPv4-mapped IPv6 included). The connection goes to the vetted address (pinned), with Host and TLS SNI set to the
  hostname so certificates are still verified — DNS cannot be re-pointed between check and connect.
* Redirects are followed manually (max 5), each hop re-checked: same registered domain, same rules.
* The crawl never leaves the source's registered domain (eTLD+1); robots.txt is obeyed (unreachable robots.txt
  stops the crawl), with its crawl-delay (≤ 10 s) and a 0.5 s minimum gap between requests.
* Limits: depth and page count (source and plan), 5 MB per HTML page, 20 MB per PDF, 15 s read timeout, only HTML,
  plain text and PDF are kept. <meta name="robots" content="noindex/nofollow"> is respected.
* Change detection: conditional requests (ETag / Last-Modified) and a hash of the extracted text, so unchanged pages
  are not re-embedded. Pages that disappear (404/410) are removed from the knowledge base.
"""
from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import ipaddress
import logging
import re
import socket
import time
import urllib.robotparser
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlsplit, urlunsplit

from ..rag import text as T

log = logging.getLogger("onechat.crawler")

MAX_REDIRECTS = 5
MAX_HTML_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 20 * 1024 * 1024
MIN_DELAY_S = 0.5
MAX_CRAWL_DELAY_S = 10.0
KEEP_TYPES = {"text/html": "html", "application/xhtml+xml": "html", "text/plain": "txt", "application/pdf": "pdf"}
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid$|gclid$|mc_cid$|mc_eid$|ref$|_ga$)")
# Multi-label public suffixes common for our users; anything else uses the last two labels. Approximation of the
# Public Suffix List, chosen so that "shop.example.com.bd" → "example.com.bd" and never "com.bd".
MULTI_SUFFIXES = frozenset("""
com.bd net.bd org.bd edu.bd ac.bd gov.bd mil.bd info.bd co.bd
co.uk org.uk ac.uk gov.uk me.uk ltd.uk plc.uk com.au net.au org.au edu.au gov.au co.in net.in org.in ac.in gov.in firm.in
co.jp ne.jp or.jp ac.jp com.sg edu.sg gov.sg org.sg com.my edu.my gov.my co.id ac.id go.id com.pk edu.pk gov.pk com.np
edu.np co.nz org.nz com.br gov.br co.za org.za com.cn edu.cn gov.cn com.tr com.hk com.tw co.kr com.mx com.ar com.sa
com.eg com.ng com.ph com.vn com.lk edu.lk gov.lk co.th ac.th com.qa com.kw com.om com.bh ae.org co.ae
""".split())


class CrawlError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ------------------------------------------------------------------------------------------- URLs and addresses
def registered_domain(host: str) -> str:
    host = host.strip(".").lower()
    labels = host.split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in MULTI_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _host_ascii(host: str) -> str:
    try:
        return host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise CrawlError("bad_url", "The address has an invalid host name.") from None


def normalize_url(url: str) -> str:
    """Canonical form used for de-duplication: no fragment, lowercase host, no default port, no tracking params."""
    url, _ = urldefrag(url.strip())
    p = urlsplit(url)
    host = _host_ascii(p.hostname or "")
    port = p.port
    netloc = host if port in (None, 80 if p.scheme == "http" else 443) else f"{host}:{port}"
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k)])
    return urlunsplit((p.scheme.lower(), netloc, p.path or "/", query, ""))


def validate_url(url: str) -> tuple[str, str]:
    """(normalized url, host). Raises CrawlError for anything the crawler must never request."""
    if len(url) > 2000:
        raise CrawlError("bad_url", "The address is too long.")
    try:
        p = urlsplit(url.strip())
        port = p.port
    except ValueError:
        raise CrawlError("bad_url", "That isn't a valid web address.") from None
    if p.scheme not in ("http", "https"):
        raise CrawlError("bad_url", "Only http:// and https:// addresses can be crawled.")
    if p.username or p.password:
        raise CrawlError("bad_url", "Addresses with a user name or password can't be crawled.")
    if port not in (None, 80, 443):
        raise CrawlError("bad_url", "Only the standard web ports (80 and 443) can be crawled.")
    host = _host_ascii(p.hostname or "")
    if not host or "." not in host or host.endswith((".local", ".localhost", ".internal", ".lan", ".home", ".corp")) \
            or host == "localhost":
        raise CrawlError("bad_url", "Only public websites can be crawled.")
    try:
        ipaddress.ip_address(host.strip("[]"))
        raise CrawlError("bad_url", "Use the website's name, not an IP address.")
    except ValueError:
        pass
    return normalize_url(url), host


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


Resolver = Callable[[str, int], Awaitable[list[str]]]


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(i[4][0] for i in infos))


# ------------------------------------------------------------------------------------------- fetching
@dataclass
class Fetched:
    url: str                      # final URL after redirects (normalized)
    status: int
    content_type: str = ""
    body: bytes = b""
    etag: str | None = None
    last_modified: str | None = None


class SafeFetcher:
    def __init__(self, *, user_agent: str, resolver: Resolver = system_resolver, transport: Any = None,
                 timeout_s: float = 15.0):
        import httpx
        self._httpx = httpx
        self.resolver = resolver
        self.ua = user_agent
        self.client = httpx.AsyncClient(transport=transport, follow_redirects=False, trust_env=False,
                                        timeout=httpx.Timeout(timeout_s, connect=5.0), verify=True)

    async def close(self) -> None:
        await self.client.aclose()

    async def _pinned_ip(self, host: str, port: int) -> str:
        try:
            addrs = await asyncio.wait_for(self.resolver(host, port), timeout=5)
        except (OSError, TimeoutError):
            raise CrawlError("dns", f"{host} could not be found.") from None
        if not addrs:
            raise CrawlError("dns", f"{host} could not be found.")
        if not all(is_public(a) for a in addrs):
            raise CrawlError("blocked_address", f"{host} points to a private or reserved network address and can't be crawled.")
        return addrs[0]

    async def fetch(self, url: str, *, domain: str, max_bytes: int = MAX_PDF_BYTES, headers: dict | None = None) -> Fetched:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            current, host = validate_url(current)
            if registered_domain(host) != domain:
                raise CrawlError("off_domain", "The page redirects to a different website.")
            p = urlsplit(current)
            port = p.port or (443 if p.scheme == "https" else 80)
            ip = await self._pinned_ip(host, port)
            httpx = self._httpx
            target = httpx.URL(scheme=p.scheme, host=ip, port=port, path=p.path or "/", query=p.query.encode())
            req_headers = {"Host": host if p.port in (None, 80, 443) else f"{host}:{port}", "User-Agent": self.ua,
                           "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,text/plain;q=0.8",
                           "Accept-Encoding": "gzip, deflate", **(headers or {})}
            try:
                async with self.client.stream("GET", target, headers=req_headers,
                                              extensions={"sni_hostname": host} if p.scheme == "https" else {}) as r:
                    if r.status_code in (301, 302, 303, 307, 308):
                        loc = r.headers.get("location")
                        if not loc:
                            raise CrawlError("bad_redirect", "The page redirects without a target.")
                        current = urljoin(current, loc)
                        continue
                    ctype = r.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    body = b""
                    if r.status_code == 200 and ctype in KEEP_TYPES:
                        limit = min(max_bytes, MAX_HTML_BYTES if KEEP_TYPES[ctype] != "pdf" else MAX_PDF_BYTES)
                        declared = int(r.headers.get("content-length") or 0)
                        if declared > limit:
                            raise CrawlError("too_large", "The page is too large.")
                        chunks = []
                        size = 0
                        async for chunk in r.aiter_bytes():
                            size += len(chunk)
                            if size > limit:
                                raise CrawlError("too_large", "The page is too large.")
                            chunks.append(chunk)
                        body = b"".join(chunks)
                    return Fetched(current, r.status_code, ctype, body, r.headers.get("etag"), r.headers.get("last-modified"))
            except httpx.HTTPError as exc:
                raise CrawlError("fetch_failed", f"The page could not be fetched ({type(exc).__name__}).") from None
        raise CrawlError("too_many_redirects", "The page redirects too many times.")


# ------------------------------------------------------------------------------------------- page analysis
_META_ROBOTS = re.compile(r"<meta[^>]+name=[\"']robots[\"'][^>]*content=[\"']([^\"']+)[\"']", re.I)


def extract_links(html: str, base_url: str) -> list[str]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    base = soup.find("base", href=True)
    root = urljoin(base_url, base["href"]) if base else base_url  # type: ignore[index]
    out: list[str] = []
    for a in soup.find_all("a", href=True):
        rel = " ".join(a.get("rel") or []).lower()
        if "nofollow" in rel:
            continue
        href = str(a["href"]).strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "#", "data:")):
            continue
        try:
            out.append(normalize_url(urljoin(root, href)))
        except (CrawlError, ValueError):
            continue
    return list(dict.fromkeys(out))


def meta_robots(html: str) -> set[str]:
    m = _META_ROBOTS.search(html[:20000])
    return {x.strip().lower() for x in m.group(1).split(",")} if m else set()


def path_allowed(url: str, include: list[str], exclude: list[str]) -> bool:
    p = urlsplit(url)
    path = p.path + (f"?{p.query}" if p.query else "")
    if include and not any(fnmatch.fnmatch(path, pat) for pat in include):
        return False
    return not any(fnmatch.fnmatch(path, pat) for pat in exclude)


def text_hash(blocks) -> bytes:
    joined = "\n".join(b.text or " | ".join(" | ".join(r) for r in b.rows) for b in blocks)
    return hashlib.sha256(T.search_form(joined).encode()).digest()


# ------------------------------------------------------------------------------------------- crawl plan
@dataclass
class CrawlResult:
    pages_seen: int = 0
    fetched: int = 0
    changed: list[dict] = field(default_factory=list)       # {url, kind, body, etag, last_modified, title, text_hash}
    unchanged: list[str] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)   # url -> reason
    error: str | None = None


async def crawl(fetcher: SafeFetcher, *, root_url: str, max_depth: int, max_pages: int, include: list[str],
                exclude: list[str], known: dict[str, dict], sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> CrawlResult:
    """Breadth-first crawl of one source. ``known`` maps url → previous {etag, last_modified, text_hash, load}, where
    ``load()`` returns the stored HTML of that page (used to follow links when the server answers 304)."""
    from .parsers import html_to_blocks
    root, host = validate_url(root_url)
    domain = registered_domain(host)
    res = CrawlResult()
    # robots.txt
    robots = urllib.robotparser.RobotFileParser()
    rp = urlsplit(root)
    try:
        rob = await fetcher.fetch(f"{rp.scheme}://{rp.netloc}/robots.txt", domain=domain, max_bytes=512 * 1024)
    except CrawlError as exc:
        res.error = f"robots.txt could not be read: {exc.message}"
        return res
    if rob.status >= 500:
        res.error = "robots.txt returned a server error; crawl postponed."
        return res
    robots.parse(rob.body.decode("utf-8", errors="replace").splitlines() if rob.status == 200 else [])
    delay = min(MAX_CRAWL_DELAY_S, max(MIN_DELAY_S, float(robots.crawl_delay(fetcher.ua) or 0)))

    queue: list[tuple[str, int]] = [(root, 0)]
    seen: set[str] = {root}
    last = 0.0
    while queue and res.fetched < max_pages:
        url, depth = queue.pop(0)
        res.pages_seen += 1
        if not robots.can_fetch(fetcher.ua, url):
            res.skipped[url] = "robots.txt"
            continue
        if url != root and not path_allowed(url, include, exclude):
            res.skipped[url] = "pattern"
            continue
        wait = delay - (time.monotonic() - last)
        if wait > 0:
            await sleep(wait)
        last = time.monotonic()
        prev = known.get(url) or {}
        cond = {}
        if prev.get("etag"):
            cond["If-None-Match"] = prev["etag"]
        if prev.get("last_modified"):
            cond["If-Modified-Since"] = prev["last_modified"]
        try:
            f = await fetcher.fetch(url, domain=domain, headers=cond)
        except CrawlError as exc:
            res.skipped[url] = exc.code
            continue
        res.fetched += 1
        if f.status == 304:
            res.unchanged.append(url)
            # Not modified: follow the links of the stored copy, or a re-crawl would stop at the first page.
            loader = prev.get("load")
            if depth < max_depth and loader is not None:
                try:
                    stored = loader()
                except Exception:
                    stored = None
                if stored and "nofollow" not in meta_robots(stored):
                    for link in extract_links(stored, url):
                        try:
                            _, lhost = validate_url(link)
                        except CrawlError:
                            continue
                        if registered_domain(lhost) == domain and link not in seen:
                            seen.add(link)
                            queue.append((link, depth + 1))
            continue
        if f.status in (404, 410):
            res.gone.append(url)
            continue
        if f.status != 200 or f.content_type not in KEEP_TYPES:
            res.skipped[url] = f"http_{f.status}" if f.status != 200 else "content_type"
            continue
        kind = KEEP_TYPES[f.content_type]
        final = f.url
        if final != url and final in seen:
            continue
        seen.add(final)
        if kind == "html":
            html = f.body.decode("utf-8", errors="replace")
            flags = meta_robots(html)
            title, blocks = html_to_blocks(html)
            if "nofollow" not in flags and depth < max_depth:
                for link in extract_links(html, final):
                    try:
                        _, lhost = validate_url(link)
                    except CrawlError:
                        continue
                    if registered_domain(lhost) == domain and link not in seen:
                        seen.add(link)
                        queue.append((link, depth + 1))
            if "noindex" in flags:
                res.skipped[final] = "noindex"
                continue
            if not any(b.kind != "heading" for b in blocks):
                res.skipped[final] = "empty"
                continue
            th = text_hash(blocks)
        else:
            title, th = "", hashlib.sha256(f.body).digest()
        if prev.get("text_hash") == th:
            res.unchanged.append(final)
            continue
        res.changed.append({"url": final, "kind": kind, "body": f.body, "etag": f.etag, "last_modified": f.last_modified,
                            "title": title or final, "text_hash": th})
    return res


def page_doc_id(source_id: uuid.UUID, url: str) -> uuid.UUID:
    """Stable id per (source, url), so a re-crawled page replaces its own document."""
    return uuid.uuid5(source_id, url)
