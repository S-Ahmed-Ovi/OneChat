"""Optional virus scan through a ClamAV daemon (clamd INSTREAM over TCP). Off unless ONECHAT_CLAMD_HOST is set."""
from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass
from pathlib import Path

CHUNK = 64 * 1024


@dataclass(frozen=True)
class ScanResult:
    clean: bool | None          # None: not scanned (scanner off or unreachable)
    signature: str | None = None
    error: str | None = None


async def scan_file(host: str, port: int, path: Path, *, timeout_s: float = 60.0) -> ScanResult:
    if not host:
        return ScanResult(None)
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=5)
    except (OSError, TimeoutError):
        return ScanResult(None, error="unreachable")
    try:
        writer.write(b"zINSTREAM\0")
        with open(path, "rb") as fh:  # noqa: ASYNC230  (small sequential reads of a local file)
            while chunk := fh.read(CHUNK):
                writer.write(struct.pack(">I", len(chunk)) + chunk)
                await writer.drain()
        writer.write(struct.pack(">I", 0))
        await writer.drain()
        reply = (await asyncio.wait_for(reader.read(4096), timeout=timeout_s)).decode(errors="replace").strip("\0 \n")
    except (OSError, TimeoutError):
        return ScanResult(None, error="scan_failed")
    finally:
        writer.close()
    if reply.endswith("OK"):
        return ScanResult(True)
    if reply.endswith("FOUND"):
        return ScanResult(False, signature=reply.rsplit(" ", 2)[-2] if " " in reply else "unknown")
    return ScanResult(None, error="scan_failed")
