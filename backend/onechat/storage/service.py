"""Tenant file storage.

Keys are always generated here as  tenants/<tenant uuid>/<area>/<name>  - never from user input -
and every read/write re-checks that the resolved path stays inside that tenant's prefix.
v1 backend: local filesystem (a dedicated Docker volume). An S3-compatible backend implements
the same Backend protocol later; callers do not change.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Protocol

AREAS = ("uploads", "exports", "branding", "tmp")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,180}$")


class StorageError(Exception):
    pass


class Backend(Protocol):
    def write_stream(self, key: str, chunks: Iterator[bytes], max_bytes: int) -> int: ...
    def open(self, key: str) -> BinaryIO: ...
    def delete(self, key: str) -> None: ...
    def delete_prefix(self, prefix: str) -> int: ...
    def exists(self, key: str) -> bool: ...
    def ensure_prefix(self, prefix: str) -> None: ...
    async def write_stream_async(self, key: str, chunks: AsyncIterator[bytes], max_bytes: int) -> int: ...
    def local_path(self, key: str): ...


class LocalBackend:
    def __init__(self, root: str | os.PathLike):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents and path != self.root:
            raise StorageError("path escapes storage root")
        return path

    def ensure_prefix(self, prefix: str) -> None:
        self._path(prefix).mkdir(parents=True, exist_ok=True)

    def write_stream(self, key: str, chunks: Iterator[bytes], max_bytes: int) -> int:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".part-{uuid.uuid4().hex[:8]}")
        written = 0
        try:
            with open(tmp, "wb") as fh:
                for chunk in chunks:
                    written += len(chunk)
                    if written > max_bytes:
                        raise StorageError("file exceeds the size limit")
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            return written
        finally:
            if tmp.exists():
                tmp.unlink()

    def open(self, key: str) -> BinaryIO:
        return open(self._path(key), "rb")

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> int:
        base = self._path(prefix)
        if not base.exists():
            return 0
        count = 0
        for p in sorted(base.rglob("*"), key=lambda x: len(x.parts), reverse=True):
            if p.is_file() or p.is_symlink():
                p.unlink()
                count += 1
            else:
                p.rmdir()
        base.rmdir()
        return count

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    async def write_stream_async(self, key: str, chunks: AsyncIterator[bytes], max_bytes: int) -> int:
        """Async variant for uploads: the limit is enforced while bytes arrive, before anything is kept."""
        import asyncio
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".part-{uuid.uuid4().hex[:8]}")
        written = 0
        fh = open(tmp, "wb")  # noqa: ASYNC230  (local volume; each chunk write is offloaded below)
        try:
            async for chunk in chunks:
                written += len(chunk)
                if written > max_bytes:
                    raise StorageError("file exceeds the size limit")
                await asyncio.to_thread(fh.write, chunk)
            await asyncio.to_thread(fh.flush)
            await asyncio.to_thread(os.fsync, fh.fileno())
            fh.close()
            os.replace(tmp, path)
            return written
        finally:
            if not fh.closed:
                fh.close()
            if tmp.exists():
                tmp.unlink()

    @contextmanager
    def local_path(self, key: str):
        """A filesystem path for parsers. Local backend: the file itself. (An S3 backend downloads to a temp file.)"""
        yield self._path(key)


class StorageService:
    def __init__(self, backend: Backend, signing_key: bytes):
        self.backend = backend
        self._signing_key = signing_key

    @staticmethod
    def tenant_prefix(tenant_id: str | uuid.UUID) -> str:
        return f"tenants/{uuid.UUID(str(tenant_id))}/"

    def key(self, tenant_id: str | uuid.UUID, area: str, name: str) -> str:
        if area not in AREAS:
            raise StorageError(f"unknown area {area!r}")
        if not _SAFE_NAME.match(name) or ".." in name:
            raise StorageError("unsafe file name")
        return f"{self.tenant_prefix(tenant_id)}{area}/{name}"

    def assert_owned(self, tenant_id: str | uuid.UUID, key: str) -> None:
        if not key.startswith(self.tenant_prefix(tenant_id)) or ".." in key:
            raise StorageError("key does not belong to tenant")

    def provision(self, tenant_id: str | uuid.UUID) -> str:
        prefix = self.tenant_prefix(tenant_id)
        for area in AREAS:
            self.backend.ensure_prefix(prefix + area)
        return prefix

    def destroy(self, tenant_id: str | uuid.UUID) -> int:
        return self.backend.delete_prefix(self.tenant_prefix(tenant_id))

    def write(self, tenant_id, key: str, chunks: Iterator[bytes], max_bytes: int) -> int:
        self.assert_owned(tenant_id, key)
        return self.backend.write_stream(key, chunks, max_bytes)

    def open(self, tenant_id, key: str) -> BinaryIO:
        self.assert_owned(tenant_id, key)
        return self.backend.open(key)

    async def write_async(self, tenant_id, key: str, chunks: AsyncIterator[bytes], max_bytes: int) -> int:
        self.assert_owned(tenant_id, key)
        return await self.backend.write_stream_async(key, chunks, max_bytes)  # type: ignore[attr-defined]

    def local_path(self, tenant_id, key: str):
        self.assert_owned(tenant_id, key)
        return self.backend.local_path(key)  # type: ignore[attr-defined]

    def delete(self, tenant_id, key: str) -> None:
        self.assert_owned(tenant_id, key)
        self.backend.delete(key)

    # ---- signed download URLs (served by the API, valid for a few minutes)
    def sign(self, key: str, ttl_s: int = 300, now: float | None = None) -> str:
        exp = int((now if now is not None else time.time()) + ttl_s)
        mac = hmac.new(self._signing_key, f"{key}|{exp}".encode(), hashlib.sha256).digest()
        token = base64.urlsafe_b64encode(mac[:18]).decode().rstrip("=")
        return f"exp={exp}&sig={token}"

    def verify_signature(self, key: str, exp: int, sig: str, now: float | None = None) -> bool:
        if exp < int(now if now is not None else time.time()):
            return False
        mac = hmac.new(self._signing_key, f"{key}|{exp}".encode(), hashlib.sha256).digest()
        expected = base64.urlsafe_b64encode(mac[:18]).decode().rstrip("=")
        return hmac.compare_digest(expected, sig)
