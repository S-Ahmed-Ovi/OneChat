"""SafeFetcher against a mock transport: pinning, DNS checks, redirects, streaming size limit. Needs httpx."""
from __future__ import annotations

import asyncio

import pytest

httpx = pytest.importorskip("httpx")

from onechat.ingest import crawler as C  # noqa: E402

PUBLIC_IP = "93.184.216.34"


def run(c):
    return asyncio.run(c)


# ------------------------------------------------------------------------------------------- fetching
class Site:
    """Mock web server keyed by Host header; records requests so tests can check pinning and headers."""

    def __init__(self, pages: dict[str, tuple[int, str, bytes | str, dict]]):
        self.pages = pages
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = f"{request.headers['host']}{request.url.raw_path.decode()}"
        if key not in self.pages:
            return httpx.Response(404, text="not found")
        status, ctype, body, headers = self.pages[key]
        if "etag" in headers and request.headers.get("if-none-match") == headers["etag"]:
            return httpx.Response(304)
        return httpx.Response(status, content=body.encode() if isinstance(body, str) else body,
                              headers={"content-type": ctype, **headers})


def fetcher_for(site: Site, resolver=None) -> C.SafeFetcher:
    async def res(host, port):
        return [PUBLIC_IP]
    return C.SafeFetcher(user_agent="OneChatBot/1.0", resolver=resolver or res, transport=httpx.MockTransport(site.handler))


def test_connection_is_pinned_to_the_vetted_ip_with_host_and_sni():
    site = Site({"acme.example/": (200, "text/html", "<h1>Hi</h1><p>Text</p>", {})})
    f = fetcher_for(site)
    r = run(f.fetch("https://acme.example/", domain="acme.example"))
    req = site.requests[0]
    assert r.status == 200 and req.url.host == PUBLIC_IP and req.headers["host"] == "acme.example"
    assert req.extensions.get("sni_hostname") == "acme.example"


def test_dns_pointing_to_private_address_is_blocked():
    site = Site({})

    async def rebinding(host, port):
        return [PUBLIC_IP, "10.0.0.7"]          # any private answer blocks the host
    with pytest.raises(C.CrawlError) as info:
        run(fetcher_for(site, rebinding).fetch("https://acme.example/", domain="acme.example"))
    assert info.value.code == "blocked_address" and site.requests == []


def test_redirects_are_rechecked_each_hop():
    site = Site({
        "acme.example/old": (301, "text/html", "", {"location": "https://www.acme.example/new"}),
        "www.acme.example/new": (200, "text/html", "<p>new</p>", {}),
        "acme.example/evil": (302, "text/html", "", {"location": "http://169.254.169.254/latest/meta-data/"}),
        "acme.example/away": (302, "text/html", "", {"location": "https://other.example/"}),
        "acme.example/loop": (302, "text/html", "", {"location": "/loop"}),
    })
    f = fetcher_for(site)
    assert run(f.fetch("https://acme.example/old", domain="acme.example")).url == "https://www.acme.example/new"
    for path, code in (("evil", "bad_url"), ("away", "off_domain"), ("loop", "too_many_redirects")):
        with pytest.raises(C.CrawlError) as info:
            run(f.fetch(f"https://acme.example/{path}", domain="acme.example"))
        assert info.value.code == code
    assert not any(r.url.host == "169.254.169.254" for r in site.requests)


def test_size_limit_is_enforced_while_streaming():
    site = Site({"acme.example/big": (200, "text/html", "x" * (C.MAX_HTML_BYTES + 10), {})})
    with pytest.raises(C.CrawlError) as info:
        run(fetcher_for(site).fetch("https://acme.example/big", domain="acme.example"))
    assert info.value.code == "too_large"


