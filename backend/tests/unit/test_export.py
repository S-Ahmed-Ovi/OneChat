"""Workspace export: zip layout, model/token/cost fields removed, original files included, missing files reported."""
from __future__ import annotations

import asyncio
import io
import json
import uuid
import zipfile
from contextlib import asynccontextmanager
from types import SimpleNamespace

from onechat.db import queries_export as E
from onechat.services import export

TID = uuid.uuid4()


class Tx:
    async def one(self, stmt, **kw):
        return {"slug": "acme-cloud", "name": "Acme Cloud", "profile_model": "embed-secret-model"}

    async def all(self, stmt, **kw):
        if stmt is E.EXPORT["documents"]:
            return [{"id": "d1", "title": "Refunds", "storage_key": f"tenants/{TID}/uploads/refunds.pdf", "sha256": b"\x01\x02"},
                    {"id": "d2", "title": "Gone", "storage_key": f"tenants/{TID}/uploads/gone.pdf", "sha256": b"\x03"}]
        if stmt is E.EXPORT["messages"]:
            return [{"id": "m1", "role": "assistant", "content": "রিফান্ড ৭ দিনে", "tokens_in": 1200, "tokens_out": 90,
                     "cost_micros": 410, "latency_ms": 900}]
        return []


class Storage:
    def open(self, tid, key):
        if key.endswith("gone.pdf"):
            raise FileNotFoundError(key)
        return io.BytesIO(b"%PDF-1.7 refunds")


def ctx():
    @asynccontextmanager
    async def tenant(tid):
        assert tid == TID
        yield Tx()
    return SimpleNamespace(db=SimpleNamespace(tenant=tenant), storage=Storage())


def test_export_zip_contents_and_redaction():
    f, name, manifest = asyncio.run(export.build_export(ctx(), TID))
    assert name.startswith("onechat-export-acme-cloud-") and name.endswith(".zip")
    z = zipfile.ZipFile(f)
    names = set(z.namelist())
    assert {"README.txt", "manifest.json", "data/messages.jsonl", "data/documents.jsonl"} <= names
    assert {f"data/{t}.jsonl" for t in E.EXPORT_TABLES} <= names
    assert z.read(f"files/tenants/{TID}/uploads/refunds.pdf") == b"%PDF-1.7 refunds"
    msg = json.loads(z.read("data/messages.jsonl").decode().splitlines()[0])
    assert msg == {"id": "m1", "role": "assistant", "content": "রিফান্ড ৭ দিনে", "latency_ms": 900}
    doc = json.loads(z.read("data/documents.jsonl").decode().splitlines()[0])
    assert doc["sha256"] == "0102"
    m = json.loads(z.read("manifest.json"))
    assert m["rows"]["messages"] == 1 and m["files"] == 1 and m["missing_files"] == [f"tenants/{TID}/uploads/gone.pdf"]
    assert m == manifest
    assert b"embed-secret-model" not in b"".join(z.read(n) for n in names)


def test_internal_tables_are_not_exported():
    assert not {"usage_events", "usage_daily", "tenant_model_assignments", "ingestion_jobs"} & set(E.EXPORT_TABLES)
    assert set(E.EXPORT) == set(E.EXPORT_TABLES)
