"""Workspace data export (GDPR-style portability): one zip with every workspace row as JSON Lines and every
stored original file.

    README.txt                  what is inside
    manifest.json               workspace, time, row and file counts
    data/<table>.jsonl          one JSON object per row (model names, token counts and model cost removed)
    files/<storage key>         uploaded originals and crawled pages, as stored

Rows are read as onechat_app under row-level security, so the export cannot contain another workspace's data.
The zip is built in a temporary file (spills to disk above 32 MB) and streamed to the caller.
"""
from __future__ import annotations

import json
import tempfile
import uuid
import zipfile
from datetime import UTC, datetime

from ..core.redact import for_tenant
from ..db import queries_export as E
from ..db import queries_rag as R

README = """OneChat workspace export

data/      one file per table, JSON Lines (one JSON object per line). Times are UTC (ISO 8601).
files/     the original files you uploaded and the pages read from your websites, as stored.
manifest.json  when the export was made and how many rows and files it holds.

Not included: search indexes (rebuilt from these files), cached answers, rate-limit counters, and internal
records of which AI models answered and what they cost.
"""


def _default(v):
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    return str(v)


def row_json(row: dict) -> str:
    return json.dumps(for_tenant(dict(row)), ensure_ascii=False, default=_default, separators=(",", ":"))


async def build_export(ctx, tenant_id) -> tuple[tempfile.SpooledTemporaryFile, str, dict]:
    tid = uuid.UUID(str(tenant_id))
    now = datetime.now(UTC)
    out = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    counts: dict[str, int] = {}
    files = 0
    missing: list[str] = []
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr("README.txt", README)
        async with ctx.db.tenant(tid) as tx:
            tenant = await tx.one(R.RAG_TENANT_APP)
            documents = []
            for table in E.EXPORT_TABLES:
                rows = await tx.all(E.EXPORT[table])
                counts[table] = len(rows)
                z.writestr(f"data/{table}.jsonl", "".join(row_json(r) + "\n" for r in rows))
                if table == "documents":
                    documents = rows
        for doc in documents:
            key = doc.get("storage_key")
            if not key:
                continue
            try:
                with ctx.storage.open(tid, key) as src, z.open(f"files/{key}", "w", force_zip64=True) as dst:
                    while chunk := src.read(1024 * 1024):
                        dst.write(chunk)
                files += 1
            except (FileNotFoundError, OSError):
                missing.append(key)
        manifest = {"workspace": {"id": str(tid), "name": tenant["name"] if tenant else None},
                    "created_at": now.isoformat(), "format": 1, "rows": counts, "files": files, "missing_files": missing}
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    out.seek(0)
    slug = (tenant or {}).get("slug") or str(tid)[:8]
    return out, f"onechat-export-{slug}-{now:%Y%m%d-%H%M}.zip", manifest


def stream(fileobj, chunk: int = 256 * 1024):
    """Iterate a finished export and close (delete) it afterwards."""
    try:
        while data := fileobj.read(chunk):
            yield data
    finally:
        fileobj.close()


async def export_response(ctx, tenant_id, actor) -> StreamingResponse:  # noqa: F821 (FastAPI type)
    from fastapi.responses import StreamingResponse

    from . import audit
    fileobj, filename, manifest = await build_export(ctx, tenant_id)
    async with ctx.db.tenant(uuid.UUID(str(tenant_id))) as tx:
        await audit.tenant_event(tx, actor, "tenant.exported", target_type="tenant", target_id=str(tenant_id),
                                 after={"rows": sum(manifest["rows"].values()), "files": manifest["files"]})
    return StreamingResponse(stream(fileobj), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})
