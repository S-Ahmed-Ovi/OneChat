"""Origin normalisation for the widget allow-list and CORS.

An origin is scheme://host[:port]: lowercase, IDNA-encoded host, default ports dropped, no path,
no query, no trailing slash. "https://Acme.example/" and "https://acme.example:443" are the same origin.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}


class InvalidOrigin(ValueError):
    pass


def normalize_origin(value: str, *, allow_http_localhost: bool = True) -> str:
    raw = (value or "").strip()
    if not raw or len(raw) > 300:
        raise InvalidOrigin("Enter an origin such as https://www.example.com")
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise InvalidOrigin("Origins must start with https:// (or http:// for localhost).")
    if parts.username or parts.password:
        raise InvalidOrigin("Origins cannot contain a user name or password.")
    if (parts.path not in ("", "/")) or parts.query or parts.fragment:
        raise InvalidOrigin("Use only the scheme, host and port, without a path.")
    host = parts.hostname
    if not host:
        raise InvalidOrigin("The origin has no host name.")
    if "*" in host:
        raise InvalidOrigin("Wildcards are not allowed; list each origin.")
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise InvalidOrigin("The host name is not valid.") from exc
    try:
        port = parts.port
    except ValueError as exc:
        raise InvalidOrigin("The port is not valid.") from exc

    is_local = host in ("localhost", "127.0.0.1", "[::1]", "::1")
    if scheme == "http" and not (allow_http_localhost and is_local):
        raise InvalidOrigin("Use https:// for public sites.")
    if not is_local and _is_ip(host):
        raise InvalidOrigin("Use a domain name, not an IP address.")

    hostport = f"[{host}]" if ":" in host and not host.startswith("[") else host
    if port is not None and port != _DEFAULT_PORTS[scheme]:
        hostport = f"{hostport}:{port}"
    return f"{scheme}://{hostport}"


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def origin_allowed(request_origin: str | None, allowed: list[str]) -> bool:
    if not request_origin:
        return False
    try:
        candidate = normalize_origin(request_origin)
    except InvalidOrigin:
        return False
    return candidate in set(allowed)
