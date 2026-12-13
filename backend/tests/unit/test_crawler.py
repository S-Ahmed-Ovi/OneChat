from __future__ import annotations

import asyncio
import uuid

import pytest

from onechat.ingest import crawler as C

PUBLIC_IP = "93.184.216.34"


def run(c):
    return asyncio.run(c)


@pytest.mark.parametrize("url,ok", [
    ("https://acme.example/", True), ("http://shop.acme.example/a?b=1", True),
    ("ftp://acme.example/", False), ("file:///etc/passwd", False), ("https://user:pw@acme.example/", False),
    ("https://acme.example:8443/", False), ("https://127.0.0.1/", False), ("https://[::1]/", False),
    ("https://169.254.169.254/latest/meta-data", False), ("https://localhost/", False), ("https://intranet/", False),
    ("https://printer.local/", False), ("https://db.internal/", False), ("javascript:alert(1)", False),
])
def test_validate_url(url, ok):
    if ok:
        assert C.validate_url(url)[0].startswith(("http://", "https://"))
    else:
        with pytest.raises(C.CrawlError):
            C.validate_url(url)


@pytest.mark.parametrize("addr,public", [
    ("93.184.216.34", True), ("2606:4700::6810:84e5", True),
    ("10.0.0.5", False), ("172.16.3.1", False), ("192.168.1.1", False), ("127.0.0.1", False), ("169.254.169.254", False),
    ("100.64.0.1", False), ("0.0.0.0", False), ("224.0.0.1", False), ("203.0.113.9", False), ("::1", False),
    ("fe80::1", False), ("fc00::1", False), ("::ffff:10.0.0.1", False), ("::ffff:93.184.216.34", True),
])
def test_is_public(addr, public):
    assert C.is_public(addr) is public


@pytest.mark.parametrize("host,domain", [
    ("www.acme.example", "acme.example"), ("shop.acme.com.bd", "acme.com.bd"), ("acme.com.bd", "acme.com.bd"),
    ("a.b.acme.co.uk", "acme.co.uk"), ("Docs.Acme.Example.", "acme.example"),
])
def test_registered_domain(host, domain):
    assert C.registered_domain(host) == domain


def test_normalize_url_strips_fragment_tracking_and_default_port():
    assert C.normalize_url("HTTPS://Acme.Example:443/a?utm_source=x&id=2#top") == "https://acme.example/a?id=2"



class FakeFetcher:
    """Stands in for SafeFetcher: same fetch() contract, pages keyed by URL, redirects and 304 handled."""
    ua = "OneChatBot/1.0"

    def __init__(self, pages):
        self.pages = pages
        self.requests: list[tuple[str, dict]] = []

    async def fetch(self, url, *, domain, max_bytes=C.MAX_PDF_BYTES, headers=None):
        url, host = C.validate_url(url)
        if C.registered_domain(host) != domain:
            raise C.CrawlError("off_domain", "off")
        self.requests.append((url, headers or {}))
        key = url.split("://", 1)[1]
        if key not in self.pages:
            return C.Fetched(url, 404)
        status, ctype, body, hdrs = self.pages[key]
        if "etag" in hdrs and (headers or {}).get("If-None-Match") == hdrs["etag"]:
            return C.Fetched(url, 304)
        ctype = ctype.split(";", 1)[0]
        return C.Fetched(url, status, ctype, body.encode() if isinstance(body, str) else body, hdrs.get("etag"))


# ------------------------------------------------------------------------------------------- crawl
def site_pages(extra: dict | None = None):
    pages = {
        "acme.example/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /private/\n", {}),
        "acme.example/": (200, "text/html", """<html><head><title>Acme Cloud</title></head><body>
            <nav><a href="/nav-only">nav</a></nav><main><h1>Acme Cloud</h1><p>Hosting for Bangladesh.</p>
            <a href="/pricing">Pricing</a> <a href="/private/admin">Admin</a> <a href="https://other.example/x">Other</a>
            <a href="/blog/post?utm_source=x">Post</a> <a href="/guide.pdf">Guide</a> <a href="/gone">Gone</a>
            <a href="/noindex">NI</a> <a href="mailto:a@b.c">mail</a> <a href="/pricing#plans">Pricing again</a></main>
            </body></html>""", {"etag": '"root-1"'}),
        "acme.example/pricing": (200, "text/html; charset=utf-8",
                                 "<h1>Pricing</h1><p>Growth costs 4,500 BDT.</p><a href='/deep/1'>deeper</a>", {}),
        "acme.example/deep/1": (200, "text/html", "<p>Depth two page.</p><a href='/deep/2'>deeper</a>", {}),
        "acme.example/deep/2": (200, "text/html", "<p>Depth three page.</p>", {}),
        "acme.example/blog/post": (200, "text/html", "<h1>Post</h1><p>Blog text.</p>", {}),
        "acme.example/guide.pdf": (200, "application/pdf", b"%PDF-1.4 fake", {}),
        "acme.example/noindex": (200, "text/html", "<meta name='robots' content='noindex'><p>Hidden</p>", {}),
        "acme.example/private/admin": (200, "text/html", "<p>secret</p>", {}),
    }
    pages.update(extra or {})
    return pages


def test_full_crawl_rules():
    site = FakeFetcher(site_pages())
    slept: list[float] = []

    async def no_sleep(s):
        slept.append(s)
    res = run(C.crawl(site, root_url="https://acme.example/", max_depth=2, max_pages=50,
                      include=[], exclude=["/blog/*"], known={}, sleep=no_sleep))
    changed = {c["url"] for c in res.changed}
    assert changed == {"https://acme.example/", "https://acme.example/pricing", "https://acme.example/deep/1",
                       "https://acme.example/guide.pdf"}
    assert "https://acme.example/deep/2" not in changed                          # depth limit
    assert res.skipped["https://acme.example/private/admin"] == "robots.txt"
    assert res.skipped["https://acme.example/blog/post"] == "pattern"
    assert res.skipped["https://acme.example/noindex"] == "noindex"
    assert set(res.gone) == {"https://acme.example/gone", "https://acme.example/nav-only"}  # nav links are followed
    assert not any("other.example" in u for u, _ in site.requests)        # off-domain never fetched
    # one pause before every request after the first; each is the 0.5 s gap minus the time spent on the page
    assert len(slept) == res.fetched - 1 and all(0.3 < s <= C.MIN_DELAY_S for s in slept)


def test_page_limit_and_change_detection():
    site = FakeFetcher(site_pages())

    async def nosleep(_):
        return None
    first = run(C.crawl(site, root_url="https://acme.example/", max_depth=3, max_pages=3, include=[],
                        exclude=[], known={}, sleep=nosleep))
    assert first.fetched == 3
    bodies = {c["url"]: c["body"].decode() for c in first.changed}
    known = {c["url"]: {"etag": c["etag"], "last_modified": None, "text_hash": c["text_hash"],
                        "load": (lambda u=c["url"]: bodies[u])} for c in first.changed}
    again = run(C.crawl(site, root_url="https://acme.example/", max_depth=1, max_pages=10, include=[],
                        exclude=[], known=known, sleep=nosleep))
    assert "https://acme.example/" in again.unchanged and "https://acme.example/pricing" in again.unchanged
    assert any(h.get("If-None-Match") == '"root-1"' for _, h in site.requests)


def test_robots_unreachable_or_5xx_stops_the_crawl():
    site = FakeFetcher({"acme.example/robots.txt": (503, "text/plain", "down", {})})
    res = run(C.crawl(site, root_url="https://acme.example/", max_depth=1, max_pages=5, include=[], exclude=[],
                      known={}))
    assert res.error and res.fetched == 0


def test_page_doc_id_is_stable():
    s = uuid.uuid4()
    assert C.page_doc_id(s, "https://a.example/x") == C.page_doc_id(s, "https://a.example/x")
    assert C.page_doc_id(s, "https://a.example/x") != C.page_doc_id(s, "https://a.example/y")
