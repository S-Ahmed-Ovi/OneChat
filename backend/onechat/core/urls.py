"""Small URL helpers with no dependencies."""
from __future__ import annotations

import ipaddress

LOCAL_HOSTNAMES = {"localhost", "host.docker.internal", "gateway.docker.internal"}


def is_local_host(hostname: str) -> bool:
    """True for a server on this machine or the private network: localhost, Docker's name for the host, a one-word
    Docker service name (``ollama``), a ``.local``/``.internal``/``.lan`` name, or a loopback/private/link-local IP."""
    host = hostname.lower().strip("[]")
    if host in LOCAL_HOSTNAMES or ("." not in host and ":" not in host):
        return True
    if host.endswith((".local", ".internal", ".lan", ".home.arpa")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local
